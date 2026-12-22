"""Four-row ablation comparison: B0 / B1 / B2a / B2 (DESIGN §7.4).

All systems use the same model snapshot, Playbook, model settings, and budget policy,
run on the same dev cases with ``repeat=3``. Outputs are mapped into the shared
``EvalOutput`` schema and scored with the M4 evaluators/metrics (verdict accuracy,
detection P/R/F1, high-risk recall, type consistency, abstention, coverage, evidence
invariants, pass^k). B0/B1 citations are verified post hoc with the same verifier;
their verified quote rate is reported alongside B2's construction-guaranteed 100%.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Literal

from pydantic_evals.reporting import EvaluationReportAdapter

from .. import __version__
from ..document import parse_contract_file
from ..runtime.agent import run_agent_review
from ..runtime.baselines import run_b0_review, run_b1_review
from ..runtime.models import load_agent_config, resolve_agent_model
from ..schemas import Playbook
from .evaluators import compute_report_metrics
from .metrics import RunRecord, build_run_records, wilson_ci
from .models import EvalInputs, EvalOutput, build_eval_output, count_invalid_tool_calls
from .runner import (
    EVAL_SCHEMA_VERSION,
    EvalDataError,
    _git_commit,
    _prompt_sha256,
    _render_report_text,
    _sha256_json,
    _write_json,
    build_pydantic_dataset,
    load_eval_data,
)

ABLATION_SCHEMA_VERSION = "1.0.0"
ABLATION_SYSTEMS: tuple[str, ...] = ("B0", "B1", "B2a", "B2")
SYSTEM_DESCRIPTIONS = {
    "B0": "单次长上下文 Prompt（无工具；全文 + Playbook + 输出 schema）",
    "B1": "逐规则 Agent（同 5 工具与预算；record_finding 不校验引文、无负向协议）",
    "B2a": "B1 + 证据句柄/核验 + 负向证据 + 重试",
    "B2": "B2a + Critic（只降级；OutputGuardrail）",
}


@dataclass
class _AblationModel:
    resolved: Any
    model_name: str
    model_settings: dict[str, Any]
    budget: Any


def _resolve_ablation_model(model_override: Any) -> _AblationModel:
    from pydantic_ai.models import Model

    # Always load config so budget/model_settings are identical across systems.
    override_spec = model_override if isinstance(model_override, str) else None
    cfg = load_agent_config(model_override=override_spec)
    if isinstance(model_override, Model):
        resolved = model_override
        model_name = getattr(model_override, "model_name", type(model_override).__name__)
    else:
        resolved = resolve_agent_model(cfg.model)
        model_name = cfg.model
    return _AblationModel(
        resolved=resolved,
        model_name=model_name,
        model_settings=cfg.model_settings,
        budget=cfg.budget,
    )


def _make_system_task(
    system: str,
    *,
    model: _AblationModel,
    playbook: Playbook,
    contracts_root: Path,
) -> Callable[[EvalInputs], Any]:
    async def task(inputs: EvalInputs) -> EvalOutput:
        contract_path = Path(inputs.contract_path)
        if not contract_path.is_absolute():
            contract_path = contracts_root / contract_path
        parsed = parse_contract_file(contract_path)

        if system == "B0":
            output = await run_b0_review(
                parsed,
                model=model.resolved,
                playbook=playbook,
                model_settings=model.model_settings or None,
            )
            return output.model_copy(
                update={
                    "case_id": inputs.case_id,
                    "engine_mode": "B0",
                    "model": model.model_name,
                }
            )
        if system == "B1":
            output = await run_b1_review(
                parsed,
                model=model.resolved,
                playbook=playbook,
                budget=model.budget,
                model_settings=model.model_settings or None,
            )
            return output.model_copy(
                update={
                    "case_id": inputs.case_id,
                    "engine_mode": "B1",
                    "model": model.model_name,
                }
            )
        if system in {"B2a", "B2"}:
            outcome = await run_agent_review(
                parsed,
                model=model.resolved,
                playbook=playbook,
                budget=model.budget,
                handle_seed=parsed.sha256[:12],
                model_settings=model.model_settings or None,
                critic=(system == "B2"),
            )
            return build_eval_output(
                case_id=inputs.case_id,
                engine_mode="agent",
                model=outcome.model_name,
                playbook=playbook,
                parsed=parsed,
                findings=outcome.findings,
                usage=outcome.usage,
                elapsed_ms=outcome.elapsed_ms,
                exit_code=outcome.exit_code,
                incomplete=outcome.incomplete,
                rule_runs=outcome.rule_runs,
                runtime_error=("model_error_rules>0" if outcome.exit_code == 1 else None),
                canary=outcome.canary,
                invalid_tool_calls=count_invalid_tool_calls(outcome.messages_by_rule),
            )
        raise ValueError(f"未知消融系统：{system!r}")

    return task


def _citation_metrics(runs: list[RunRecord]) -> dict[str, Any]:
    submitted = 0
    unverified = 0
    findings_with_quotes = 0
    findings_with_verified_quote = 0
    decided_findings = 0
    for run in runs:
        for record in run.records:
            outcome = record.outcome
            if record.pred in {"ok", "violated", "missing"}:
                decided_findings += 1
            if outcome is None:
                continue
            count = int(outcome.evidence_count or 0)
            bad = int(outcome.unverified_evidence_count or 0)
            submitted += count
            unverified += bad
            if count > 0:
                findings_with_quotes += 1
                if count - bad > 0:
                    findings_with_verified_quote += 1
    verified = max(0, submitted - unverified)
    rate = round(verified / submitted, 6) if submitted else None
    return {
        "submittedQuotes": submitted,
        "verifiedQuotes": verified,
        "unverifiedQuotes": unverified,
        "verifiedQuoteRate": rate,
        "verifiedQuoteRateWilson95": wilson_ci(verified, submitted) if submitted else None,
        "decidedFindings": decided_findings,
        "findingsWithQuotes": findings_with_quotes,
        "findingsWithVerifiedQuote": findings_with_verified_quote,
    }


COMPARISON_METRICS = (
    "verdictAccuracy",
    "detectionPrecision",
    "detectionRecall",
    "detectionF1",
    "highRiskRecall",
    "typeConsistencyRate",
    "negativeFalsePositiveRate",
    "abstentionRate",
    "coverageFailureRate",
    "verifiedQuoteRate",
    "invariantPassRate",
)


def _metric_with_ci(metrics: dict[str, Any], citation: dict[str, Any], key: str) -> tuple[float | None, list[float] | None]:
    if key == "verifiedQuoteRate":
        return citation.get("verifiedQuoteRate"), citation.get("verifiedQuoteRateWilson95")
    micro = metrics.get("micro", {}).get(key, {})
    value = micro.get("value")
    ci = micro.get("wilson95") or micro.get("clusterBootstrap95")
    return value, ci


def _ci_overlap(ci_a: list[float] | None, ci_b: list[float] | None) -> bool | None:
    if not ci_a or not ci_b:
        return None
    return bool(max(ci_a[0], ci_b[0]) <= min(ci_a[1], ci_b[1]))


def _round_delta(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(b - a, 6)


def _sum_critic_usage(outputs: Iterable[Any]) -> dict[str, int]:
    totals = {"criticRequests": 0, "criticUpholds": 0, "criticDowngraded": 0, "criticFailed": 0}
    for output in outputs:
        usage = None
        if output is None:
            continue
        if isinstance(output, dict):
            usage = output.get("usage")
        else:
            usage = getattr(output, "usage", None)
        if not isinstance(usage, dict):
            continue
        totals["criticRequests"] += int(usage.get("critic_requests", 0) or 0)
        totals["criticUpholds"] += int(usage.get("critic_upholds", 0) or 0)
        totals["criticDowngraded"] += int(usage.get("critic_downgraded", 0) or 0)
        totals["criticFailed"] += int(usage.get("critic_failed", 0) or 0)
    return totals


def build_comparison(system_results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Build four-row quality+cost table with deltas and CI-overlap flags vs previous system."""
    present = [name for name in ABLATION_SYSTEMS if name in system_results]
    rows: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for system in present:
        result = system_results[system]
        metrics = result["metrics"]
        citation = result["citation"]
        usage = metrics.get("usage", {})
        runs = max(1, int(metrics.get("counts", {}).get("runs", 0) or 0))
        values: dict[str, float | None] = {}
        cis: dict[str, list[float] | None] = {}
        for key in COMPARISON_METRICS:
            value, ci = _metric_with_ci(metrics, citation, key)
            values[key] = value
            cis[key] = ci
        pass_k = metrics.get("passK", {})
        row: dict[str, Any] = {
            "system": system,
            "description": SYSTEM_DESCRIPTIONS.get(system, ""),
            "metrics": values,
            "ci": cis,
            "pass3ContractInvariantsRate": pass_k.get("pass3ContractInvariantsRate"),
            "pass3ContractExactRate": pass_k.get("pass3ContractExactRate"),
            "pass3FindingStabilityRate": pass_k.get("pass3FindingStabilityRate"),
            "pass3FindingExactRate": pass_k.get("pass3FindingExactRate"),
            "citation": citation,
            "counts": {
                k: metrics.get("counts", {}).get(k)
                for k in (
                    "contracts",
                    "runs",
                    "items",
                    "goldPositives",
                    "tp",
                    "fp",
                    "fn",
                    "exact",
                    "abstentions",
                    "unverifiedEvidence",
                    "negativeFailures",
                    "taskFailures",
                    "evaluatorFailures",
                )
            },
            "cost": {
                "modelRequests": usage.get("modelRequests", 0),
                "avgModelRequestsPerRun": round(float(usage.get("modelRequests", 0) or 0) / runs, 2),
                "toolAttempts": usage.get("toolAttempts", 0),
                "avgToolAttemptsPerRun": round(float(usage.get("toolAttempts", 0) or 0) / runs, 2),
                "inputTokens": usage.get("inputTokens", 0),
                "outputTokens": usage.get("outputTokens", 0),
                "estimatedCostUsd": usage.get("estimatedCostUsd", 0.0),
                "wallTimeMs": usage.get("wallTimeMs", 0),
                "avgElapsedMsPerRun": usage.get("meanElapsedMsPerRun", 0.0),
            },
            "deltaVsPrevious": None,
        }
        if previous is not None:
            delta: dict[str, Any] = {}
            for key in COMPARISON_METRICS:
                change = _round_delta(previous["metrics"].get(key), values.get(key))
                delta[key] = {
                    "delta": change,
                    "ciOverlap": _ci_overlap(previous.get("ci", {}).get(key), cis.get(key)),
                    "previous": previous["metrics"].get(key),
                    "current": values.get(key),
                }
            delta["cost"] = {
                "modelRequestsDelta": row["cost"]["modelRequests"] - previous["cost"]["modelRequests"],
                "avgModelRequestsDelta": round(
                    row["cost"]["avgModelRequestsPerRun"] - previous["cost"]["avgModelRequestsPerRun"], 2
                ),
                "inputTokensDelta": row["cost"]["inputTokens"] - previous["cost"]["inputTokens"],
                "outputTokensDelta": row["cost"]["outputTokens"] - previous["cost"]["outputTokens"],
                "wallTimeMsDelta": row["cost"]["wallTimeMs"] - previous["cost"]["wallTimeMs"],
            }
            row["deltaVsPrevious"] = {"previousSystem": previous["system"], **delta}
        rows.append(row)
        previous = row
    comparison: dict[str, Any] = {"order": present, "rows": rows}
    # Critic retention hint (B2 vs B2a); automated metrics cannot replace human citation-support review.
    if "B2a" in system_results and "B2" in system_results:
        row_b2a = next(r for r in rows if r["system"] == "B2a")
        row_b2 = next(r for r in rows if r["system"] == "B2")
        deltas = row_b2["deltaVsPrevious"] or {}
        prec = deltas.get("detectionPrecision", {})
        f1 = deltas.get("detectionF1", {})
        acc = deltas.get("verdictAccuracy", {})
        abst = deltas.get("abstentionRate", {})
        cit = row_b2["citation"]["verifiedQuoteRate"]
        cit_b2a = row_b2a["citation"]["verifiedQuoteRate"]
        eps = 1e-9

        def _gain(entry: dict[str, Any]) -> float:
            value = entry.get("delta")
            return float(value) if isinstance(value, (int, float)) else 0.0

        precision_gain = _gain(prec) > eps
        f1_gain = _gain(f1) > eps
        acc_loss = _gain(acc) < -eps
        abstention_loss = _gain(abst) > eps  # abstentionRate delta positive = more abstention (worse)
        cost_delta = row_b2["cost"]["modelRequests"] - row_b2a["cost"]["modelRequests"]

        def _critic_usage(system: str) -> dict[str, int]:
            raw = system_results.get(system, {}).get("criticUsage") or {}
            return {
                "criticRequests": int(raw.get("criticRequests", 0) or 0),
                "criticUpholds": int(raw.get("criticUpholds", 0) or 0),
                "criticDowngraded": int(raw.get("criticDowngraded", 0) or 0),
                "criticFailed": int(raw.get("criticFailed", 0) or 0),
            }

        critic_b2a = _critic_usage("B2a")
        critic_b2 = _critic_usage("B2")
        no_intervention = (
            critic_b2["criticRequests"] > 0
            and critic_b2["criticDowngraded"] == 0
            and critic_b2["criticFailed"] == 0
        )
        if precision_gain or f1_gain:
            recommendation = (
                "automated detection precision/F1 gain observed; still requires human citation-support spot check "
                "and CI-aware review before making Critic default"
            )
        elif no_intervention:
            recommendation = (
                f"Critic made no interventions ({critic_b2['criticRequests']} requests, "
                f"{critic_b2['criticUpholds']} uphold, 0 downgrade, 0 failed); any B2 vs B2a metric difference is "
                "run-to-run variance, not a Critic effect. No automated gain: per DESIGN §5.6/§7.4, keep Critic "
                "disabled/remove unless human citation-support spot checks show a clear gain"
            )
        else:
            details: list[str] = []
            if acc_loss:
                details.append("verdict accuracy lower")
            if abstention_loss:
                details.append("abstention higher")
            if cost_delta > 0:
                details.append(f"model requests +{cost_delta}")
            if critic_b2["criticDowngraded"]:
                details.append(f"critic downgrades {critic_b2['criticDowngraded']}")
            if critic_b2["criticFailed"]:
                details.append(f"critic failed {critic_b2['criticFailed']}")
            suffix = (" (" + ", ".join(details) + ")") if details else ""
            recommendation = (
                "no automated detection precision/F1 gain over B2a"
                + suffix
                + ": per DESIGN §5.6/§7.4, Critic should be removed or kept disabled unless human "
                "citation-support spot checks show a clear gain"
            )
        comparison["criticDecision"] = {
            "b2a": {
                "detectionPrecision": row_b2a["metrics"]["detectionPrecision"],
                "detectionF1": row_b2a["metrics"]["detectionF1"],
                "verdictAccuracy": row_b2a["metrics"]["verdictAccuracy"],
                "abstentionRate": row_b2a["metrics"]["abstentionRate"],
                "verifiedQuoteRate": cit_b2a,
                "cost": row_b2a["cost"],
                "criticUsage": critic_b2a,
            },
            "b2": {
                "detectionPrecision": row_b2["metrics"]["detectionPrecision"],
                "detectionF1": row_b2["metrics"]["detectionF1"],
                "verdictAccuracy": row_b2["metrics"]["verdictAccuracy"],
                "abstentionRate": row_b2["metrics"]["abstentionRate"],
                "verifiedQuoteRate": cit,
                "cost": row_b2["cost"],
                "criticUsage": critic_b2,
            },
            "deltas": {
                "detectionPrecision": prec,
                "detectionF1": f1,
                "verdictAccuracy": acc,
                "abstentionRate": abst,
                "costModelRequests": cost_delta,
                "verifiedQuoteRate": _round_delta(cit_b2a, cit),
            },
            "humanCitationSupport": "not_measured (no human spot check in this run)",
            "recommendation": recommendation,
        }
    return comparison


