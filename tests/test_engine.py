"""Deterministic review engine: evidence handles, coverage and numeric verdicts."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from clauselens.document import ParsedContract, parse_contract_bytes, parse_contract_file
from clauselens.engine import review_contract
from clauselens.engine.reviewer import convert_to_base
from clauselens.playbook import load_playbook
from clauselens.schemas import CoverageStatus, EvidenceRole, Verdict, validate_finding_against_rule

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"
PB = load_playbook()


@pytest.mark.parametrize(
    ("name", "leaf_count", "risk_count"),
    [
        ("vendor-purchase-agreement.txt", 8, 6),
        ("saas-subscription-agreement.txt", 13, 3),
    ],
)
def test_added_samples_close_all_rules_with_verified_evidence(name: str, leaf_count: int, risk_count: int) -> None:
    parsed = parse_contract_file(ROOT / "samples" / name)
    assert parsed.check_coverage()[0]
    assert len(parsed.leaf_clauses()) == leaf_count
    outcome = review_contract(parsed, PB)
    assert len(outcome.findings) == len(PB.rules) == 10
    assert len(outcome.risks) == risk_count
    for finding in outcome.findings:
        for evidence in finding.evidence:
            start, end = evidence.normalized_span["start"], evidence.normalized_span["end"]
            assert parsed.canonical_text[start:end] == evidence.normalized_quote


def test_sample_review_closes_every_rule() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    assert len(outcome.findings) == len(PB.rules) == 10
    assert {f.rule_id: f.verdict for f in outcome.findings} == {
        "payment-term-max-60d": Verdict.ok,
        "no-full-prepayment": Verdict.ok,
        "late-payment-interest": Verdict.ok,
        "unilateral-termination": Verdict.ok,
        "liability-cap-min": Verdict.violated,
        "confidentiality-term": Verdict.violated,
        "ip-ownership": Verdict.violated,
        "acceptance-standard": Verdict.violated,
        "dispute-resolution": Verdict.violated,
        "governing-law": Verdict.ok,
    }
    assert outcome.counts == {"high": 2, "medium": 2, "low": 1}
    assert outcome.risk_score == 88  # 100 - 2*6 - 0 (medium<=2) - 0.3 (1 low) = 87.7 -> 88
    # Validate every finding against its rule and the evidence contract.
    rules = {r.id: r for r in PB.rules}
    for finding in outcome.findings:
        validate_finding_against_rule(finding, rules[finding.rule_id])
        assert finding.coverage.status is CoverageStatus.sufficient


def test_every_supporting_handle_points_to_real_text() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    for finding in outcome.findings:
        for ev in finding.evidence:
            assert re.fullmatch(r"ev_[0-9a-f]{8}", ev.handle)
            assert ev.role is EvidenceRole.supports
            start, end = ev.normalized_span["start"], ev.normalized_span["end"]
            assert parsed.canonical_text[start:end] == ev.normalized_quote
            clause = parsed.clause(ev.clause_id)
            assert clause is not None
            assert clause.start <= start < end <= clause.end


def test_prohibition_ok_has_full_scan_negative_evidence() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    finding = next(f for f in outcome.findings if f.rule_id == "no-full-prepayment")
    assert finding.verdict is Verdict.ok
    assert finding.evidence == []
    neg = finding.negative_evidence
    assert neg is not None
    assert neg.full_scan is True
    assert neg.scanned_clause_ids == [c.id for c in parsed.leaf_clauses()]
    assert len(neg.excluded) == finding.coverage.candidate_count
    assert all(item.reason for item in neg.excluded)
    assert "keyword" in neg.query_families and "synonym" in neg.query_families and "clause_type" in neg.query_families


def test_numeric_bound_verdicts_are_computed_by_code() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    payment = next(f for f in outcome.findings if f.rule_id == "payment-term-max-60d")
    assert payment.verdict is Verdict.ok
    assert payment.numeric is not None
    assert payment.numeric.raw_value == 30 and payment.numeric.value_in_base == 30
    assert payment.numeric.satisfied is True and payment.numeric.operator == "<=" and payment.numeric.threshold == 60

    liability = next(f for f in outcome.findings if f.rule_id == "liability-cap-min")
    assert liability.verdict is Verdict.violated
    assert liability.numeric is not None
    assert liability.numeric.raw_value == 5 and liability.numeric.satisfied is False and liability.numeric.threshold == 20
    assert convert_to_base(3, "month") == 90
    assert convert_to_base(2, "周") == 14


def test_missing_and_violated_paths_on_bad_contract() -> None:
    text = (
        "技术服务合同\n"
        "第1条 付款\n"
        "合同签订后甲方应一次性支付全部价款。甲方应在收到发票后九十（90）日内支付服务费。\n"
        "第2条 解除\n"
        "甲方有权随时单方解除本合同，无需通知乙方。\n"
        "第3条 知识产权\n"
        "乙方保留核心算法及底层组件的全部知识产权，甲方仅获得有限使用许可。\n"
        "第4条 验收\n"
        "项目验收标准由甲方单方确认，以甲方出具的书面验收意见为准。\n"
        "第5条 违约责任\n"
        "乙方逾期交付的，违约金上限为合同总额的 5%。\n"
        "第6条 争议解决\n"
        "协商不成的，提交仲裁委员会仲裁。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "bad.txt")
    outcome = review_contract(parsed, PB)
    verdicts = {f.rule_id: f.verdict for f in outcome.findings}
    assert verdicts["payment-term-max-60d"] is Verdict.violated
    assert verdicts["no-full-prepayment"] is Verdict.violated
    assert verdicts["unilateral-termination"] is Verdict.violated
    assert verdicts["liability-cap-min"] is Verdict.violated
    assert verdicts["ip-ownership"] is Verdict.violated
    assert verdicts["acceptance-standard"] is Verdict.violated
    assert verdicts["dispute-resolution"] is Verdict.violated
    assert verdicts["late-payment-interest"] is Verdict.missing
    assert verdicts["confidentiality-term"] is Verdict.missing
    assert verdicts["governing-law"] is Verdict.missing
    assert len(outcome.findings) == 10

    payment = next(f for f in outcome.findings if f.rule_id == "payment-term-max-60d")
    assert payment.numeric is not None and payment.numeric.raw_value == 90 and payment.numeric.satisfied is False

    missing_late = next(f for f in outcome.findings if f.rule_id == "late-payment-interest")
    assert missing_late.evidence == []
    assert missing_late.negative_evidence is not None
    assert missing_late.negative_evidence.full_scan is True
    assert missing_late.coverage.candidate_count >= 1

    assert outcome.counts["high"] >= 4
    assert outcome.risk_score < 80
    rules = {r.id: r for r in PB.rules}
    for finding in outcome.findings:
        validate_finding_against_rule(finding, rules[finding.rule_id])


def test_unit_conversion_for_months() -> None:
    text = "服务合同\n第1条 付款\n甲方应在验收合格后 3 个月内支付服务费。\n第2条 适用法律\n本合同适用中华人民共和国法律。"
    parsed = parse_contract_bytes(text.encode("utf-8"), "months.txt")
    outcome = review_contract(parsed, PB)
    payment = next(f for f in outcome.findings if f.rule_id == "payment-term-max-60d")
    assert payment.verdict is Verdict.violated
    assert payment.numeric is not None
    assert payment.numeric.unit == "month" and payment.numeric.raw_value == 3
    assert payment.numeric.value_in_base == 90 and payment.numeric.threshold == 60
    assert "90 天" in payment.claim


def test_confidentiality_with_explicit_term_is_ok() -> None:
    text = (
        "保密协议\n第1条 保密义务\n双方应对商业秘密承担保密义务，保密期限自本协议终止后持续三年。\n"
        "第2条 适用法律\n适用中华人民共和国法律。"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "nda.txt")
    outcome = review_contract(parsed, PB)
    conf = next(f for f in outcome.findings if f.rule_id == "confidentiality-term")
    assert conf.verdict is Verdict.ok
    assert conf.evidence and "三年" in conf.evidence[0].normalized_quote


def test_outcome_shape_has_unique_finding_per_rule_and_suggestions() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    rule_ids = [f.rule_id for f in outcome.findings]
    assert sorted(rule_ids) == sorted(r.id for r in PB.rules)
    assert len(set(rule_ids)) == len(rule_ids)
    assert len(outcome.risks) == len(outcome.suggestions) == 5
    for risk, suggestion in zip(outcome.risks, outcome.suggestions):
        assert suggestion.risk_id == risk.id
        assert suggestion.content
        assert risk.clause_label.startswith("第 ")
    assert isinstance(parsed, ParsedContract)
