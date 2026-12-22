"""Evaluation metrics: per-rule P/R/F1, micro/macro, coverage and cluster bootstrap CI.

All formulas are explicit and documented in ``evals/README.md``.  The scoring unit
is ``(contract, rule)``; gold labels are ``ok | violated | missing``; a predicted
``needs_human`` (or missing/invalid finding) is an abstention, never a correct
positive.  Binomial Wilson intervals use ``statsmodels`` when available; cluster
bootstrap CIs resample contracts (not findings) with ``scipy.stats.bootstrap``.
"""

from __future__ import annotations

import math
import random
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import EvalOutput, GoldLabels, RuleOutcome, coverage_is_sufficient

METRIC_KEYS = (
    "detectionPrecision",
    "detectionRecall",
    "detectionF1",
    "verdictAccuracy",
    "typeConsistencyRate",
    "highRiskRecall",
    "negativeFalsePositiveRate",
    "abstentionRate",
    "coverageFailureRate",
    "negativeCoverageFailureRate",
    "invariantPassRate",
)


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value):
        return None
    return round(float(value), digits)


def _safe_div(num: float, den: float) -> float | None:
    if den <= 0:
        return None
    return _round(num / den)


@dataclass
class RuleRecord:
    case_id: str
    source_type: str
    rule_id: str
    risk: str
    gold: str
    pred: str | None
    outcome: RuleOutcome | None
    coverage_status: str | None
    negative_required: bool = False
    negative_complete: bool = False
    unverified_evidence_count: int = 0

    @property
    def gold_positive(self) -> bool:
        return self.gold in {"violated", "missing"}

    @property
    def pred_positive(self) -> bool:
        return self.pred in {"violated", "missing"}

    @property
    def abstained(self) -> bool:
        return self.pred not in {"ok", "violated", "missing"}

    @property
    def exact(self) -> bool:
        return self.pred == self.gold

    @property
    def tp(self) -> bool:
        return self.gold_positive and self.pred_positive

    @property
    def fp(self) -> bool:
        return (not self.gold_positive) and self.pred_positive

    @property
    def fn(self) -> bool:
        return self.gold_positive and not self.pred_positive

    @property
    def positive_type_match(self) -> bool:
        return self.gold_positive and self.pred == self.gold

    @property
    def item_invariants_ok(self) -> bool:
        if self.outcome is None:
            return False
        if not self.outcome.schema_valid or self.outcome.unverified_evidence_count != 0:
            return False
        if self.negative_required and not self.negative_complete:
            return False
        return True


@dataclass
class RunRecord:
    case_id: str
    run_name: str
    split: str
    source_type: str
    gold: GoldLabels
    output: EvalOutput | None
    records: list[RuleRecord]
    excluded_rule_ids: set[str] = field(default_factory=set)
    invariants_ok: bool = False
    exact_all: bool = False
    elapsed_ms: int = 0

    @property
    def record_map(self) -> dict[str, RuleRecord]:
        return {record.rule_id: record for record in self.records}


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _coerce_gold(value: Any) -> GoldLabels:
    if isinstance(value, GoldLabels):
        return value
    if isinstance(value, dict):
        return GoldLabels.model_validate(value)
    if hasattr(value, "model_dump"):
        return GoldLabels.model_validate(value.model_dump())
    raise TypeError(f"expected GoldLabels-compatible object, got {type(value).__name__}")


def _coerce_output(value: Any) -> EvalOutput | None:
    if value is None or isinstance(value, EvalOutput):
        return value
    if isinstance(value, dict):
        try:
            return EvalOutput.model_validate(value)
        except Exception:
            return None
    if hasattr(value, "model_dump"):
        try:
            return EvalOutput.model_validate(value.model_dump())
        except Exception:
            return None
    return None