def render_ablation_table(comparison: dict[str, Any]) -> str:
    """Compact terminal/markdown-friendly four-row table."""
    def fmt(value: float | None, pct: bool = True) -> str:
        if value is None:
            return "n/a"
        return f"{value * 100:.1f}%" if pct else f"{value:.2f}"

    def delta_text(row: dict[str, Any], key: str) -> str:
        delta = row.get("deltaVsPrevious") or {}
        entry = delta.get(key) or {}
        value = entry.get("delta")
        if value is None:
            return "—"
        sign = "+" if value >= 0 else ""
        overlap = entry.get("ciOverlap")
        overlap_text = "CI重叠" if overlap is True else ("CI不重叠" if overlap is False else "CI n/a")
        return f"{sign}{value * 100:.1f}pp ({overlap_text})"

    header = (
        "System | 说明 | VerdictAcc | DetP | DetR | F1 | HR-Recall | TypeOK | Abstain | "
        "VerifiedQuote | Invariants | pass^3 Contract Exact | ΔF1 vs 上一行 (CI) | Req(avg/run) | Tools(avg/run) | Tokens in/out"
    )
    lines = [header, " | ".join(["---"] * 16)]
    for row in comparison.get("rows", []):
        metrics = row["metrics"]
        cost = row["cost"]
        pass3 = row.get("pass3ContractExactRate")
        lines.append(
            " | ".join(
                [
                    row["system"],
                    row.get("description", ""),
                    fmt(metrics.get("verdictAccuracy")),
                    fmt(metrics.get("detectionPrecision")),
                    fmt(metrics.get("detectionRecall")),
                    fmt(metrics.get("detectionF1")),
                    fmt(metrics.get("highRiskRecall")),
                    fmt(metrics.get("typeConsistencyRate")),
                    fmt(metrics.get("abstentionRate")),
                    fmt(metrics.get("verifiedQuoteRate")),
                    fmt(metrics.get("invariantPassRate")),
                    fmt(pass3) if pass3 is not None else "n/a",
                    delta_text(row, "detectionF1"),
                    f"{cost['modelRequests']} ({cost['avgModelRequestsPerRun']:.1f})",
                    f"{cost['toolAttempts']} ({cost['avgToolAttemptsPerRun']:.1f})",
                    f"{cost['inputTokens']}/{cost['outputTokens']}",
                ]
            )
        )
    decision = comparison.get("criticDecision")
    if decision:
        lines.append("")
        lines.append(
            "Critic 去留（B2 vs B2a）："
            + f"detectionPrecision Δ={decision['deltas'].get('detectionPrecision', {}).get('delta')}, "
            + f"F1 Δ={decision['deltas'].get('detectionF1', {}).get('delta')}, "
            + f"VerdictAcc Δ={decision['deltas'].get('verdictAccuracy', {}).get('delta')}; "
            + f"人工引文支撑：{decision['humanCitationSupport']}"
        )
        usage = decision.get("b2", {}).get("criticUsage") or {}
        if usage.get("criticRequests"):
            lines.append(
                "B2 Critic 调用："
                + f"{usage.get('criticRequests', 0)} 请求 / {usage.get('criticUpholds', 0)} uphold / "
                + f"{usage.get('criticDowngraded', 0)} downgrade / {usage.get('criticFailed', 0)} failed"
            )
        lines.append("  建议：" + decision["recommendation"])
    return "\n".join(lines)


