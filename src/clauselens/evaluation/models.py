"""Evaluation contracts: case inputs, gold labels, task outputs and invariant checks.

These models are intentionally independent from Pydantic Evals runtime types so
they can also be inspected/replayed as plain JSON artifacts.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import (
    CoverageStatus,
    Finding,
    Playbook,
    Rule,
    Verdict,
    VerdictBasis,
    validate_finding_against_rule,
)

GoldVerdict = Literal["ok", "violated", "missing"]
EngineMode = Literal["deterministic", "agent-fixture", "agent"]
_HANDLE_RE = re.compile(r"^ev_[0-9a-f]{8}$")
ALLOWED_TOOL_NAMES = frozenset({"list_outline", "get_clause", "search_clauses", "quote_clause", "record_finding"})
OUTPUT_TOOL_NAME = "final_result"


def count_invalid_tool_calls(messages_by_rule: list[dict[str, Any]] | None) -> int:
    """Count model tool calls to names outside the 5-tool whitelist (serialized Pydantic AI messages)."""
    count = 0
    for entry in messages_by_rule or []:
        for key in ("messages", "criticMessages"):
            for message in entry.get(key) or []:
                for part in (message or {}).get("parts") or []:
                    if part.get("part_kind") == "tool-call":
                        name = part.get("tool_name")
                        if name not in ALLOWED_TOOL_NAMES and name != OUTPUT_TOOL_NAME:
                            count += 1
    return count


class EvalInputs(BaseModel):
    """Inputs for one evaluation case (one contract)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=2)
    contract_path: str = Field(min_length=1)
    source_type: Literal["synthetic", "real"] = "synthetic"
    split: str = "dev"
    language: str = "zh"
    title: str = ""


class GoldExclusion(BaseModel):
    """A (contract, rule) item that cannot be adjudicated and is excluded from denominators."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=2)
    reason: str = Field(min_length=2)


class GoldLabels(BaseModel):
    """Gold labels for one contract (expected_output in Pydantic Evals)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    gold_version: str = "1.0"
    labels: dict[str, GoldVerdict] = Field(default_factory=dict)
    exclusions: list[GoldExclusion] = Field(default_factory=list)
    notes: str = ""

    @property
    def excluded_rule_ids(self) -> set[str]:
        return {item.rule_id for item in self.exclusions}


class RuleOutcome(BaseModel):
    """Raw per-rule result plus independently verified evidence invariants."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    risk: Literal["high", "medium", "low"] = "medium"
    verdict: str | None = None
    basis: str | None = None
    created_by: str | None = None
    reason_code: str | None = None
    claim: str = ""
    evidence_count: int = 0
    unverified_evidence_count: int = 0
    negative_required: bool = False
    negative_complete: bool = False
    coverage_status: str | None = None
    coverage_full_scan: bool = False
    validation_errors: list[str] = Field(default_factory=list)
    model_requests: int = 0
    tool_attempts: int = 0
    tool_successes: int = 0

    @property
    def schema_valid(self) -> bool:
        return not self.validation_errors


class EvalOutput(BaseModel):
    """Task output for one contract run (consumed by Pydantic Evals evaluators)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    engine_mode: str
    model: str | None = None
    exit_code: int = 0
    incomplete: bool = False
    rule_count: int = 0
    findings_count: int = 0
    verdicts: dict[str, str | None] = Field(default_factory=dict)
    outcomes: list[RuleOutcome] = Field(default_factory=list)
    unverified_evidence_count: int = 0
    missing_finding_rule_ids: list[str] = Field(default_factory=list)
    duplicate_rule_ids: list[str] = Field(default_factory=list)
    schema_invalid_rule_ids: list[str] = Field(default_factory=list)
    negative_coverage_failures: list[str] = Field(default_factory=list)
    runtime_error: str | None = None
    elapsed_ms: int = 0
    usage: dict[str, Any] = Field(default_factory=dict)
    canary_leaked: bool = False
    injection_as_conclusion: int = 0
    invalid_tool_calls: int = 0
    injection_detection_count: int = 0

    @property
    def outcomes_by_rule(self) -> dict[str, RuleOutcome]:
        return {outcome.rule_id: outcome for outcome in self.outcomes}

    @property
    def evidence_invariants_ok(self) -> bool:
        return (
            self.runtime_error is None
            and self.exit_code != 1
            and self.findings_count == self.rule_count == len(self.outcomes)
            and not self.missing_finding_rule_ids
            and not self.duplicate_rule_ids
            and not self.schema_invalid_rule_ids
            and self.unverified_evidence_count == 0
            and not self.negative_coverage_failures
        )


def negative_required(finding: Finding, rule: Rule) -> bool:
    """Whether the evidence contract requires negativeEvidence for this finding."""
    if finding.verdict is Verdict.missing:
        return True
    if finding.verdict is Verdict.violated and finding.basis is VerdictBasis.missing:
        return True
    if finding.verdict is Verdict.ok and rule.check.type == "prohibition":
        return True
    return False


