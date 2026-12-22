"""Pydantic Evals based evaluation pipeline (M4).

Public entry points:
* ``load_eval_data`` — load ``evals/cases/<split>`` + ``evals/gold/<split>``;
* ``build_pydantic_dataset`` — assemble a Pydantic Evals ``Dataset``;
* ``run_evaluation`` / ``run_evaluation_sync`` — evaluate and persist artifacts.
"""

from __future__ import annotations

from .evaluators import (
    ContractMetricsReportEvaluator,
    EvidenceInvariantEvaluator,
    VerdictEvaluator,
    compute_report_metrics,
)
from .metrics import build_run_records, compute_metrics, metrics_to_analyses
from .models import (
    EvalInputs,
    EvalOutput,
    GoldExclusion,
    GoldLabels,
    RuleOutcome,
    build_eval_output,
    enforce_gold_against_playbook,
)
from .runner import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_BOOTSTRAP_SEED,
    EVAL_SCHEMA_VERSION,
    EvalCaseSpec,
    EvalDataError,
    EvaluationRunResult,
    LoadedEvalData,
    build_pydantic_dataset,
    load_eval_data,
    render_cli_summary,
    run_evaluation,
    run_evaluation_sync,
)

__all__ = [
    "ContractMetricsReportEvaluator",
    "DEFAULT_BOOTSTRAP_RESAMPLES",
    "DEFAULT_BOOTSTRAP_SEED",
    "EVAL_SCHEMA_VERSION",
    "EvalCaseSpec",
    "EvalDataError",
    "EvalInputs",
    "EvalOutput",
    "EvaluationRunResult",
    "EvidenceInvariantEvaluator",
    "GoldExclusion",
    "GoldLabels",
    "LoadedEvalData",
    "RuleOutcome",
    "VerdictEvaluator",
    "build_eval_output",
    "build_pydantic_dataset",
    "build_run_records",
    "compute_metrics",
    "compute_report_metrics",
    "enforce_gold_against_playbook",
    "load_eval_data",
    "metrics_to_analyses",
    "render_cli_summary",
    "run_evaluation",
    "run_evaluation_sync",
]