async def run_ablation(
    *,
    evals_dir: str | Path = "evals",
    split: str = "dev",
    systems: Iterable[str] | None = None,
    repeat: int = 3,
    max_concurrency: int = 2,
    out_dir: str | Path | None = None,
    model: Any = None,
    cases: list[str] | None = None,
    progress: bool = False,
    bootstrap_resamples: int = 2000,
    bootstrap_seed: int = 20250601,
    reuse_existing: bool = False,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run B0/B1/B2a/B2 on the same dev cases (repeat=3 default), persist per-system reports + comparison.

    With ``reuse_existing=True`` any already-persisted ``systems/<name>/metrics.json``
    under ``out_dir`` is reused (validated against split/model/repeat/playbook) so
    expensive live systems can be run in separate invocations and merged.
    """
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()
    selected = [str(system) for system in (systems or ABLATION_SYSTEMS)]
    unknown = [s for s in selected if s not in ABLATION_SYSTEMS]
    if unknown:
        raise EvalDataError(f"未知消融系统：{unknown}；可选：{list(ABLATION_SYSTEMS)}")
    if repeat < 1:
        raise ValueError("repeat 必须 >= 1")
    data = load_eval_data(evals_dir, split=split, cases=cases)
    playbook = data.playbook
    rule_order = [rule.id for rule in playbook.rules]
    rule_risks = {rule.id: rule.risk.value for rule in playbook.rules}
    ablation_model = _resolve_ablation_model(model)
    evals_path = Path(evals_dir)
    contracts_root = evals_path.parent
    dataset = build_pydantic_dataset(
        data,
        name=f"clauselens-ablation-{split}",
        bootstrap_resamples=bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
    )
    dataset_snapshot = {
        "schemaVersion": ABLATION_SCHEMA_VERSION,
        "name": dataset.name,
        "split": split,
        "cases": [
            {
                "name": spec.case_id,
                "inputs": spec.inputs.model_dump(mode="json"),
                "expectedOutput": spec.gold.model_dump(mode="json"),
            }
            for spec in data.cases
        ],
        "systems": list(ABLATION_SYSTEMS),
        "repeat": repeat,
    }
    dataset_sha256 = _sha256_json(dataset_snapshot)
    timestamp = started_at.strftime("%Y%m%d-%H%M%S")
    resolved_out = (
        Path(out_dir) if out_dir is not None else evals_path / "results" / f"ablation-{split}-{timestamp}"
    )
    resolved_out.mkdir(parents=True, exist_ok=True)
    systems_dir = resolved_out / "systems"
    system_results: dict[str, dict[str, Any]] = {}
    system_sources: dict[str, str] = {}

    # When reusing, include already-persisted systems in the final comparison even if not requested to run.
    order = [
        system
        for system in ABLATION_SYSTEMS
        if system in set(selected) or (reuse_existing and (systems_dir / system.lower() / "metrics.json").is_file())
    ]
    for system in order:
        system_dir = systems_dir / system.lower()
        existing_metrics_path = system_dir / "metrics.json"
        if reuse_existing and existing_metrics_path.is_file():
            existing = json.loads(existing_metrics_path.read_text(encoding="utf-8"))
            run_info = existing.get("run", {})
            if (
                run_info.get("repeat") != repeat
                or run_info.get("split") != split
                or run_info.get("playbookSha256") != playbook.sha256()
            ):
                raise EvalDataError(
                    f"已有 {system} 结果与当前 repeat/split/playbook 不一致，拒绝混用：{existing_metrics_path}"
                )
            core = {
                key: value
                for key, value in existing.items()
                if key not in {"schemaVersion", "system", "description", "run", "citation"}
            }
            citation = existing.get("citation", {})
            report_path = system_dir / "report.json"
            critic_usage = {"criticRequests": 0, "criticUpholds": 0, "criticDowngraded": 0, "criticFailed": 0}
            try:
                existing_report = json.loads(report_path.read_text(encoding="utf-8"))
                critic_usage = _sum_critic_usage(
                    case.get("output") for case in existing_report.get("cases", []) if isinstance(case, dict)
                )
            except Exception:
                pass
            system_results[system] = {
                "metrics": core,
                "citation": citation,
                "criticUsage": critic_usage,
                "elapsedMs": int(run_info.get("elapsedMs", 0) or 0),
                "reportPath": str(report_path.relative_to(resolved_out)).replace("\\", "/"),
            }
            system_sources[system] = "reused"
            if log:
                log(f"[{system}] 复用已有结果：{existing_metrics_path}")
            continue
        if log:
            log(f"[{system}] 开始：{SYSTEM_DESCRIPTIONS[system]}")
        system_started = time.perf_counter()
        task = _make_system_task(system, model=ablation_model, playbook=playbook, contracts_root=contracts_root)
        report = await dataset.evaluate(
            task,
            name=f"ablation-{system}",
            repeat=repeat,
            max_concurrency=max(1, int(max_concurrency)),
            progress=progress,
            metadata={
                "system": system,
                "repeat": repeat,
                "model": ablation_model.model_name,
                "ablationDatasetSha256": dataset_sha256,
            },
        )
        metrics = compute_report_metrics(
            report,
            rule_order=rule_order,
            rule_risks=rule_risks,
            repeat=repeat,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_seed=bootstrap_seed,
        )
        runs = build_run_records(report.cases, rule_order, rule_risks)
        citation = _citation_metrics(runs)
        critic_usage = _sum_critic_usage(getattr(case, "output", None) for case in report.cases)
        elapsed_ms = int((time.perf_counter() - system_started) * 1000)
        metrics_payload = {
            "schemaVersion": ABLATION_SCHEMA_VERSION,
            "system": system,
            "description": SYSTEM_DESCRIPTIONS[system],
            "run": {
                "split": split,
                "model": ablation_model.model_name,
                "repeat": repeat,
                "elapsedMs": elapsed_ms,
                "datasetSha256": dataset_sha256,
                "playbookSha256": playbook.sha256(),
            },
            **metrics,
            "citation": citation,
            "criticUsage": critic_usage,
        }
        system_dir = systems_dir / system.lower()
        system_dir.mkdir(parents=True, exist_ok=True)
        _write_json(system_dir / "metrics.json", metrics_payload)
        _write_json(system_dir / "dataset.json", dataset_snapshot)
        (system_dir / "report.json").write_bytes(EvaluationReportAdapter.dump_json(report, indent=2, fallback=str))
        (system_dir / "report.txt").write_text(_render_report_text(report), encoding="utf-8")
        system_results[system] = {
            "metrics": metrics,
            "citation": citation,
            "criticUsage": critic_usage,
            "elapsedMs": elapsed_ms,
            "reportPath": str((system_dir / "report.json").relative_to(resolved_out)).replace("\\", "/"),
        }
        system_sources[system] = "executed"
        if log:
            micro = metrics["micro"]
            log(
                f"[{system}] 完成：VerdictAcc={micro['verdictAccuracy']['value']}, "
                f"DetF1={micro['detectionF1']['value']}, verifiedQuotes={citation['verifiedQuoteRate']}, "
                f"requests={metrics['usage']['modelRequests']}, elapsedMs={elapsed_ms}"
            )

    comparison = build_comparison(system_results)
    finished_at = datetime.now(timezone.utc)
    duration_ms = int((time.perf_counter() - started) * 1000)
    run_meta = {
        "name": f"clauselens-ablation-{split}",
        "split": split,
        "systems": order,
        "model": ablation_model.model_name,
        "repeat": repeat,
        "maxConcurrency": max_concurrency,
        "cases": [spec.case_id for spec in data.cases],
        "startedAt": started_at.isoformat(),
        "finishedAt": finished_at.isoformat(),
        "durationMs": duration_ms,
        "totalSystemElapsedMs": sum(int(result.get("elapsedMs", 0) or 0) for result in system_results.values()),
        "executedSystems": [name for name in order if system_sources.get(name) == "executed"],
        "reusedSystems": [name for name in order if system_sources.get(name) == "reused"],
        "systemSources": {name: system_sources.get(name, "executed") for name in order},
        "codeVersion": __version__,
        "gitCommit": _git_commit(),
        "playbookId": playbook.id,
        "playbookSha256": playbook.sha256(),
        "datasetSha256": dataset_sha256,
        "promptSha256": _prompt_sha256(),
        "note": (
            "B0/B1 citations are verified post hoc with the same verifier; B2/B2a verify at write time. "
            "Only synthetic dev contracts are used; human citation-support review was not performed. "
            "Cost uses token/request/wall-time counts because OpenCode Go has no genai-prices cost."
        ),
    }
    aggregate = {
        "schemaVersion": ABLATION_SCHEMA_VERSION,
        "run": run_meta,
        "systems": {
            system: {
                "description": SYSTEM_DESCRIPTIONS[system],
                "citation": result["citation"],
                "criticUsage": result.get("criticUsage", {}),
                "metrics": {
                    **result["metrics"],
                    "citation": result["citation"],
                    "criticUsage": result.get("criticUsage", {}),
                },
                "elapsedMs": result["elapsedMs"],
                "reportPath": result["reportPath"],
            }
            for system, result in system_results.items()
        },
        "comparison": comparison,
    }
    _write_json(resolved_out / "ablation.json", aggregate)
    table = render_ablation_table(comparison)
    (resolved_out / "ablation.txt").write_text(table + "\n", encoding="utf-8")
    manifest = {
        "schemaVersion": ABLATION_SCHEMA_VERSION,
        "runId": resolved_out.name,
        "createdAt": finished_at.isoformat(),
        "codeVersion": __version__,
        "gitCommit": run_meta["gitCommit"],
        "playbookSha256": playbook.sha256(),
        "datasetSha256": dataset_sha256,
        "model": ablation_model.model_name,
        "systems": order,
        "repeat": repeat,
        "files": {
            "ablation": "ablation.json",
            "table": "ablation.txt",
            "systems": "systems/<system>/{metrics.json,report.json,report.txt,dataset.json}",
        },
    }
    _write_json(resolved_out / "manifest.json", manifest)
    return {
        "out_dir": resolved_out,
        "ablation": aggregate,
        "table": table,
        "manifest": manifest,
        "systemReports": {name: result["reportPath"] for name, result in system_results.items()},
    }


__all__ = [
    "ABLATION_SCHEMA_VERSION",
    "ABLATION_SYSTEMS",
    "COMPARISON_METRICS",
    "SYSTEM_DESCRIPTIONS",
    "build_comparison",
    "render_ablation_table",
    "run_ablation",
]