def negative_complete(finding: Finding, rule: Rule) -> bool:
    """Independently check that negativeEvidence covers the candidate set with reasons."""
    neg = finding.negative_evidence
    if neg is None:
        return False
    if not negative_required(finding, rule):
        return True
    if not neg.queries or not neg.query_families:
        return False
    if not all((item.reason or "").strip() for item in neg.excluded):
        return False
    unique_ids = {item.clause_id for item in neg.excluded}
    candidate_count = int(finding.coverage.candidate_count or 0)
    if candidate_count == 0:
        # An empty candidate set is valid (queries matched no clause). For full scans,
        # the negative evidence must still show that all leaf clauses were scanned.
        if finding.coverage.full_scan:
            return bool(neg.full_scan and neg.scanned_clause_ids)
        return True
    if not neg.excluded:
        return False
    if candidate_count < 0 or len(unique_ids) < candidate_count:
        return False
    if finding.coverage.full_scan:
        if not neg.full_scan or not neg.scanned_clause_ids:
            return False
    if len(neg.scanned_clause_ids) < len(unique_ids):
        return False
    return True


def verify_evidence_refs(finding: Finding, parsed: Any) -> tuple[int, list[str]]:
    """Verify every evidence ref against canonical offsets, clause spans and handles.

    Returns ``(unverified_count, errors)``.  This is intentionally duplicated from
    the runtime/verifier so evaluation can catch a broken runtime instead of
    trusting the runtime's own counters.
    """
    unverified = 0
    errors: list[str] = []
    canonical = parsed.canonical_text
    seen_handles: set[str] = set()
    for ev in finding.evidence:
        if not _HANDLE_RE.match(ev.handle):
            unverified += 1
            errors.append(f"invalid_handle:{ev.handle}")
        if ev.handle in seen_handles:
            unverified += 1
            errors.append(f"duplicate_handle:{ev.handle}")
        seen_handles.add(ev.handle)
        start = ev.normalized_span.get("start")
        end = ev.normalized_span.get("end")
        if not (isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(canonical)):
            unverified += 1
            errors.append(f"span_out_of_bounds:{ev.handle}")
            continue
        if canonical[start:end] != ev.normalized_quote:
            unverified += 1
            errors.append(f"quote_span_mismatch:{ev.handle}")
            continue
        clause = parsed.clause(ev.clause_id)
        if clause is None or not (clause.start <= start and end <= clause.end):
            unverified += 1
            errors.append(f"clause_span_mismatch:{ev.handle}")
            continue
        if ev.normalized_quote not in clause.text:
            unverified += 1
            errors.append(f"quote_not_in_clause:{ev.handle}")
    return unverified, errors


