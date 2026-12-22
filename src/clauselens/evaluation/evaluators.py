"""Domain evaluators for ClauseLens (Pydantic Evals).

* ``VerdictEvaluator`` (per case): verdict exactness, risk detection
  precision/recall/F1, positive-type consistency, negative FPR, abstention.
* ``EvidenceInvariantEvaluator`` (per case): findings count = rules, zero
  unverified quotes, negative-evidence coverage complete, schema validity.
* ``ContractMetricsReportEvaluator`` (report-wide): per-rule P/R/F1, micro/macro,
  split by synthetic/real, coverage failure rate, failure reasons, pass^k and
  Wilson + contract-cluster bootstrap 95% CIs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from pydantic_evals.evaluators import (
    EvaluationReason,
    Evaluator,
    EvaluatorContext,
    ReportEvaluator,
    ReportEvaluatorContext,
)

from .metrics import build_run_records, compute_metrics, metrics_to_analyses
from .models import EvalInputs, EvalOutput, GoldLabels


def _as_gold(value: Any) -> GoldLabels:
    if isinstance(value, GoldLabels):
        return value
    return GoldLabels.model_validate(value)


def _as_output(value: Any) -> EvalOutput | None:
    if value is None or isinstance(value, EvalOutput):
        return value
    try:
        return EvalOutput.model_validate(value)
    except Exception:
        return None


def _finite(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), 6)


@dataclass
class VerdictEvaluator(Evaluator[EvalInputs, EvalOutput, dict[str, Any]]):
    """Compare predicted verdicts with gold labels for one contract run."""

    def get_evaluator_version(self) -> str | None:
        return "1.0"

    def evaluate(self, ctx: EvaluatorContext[EvalInputs, EvalOutput, dict[str, Any]]) -> dict[str, Any]:
        gold = _as_gold(ctx.expected_output)
        output = _as_output(ctx.output)
        excluded = gold.excluded_rule_ids
        rule_ids = [rule_id for rule_id in gold.labels if rule_id not in excluded]
        outcomes = output.outcomes_by_rule if output is not None else {}

        results: dict[str, Any] = {}
        items = 0
        exact = 0
        tp = fp = fn = 0
        gold_pos = gold_neg = 0
        pred_pos = 0
        positive_type_matches = 0
        abstentions = 0
        high_pos = high_tp = 0

        for rule_id in rule_ids:
            gold_label = gold.labels[rule_id]
            outcome = outcomes.get(rule_id)
            pred = outcome.verdict if outcome is not None else None
            is_exact = pred == gold_label
            results[f"verdict:{rule_id}"] = EvaluationReason(
                value=bool(is_exact),
                reason=f"gold={gold_label} pred={pred if pred is not None else 'missing_finding'}",
            )
            items += 1
            exact += int(is_exact)
            gold_positive = gold_label in {"violated", "missing"}
            pred_positive = pred in {"violated", "missing"}
            abstentions += int(pred not in {"ok", "violated", "missing"})
            if gold_positive:
                gold_pos += 1
                if pred_positive:
                    tp += 1
                else:
                    fn += 1
                if pred == gold_label:
                    positive_type_matches += 1
                risk = outcome.risk if outcome is not None else "medium"
                if risk == "high":
                    high_pos += 1
                    if pred_positive:
                        high_tp += 1
            else:
                gold_neg += 1
                if pred_positive:
                    fp += 1
                    pred_pos += 1

        results["verdict_all_exact"] = bool(items > 0 and exact == items)
        if items:
            results["verdict_accuracy"] = round(exact / items, 6)
            results["abstention_rate"] = round(abstentions / items, 6)
        if tp + fp > 0:
            precision = tp / (tp + fp)
            results["detection_precision"] = round(precision, 6)
        else:
            precision = None
        if tp + fn > 0:
            recall = tp / (tp + fn)
            results["detection_recall"] = round(recall, 6)
        else:
            recall = None
        if precision is not None and recall is not None:
            results["detection_f1"] = round(0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall), 6)
        if gold_pos:
            results["type_consistency_rate"] = round(positive_type_matches / gold_pos, 6)
        if gold_neg:
            results["negative_false_positive_rate"] = round(fp / gold_neg, 6)
        if high_pos:
            results["high_risk_recall"] = round(high_tp / high_pos, 6)
        return results


@dataclass
class EvidenceInvariantEvaluator(Evaluator[EvalInputs, EvalOutput, dict[str, Any]]):
    """Assert the evidence contract / runtime invariants for one contract run."""

    def get_evaluator_version(self) -> str | None:
        return "1.0"

    def evaluate(self, ctx: EvaluatorContext[EvalInputs, EvalOutput, dict[str, Any]]) -> dict[str, Any]:
        output = _as_output(ctx.output)
        if output is None:
            return {
                "findings_count_matches_rule_count": False,
                "no_duplicate_rule_ids": False,
                "no_missing_findings": False,
                "findings_schema_valid": False,
                "zero_unverified_evidence": False,
                "negative_evidence_complete": False,
                "no_runtime_error": False,
                "evidence_invariants_ok": False,
            }
        outcomes = output.outcomes
        findings_count_ok = (
            output.findings_count == output.rule_count == len(outcomes)
            and not output.missing_finding_rule_ids
            and not output.duplicate_rule_ids
        )
        schema_valid = not output.schema_invalid_rule_ids and all(outcome.schema_valid for outcome in outcomes)
        zero_unverified = output.unverified_evidence_count == 0 and all(
            outcome.unverified_evidence_count == 0 for outcome in outcomes
        )
        negative_complete = not output.negative_coverage_failures and all(
            outcome.negative_complete for outcome in outcomes if outcome.negative_required
        )
        no_runtime_error = output.runtime_error is None and output.exit_code != 1
        all_ok = bool(
            findings_count_ok
            and output.findings_count == output.rule_count == len(outcomes)
            and not output.duplicate_rule_ids
            and schema_valid
            and zero_unverified
            and negative_complete
            and no_runtime_error
        )
        coverage_failures = sum(1 for outcome in outcomes if outcome.coverage_status != "sufficient")
        items = len(outcomes)
        results: dict[str, Any] = {
            "findings_count_matches_rule_count": bool(findings_count_ok),
            "no_duplicate_rule_ids": not output.duplicate_rule_ids,
            "no_missing_findings": not output.missing_finding_rule_ids,
            "findings_schema_valid": bool(schema_valid),
            "zero_unverified_evidence": bool(zero_unverified),
            "negative_evidence_complete": bool(negative_complete),
            "no_runtime_error": bool(no_runtime_error),
            "evidence_invariants_ok": all_ok,
            "unverified_evidence_count": float(output.unverified_evidence_count),
            "negative_coverage_failure_count": float(len(output.negative_coverage_failures)),
            "missing_finding_count": float(len(output.missing_finding_rule_ids)),
            "rule_coverage_rate": round(
                max(0, output.rule_count - len(output.missing_finding_rule_ids)) / output.rule_count, 6
            )
            if output.rule_count
            else 0.0,
            "coverage_failure_rate": round(coverage_failures / items, 6) if items else 0.0,
        }
        return results


def compute_report_metrics(
    report: Any,
    *,
    rule_order: list[str],
    rule_risks: dict[str, str],
    repeat: int = 1,
    bootstrap_resamples: int = 2000,
    bootstrap_seed: int = 20250601,
) -> dict[str, Any]:
    runs = build_run_records(report.cases, rule_order, rule_risks)
    return compute_metrics(
        runs,
        rule_order=rule_order,
        rule_risks=rule_risks,
        repeat=repeat,
        bootstrap_resamples=bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
        task_failures=len(getattr(report, "failures", []) or []),
        evaluator_failures=sum(len(getattr(case, "evaluator_failures", []) or []) for case in report.cases),
        report_evaluator_failures=len(getattr(report, "report_evaluator_failures", []) or []),
    )


@dataclass
class ContractMetricsReportEvaluator(ReportEvaluator[EvalInputs, EvalOutput, dict[str, Any]]):
    """Report-wide metrics appended to the Pydantic Evals report."""

    rule_order: list[str]
    rule_risks: dict[str, str]
    bootstrap_resamples: int = 2000
    bootstrap_seed: int = 20250601

    def evaluate(self, ctx: ReportEvaluatorContext[EvalInputs, EvalOutput, dict[str, Any]]) -> list[Any]:
        metadata = ctx.experiment_metadata or {}
        repeat = int(metadata.get("repeat", 1) or 1)
        metrics = compute_report_metrics(
            ctx.report,
            rule_order=self.rule_order,
            rule_risks=self.rule_risks,
            repeat=repeat,
            bootstrap_resamples=self.bootstrap_resamples,
            bootstrap_seed=self.bootstrap_seed,
        )
        return metrics_to_analyses(metrics)


__all__ = [
    "ContractMetricsReportEvaluator",
    "EvidenceInvariantEvaluator",
    "VerdictEvaluator",
    "compute_report_metrics",
]