def build_run_records(
    cases: Iterable[Any],
    rule_order: list[str],
    rule_risks: dict[str, str],
) -> list[RunRecord]:
    """Convert Pydantic Evals report cases into plain evaluation run records."""
    runs: list[RunRecord] = []
    for case in cases:
        metadata = _attr(case, "metadata") or {}
        inputs = _attr(case, "inputs")
        expected = _coerce_gold(_attr(case, "expected_output"))
        output = _coerce_output(_attr(case, "output"))
        case_id = (
            (metadata.get("caseId") if isinstance(metadata, dict) else None)
            or expected.case_id
            or _attr(case, "source_case_name")
            or _attr(case, "name")
            or "unknown"
        )
        source_type = (
            (metadata.get("sourceType") if isinstance(metadata, dict) else None)
            or _attr(inputs, "source_type")
            or "synthetic"
        )
        split = (metadata.get("split") if isinstance(metadata, dict) else None) or _attr(inputs, "split") or "dev"

        excluded = expected.excluded_rule_ids
        outcome_map = output.outcomes_by_rule if output is not None else {}
        records: list[RuleRecord] = []
        for rule_id in rule_order:
            if rule_id in excluded:
                continue
            if rule_id not in expected.labels:
                continue
            outcome = outcome_map.get(rule_id)
            pred = outcome.verdict if outcome is not None else None
            if pred not in {"ok", "violated", "missing", "needs_human"}:
                pred = None
            records.append(
                RuleRecord(
                    case_id=case_id,
                    source_type=source_type,
                    rule_id=rule_id,
                    risk=rule_risks.get(rule_id, outcome.risk if outcome is not None else "medium"),
                    gold=expected.labels[rule_id],
                    pred=pred,
                    outcome=outcome,
                    coverage_status=outcome.coverage_status if outcome is not None else None,
                    negative_required=bool(outcome.negative_required) if outcome is not None else False,
                    negative_complete=bool(outcome.negative_complete) if outcome is not None else False,
                    unverified_evidence_count=int(outcome.unverified_evidence_count) if outcome is not None else 0,
                )
            )

        contract_invariants = bool(
            output is not None
            and output.evidence_invariants_ok
            and output.rule_count == len(rule_order)
            and len(output.outcomes) == len(rule_order)
            and all(record.item_invariants_ok for record in records)
        )
        runs.append(
            RunRecord(
                case_id=case_id,
                run_name=_attr(case, "name") or case_id,
                split=split,
                source_type=source_type,
                gold=expected,
                output=output,
                records=records,
                excluded_rule_ids=excluded,
                invariants_ok=contract_invariants,
                exact_all=contract_invariants and all(record.exact for record in records),
                elapsed_ms=int(output.elapsed_ms) if output is not None else 0,
            )
        )
    return runs


def _raw_counts(records: list[RuleRecord]) -> dict[str, int]:
    counts = Counter()
    for record in records:
        counts["items"] += 1
        counts["goldPositives"] += int(record.gold_positive)
        counts["goldNegatives"] += int(not record.gold_positive)
        counts["predictedPositives"] += int(record.pred_positive)
        counts["tp"] += int(record.tp)
        counts["fp"] += int(record.fp)
        counts["fn"] += int(record.fn)
        counts["tn"] += int((not record.gold_positive) and (not record.pred_positive))
        counts["exact"] += int(record.exact)
        counts["positiveTypeMatches"] += int(record.positive_type_match)
        counts["abstentions"] += int(record.abstained)
        counts["negativeRequired"] += int(record.negative_required)
        counts["negativeFailures"] += int(record.negative_required and not record.negative_complete)
        counts["unverifiedEvidence"] += int(record.unverified_evidence_count)
        counts["invariantOkItems"] += int(record.item_invariants_ok)
        counts["coverageFailures"] += int(not coverage_is_sufficient(record.coverage_status))
        counts["coverageUnknown"] += int(record.coverage_status == "unknown")
        counts["coveragePartial"] += int(record.coverage_status == "partial")
        counts["coverageMissing"] += int(record.coverage_status is None)
        if record.risk == "high":
            counts["highRiskItems"] += 1
            counts["highRiskGoldPositives"] += int(record.gold_positive)
            counts["highRiskTp"] += int(record.tp)
    return dict(counts)


def _wilson_ci(num: int, den: int) -> list[float] | None:
    if den <= 0:
        return None
    try:
        from statsmodels.stats.proportion import proportion_confint

        low, high = proportion_confint(num, den, alpha=0.05, method="wilson")
        if math.isfinite(low) and math.isfinite(high):
            return [round(float(low), 6), round(float(high), 6)]
        return None
    except Exception:
        if num < 0 or num > den:
            return None
        z = 1.959963984540054
        p = num / den
        denom = 1 + z * z / den
        centre = (p + z * z / (2 * den)) / denom
        half = (z * math.sqrt((p * (1 - p) + z * z / (4 * den)) / den)) / denom
        return [round(max(0.0, centre - half), 6), round(min(1.0, centre + half), 6)]