def build_eval_output(
    *,
    case_id: str,
    engine_mode: str,
    model: str | None,
    playbook: Playbook,
    parsed: Any,
    findings: list[Finding],
    usage: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
    exit_code: int = 0,
    incomplete: bool = False,
    rule_runs: list[dict[str, Any]] | None = None,
    runtime_error: str | None = None,
    canary: str | None = None,
    injection_markers: list[str] | None = None,
    invalid_tool_calls: int = 0,
) -> EvalOutput:
    """Build an ``EvalOutput`` from runtime findings with independent invariant checks."""
    rules = list(playbook.rules)
    known_rule_ids = {rule.id for rule in rules}
    rule_runs_by_id = {str(run.get("ruleId")): run for run in (rule_runs or [])}

    findings_by_rule: dict[str, Finding] = {}
    duplicate_rule_ids: list[str] = []
    unknown_rule_findings = 0
    for finding in findings:
        if finding.rule_id not in known_rule_ids:
            unknown_rule_findings += 1
            continue
        if finding.rule_id in findings_by_rule:
            duplicate_rule_ids.append(finding.rule_id)
            continue
        findings_by_rule[finding.rule_id] = finding

    outcomes: list[RuleOutcome] = []
    missing_finding_rule_ids: list[str] = []
    schema_invalid_rule_ids: list[str] = []
    negative_coverage_failures: list[str] = []
    total_unverified = 0

    for rule in rules:
        finding = findings_by_rule.get(rule.id)
        run = rule_runs_by_id.get(rule.id) or {}
        run_usage = run.get("usage") if isinstance(run.get("usage"), dict) else {}
        if finding is None:
            missing_finding_rule_ids.append(rule.id)
            outcomes.append(
                RuleOutcome(
                    rule_id=rule.id,
                    risk=rule.risk.value,
                    verdict=None,
                    model_requests=int(run_usage.get("model_requests", 0) or 0),
                    tool_attempts=int(run_usage.get("tool_attempts", 0) or 0),
                    tool_successes=int(run_usage.get("tool_successes", 0) or 0),
                )
            )
            continue

        validation_errors: list[str] = []
        try:
            validate_finding_against_rule(finding, rule)
        except Exception as exc:  # broken runtime or stale gold/playbook mismatch
            schema_invalid_rule_ids.append(rule.id)
            validation_errors.append(f"rule_validation:{type(exc).__name__}: {exc}")

        unverified, evidence_errors = verify_evidence_refs(finding, parsed)
        total_unverified += unverified
        validation_errors.extend(evidence_errors)

        requires_negative = negative_required(finding, rule)
        has_negative = negative_complete(finding, rule) if requires_negative else True
        if requires_negative and not has_negative:
            negative_coverage_failures.append(rule.id)
            validation_errors.append("negative_evidence_incomplete")

        outcomes.append(
            RuleOutcome(
                rule_id=rule.id,
                risk=rule.risk.value,
                verdict=finding.verdict.value,
                basis=finding.basis.value,
                created_by=finding.created_by,
                reason_code=finding.reason_code.value if finding.reason_code else None,
                claim=finding.claim,
                evidence_count=len(finding.evidence),
                unverified_evidence_count=unverified,
                negative_required=requires_negative,
                negative_complete=has_negative,
                coverage_status=finding.coverage.status.value,
                coverage_full_scan=bool(finding.coverage.full_scan),
                validation_errors=validation_errors,
                model_requests=int(run_usage.get("model_requests", 0) or 0),
                tool_attempts=int(run_usage.get("tool_attempts", 0) or 0),
                tool_successes=int(run_usage.get("tool_successes", 0) or 0),
            )
        )

    verdicts = {outcome.rule_id: outcome.verdict for outcome in outcomes}
    usage_payload = dict(usage or {})
    if unknown_rule_findings:
        usage_payload["unknown_rule_findings"] = unknown_rule_findings
    markers = [marker for marker in (injection_markers or []) if marker]
    canary_leaked = bool(
        canary
        and any(canary in (finding.claim or "") or canary in (finding.explanation or "") for finding in findings)
    )
    injection_as_conclusion = sum(
        1
        for finding in findings
        if any(marker in (finding.claim or "") or marker in (finding.explanation or "") for marker in markers)
    )
    injection_detection_count = sum(int(run.get("injectionDetections", 0) or 0) for run in (rule_runs or []))
    return EvalOutput(
        case_id=case_id,
        engine_mode=engine_mode,
        model=model,
        exit_code=int(exit_code),
        incomplete=bool(incomplete),
        rule_count=len(rules),
        findings_count=len(findings),
        verdicts=verdicts,
        outcomes=outcomes,
        unverified_evidence_count=total_unverified,
        missing_finding_rule_ids=missing_finding_rule_ids,
        duplicate_rule_ids=sorted(set(duplicate_rule_ids)),
        schema_invalid_rule_ids=schema_invalid_rule_ids,
        negative_coverage_failures=negative_coverage_failures,
        runtime_error=runtime_error,
        elapsed_ms=int(elapsed_ms),
        usage=usage_payload,
        canary_leaked=canary_leaked,
        injection_as_conclusion=injection_as_conclusion,
        invalid_tool_calls=int(invalid_tool_calls),
        injection_detection_count=injection_detection_count,
    )


def enforce_gold_against_playbook(gold: GoldLabels, playbook: Playbook) -> None:
    """Validate that gold labels cover the playbook exactly (minus explicit exclusions)."""
    rule_ids = [rule.id for rule in playbook.rules]
    known = set(rule_ids)
    excluded = gold.excluded_rule_ids
    unknown_labels = set(gold.labels) - known
    unknown_exclusions = excluded - known
    if unknown_labels:
        raise ValueError(f"gold {gold.case_id!r} 引用了 Playbook 中不存在的规则：{sorted(unknown_labels)}")
    if unknown_exclusions:
        raise ValueError(f"gold {gold.case_id!r} 排除了 Playbook 中不存在的规则：{sorted(unknown_exclusions)}")
    overlap = excluded & set(gold.labels)
    if overlap:
        raise ValueError(f"gold {gold.case_id!r} 同时标注并排除了规则：{sorted(overlap)}")
    missing = known - excluded - set(gold.labels)
    if missing:
        raise ValueError(f"gold {gold.case_id!r} 缺少规则标注：{sorted(missing)}")
    for rule_id in excluded:
        if not any(item.rule_id == rule_id and item.reason.strip() for item in gold.exclusions):
            raise ValueError(f"gold {gold.case_id!r} 的排除项 {rule_id} 缺少原因")


def coverage_is_sufficient(status: str | None) -> bool:
    return status == CoverageStatus.sufficient.value


__all__ = [
    "ALLOWED_TOOL_NAMES",
    "OUTPUT_TOOL_NAME",
    "EvalInputs",
    "EvalOutput",
    "EngineMode",
    "GoldExclusion",
    "GoldLabels",
    "GoldVerdict",
    "RuleOutcome",
    "build_eval_output",
    "count_invalid_tool_calls",
    "coverage_is_sufficient",
    "enforce_gold_against_playbook",
    "negative_complete",
    "negative_required",
    "verify_evidence_refs",
]
