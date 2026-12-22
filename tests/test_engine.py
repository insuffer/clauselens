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


def test_template_blank_fields_unchecked_boxes_and_mutual_termination_are_handled() -> None:
    text = (
        "房屋租赁合同\n"
        "第1条 租金支付\n"
        "甲方逾期交付房屋，每逾期一日，应当向乙方支付违约金 元。\n"
        "第2条 逾期付款\n"
        "乙方逾期向甲方支付租金，每逾期一日，应当向甲方支付违约金 元或按日租金 倍支付违约金。\n"
        "第3条 合同解除\n"
        "甲方或者乙方可以随时解除合同。\n"
        "第4条 争议解决\n"
        "因本合同发生的争议，双方应友好协商解决；协商不成的，按下述第 种方式解决：\n"
        "□向 人民法院提起诉讼。\n"
        "□向 仲裁委员会申请仲裁。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "template-fields.txt", engine="builtin")
    outcome = review_contract(parsed, PB)
    by_rule = {f.rule_id: f for f in outcome.findings}

    # "每逾期一日…支付违约金" is a late-delivery penalty, not a net-1-day payment term.
    assert by_rule["payment-term-max-60d"].verdict is Verdict.missing
    # A blank late-payment amount/ratio must not be reported as ok.
    late = by_rule["late-payment-interest"]
    assert late.verdict is Verdict.violated
    assert "空白" in late.claim and late.evidence and "违约金" in late.evidence[0].normalized_quote
    # "甲方或者乙方可以随时解除合同" is mutual, not an exclusive Party-A right.
    assert by_rule["unilateral-termination"].verdict is Verdict.ok
    # Blank ordinal + unchecked boxes: template violation with a keyword-aligned quote.
    dispute = by_rule["dispute-resolution"]
    assert dispute.verdict is Verdict.violated
    assert "空白" in dispute.claim
    assert dispute.evidence and "第 种方式" in dispute.evidence[0].normalized_quote

    rules = {r.id: r for r in PB.rules}
    for finding in outcome.findings:
        validate_finding_against_rule(finding, rules[finding.rule_id])


def test_unchecked_dispute_options_are_not_reported_as_arbitration_litigation_conflict() -> None:
    text = (
        "服务合同\n"
        "第1条 争议解决\n"
        "本合同项下发生的争议，双方应友好协商解决，如协商不成的，可按下述方式解决：\n"
        "□向 人民法院提起诉讼。\n"
        "□向 仲裁委员会申请仲裁。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "unchecked-dispute.txt", engine="builtin")
    finding = next(f for f in review_contract(parsed, PB).findings if f.rule_id == "dispute-resolution")
    assert finding.verdict is Verdict.violated
    assert "未勾选" in finding.claim and "同时约定仲裁与诉讼" not in finding.claim
    quote = finding.evidence[0].normalized_quote
    assert ("争议" in quote or "解决" in quote) and "□" not in quote


def test_template_keyword_aligned_quotes_for_confidentiality_ip_governing_law_and_acceptance() -> None:
    text = (
        "合同\n"
        "第1条 适用法律\n"
        "本合同适用的法律是指中华人民共和国的法律、行政法规。\n"
        "第2条 资料提供\n"
        "委托人应向监理人提供资料，回收、保密要求等在《专用条件》中约定。\n"
        "第3条 保密义务\n"
        "未经委托人允许，监理人不得泄露委托人申明的技术和商业秘密。\n"
        "第4条 贡献分工\n"
        "甲方 | □提供原始数据 □提供知识产权 □其他\n"
        "第5条 知识产权\n"
        "任何产品或服务涉及第三方知识产权或商业秘密的，不得侵害。\n"
        "第6条 版权归属\n"
        "监理人对于由其编制的所有文件拥有版权，委托人仅有权为本项目使用。\n"
        "第7条 交付验收\n"
        "《房屋附属设施、设备清单》经双方交验签字或盖章并移交后视为交付完成。\n"
        "第8条 附件\n"
        "本表适用于房屋出租人和承租人在承租验收和退租验收时使用，双方填写核对无误后签字确认。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "template-quotes.txt", engine="builtin")
    outcome = review_contract(parsed, PB)
    by_rule = {f.rule_id: f for f in outcome.findings}

    governing = by_rule["governing-law"]
    assert governing.verdict is Verdict.ok
    assert "适用" in governing.evidence[0].normalized_quote and "中华人民共和国" in governing.evidence[0].normalized_quote

    conf = by_rule["confidentiality-term"]
    assert conf.verdict is Verdict.violated
    # Must quote the real confidentiality obligation (clause 3), not the unrelated "保密要求" mention.
    assert "商业秘密" in conf.evidence[0].normalized_quote and "监理人" in conf.evidence[0].normalized_quote

    ip = by_rule["ip-ownership"]
    assert ip.verdict is Verdict.violated
    ip_quote = ip.evidence[0].normalized_quote
    assert "版权" in ip_quote and "监理人" in ip_quote and "□" not in ip_quote

    acceptance = by_rule["acceptance-standard"]
    assert acceptance.verdict is Verdict.violated
    acc_quote = acceptance.evidence[0].normalized_quote
    assert "交验" in acc_quote and "本表适用于" not in acc_quote


def test_ip_clause_without_ownership_terms_is_missing_not_violated() -> None:
    text = (
        "数据合作合同\n"
        "第1条 知识产权\n"
        "任何产品或服务涉及第三方知识产权或商业秘密的，不得侵害；一方侵权的应承担赔偿责任。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "ip-incidental.txt", engine="builtin")
    finding = next(f for f in review_contract(parsed, PB).findings if f.rule_id == "ip-ownership")
    assert finding.verdict is Verdict.missing
    assert finding.evidence == [] and finding.negative_evidence is not None
    assert finding.negative_evidence.excluded
    assert finding.coverage.candidate_count == len(finding.negative_evidence.excluded)


def test_more_template_awareness_for_blank_formulas_conditional_termination_ip_and_acceptance() -> None:
    text = (
        "综合服务合同\n"
        "第1条 委托费用\n"
        "甲方逾期 日支付委托费用的，应当按 的标准支付违约金。\n"
        "第2条 合同解除\n"
        "有下列情形之一的，甲方有权单方解除合同：\n"
        "（1）乙方违反合同约定造成重大数据泄露事件的；\n"
        "（2）乙方未履行合同主要义务且经甲方催告仍不履行义务的。\n"
        "第3条 知识产权\n"
        "甲方保证所提供的数据不侵害任何第三方知识产权；若造成损失，甲方应赔偿乙方因此遭受的所有损失。\n"
        "第4条 验收\n"
        "乙方提交验收标准；委托人逾期未答复的，视为委托人认可。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "more-template-aware.txt", engine="builtin")
    by_rule = {f.rule_id: f for f in review_contract(parsed, PB).findings}
    late = by_rule["late-payment-interest"]
    assert late.verdict is Verdict.violated and "空白" in late.claim
    assert late.evidence and "按 的标准" in late.evidence[0].normalized_quote
    # Enumerated breach-based termination is conditional, not an arbitrary Party-A right.
    assert by_rule["unilateral-termination"].verdict is Verdict.ok
    # Unrelated non-infringement / "all losses" wording is not an IP ownership clause.
    ip = by_rule["ip-ownership"]
    assert ip.verdict is Verdict.missing and ip.evidence == [] and ip.negative_evidence is not None
    # "视为委托人认可" is not "视为验收合格"; objective words alone cannot satisfy acceptance.
    acceptance = by_rule["acceptance-standard"]
    assert acceptance.verdict is Verdict.violated
    assert "未同时设置" in acceptance.claim


def test_payment_term_with_subject_between_months_and_payment_is_detected() -> None:
    text = (
        "设计合同\n"
        "第1条 设计费支付\n"
        "施工图设计文件提交后 3 个月内，发包人向设计人支付设计费总额的 10%。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "design-payment.txt", engine="builtin")
    payment = next(f for f in review_contract(parsed, PB).findings if f.rule_id == "payment-term-max-60d")
    assert payment.verdict is Verdict.violated
    assert payment.numeric is not None and payment.numeric.raw_value == 3 and payment.numeric.unit == "month"
    assert payment.numeric.value_in_base == 90 and payment.numeric.satisfied is False


def test_cure_period_after_non_payment_is_not_a_payment_term() -> None:
    text = (
        "造价咨询合同\n"
        "第1条 酬金\n"
        "委托人未按约定支付服务酬金，经咨询人催告后，在 28 天内仍未支付的，咨询人可以解除合同。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "cure-period.txt", engine="builtin")
    payment = next(f for f in review_contract(parsed, PB).findings if f.rule_id == "payment-term-max-60d")
    assert payment.verdict is Verdict.missing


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