def wilson_ci(num: int, den: int) -> list[float] | None:
    """Public Wilson 95% interval helper (statsmodels with pure-Python fallback)."""
    return _wilson_ci(num, den)


def _metric_value(counts: dict[str, int], key: str) -> tuple[float | None, int | None, int | None]:
    """Return (value, numerator, denominator) for a metric key."""
    items = counts.get("items", 0)
    gold_pos = counts.get("goldPositives", 0)
    gold_neg = counts.get("goldNegatives", 0)
    tp = counts.get("tp", 0)
    fp = counts.get("fp", 0)
    fn = counts.get("fn", 0)
    exact = counts.get("exact", 0)
    if key == "detectionPrecision":
        return _safe_div(tp, tp + fp), tp, tp + fp
    if key == "detectionRecall":
        return _safe_div(tp, tp + fn), tp, tp + fn
    if key == "detectionF1":
        precision = _safe_div(tp, tp + fp)
        recall = _safe_div(tp, tp + fn)
        if precision is None or recall is None:
            value = None
        elif precision + recall == 0:
            value = 0.0
        else:
            value = _round(2 * precision * recall / (precision + recall))
        return value, None, None
    if key == "verdictAccuracy":
        return _safe_div(exact, items), exact, items
    if key == "typeConsistencyRate":
        return _safe_div(counts.get("positiveTypeMatches", 0), gold_pos), counts.get("positiveTypeMatches", 0), gold_pos
    if key == "highRiskRecall":
        high_pos = counts.get("highRiskGoldPositives", 0)
        high_tp = counts.get("highRiskTp", 0)
        return _safe_div(high_tp, high_pos), high_tp, high_pos
    if key == "negativeFalsePositiveRate":
        return _safe_div(fp, gold_neg), fp, gold_neg
    if key == "abstentionRate":
        return _safe_div(counts.get("abstentions", 0), items), counts.get("abstentions", 0), items
    if key == "coverageFailureRate":
        return _safe_div(counts.get("coverageFailures", 0), items), counts.get("coverageFailures", 0), items
    if key == "negativeCoverageFailureRate":
        failures = counts.get("negativeFailures", 0)
        required = counts.get("negativeRequired", 0)
        return _safe_div(failures, required), failures, required
    if key == "invariantPassRate":
        return _safe_div(counts.get("invariantOkItems", 0), items), counts.get("invariantOkItems", 0), items
    raise KeyError(key)


def _micro_metrics(counts: dict[str, int], *, with_wilson: bool = True) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key in METRIC_KEYS:
        value, num, den = _metric_value(counts, key)
        entry: dict[str, Any] = {
            "value": value,
            "numerator": num,
            "denominator": den,
            "wilson95": _wilson_ci(num, den) if with_wilson and num is not None and den is not None else None,
        }
        out[key] = entry
    return out


def _is_source_real(source_type: str) -> bool:
    return source_type == "real"


