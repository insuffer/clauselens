"""Domain contracts for ClauseLens v0.4.1.

The module is deliberately framework-light: every public artifact (Finding, Playbook,
RunMeta, ReplayManifest) is a Pydantic v2 model that can be exported to JSON Schema.
Business invariants live in model validators so that the runtime, the API and replay
all share the exact same definition of a "closed" finding.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

SCHEMA_VERSION = "1.0.0"
ARTIFACT_SCHEMA_VERSION = "1.0.0"
HANDLE_PATTERN = r"^ev_[0-9a-f]{8}$"


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        serialize_by_alias=True,
        extra="forbid",
        str_strip_whitespace=True,
    )


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Verdict(str, Enum):
    ok = "ok"
    violated = "violated"
    missing = "missing"
    needs_human = "needs_human"


class RiskLevel(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class EvidenceRole(str, Enum):
    supports = "supports"
    context = "context"


class CoverageStatus(str, Enum):
    sufficient = "sufficient"
    partial = "partial"
    unknown = "unknown"


class VerdictBasis(str, Enum):
    present = "present"
    missing = "missing"
    not_applicable = "not_applicable"


MODEL_REASON_CODES: frozenset[str] = frozenset(
    {"insufficient_evidence", "ambiguous_rule", "conflicting_clauses"}
)
RUNTIME_REASON_CODES: frozenset[str] = frozenset(
    {
        "manual_only",
        "verifier_rejected",
        "critic_downgraded",
        "critic_failed",
        "budget_exhausted",
        "parse_incomplete",
    }
)


class ReasonCode(str, Enum):
    manual_only = "manual_only"
    insufficient_evidence = "insufficient_evidence"
    ambiguous_rule = "ambiguous_rule"
    conflicting_clauses = "conflicting_clauses"
    verifier_rejected = "verifier_rejected"
    critic_downgraded = "critic_downgraded"
    critic_failed = "critic_failed"
    budget_exhausted = "budget_exhausted"
    parse_incomplete = "parse_incomplete"


UNIT_TO_DAYS: dict[str, float] = {
    "day": 1.0,
    "days": 1.0,
    "日": 1.0,
    "天": 1.0,
    "工作日": 1.0,
    "week": 7.0,
    "周": 7.0,
    "month": 30.0,
    "月": 30.0,
    "个月": 30.0,
}


def normalize_unit(unit: str) -> str:
    u = unit.strip().lower()
    if u in {"day", "days", "日", "天", "工作日"}:
        return "day"
    if u in {"week", "周"}:
        return "week"
    if u in {"month", "月", "个月"}:
        return "month"
    if u in {"percent", "%", "％"}:
        return "percent"
    return u


def convert_to_base(value: float, unit: str) -> float:
    """Convert a measurement to the canonical base unit (day or percent)."""
    normalized = normalize_unit(unit)
    if normalized in {"day", "week", "month"}:
        factor = {"day": 1.0, "week": 7.0, "month": 30.0}[normalized]
        return round(value * factor, 4)
    return round(value, 4)


# ---------------------------------------------------------------------------
# Evidence protocol
# ---------------------------------------------------------------------------


class EvidenceLocation(CamelModel):
    page: int | None = None
    bbox: list[float] | None = None
    block_id: str | None = None


class TableEvidence(CamelModel):
    table_ref: str | None = None
    row: int | None = None
    column: int | None = None
    cell_ref: str | None = None


class EvidenceRef(CamelModel):
    """A server-issued evidence handle. Models never write quotes/offsets directly."""

    handle: str = Field(pattern=HANDLE_PATTERN)
    clause_id: str
    role: EvidenceRole = EvidenceRole.supports
    normalized_quote: str = Field(min_length=1)
    raw_quote: str = Field(min_length=1)
    normalized_span: dict[str, int]
    docling_refs: list[str] = Field(default_factory=list)
    loc: EvidenceLocation = Field(default_factory=EvidenceLocation)
    table: TableEvidence | None = None

    @field_validator("normalized_span")
    @classmethod
    def _span_valid(cls, value: dict[str, int]) -> dict[str, int]:
        if value.get("start", -1) < 0 or value.get("end", -1) <= value.get("start", -1):
            raise ValueError("normalizedSpan must be 0 <= start < end")
        return value


class ExcludedCandidate(CamelModel):
    clause_id: str
    heading: str = ""
    reason: str = Field(min_length=1)


class NegativeEvidence(CamelModel):
    """Evidence that a deterministic candidate set was searched and excluded.

    Negative evidence is deliberately separate from `supports` evidence; one can
    never substitute for the other.
    """

    queries: list[str] = Field(min_length=1)
    query_families: list[str] = Field(min_length=1)
    excluded: list[ExcludedCandidate] = Field(default_factory=list)
    full_scan: bool = False
    scanned_clause_ids: list[str] = Field(default_factory=list)
    note: str = ""


class CoverageSummary(CamelModel):
    status: CoverageStatus
    query_families: list[str] = Field(default_factory=list)
    full_scan: bool = False
    candidate_count: int = Field(default=0, ge=0)


class NumericObservation(CamelModel):
    field: str
    raw_value: float
    unit: str
    value_in_base: float
    base_unit: str
    operator: Literal["<=", "<", ">=", ">", "=="]
    threshold: float
    satisfied: bool


def compare(value: float, operator: str, threshold: float) -> bool:
    if operator == "<=":
        return value <= threshold
    if operator == "<":
        return value < threshold
    if operator == ">=":
        return value >= threshold
    if operator == ">":
        return value > threshold
    if operator == "==":
        return value == threshold
    raise ValueError(f"unsupported operator: {operator}")


# ---------------------------------------------------------------------------
# Finding
# ---------------------------------------------------------------------------


class Finding(CamelModel):
    schema_version: str = SCHEMA_VERSION
    id: str
    rule_id: str
    rule_title: str
    category: str
    check_type: Literal["assertion", "prohibition", "numeric_bound", "manual_only"]
    verdict: Verdict
    risk: RiskLevel
    claim: str = Field(min_length=1, max_length=500)
    reason_code: ReasonCode | None = None
    explanation: str | None = None
    basis: VerdictBasis = VerdictBasis.present
    evidence: list[EvidenceRef] = Field(default_factory=list)
    negative_evidence: NegativeEvidence | None = None
    coverage: CoverageSummary
    numeric: NumericObservation | None = None
    created_by: Literal["model", "runtime"] = "model"
    suggestion: str | None = None

    @model_validator(mode="after")
    def _enforce_evidence_contract(self) -> "Finding":
        handles = [e.handle for e in self.evidence]
        duplicates = sorted({handle for handle in handles if handles.count(handle) > 1})
        if duplicates:
            raise ValueError(f"duplicate evidence handles are not allowed: {', '.join(duplicates)}")
        supports = [e for e in self.evidence if e.role == EvidenceRole.supports]
        neg = self.negative_evidence

        if self.verdict is Verdict.needs_human:
            if self.reason_code is None:
                raise ValueError("needs_human requires reasonCode")
            if self.created_by == "model" and self.reason_code.value not in MODEL_REASON_CODES:
                raise ValueError(
                    "model-authored needs_human may only use insufficient_evidence, "
                    "ambiguous_rule or conflicting_clauses"
                )
            if self.coverage.status is CoverageStatus.sufficient:
                raise ValueError("needs_human coverage must be partial or unknown")
            return self

        if self.reason_code is not None:
            raise ValueError("reasonCode is only allowed for needs_human findings")

        if self.coverage.status is not CoverageStatus.sufficient:
            raise ValueError("decided findings require coverage.status=sufficient")

        if self.verdict is Verdict.missing:
            if self.check_type in {"prohibition", "manual_only"}:
                raise ValueError(f"{self.check_type} rules cannot produce missing")
            if neg is None:
                raise ValueError("missing requires negativeEvidence covering the candidate set")
            if supports:
                raise ValueError("missing findings cannot carry supports evidence")
            if self.basis is not VerdictBasis.missing:
                raise ValueError("missing verdict requires basis=missing")
            return self

        if self.verdict is Verdict.ok and self.check_type == "prohibition":
            if neg is None:
                raise ValueError("prohibition ok means 'no counterexample found' and requires negativeEvidence")
            return self

        if self.verdict is Verdict.violated and self.basis is VerdictBasis.missing:
            if self.check_type == "prohibition":
                raise ValueError("prohibition violated must be supported by counterexample evidence")
            if neg is None:
                raise ValueError("onMissing=violated findings require negativeEvidence")
            if supports:
                raise ValueError("missing-based violated findings cannot carry supports evidence")
            return self

        if self.check_type == "manual_only":
            raise ValueError("manual_only rules must be finalized as needs_human by the runtime")

        if not supports:
            raise ValueError(f"{self.verdict.value} finding requires at least one supports handle")
        return self


# ---------------------------------------------------------------------------
# Playbook
# ---------------------------------------------------------------------------


class SearchHints(CamelModel):
    keywords: list[str] = Field(min_length=1)
    synonyms: list[str] = Field(default_factory=list)
    clause_types: list[str] = Field(default_factory=list)
    query_families: list[str] = Field(default_factory=lambda: ["keyword", "synonym", "clause_type"])


class CoveragePolicy(CamelModel):
    min_query_families: int = Field(default=3, ge=1)
    require_full_scan_for_missing: bool = False


class NumericBoundCheck(CamelModel):
    type: Literal["numeric_bound"] = "numeric_bound"
    field: str
    unit: str
    op: Literal["<=", "<", ">=", ">", "=="]
    value: float

    @field_validator("unit")
    @classmethod
    def _supported_unit(cls, unit: str) -> str:
        normalized = normalize_unit(unit)
        if normalized not in {"day", "week", "month", "percent"}:
            raise ValueError(f"unsupported numeric unit: {unit}")
        return unit


class AssertionCheck(CamelModel):
    type: Literal["assertion"] = "assertion"
    statement: str = Field(min_length=4)


class ProhibitionCheck(CamelModel):
    type: Literal["prohibition"] = "prohibition"
    statement: str = Field(min_length=4)


class ManualOnlyCheck(CamelModel):
    type: Literal["manual_only"] = "manual_only"
    statement: str = Field(min_length=4)


CheckSpec = Annotated[
    NumericBoundCheck | AssertionCheck | ProhibitionCheck | ManualOnlyCheck,
    Field(discriminator="type"),
]


class Rule(CamelModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{2,63}$")
    category: str
    title: str = Field(min_length=2, max_length=80)
    description: str = ""
    check: CheckSpec
    on_missing: Literal["missing", "violated"] | None = None
    risk: RiskLevel
    search_hints: SearchHints
    coverage_policy: CoveragePolicy | None = None
    source: str = "公开审查清单整理"
    suggestion_hint: str | None = None
    clause_type: str | None = None

    @model_validator(mode="after")
    def _validate_rule(self) -> "Rule":
        check_type = self.check.type
        if check_type == "manual_only":
            if self.on_missing is not None:
                raise ValueError("manual_only rules must not define onMissing")
        elif check_type == "prohibition":
            if self.on_missing is not None:
                raise ValueError("prohibition rules always resolve to ok/violated; onMissing is not allowed")
        else:
            if self.on_missing is None:
                self.on_missing = "missing"  # type: ignore[assignment]
            if check_type == "numeric_bound":
                hint_terms = " ".join(self.search_hints.keywords + self.search_hints.synonyms)
                if not any(token in hint_terms for token in (self.check.field[:2],)):
                    # Non-fatal heuristics belong to the engine; only structural contract is enforced here.
                    pass

        needs_policy = self.on_missing == "missing" or self.risk is RiskLevel.high
        if needs_policy and self.coverage_policy is None:
            raise ValueError("coveragePolicy is required for missing-eligible or high-risk rules")
        if self.coverage_policy is not None:
            families = set(self.search_hints.query_families)
            if len(families) < self.coverage_policy.min_query_families:
                raise ValueError("searchHints.queryFamilies does not satisfy coveragePolicy.minQueryFamilies")
        self.clause_type = self.clause_type or self.category
        return self


class Playbook(CamelModel):
    version: int = 1
    id: str
    title: str
    description: str = ""
    updated_at: str | None = None
    rules: list[Rule] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> "Playbook":
        ids = [r.id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("rule ids must be unique inside a playbook")
        return self

    def canonical_json(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True)
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Runtime artifacts
# ---------------------------------------------------------------------------


class ArtifactBase(CamelModel):
    schema_version: str = ARTIFACT_SCHEMA_VERSION


class RunMeta(ArtifactBase):
    run_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    code_version: str = "0.4.1"
    engine_mode: Literal["deterministic", "agent", "replay"] = "deterministic"
    document_sha256: str = ""
    playbook_id: str
    playbook_sha256: str
    prompt_sha256: str | None = None
    model: str | None = None
    model_settings: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)
    exit_code: int = 0
    incomplete: bool = False
    rule_count: int = 0
    finding_count: int = 0
    elapsed_ms: int = 0
    packages: dict[str, str] = Field(default_factory=dict)
    parser: dict[str, Any] = Field(default_factory=dict)
    tracing: dict[str, Any] = Field(default_factory=dict)


class RenderManifest(ArtifactBase):
    run_id: str
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    template: str = "report.html.j2"
    template_sha256: str = ""
    renderer_version: str = "0.4.1"
    findings_sha256: str = ""
    html_sha256: str = ""
    assets: dict[str, str] = Field(default_factory=dict)
    tool: str = "clauselens-report"


class ReplayManifest(ArtifactBase):
    run_id: str
    replayed_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    model_called: bool = False
    schema_valid: bool
    invariants_valid: bool
    compatible: bool
    html_sha256_before: str | None = None
    html_sha256_after: str | None = None
    byte_identical: bool | None = None
    differences: list[str] = Field(default_factory=list)


def export_json_schemas() -> dict[str, dict[str, Any]]:
    """Return formal JSON Schemas for every public artifact."""
    models: dict[str, type[BaseModel]] = {
        "finding": Finding,
        "evidence": EvidenceRef,
        "negative_evidence": NegativeEvidence,
        "playbook": Playbook,
        "run_meta": RunMeta,
        "render_manifest": RenderManifest,
        "replay_manifest": ReplayManifest,
    }
    return {name: model.model_json_schema(by_alias=True) for name, model in models.items()}


def validate_finding_against_rule(finding: Finding, rule: Rule) -> Finding:
    """Business invariants that need the rule alongside the finding."""
    if finding.rule_id != rule.id:
        raise ValueError(f"finding ruleId {finding.rule_id} does not match rule {rule.id}")
    if finding.risk is not rule.risk:
        raise ValueError("finding risk must come from the playbook rule")
    if finding.check_type != rule.check.type:
        raise ValueError("finding checkType does not match rule")

    if rule.check.type == "manual_only":
        if not (
            finding.verdict is Verdict.needs_human
            and finding.reason_code is ReasonCode.manual_only
            and finding.created_by == "runtime"
        ):
            raise ValueError("manual_only rules must be finalized by runtime as needs_human(manual_only)")
        return finding

    if finding.verdict is Verdict.needs_human:
        return finding

    if rule.check.type == "prohibition":
        if finding.verdict not in {Verdict.ok, Verdict.violated}:
            raise ValueError("prohibition rules only resolve to ok / violated / needs_human")
        return finding

    # assertion / numeric_bound
    if finding.verdict is Verdict.missing:
        if rule.on_missing != "missing":
            raise ValueError("rule is onMissing=violated and cannot produce missing")
    if finding.verdict is Verdict.violated and finding.basis is VerdictBasis.missing:
        if rule.on_missing != "violated":
            raise ValueError("missing-based violated is only allowed with onMissing=violated")

    if rule.check.type == "numeric_bound":
        if finding.basis is not VerdictBasis.missing:
            if finding.numeric is None:
                raise ValueError("numeric_bound present findings require numeric observation")
            n = finding.numeric
            base_unit = "percent" if normalize_unit(rule.check.unit) == "percent" else "day"
            expected_unit = normalize_unit(rule.check.unit)
            observed_unit = normalize_unit(n.unit)
            allowed_units = {"percent"} if expected_unit == "percent" else {"day", "week", "month"}
            if observed_unit not in allowed_units:
                raise ValueError("numeric unit does not match the rule unit")
            expected_value = convert_to_base(n.raw_value, n.unit)
            if abs(expected_value - n.value_in_base) > 1e-6:
                raise ValueError("numeric valueInBase is inconsistent with unit conversion")
            threshold = convert_to_base(rule.check.value, rule.check.unit)
            expected_satisfied = compare(expected_value, rule.check.op, threshold)
            if expected_satisfied != n.satisfied:
                raise ValueError("numeric.satisfied is inconsistent with the rule operator")
            expected_verdict = Verdict.ok if expected_satisfied else Verdict.violated
            if finding.verdict is not expected_verdict:
                raise ValueError("numeric verdict must be computed by code from the operator")
            if n.base_unit != base_unit:
                raise ValueError("numeric baseUnit is invalid")
    return finding


def model_to_jsonable(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json", by_alias=True)
