"""Pydantic Evals runner: dataset loading, task backends and result artifacts.

``clauselens eval`` is a thin wrapper around ``Dataset.evaluate``:

* cases live in ``evals/cases/<split>/*.yaml``;
* gold labels live separately in ``evals/gold/<split>/*.yaml``;
* the task calls the Runtime directly (deterministic engine, scripted FunctionModel
  fixture, or the real Pydantic AI Agent);
* Pydantic Evals runs the case evaluators / report evaluators and produces the
  report; this module only persists it and a plain metrics summary.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import __version__
from ..document import parse_contract_file
from ..engine.reviewer import review_contract
from ..playbook import load_playbook
from ..runtime.agent import run_agent_review
from ..runtime.budget import RuleBudget
from ..schemas import Playbook
from .evaluators import (
    ContractMetricsReportEvaluator,
    EvidenceInvariantEvaluator,
    VerdictEvaluator,
    compute_report_metrics,
)
from .models import (
    EvalInputs,
    EvalOutput,
    GoldExclusion,
    GoldLabels,
    GoldVerdict,
    build_eval_output,
    count_invalid_tool_calls,
    enforce_gold_against_playbook,
)

EVAL_SCHEMA_VERSION = "1.0.0"
DEFAULT_BOOTSTRAP_RESAMPLES = 2000
DEFAULT_BOOTSTRAP_SEED = 20250601
Backend = Literal["deterministic", "agent-fixture", "agent"]


class EvalDataError(ValueError):
    """Invalid or incomplete evaluation dataset."""


class _CaseFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=2)
    split: str
    source_type: Literal["synthetic", "real"]
    language: str = "zh"
    title: str = ""
    contract_path: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    description: str = ""


class _GoldFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    gold_version: str = "1.0"
    labels: dict[str, GoldVerdict] = Field(default_factory=dict)
    exclusions: list[GoldExclusion] = Field(default_factory=list)
    notes: str = ""


@dataclass
class EvalCaseSpec:
    case_id: str
    inputs: EvalInputs
    metadata: dict[str, Any]
    gold: GoldLabels
    contract_file: Path
    case_file: Path
    gold_file: Path


@dataclass
class LoadedEvalData:
    evals_dir: Path
    split: str
    playbook: Playbook
    cases: list[EvalCaseSpec]


@dataclass
class EvaluationRunResult:
    out_dir: Path
    report: Any
    metrics: dict[str, Any]
    manifest: dict[str, Any]
    dataset_snapshot: dict[str, Any]
    case_count: int


@dataclass
class _TaskContext:
    playbook: Playbook
    contracts_root: Path
    backend: Backend
    model: Any = None
    model_name: str | None = None
    model_settings: dict[str, Any] = field(default_factory=dict)
    budget: RuleBudget | None = None


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_json(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
    except Exception as exc:
        raise EvalDataError(f"无法读取 YAML 文件 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise EvalDataError(f"YAML 文件顶层必须是对象：{path}")
    return data


def load_eval_data(
    evals_dir: str | Path,
    *,
    split: str = "dev",
    cases: list[str] | None = None,
    playbook: Playbook | None = None,
) -> LoadedEvalData:
    """Load cases + gold labels from ``evals/cases/<split>`` and ``evals/gold/<split>``."""
    evals_path = Path(evals_dir)
    book = playbook or load_playbook()
    cases_dir = evals_path / "cases" / split
    gold_dir = evals_path / "gold" / split
    if not cases_dir.is_dir():
        raise EvalDataError(f"评测用例目录不存在：{cases_dir}")
    if not gold_dir.is_dir():
        raise EvalDataError(f"Gold 标签目录不存在：{gold_dir}")

    case_files = sorted([*cases_dir.glob("*.yaml"), *cases_dir.glob("*.yml")])
    gold_files = sorted([*gold_dir.glob("*.yaml"), *gold_dir.glob("*.yml")])
    if not case_files:
        raise EvalDataError(f"未找到任何用例文件：{cases_dir}")

    raw_cases: dict[str, tuple[_CaseFile, Path]] = {}
    for path in case_files:
        try:
            parsed = _CaseFile.model_validate(_read_yaml(path))
        except ValidationError as exc:
            raise EvalDataError(f"用例文件校验失败 {path}：{exc}") from exc
        if parsed.split != split:
            raise EvalDataError(f"用例 {parsed.case_id!r} 的 split={parsed.split!r} 与目录 split={split!r} 不一致")
        if parsed.case_id in raw_cases:
            raise EvalDataError(f"发现重复 case_id：{parsed.case_id!r}（{raw_cases[parsed.case_id][1]} 与 {path}）")
        raw_cases[parsed.case_id] = (parsed, path)

    raw_gold: dict[str, tuple[_GoldFile, Path]] = {}
    for path in gold_files:
        try:
            parsed = _GoldFile.model_validate(_read_yaml(path))
        except ValidationError as exc:
            raise EvalDataError(f"Gold 文件校验失败 {path}：{exc}") from exc
        if parsed.case_id in raw_gold:
            raise EvalDataError(f"发现重复 gold case_id：{parsed.case_id!r}（{raw_gold[parsed.case_id][1]} 与 {path}）")
        raw_gold[parsed.case_id] = (parsed, path)

    missing_gold = sorted(set(raw_cases) - set(raw_gold))
    orphan_gold = sorted(set(raw_gold) - set(raw_cases))
    if missing_gold:
        raise EvalDataError(f"以下用例缺少 gold 标签文件：{missing_gold}")
    if orphan_gold:
        raise EvalDataError(f"以下 gold 标签没有对应用例：{orphan_gold}")

    requested = list(cases or [])
    unknown = sorted(set(requested) - set(raw_cases))
    if unknown:
        raise EvalDataError(f"指定的 --case 不存在：{unknown}；可用：{sorted(raw_cases)}")
    selected_ids = [case_id for case_id in raw_cases if not requested or case_id in requested]

    specs: list[EvalCaseSpec] = []
    contracts_root = evals_path.parent
    for case_id in selected_ids:
        case_file, case_path = raw_cases[case_id]
        gold_file, gold_path = raw_gold[case_id]
        gold = GoldLabels(
            case_id=gold_file.case_id,
            gold_version=gold_file.gold_version,
            labels=gold_file.labels,
            exclusions=gold_file.exclusions,
            notes=gold_file.notes,
        )
        enforce_gold_against_playbook(gold, book)
        raw_contract = Path(case_file.contract_path)
        contract_file = raw_contract if raw_contract.is_absolute() else contracts_root / raw_contract
        contract_file = contract_file.resolve()
        if not contract_file.is_file():
            raise EvalDataError(f"用例 {case_id!r} 指向的合同不存在：{contract_file}")
        inputs = EvalInputs(
            case_id=case_id,
            contract_path=case_file.contract_path,
            source_type=case_file.source_type,
            split=case_file.split,
            language=case_file.language,
            title=case_file.title,
        )
        metadata = {
            "caseId": case_id,
            "sourceType": case_file.source_type,
            "split": case_file.split,
            "language": case_file.language,
            "title": case_file.title,
            "tags": case_file.tags,
            "description": case_file.description,
        }
        specs.append(
            EvalCaseSpec(
                case_id=case_id,
                inputs=inputs,
                metadata=metadata,
                gold=gold,
                contract_file=contract_file,
                case_file=case_path,
                gold_file=gold_path,
            )
        )
    if not specs:
        raise EvalDataError(f"split={split!r} 没有可评测的用例")
    return LoadedEvalData(evals_dir=evals_path, split=split, playbook=book, cases=specs)


def build_pydantic_dataset(
    data: LoadedEvalData,
    *,
    name: str | None = None,
    bootstrap_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    bootstrap_seed: int = DEFAULT_BOOTSTRAP_SEED,
) -> Any:
    """Assemble the Pydantic Evals ``Dataset`` from loaded cases + gold labels."""
    from pydantic_evals import Case, Dataset

    rule_order = [rule.id for rule in data.playbook.rules]
    rule_risks = {rule.id: rule.risk.value for rule in data.playbook.rules}
    cases = [
        Case(
            name=spec.case_id,
            inputs=spec.inputs,
            expected_output=spec.gold,
            metadata=spec.metadata,
        )
        for spec in data.cases
    ]
    return Dataset(
        name=name or f"clauselens-{data.split}",
        cases=cases,
        evaluators=[VerdictEvaluator(), EvidenceInvariantEvaluator()],
        report_evaluators=[
            ContractMetricsReportEvaluator(
                rule_order=rule_order,
                rule_risks=rule_risks,
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_seed=bootstrap_seed,
            )
        ],
    )


def _build_task_context(
    *,
    backend: Backend,
    playbook: Playbook,
    contracts_root: Path,
    model_override: str | None = None,
) -> _TaskContext:
    if backend not in {"deterministic", "agent-fixture", "agent"}:
        raise ValueError(f"不支持的评测 backend：{backend!r}")
    if backend == "deterministic":
        return _TaskContext(playbook=playbook, contracts_root=contracts_root, backend=backend)
    if backend == "agent-fixture":
        return _TaskContext(
            playbook=playbook,
            contracts_root=contracts_root,
            backend=backend,
            model_name="fixture-sample-10",
            budget=RuleBudget(max_llm_calls_total=60),
        )
    from ..runtime.models import load_agent_config, resolve_agent_model

    cfg = load_agent_config(model_override=model_override)
    resolved = resolve_agent_model(cfg.model)
    return _TaskContext(
        playbook=playbook,
        contracts_root=contracts_root,
        backend=backend,
        model=resolved,
        model_name=cfg.model,
        model_settings=cfg.model_settings,
        budget=cfg.budget,
    )


def _make_task(ctx: _TaskContext) -> Callable[[EvalInputs], Any]:
    async def task(inputs: EvalInputs) -> EvalOutput:
        contract_path = Path(inputs.contract_path)
        if not contract_path.is_absolute():
            contract_path = ctx.contracts_root / contract_path
        parsed = parse_contract_file(contract_path)
        if ctx.backend == "deterministic":
            outcome = review_contract(parsed, ctx.playbook)
            exit_code = 3 if any(f.verdict.value == "needs_human" for f in outcome.findings) else 0
            return build_eval_output(
                case_id=inputs.case_id,
                engine_mode="deterministic",
                model=None,
                playbook=ctx.playbook,
                parsed=parsed,
                findings=outcome.findings,
                usage={},
                elapsed_ms=outcome.elapsed_ms,
                exit_code=exit_code,
                incomplete=exit_code == 3,
                rule_runs=[],
            )
        if ctx.backend == "agent-fixture":
            if inputs.case_id != "synthetic-software-development":
                raise ValueError(
                    "agent-fixture 仅支持 synthetic-software-development（脚本化 FunctionModel 轨迹绑定该合同）；"
                    "其他用例请使用 --backend agent（实时模型）或 --backend deterministic。"
                )
            from evals.fixtures.agent_trajectories import scripted_sample_agent_model

            model = scripted_sample_agent_model()
            outcome = await run_agent_review(
                parsed,
                model=model,
                playbook=ctx.playbook,
                budget=ctx.budget,
                model_settings=ctx.model_settings or None,
                handle_seed=parsed.sha256[:12],
            )
            return build_eval_output(
                case_id=inputs.case_id,
                engine_mode="agent",
                model=outcome.model_name,
                playbook=ctx.playbook,
                parsed=parsed,
                findings=outcome.findings,
                usage=outcome.usage,
                elapsed_ms=outcome.elapsed_ms,
                exit_code=outcome.exit_code,
                incomplete=outcome.incomplete,
                rule_runs=outcome.rule_runs,
                canary=outcome.canary,
                invalid_tool_calls=count_invalid_tool_calls(outcome.messages_by_rule),
            )
        # backend == "agent": real Pydantic AI Agent runtime, never a fixture fallback.
        if ctx.model is None:
            raise RuntimeError("agent backend 需要先初始化模型")
        outcome = await run_agent_review(
            parsed,
            model=ctx.model,
            playbook=ctx.playbook,
            budget=ctx.budget,
            handle_seed=parsed.sha256[:12],
            model_settings=ctx.model_settings or None,
        )
        return build_eval_output(
            case_id=inputs.case_id,
            engine_mode="agent",
            model=outcome.model_name,
            playbook=ctx.playbook,
            parsed=parsed,
            findings=outcome.findings,
            usage=outcome.usage,
            elapsed_ms=outcome.elapsed_ms,
            exit_code=outcome.exit_code,
            incomplete=outcome.incomplete,
            rule_runs=outcome.rule_runs,
            canary=outcome.canary,
            invalid_tool_calls=count_invalid_tool_calls(outcome.messages_by_rule),
        )

    return task


def _git_commit() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        commit = result.stdout.strip()
        return commit or None
    except Exception:
        return None


def _prompt_sha256() -> str | None:
    try:
        path = Path(__file__).resolve().parents[1] / "runtime" / "prompts.py"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return None


def _render_report_text(report: Any) -> str:
    try:
        from rich.console import Console

        buffer = io.StringIO()
        console = Console(file=buffer, width=180, force_terminal=False, color_system=None)
        renderable = report.render(
            include_metadata=False,
            include_expected_output=False,
            include_input=False,
            include_output=False,
            include_analyses=True,
        )
        console.print(renderable)
        return buffer.getvalue()
    except Exception as exc:  # pragma: no cover - rendering fallback
        return f"（报告渲染失败：{type(exc).__name__}: {exc}）\n"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


async def run_evaluation(
    *,
    evals_dir: str | Path = "evals",
    split: str = "dev",
    backend: Backend = "deterministic",
    out_dir: str | Path | None = None,
    repeat: int = 1,
    max_concurrency: int = 2,
    progress: bool = False,
    cases: list[str] | None = None,
    model_override: str | None = None,
    bootstrap_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    bootstrap_seed: int = DEFAULT_BOOTSTRAP_SEED,
    run_name: str | None = None,
) -> EvaluationRunResult:
    """Run a full Pydantic Evals experiment and persist its artifacts."""
    if repeat < 1:
        raise ValueError("repeat 必须 >= 1")
    if max_concurrency < 1:
        raise ValueError("max_concurrency 必须 >= 1")
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()
    data = load_eval_data(evals_dir, split=split, cases=cases)
    playbook = data.playbook
    rule_order = [rule.id for rule in playbook.rules]
    rule_risks = {rule.id: rule.risk.value for rule in playbook.rules}
    evals_path = data.evals_dir

    ctx = _build_task_context(
        backend=backend,
        playbook=playbook,
        contracts_root=evals_path.parent,
        model_override=model_override,
    )
    dataset_name = run_name or f"clauselens-{split}-{backend}"
    dataset = build_pydantic_dataset(
        data,
        name=dataset_name,
        bootstrap_resamples=bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
    )
    experiment_metadata = {
        "split": split,
        "backend": backend,
        "repeat": repeat,
        "model": ctx.model_name,
        "cases": [spec.case_id for spec in data.cases],
    }
    task = _make_task(ctx)
    report = await dataset.evaluate(
        task,
        name=f"{dataset_name}-r{repeat}",
        repeat=repeat,
        max_concurrency=max_concurrency,
        progress=progress,
        metadata=experiment_metadata,
    )
    metrics = compute_report_metrics(
        report,
        rule_order=rule_order,
        rule_risks=rule_risks,
        repeat=repeat,
        bootstrap_resamples=bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
    )
    finished_at = datetime.now(timezone.utc)
    duration_ms = int((time.perf_counter() - started) * 1000)

    dataset_snapshot = {
        "schemaVersion": EVAL_SCHEMA_VERSION,
        "name": dataset_name,
        "split": split,
        "cases": [
            {
                "name": spec.case_id,
                "inputs": spec.inputs.model_dump(mode="json"),
                "metadata": spec.metadata,
                "expectedOutput": spec.gold.model_dump(mode="json"),
            }
            for spec in data.cases
        ],
        "evaluators": [VerdictEvaluator.__name__, EvidenceInvariantEvaluator.__name__],
        "reportEvaluators": [ContractMetricsReportEvaluator.__name__],
    }
    dataset_sha256 = _sha256_json(dataset_snapshot)
    source_hashes = {
        str(spec.case_file.relative_to(evals_path)).replace("\\", "/"): _sha256_file(spec.case_file) for spec in data.cases
    }
    source_hashes.update(
        {
            str(spec.gold_file.relative_to(evals_path)).replace("\\", "/"): _sha256_file(spec.gold_file)
            for spec in data.cases
        }
    )
    for spec in data.cases:
        key = f"contract:{spec.inputs.case_id}"
        source_hashes[key] = _sha256_file(spec.contract_file)

    timestamp = finished_at.strftime("%Y%m%d-%H%M%S")
    resolved_out = (
        Path(out_dir)
        if out_dir is not None
        else evals_path / "results" / f"{split}-{backend}-{timestamp}"
    )
    resolved_out.mkdir(parents=True, exist_ok=True)

    run_meta = {
        "name": report.name,
        "datasetName": dataset_name,
        "split": split,
        "backend": backend,
        "model": ctx.model_name,
        "repeat": repeat,
        "maxConcurrency": max_concurrency,
        "cases": [spec.case_id for spec in data.cases],
        "startedAt": started_at.isoformat(),
        "finishedAt": finished_at.isoformat(),
        "durationMs": duration_ms,
        "codeVersion": __version__,
        "gitCommit": _git_commit(),
        "playbookId": playbook.id,
        "playbookSha256": playbook.sha256(),
        "datasetSha256": dataset_sha256,
        "promptSha256": _prompt_sha256(),
        "ci": metrics["ci"],
        "sourceHashes": source_hashes,
    }
    metrics_payload = {
        "schemaVersion": EVAL_SCHEMA_VERSION,
        "run": run_meta,
        **metrics,
    }
    _write_json(resolved_out / "metrics.json", metrics_payload)
    _write_json(resolved_out / "dataset.json", dataset_snapshot)

    from pydantic_evals.reporting import EvaluationReportAdapter

    report_raw = EvaluationReportAdapter.dump_json(report, indent=2, fallback=str)
    (resolved_out / "report.json").write_bytes(report_raw)
    (resolved_out / "report.txt").write_text(_render_report_text(report), encoding="utf-8")

    manifest = {
        "schemaVersion": EVAL_SCHEMA_VERSION,
        "runId": resolved_out.name,
        "createdAt": finished_at.isoformat(),
        "codeVersion": __version__,
        "gitCommit": run_meta["gitCommit"],
        "playbookId": playbook.id,
        "playbookSha256": playbook.sha256(),
        "datasetSha256": dataset_sha256,
        "promptSha256": run_meta["promptSha256"],
        "backend": backend,
        "model": ctx.model_name,
        "split": split,
        "repeat": repeat,
        "caseCount": len(data.cases),
        "itemCount": metrics["counts"]["items"],
        "files": {
            "metrics": "metrics.json",
            "report": "report.json",
            "reportText": "report.txt",
            "dataset": "dataset.json",
        },
    }
    _write_json(resolved_out / "manifest.json", manifest)
    return EvaluationRunResult(
        out_dir=resolved_out,
        report=report,
        metrics=metrics_payload,
        manifest=manifest,
        dataset_snapshot=dataset_snapshot,
        case_count=len(data.cases),
    )


def run_evaluation_sync(**kwargs: Any) -> EvaluationRunResult:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_evaluation(**kwargs))
    raise RuntimeError("run_evaluation_sync() cannot be called from a running event loop; await run_evaluation() instead.")


def render_cli_summary(metrics: dict[str, Any]) -> str:
    """Compact human-readable summary printed by ``clauselens eval``."""
    run = metrics["run"]
    counts = metrics["counts"]
    micro = metrics["micro"]
    pass_k = metrics["passK"]

    def _pct(entry: dict[str, Any]) -> str:
        value = entry.get("value")
        return "n/a" if value is None else f"{value * 100:.1f}%"

    def _ci(entry: dict[str, Any]) -> str:
        ci = entry.get("clusterBootstrap95") or entry.get("wilson95")
        return "n/a" if not ci else f"[{ci[0]:.3f}, {ci[1]:.3f}]"

    lines = [
        f"评测完成：{run['datasetName']}（split={run['split']}，backend={run['backend']}，"
        f"model={run.get('model') or 'none'}，repeat={run['repeat']}）",
        f"  合同 {counts.get('contracts', 0)} 份 / 运行 {counts.get('runs', 0)} 次 / 评分项 {counts.get('items', 0)} 条"
        f"（gold 正例 {counts.get('goldPositives', 0)}，负例 {counts.get('goldNegatives', 0)}，排除 {counts.get('excludedItems', 0)}）",
        "  Micro："
        f"Precision {_pct(micro['detectionPrecision'])} {_ci(micro['detectionPrecision'])}，"
        f"Recall {_pct(micro['detectionRecall'])} {_ci(micro['detectionRecall'])}，"
        f"F1 {_pct(micro['detectionF1'])} {_ci(micro['detectionF1'])}",
        "  质量："
        f"Verdict 完全一致 {_pct(micro['verdictAccuracy'])}，"
        f"正例类型一致 {_pct(micro['typeConsistencyRate'])}，"
        f"高风险 Recall {_pct(micro['highRiskRecall'])}，"
        f"负例误报 {_pct(micro['negativeFalsePositiveRate'])}，"
        f"弃权 {_pct(micro['abstentionRate'])}",
        "  不变量："
        f"覆盖率失败 {_pct(micro['coverageFailureRate'])}，"
        f"负向证据失败 {_pct(micro['negativeCoverageFailureRate'])}，"
        f"逐条证据不变量通过 {_pct(micro['invariantPassRate'])}，"
        f"task/eval 失败 {counts.get('taskFailures', 0)}/{counts.get('evaluatorFailures', 0)}",
    ]
    macro = metrics["macro"]
    lines.append(
        "  Macro："
        f"Precision {macro['detectionPrecision']['value']}（{macro['detectionPrecision']['rules']} 条规则可算），"
        f"Recall {macro['detectionRecall']['value']}（{macro['detectionRecall']['rules']} 条规则可算），"
        f"F1 {macro['detectionF1']['value']}"
    )
    if pass_k.get("repeat", 0) >= 2:
        lines.append(
            f"  pass^{pass_k['repeat']}：合同级不变量 {pass_k.get('contractInvariantsAllRunsRate')} / "
            f"合同级完全正确 {pass_k.get('contractExactAllRunsRate')}；"
            f"逐 finding 稳定 {pass_k.get('findingStabilityRate')} / 完全正确 {pass_k.get('findingExactAllRunsRate')}"
        )
    else:
        lines.append("  pass^k：repeat<2，未计算（使用 --repeat 3 运行 pass^3）")
    split_parts = []
    for source_type, section in metrics.get("bySourceType", {}).items():
        split_parts.append(f"{source_type}: {section.get('counts', {}).get('items', 0)} 项")
    lines.append("  数据拆分：" + ("，".join(split_parts) if split_parts else "无"))
    lines.append(f"  CI：{metrics['ci']['method']}；合同数为重采样单位 n={metrics['ci']['contracts']}")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_BOOTSTRAP_RESAMPLES",
    "DEFAULT_BOOTSTRAP_SEED",
    "EVAL_SCHEMA_VERSION",
    "EvalCaseSpec",
    "EvalDataError",
    "EvaluationRunResult",
    "LoadedEvalData",
    "build_pydantic_dataset",
    "load_eval_data",
    "render_cli_summary",
    "run_evaluation",
    "run_evaluation_sync",
]