def _per_rule_metrics(
    records: list[RuleRecord],
    rule_order: list[str],
    rule_risks: dict[str, str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rule_id in rule_order:
        subset = [record for record in records if record.rule_id == rule_id]
        if not subset:
            continue
        counts = _raw_counts(subset)
        precision, p_num, p_den = _metric_value(counts, "detectionPrecision")
        recall, r_num, r_den = _metric_value(counts, "detectionRecall")
        f1, _, _ = _metric_value(counts, "detectionF1")
        rows.append(
            {
                "ruleId": rule_id,
                "risk": rule_risks.get(rule_id, "unknown"),
                "items": counts.get("items", 0),
                "goldPositives": counts.get("goldPositives", 0),
                "goldNegatives": counts.get("goldNegatives", 0),
                "predictedPositives": counts.get("predictedPositives", 0),
                "tp": counts.get("tp", 0),
                "fp": counts.get("fp", 0),
                "fn": counts.get("fn", 0),
                "tn": counts.get("tn", 0),
                "precision": precision,
                "precisionWilson95": _wilson_ci(p_num or 0, p_den or 0) if p_den else None,
                "recall": recall,
                "recallWilson95": _wilson_ci(r_num or 0, r_den or 0) if r_den else None,
                "f1": f1,
                "typeConsistencyRate": _metric_value(counts, "typeConsistencyRate")[0],
                "verdictAccuracy": _metric_value(counts, "verdictAccuracy")[0],
                "abstentionRate": _metric_value(counts, "abstentionRate")[0],
                "negativeRequired": counts.get("negativeRequired", 0),
                "negativeCoverageFailures": counts.get("negativeFailures", 0),
                "coverageFailures": counts.get("coverageFailures", 0),
                "unverifiedEvidence": counts.get("unverifiedEvidence", 0),
            }
        )
    return rows


def _macro_metrics(per_rule: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    def _mean(field_name: str) -> tuple[float | None, int]:
        values = [float(row[field_name]) for row in per_rule if row.get(field_name) is not None]
        return (_round(sum(values) / len(values)) if values else None), len(values)

    precision, n_p = _mean("precision")
    recall, n_r = _mean("recall")
    f1, n_f1 = _mean("f1")
    return {
        "detectionPrecision": {"value": precision, "rules": n_p},
        "detectionRecall": {"value": recall, "rules": n_r},
        "detectionF1": {"value": f1, "rules": n_f1},
    }


def _core_section(
    records: list[RuleRecord],
    rule_order: list[str],
    rule_risks: dict[str, str],
    *,
    with_wilson: bool = True,
) -> dict[str, Any]:
    counts = _raw_counts(records)
    per_rule = _per_rule_metrics(records, rule_order, rule_risks)
    return {
        "counts": counts,
        "micro": _micro_metrics(counts, with_wilson=with_wilson),
        "macro": _macro_metrics(per_rule),
        "perRule": per_rule,
    }


def _cluster_bootstrap(
    runs: list[RunRecord],
    rule_order: list[str],
    rule_risks: dict[str, str],
    *,
    resamples: int = 2000,
    seed: int = 20250601,
) -> dict[str, list[float] | None]:
    """Resample contracts with replacement and recompute micro metrics."""
    by_contract: dict[str, list[RuleRecord]] = defaultdict(list)
    for run in runs:
        by_contract[run.case_id].extend(run.records)
    contract_ids = sorted(by_contract)
    n_contracts = len(contract_ids)
    empty = {key: None for key in METRIC_KEYS}
    if n_contracts < 2 or resamples <= 0:
        return empty

    def statistic_for(indices: list[int], key: str) -> float | None:
        sampled: list[RuleRecord] = []
        for index in indices:
            sampled.extend(by_contract[contract_ids[int(index)]])
        counts = _raw_counts(sampled)
        value, _, _ = _metric_value(counts, key)
        return value

    # Use scipy's bootstrap when available; otherwise a deterministic equivalent.
    try:
        import numpy as np
        from scipy.stats import bootstrap as scipy_bootstrap

        indices = np.arange(n_contracts)

        def _scipy_ci(key: str) -> list[float] | None:
            def stat(sample: Any) -> float:
                values = statistic_for(np.asarray(sample).ravel().tolist(), key)
                return float("nan") if values is None else float(values)

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = scipy_bootstrap(
                    (indices,),
                    stat,
                    n_resamples=resamples,
                    confidence_level=0.95,
                    method="percentile",
                    random_state=np.random.default_rng(seed),
                    vectorized=False,
                )
            low = float(result.confidence_interval.low)
            high = float(result.confidence_interval.high)
            if not (math.isfinite(low) and math.isfinite(high)):
                return None
            return [round(low, 6), round(high, 6)]

        return {key: _scipy_ci(key) for key in METRIC_KEYS}
    except Exception:
        out: dict[str, list[float] | None] = {}
        for key in METRIC_KEYS:
            rng = random.Random(seed)
            values: list[float] = []
            for _ in range(resamples):
                sample = [rng.randrange(n_contracts) for _ in range(n_contracts)]
                value = statistic_for(sample, key)
                if value is not None:
                    values.append(value)
            if not values:
                out[key] = None
                continue
            values.sort()
            lo_idx = max(0, int(round(0.025 * (len(values) - 1))))
            hi_idx = min(len(values) - 1, int(round(0.975 * (len(values) - 1))))
            out[key] = [round(values[lo_idx], 6), round(values[hi_idx], 6)]
        return out


def _pass_k(run_records: list[RunRecord], rule_order: list[str], repeat: int) -> dict[str, Any]:
    by_case: dict[str, list[RunRecord]] = defaultdict(list)
    for run in run_records:
        by_case[run.case_id].append(run)
    observed = [len(runs) for runs in by_case.values()]
    result: dict[str, Any] = {
        "repeat": int(repeat),
        "observedRunsPerCase": {"min": min(observed) if observed else 0, "max": max(observed) if observed else 0},
        "contractInvariantsAllRunsRate": None,
        "contractExactAllRunsRate": None,
        "findingStabilityRate": None,
        "findingExactAllRunsRate": None,
        "pass3ContractInvariantsRate": None,
        "pass3ContractExactRate": None,
        "pass3FindingStabilityRate": None,
        "pass3FindingExactRate": None,
    }
    if repeat < 2 or not by_case:
        result["note"] = "requires repeat>=2; pass^3 requires repeat>=3"
        return result

    contract_inv_hits = 0
    contract_exact_hits = 0
    finding_total = 0
    stability_hits = 0
    exact_hits = 0
    for runs in by_case.values():
        contract_inv_hits += int(all(run.invariants_ok for run in runs))
        contract_exact_hits += int(all(run.exact_all for run in runs))
        excluded = set().union(*(run.excluded_rule_ids for run in runs))
        maps = [run.record_map for run in runs]
        for rule_id in rule_order:
            if rule_id in excluded:
                continue
            records = [mapping.get(rule_id) for mapping in maps]
            if any(record is None for record in records):
                continue
            preds = [record.pred for record in records if record is not None]
            gold = records[0].gold  # type: ignore[union-attr]
            finding_total += 1
            stability_hits += int(len(set(preds)) == 1)
            exact_hits += int(all(pred == gold for pred in preds))

    contract_inv_rate = _safe_div(contract_inv_hits, len(by_case))
    contract_exact_rate = _safe_div(contract_exact_hits, len(by_case))
    stability_rate = _safe_div(stability_hits, finding_total)
    exact_rate = _safe_div(exact_hits, finding_total)
    result.update(
        {
            "contractInvariantsAllRunsRate": contract_inv_rate,
            "contractExactAllRunsRate": contract_exact_rate,
            "findingStabilityRate": stability_rate,
            "findingExactAllRunsRate": exact_rate,
        }
    )
    if repeat >= 3:
        result.update(
            {
                "pass3ContractInvariantsRate": contract_inv_rate,
                "pass3ContractExactRate": contract_exact_rate,
                "pass3FindingStabilityRate": stability_rate,
                "pass3FindingExactRate": exact_rate,
            }
        )
    return result


def _failure_reasons(runs: list[RunRecord]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for run in runs:
        if run.output is None:
            counter["runtime_error"] += 1
            continue
        if run.output.runtime_error:
            counter["runtime_error"] += 1
        for record in run.records:
            outcome = record.outcome
            if outcome is None:
                counter["missing_finding"] += 1
            elif not outcome.schema_valid:
                counter["schema_invalid"] += 1
            elif outcome.reason_code:
                counter[outcome.reason_code] += 1
            elif outcome.unverified_evidence_count:
                counter["unverified_evidence"] += 1
    return dict(sorted(counter.items()))


def _usage_summary(runs: list[RunRecord]) -> dict[str, Any]:
    totals: Counter[str] = Counter()
    wall = 0
    for run in runs:
        wall += int(run.elapsed_ms or 0)
        usage = run.output.usage if run.output is not None else {}
        for key in (
            "model_requests",
            "tool_attempts",
            "tool_successes",
            "input_tokens",
            "output_tokens",
            "estimated_cost_usd",
        ):
            value = usage.get(key, 0) if isinstance(usage, dict) else 0
            try:
                totals[key] += float(value or 0)
            except (TypeError, ValueError):
                pass
    runs_count = len(runs)
    return {
        "runs": runs_count,
        "modelRequests": int(totals["model_requests"]),
        "toolAttempts": int(totals["tool_attempts"]),
        "toolSuccesses": int(totals["tool_successes"]),
        "inputTokens": int(totals["input_tokens"]),
        "outputTokens": int(totals["output_tokens"]),
        "estimatedCostUsd": round(totals["estimated_cost_usd"], 8),
        "wallTimeMs": wall,
        "meanElapsedMsPerRun": round(wall / runs_count, 1) if runs_count else 0.0,
    }


def compute_metrics(
    run_records: list[RunRecord],
    *,
    rule_order: list[str],
    rule_risks: dict[str, str],
    repeat: int = 1,
    bootstrap_resamples: int = 2000,
    bootstrap_seed: int = 20250601,
    task_failures: int = 0,
    evaluator_failures: int = 0,
    report_evaluator_failures: int = 0,
) -> dict[str, Any]:
    """Compute the full evaluation metric summary from run records."""
    all_records = [record for run in run_records for record in run.records]
    base = _core_section(all_records, rule_order, rule_risks, with_wilson=True)
    bootstrap = _cluster_bootstrap(
        run_records,
        rule_order,
        rule_risks,
        resamples=bootstrap_resamples,
        seed=bootstrap_seed,
    )
    for key, entry in base["micro"].items():
        entry["clusterBootstrap95"] = bootstrap.get(key)

    by_source: dict[str, Any] = {}
    for source_type in sorted({run.source_type for run in run_records}):
        subset = [record for record in all_records if record.source_type == source_type]
        if not subset:
            continue
        section = _core_section(subset, rule_order, rule_risks, with_wilson=False)
        by_source[source_type] = {
            "counts": section["counts"],
            "micro": {key: entry["value"] for key, entry in section["micro"].items()},
            "macro": {key: entry["value"] for key, entry in section["macro"].items()},
            "contracts": len({run.case_id for run in run_records if run.source_type == source_type}),
        }

    counts = dict(base["counts"])
    counts.update(
        {
            "contracts": len({run.case_id for run in run_records}),
            "runs": len(run_records),
            "excludedItems": sum(len(run.excluded_rule_ids) for run in run_records),
            "taskFailures": int(task_failures),
            "evaluatorFailures": int(evaluator_failures),
            "reportEvaluatorFailures": int(report_evaluator_failures),
        }
    )
    return {
        "counts": counts,
        "micro": base["micro"],
        "macro": base["macro"],
        "perRule": base["perRule"],
        "bySourceType": by_source,
        "passK": _pass_k(run_records, rule_order, repeat),
        "failureReasons": _failure_reasons(run_records),
        "usage": _usage_summary(run_records),
        "ci": {
            "method": "Wilson 95% (statsmodels proportion_confint) + contract-cluster bootstrap percentile 95% (scipy.stats.bootstrap)",
            "clusterUnit": "contract",
            "bootstrapResamples": int(bootstrap_resamples),
            "bootstrapSeed": int(bootstrap_seed),
            "contracts": len({run.case_id for run in run_records}),
            "goldPositives": counts.get("goldPositives", 0),
            "items": counts.get("items", 0),
        },
    }


def _fmt_ci(ci: Any) -> str:
    if not ci or len(ci) != 2:
        return "n/a"
    return f"[{ci[0]:.3f}, {ci[1]:.3f}]"


def metrics_to_analyses(metrics: dict[str, Any]) -> list[Any]:
    """Build Pydantic Evals Analysis objects (ScalarResult / TableResult)."""
    from pydantic_evals.reporting import ScalarResult, TableResult

    analyses: list[Any] = []
    labels = {
        "detectionPrecision": "检出 Precision（micro）",
        "detectionRecall": "检出 Recall（micro）",
        "detectionF1": "检出 F1（micro）",
        "verdictAccuracy": "Verdict 完全一致率",
        "typeConsistencyRate": "正例类型一致率",
        "highRiskRecall": "高风险规则 Recall",
        "negativeFalsePositiveRate": "负例误报率",
        "abstentionRate": "弃权率（needs_human/无效）",
        "coverageFailureRate": "覆盖率失败率（partial+unknown）",
        "negativeCoverageFailureRate": "负向证据覆盖失败率",
        "invariantPassRate": "逐条证据/负向不变量通过率",
    }
    for key in METRIC_KEYS:
        entry = metrics["micro"].get(key, {})
        value = entry.get("value")
        desc = (
            f"num={entry.get('numerator')} den={entry.get('denominator')} "
            f"Wilson95={_fmt_ci(entry.get('wilson95'))} "
            f"clusterBootstrap95={_fmt_ci(entry.get('clusterBootstrap95'))}"
        )
        analyses.append(
            ScalarResult(
                title=labels.get(key, key),
                value=value if value is not None else -1.0,
                unit="ratio" if value is not None else "n/a",
                description=desc,
            )
        )

    ci_columns = ["metric", "value", "numerator", "denominator", "wilson95", "clusterBootstrap95"]
    ci_rows: list[list[Any]] = []
    for key in METRIC_KEYS:
        entry = metrics["micro"].get(key, {})
        ci_rows.append(
            [
                key,
                entry.get("value"),
                entry.get("numerator"),
                entry.get("denominator"),
                _fmt_ci(entry.get("wilson95")),
                _fmt_ci(entry.get("clusterBootstrap95")),
            ]
        )
    analyses.append(TableResult(title="Micro metrics and 95% CIs", columns=ci_columns, rows=ci_rows))

    rule_columns = [
        "ruleId",
        "risk",
        "items",
        "goldPositives",
        "goldNegatives",
        "predictedPositives",
        "tp",
        "fp",
        "fn",
        "precision",
        "recall",
        "f1",
        "typeConsistency",
        "abstentions",
        "negFailures",
    ]
    rule_rows: list[list[Any]] = []
    for row in metrics["perRule"]:
        rule_rows.append(
            [
                row["ruleId"],
                row["risk"],
                row["items"],
                row["goldPositives"],
                row["goldNegatives"],
                row["predictedPositives"],
                row["tp"],
                row["fp"],
                row["fn"],
                row["precision"],
                row["recall"],
                row["f1"],
                row["typeConsistencyRate"],
                _pct_count(row["abstentionRate"], row["items"]),
                row["negativeCoverageFailures"],
            ]
        )
    analyses.append(TableResult(title="Per-rule metrics", columns=rule_columns, rows=rule_rows))

    macro_columns = ["macroMetric", "value", "rulesScored"]
    macro_rows = [
        [
            "detectionPrecision",
            metrics["macro"]["detectionPrecision"]["value"],
            metrics["macro"]["detectionPrecision"]["rules"],
        ],
        [
            "detectionRecall",
            metrics["macro"]["detectionRecall"]["value"],
            metrics["macro"]["detectionRecall"]["rules"],
        ],
        [
            "detectionF1",
            metrics["macro"]["detectionF1"]["value"],
            metrics["macro"]["detectionF1"]["rules"],
        ],
    ]
    analyses.append(TableResult(title="Macro metrics", columns=macro_columns, rows=macro_rows))

    source_columns = ["sourceType", "contracts", "items", "goldPositives", "precision", "recall", "f1", "abstentionRate"]
    source_rows: list[list[Any]] = []
    for source_type, section in metrics["bySourceType"].items():
        source_rows.append(
            [
                source_type,
                section.get("contracts"),
                section["counts"].get("items"),
                section["counts"].get("goldPositives"),
                section["micro"].get("detectionPrecision"),
                section["micro"].get("detectionRecall"),
                section["micro"].get("detectionF1"),
                section["micro"].get("abstentionRate"),
            ]
        )
    analyses.append(TableResult(title="Synthetic vs real split", columns=source_columns, rows=source_rows))

    failure_rows = [[name, count] for name, count in metrics["failureReasons"].items()]
    if not failure_rows:
        failure_rows = [["(none)", 0]]
    analyses.append(TableResult(title="Failure reasons", columns=["reason", "count"], rows=failure_rows))

    pass_k = metrics["passK"]
    if pass_k.get("repeat", 0) >= 2:
        pk_rows = [
            ["contract", "all repeats validity/invariants", pass_k.get("contractInvariantsAllRunsRate")],
            ["contract", "all repeats exact verdicts", pass_k.get("contractExactAllRunsRate")],
            ["finding", "verdict stability across repeats", pass_k.get("findingStabilityRate")],
            ["finding", "verdict exact across repeats", pass_k.get("findingExactAllRunsRate")],
        ]
        analyses.append(
            TableResult(
                title=f"Repeat / pass^{pass_k.get('repeat')} metrics",
                columns=["unit", "criterion", "rate"],
                rows=pk_rows,
            )
        )
    return analyses


def _pct_count(rate: float | None, items: int) -> str:
    if rate is None:
        return "n/a"
    return f"{rate * 100:.1f}% ({round(rate * items)}/{items})"


def build_analyses(metrics: dict[str, Any]) -> list[Any]:
    return metrics_to_analyses(metrics)


__all__ = [
    "METRIC_KEYS",
    "RuleRecord",
    "RunRecord",
    "build_analyses",
    "build_run_records",
    "compute_metrics",
    "metrics_to_analyses",
    "wilson_ci",
]
