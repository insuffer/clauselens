"""Evidence contracts: schema, negative evidence and runtime reason codes."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from clauselens.playbook import load_playbook
from clauselens.schemas import (
    CoveragePolicy,
    CoverageStatus,
    CoverageSummary,
    EvidenceRef,
    EvidenceRole,
    ExcludedCandidate,
    Finding,
    NegativeEvidence,
    NumericObservation,
    Playbook,
    ReasonCode,
    Rule,
    SearchHints,
    Verdict,
    VerdictBasis,
    export_json_schemas,
    validate_finding_against_rule,
)

PB = load_playbook()
BY_ID = {r.id: r for r in PB.rules}


def make_evidence(role: EvidenceRole = EvidenceRole.supports, handle: str = "ev_1234abcd") -> EvidenceRef:
    return EvidenceRef(
        handle=handle,
        clauseId="s-8.2",
        role=role,
        normalizedQuote="乙方保留核心算法全部知识产权",
        rawQuote="乙方保留核心算法全部知识产权",
        normalizedSpan={"start": 10, "end": 25},
        doclingRefs=["#/texts/1"],
        loc={"page": 5, "bbox": [0.1, 0.2, 0.9, 0.3]},
    )


def make_negative() -> NegativeEvidence:
    return NegativeEvidence(
        queries=["付款", "账期", "发票"],
        queryFamilies=["keyword", "synonym", "clause_type"],
        excluded=[ExcludedCandidate(clauseId="s-5", heading="第5条 付款", reason="未约定明确付款期限")],
        fullScan=True,
        scannedClauseIds=["s-1", "s-2", "s-5"],
        note="已全量扫描并逐条排除。",
    )


def sufficient(full_scan: bool = True) -> CoverageSummary:
    return CoverageSummary(
        status=CoverageStatus.sufficient,
        queryFamilies=["keyword", "synonym", "clause_type"],
        fullScan=full_scan,
        candidateCount=1,
    )


def base_finding(rule: Rule, **overrides) -> dict:
    payload = {
        "id": "fd_test",
        "ruleId": rule.id,
        "ruleTitle": rule.title,
        "category": rule.category,
        "checkType": rule.check.type,
        "verdict": Verdict.missing,
        "risk": rule.risk,
        "claim": "测试结论",
        "basis": VerdictBasis.missing,
        "coverage": sufficient(),
        "negativeEvidence": make_negative(),
    }
    payload.update(overrides)
    return payload


def test_missing_requires_negative_evidence() -> None:
    rule = BY_ID["payment-term-max-60d"]
    payload = base_finding(rule)
    payload["negativeEvidence"] = None
    with pytest.raises(ValidationError, match="missing requires negativeEvidence"):
        Finding.model_validate(payload)
    finding = Finding.model_validate(base_finding(rule))
    assert validate_finding_against_rule(finding, rule) is finding


def test_missing_rejects_supports_evidence() -> None:
    rule = BY_ID["payment-term-max-60d"]
    payload = base_finding(rule, evidence=[make_evidence()])
    with pytest.raises(ValidationError, match="missing findings cannot carry supports evidence"):
        Finding.model_validate(payload)


def test_prohibition_ok_requires_negative_evidence() -> None:
    rule = BY_ID["no-full-prepayment"]
    payload = {
        "id": "fd_prohibit",
        "ruleId": rule.id,
        "ruleTitle": rule.title,
        "category": rule.category,
        "checkType": "prohibition",
        "verdict": Verdict.ok,
        "risk": rule.risk,
        "claim": "未发现全额预付反例",
        "basis": VerdictBasis.present,
        "coverage": sufficient(),
        "negativeEvidence": None,
    }
    with pytest.raises(ValidationError, match="prohibition ok means 'no counterexample found'"):
        Finding.model_validate(payload)
    payload["negativeEvidence"] = make_negative()
    finding = Finding.model_validate(payload)
    assert validate_finding_against_rule(finding, rule) is finding


def test_missing_based_violated_requires_negative_evidence() -> None:
    # Construct an assertion rule configured with onMissing=violated.
    rule = Rule.model_validate(
        {
            **BY_ID["ip-ownership"].model_dump(by_alias=True),
            "onMissing": "violated",
        }
    )
    assert rule.on_missing == "violated"
    payload = base_finding(
        rule,
        verdict=Verdict.violated,
        basis=VerdictBasis.missing,
        negativeEvidence=None,
        claim="缺失型违反",
    )
    with pytest.raises(ValidationError, match="onMissing=violated findings require negativeEvidence"):
        Finding.model_validate(payload)
    payload["negativeEvidence"] = make_negative()
    finding = Finding.model_validate(payload)
    assert validate_finding_against_rule(finding, rule) is finding
    # An onMissing=violated rule can never produce missing.
    bad = Finding.model_validate({**payload, "verdict": Verdict.missing, "basis": VerdictBasis.missing})
    with pytest.raises(ValueError, match="onMissing=violated"):
        validate_finding_against_rule(bad, rule)


def test_model_cannot_forge_runtime_reason_codes() -> None:
    rule = BY_ID["payment-term-max-60d"]
    payload = base_finding(
        rule,
        verdict=Verdict.needs_human,
        basis=VerdictBasis.not_applicable,
        negativeEvidence=None,
        reasonCode=ReasonCode.budget_exhausted,
        coverage=CoverageSummary(status=CoverageStatus.partial, queryFamilies=["keyword"], fullScan=False, candidateCount=0),
        createdBy="model",
    )
    with pytest.raises(ValidationError, match="model-authored needs_human may only use"):
        Finding.model_validate(payload)


def test_runtime_can_write_budget_exhausted_with_partial_coverage() -> None:
    rule = BY_ID["payment-term-max-60d"]
    payload = base_finding(
        rule,
        verdict=Verdict.needs_human,
        basis=VerdictBasis.not_applicable,
        negativeEvidence=None,
        reasonCode=ReasonCode.budget_exhausted,
        coverage=CoverageSummary(status=CoverageStatus.partial, queryFamilies=["keyword"], fullScan=False, candidateCount=0),
        createdBy="runtime",
    )
    finding = Finding.model_validate(payload)
    assert finding.reason_code is ReasonCode.budget_exhausted


def test_needs_human_requires_reason_and_not_sufficient_coverage() -> None:
    rule = BY_ID["payment-term-max-60d"]
    payload = base_finding(
        rule,
        verdict=Verdict.needs_human,
        basis=VerdictBasis.not_applicable,
        negativeEvidence=None,
        reasonCode=None,
        createdBy="runtime",
        coverage=CoverageSummary(status=CoverageStatus.unknown, queryFamilies=["keyword"], fullScan=False, candidateCount=0),
    )
    with pytest.raises(ValidationError, match="needs_human requires reasonCode"):
        Finding.model_validate(payload)
    payload["reasonCode"] = ReasonCode.insufficient_evidence
    payload["coverage"] = sufficient()
    with pytest.raises(ValidationError, match="needs_human coverage must be partial or unknown"):
        Finding.model_validate(payload)
    payload["createdBy"] = "model"
    payload["coverage"] = CoverageSummary(status=CoverageStatus.unknown, queryFamilies=["keyword"], fullScan=False, candidateCount=0)
    finding = Finding.model_validate(payload)
    assert finding.reason_code is ReasonCode.insufficient_evidence


def test_numeric_verdict_is_computed_by_code() -> None:
    rule = BY_ID["payment-term-max-60d"]
    numeric = NumericObservation(
        field="付款期限", rawValue=90, unit="day", valueInBase=90, baseUnit="day",
        operator="<=", threshold=60, satisfied=False,
    )
    payload = base_finding(
        rule,
        verdict=Verdict.violated,
        basis=VerdictBasis.present,
        negativeEvidence=None,
        evidence=[make_evidence()],
        numeric=numeric.model_dump(by_alias=True),
        createdBy="model",
    )
    finding = Finding.model_validate(payload)
    assert validate_finding_against_rule(finding, rule) is finding

    # The model claims "ok" even though 90 <= 60 is false -> rejected by code.
    cheating = Finding.model_validate({**payload, "verdict": Verdict.ok})
    with pytest.raises(ValueError, match="numeric verdict must be computed by code"):
        validate_finding_against_rule(cheating, rule)

    # Unit conversion guard: 1 week == 7 days, not 1 day.
    bad_numeric = {
        **numeric.model_dump(by_alias=True), "rawValue": 1, "unit": "week", "valueInBase": 1, "satisfied": True,
    }
    bad_conversion = Finding.model_validate({**payload, "verdict": Verdict.ok, "numeric": bad_numeric})
    with pytest.raises(ValueError, match="numeric valueInBase is inconsistent"):
        validate_finding_against_rule(bad_conversion, rule)


def test_claim_length_and_handle_pattern() -> None:
    rule = BY_ID["payment-term-max-60d"]
    with pytest.raises(ValidationError):
        Finding.model_validate(base_finding(rule, claim="超" * 501))
    with pytest.raises(ValidationError):
        make_evidence(handle="ev_zzzz")


def test_playbook_validation_rules() -> None:
    # Prohibition cannot configure onMissing=missing.
    raw = BY_ID["no-full-prepayment"].model_dump(by_alias=True)
    raw["onMissing"] = "missing"
    with pytest.raises(ValidationError, match="prohibition rules always resolve"):
        Rule.model_validate(raw)
    # High-risk missing-eligible rule needs coveragePolicy.
    raw2 = BY_ID["payment-term-max-60d"].model_dump(by_alias=True)
    raw2["coveragePolicy"] = None
    with pytest.raises(ValidationError, match="coveragePolicy is required"):
        Rule.model_validate(raw2)
    # Duplicate ids are rejected by Playbook.
    with pytest.raises(ValidationError, match="rule ids must be unique"):
        Playbook.model_validate({"version": 1, "id": "dup", "title": "重复规则", "rules": [BY_ID["late-payment-interest"].model_dump(by_alias=True)] * 2})
    assert PB.sha256() == load_playbook().sha256()


def test_formal_json_schemas_exported() -> None:
    schemas = export_json_schemas()
    for name in ("finding", "evidence", "negative_evidence", "playbook", "run_meta", "render_manifest", "replay_manifest"):
        assert name in schemas
        assert "properties" in schemas[name]
    assert "schemaVersion" in schemas["finding"]["properties"]
    assert "schemaVersion" in schemas["run_meta"]["properties"]
    assert schemas["negative_evidence"]["properties"]["excluded"]["items"]["$ref"].endswith("ExcludedCandidate")
    assert "handle" in schemas["evidence"]["properties"]
    assert schemas["finding"]["properties"]["claim"]["maxLength"] == 500
