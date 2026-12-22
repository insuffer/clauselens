"""Deterministic contract review against a ClauseLens playbook."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..document.parser import ClauseNode, ParsedContract, _cn_to_int, normalize_text
from ..playbook import load_playbook
from ..schemas import (
    CoverageStatus,
    CoverageSummary,
    EvidenceLocation,
    EvidenceRef,
    EvidenceRole,
    ExcludedCandidate,
    Finding,
    NegativeEvidence,
    NumericObservation,
    Playbook,
    ReasonCode,
    RiskLevel,
    Rule,
    Verdict,
    VerdictBasis,
    compare,
    convert_to_base,
    normalize_unit,
    validate_finding_against_rule,
)

CATEGORY_LABELS: dict[str, str] = {
    "payment": "付款结算",
    "liability": "责任与赔偿",
    "termination": "责任与赔偿",
    "confidentiality": "保密与合规",
    "ip": "知识产权",
    "acceptance": "验收与交付",
    "dispute": "争议解决",
    "governing-law": "争议解决",
}

CATEGORY_TERMS: dict[str, list[str]] = {
    "payment": ["付款", "支付", "结算", "账期", "发票", "价款", "预付", "首付"],
    "liability": ["违约金", "赔偿", "责任", "上限", "限额", "损失"],
    "termination": ["解除", "终止", "单方", "随时"],
    "confidentiality": ["保密", "商业秘密", "机密", "保密期限"],
    "ip": ["知识产权", "著作权", "版权", "专利", "源代码", "算法", "交付成果", "定制开发"],
    "acceptance": ["验收", "交付物", "试运行", "测试"],
    "dispute": ["争议", "仲裁", "诉讼", "管辖", "法院"],
    "governing-law": ["适用法律", "适用的法律", "准据法", "法律适用", "中华人民共和国法律"],
}

_UNIT_LABEL = {"工作日": "个工作日", "自然日": "日", "日": "日", "天": "天", "周": "周", "个月": "个月", "月": "个月"}
_NUM = r"([0-9]+|[一二三四五六七八九十百千零〇]+)"


# ---------------------------------------------------------------------------
# Evidence helpers
# ---------------------------------------------------------------------------


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。；;！!？?\n])", text)
    return [p.strip() for p in parts if p and p.strip()]


def _sentence_with(text: str, pattern: str | re.Pattern[str]) -> str | None:
    rx = re.compile(pattern) if isinstance(pattern, str) else pattern
    for sentence in _sentences(text):
        if rx.search(sentence):
            return sentence
    return None


# ---------------------------------------------------------------------------
# Template awareness helpers (blank amounts/ratios, unchecked boxes, blanks)
# ---------------------------------------------------------------------------

_CHECKED_MARK_RE = re.compile(r"[☑☒√✓✔■]")
_BLANK_TOKEN_RE = re.compile(r"(?:_{2,}|＿{2,}|…{2,}|\.{4,}|（\s*）|\(\s*\))")


def _has_blank_amount(text: str) -> bool:
    """Whether a sentence still contains an unfilled monetary/percentage field.

    Filled contracts keep their numbers before units (``30 日``, ``5%``, ``合同总额的 10%``),
    while official blank templates leave spaces/underscores before ``元``/``%``/``‰``/``倍``
    or after ``万分之``. Those placeholders must not be treated as a concrete promise.
    """
    if not text:
        return False
    if _BLANK_TOKEN_RE.search(text):
        return True
    if re.search(r"(?:万分之|千分之|百分之)\s*(?:的|[。；，,]|$)", text):
        return True
    if re.search(r"(?:万分之|千分之|百分之)\s+\S", text):
        return True
    for match in re.finditer(r"\s+(元|万元|亿元|%|％|‰|倍)(?![0-9A-Za-z%％])", text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        prev = text[j] if j >= 0 else ""
        if not re.match(r"[0-9０-９一二三四五六七八九十百千万亿两.．)）]", prev):
            return True
    return False


def _has_blank_formula_slot(text: str) -> bool:
    """Whether a penalty/interest formula still has a blank template slot.

    Official templates often write ``按照 的标准支付违约金`` or ``每逾期 日`` with
    only whitespace left for a missing value (no unit such as 元/% follows), so
    ``_has_blank_amount`` alone misses them and a rule could wrongly report ok.
    """
    if not text:
        return False
    if re.search(r"按照?\s+(?:的\s*)?(?:标准|比例|利率|费率|金额|方式)", text):
        return True
    if re.search(r"(?:每)?逾期\s+(?:日|天|个月|月)", text):
        return True
    return False


def _has_blank_dispute_slot(text: str) -> bool:
    """Blank ordinal / forum name left unfilled in a dispute-resolution template."""
    return bool(
        re.search(
            r"第\s*种(?:方式|解决|处理)?"
            r"|(?:向|由|在|提交|提请|选择)\s+(?:人民法院|仲裁委员会)"
            r"|提交\s+仲裁委员会",
            text,
        )
    )


def _strip_unchecked_option_lines(text: str) -> tuple[str, list[str]]:
    """Drop lines that are only unchecked ``□`` template options."""
    kept: list[str] = []
    dropped: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if "□" in stripped and not _CHECKED_MARK_RE.search(stripped):
            dropped.append(stripped)
        else:
            kept.append(line)
    return "\n".join(kept), dropped


def make_evidence(
    parsed: ParsedContract,
    clause: ClauseNode,
    quote: str,
    *,
    rule_id: str,
    role: EvidenceRole = EvidenceRole.supports,
    handle_seed: str = "",
) -> EvidenceRef:
    quote = quote.strip().replace("\n", "")
    idx = clause.text.find(quote)
    if idx < 0:
        # Fall back to whitespace-insensitive match while keeping a contiguous slice.
        compact = re.sub(r"\s+", "", clause.text)
        compact_quote = re.sub(r"\s+", "", quote)
        pos = compact.find(compact_quote)
        if pos >= 0:
            quote = clause.text[:0] + _slice_by_compact(clause.text, pos, len(compact_quote))
            idx = clause.text.find(quote)
    if idx < 0:
        raise ValueError(f"quote not found in clause {clause.id}: {quote[:30]}")
    if len(quote) < 2:
        raise ValueError("quote too short")
    start = clause.start + idx
    end = start + len(quote)
    digest_input = f"{handle_seed}|{rule_id}|{clause.id}|{quote}".encode("utf-8")
    handle = "ev_" + hashlib.sha1(digest_input).hexdigest()[:8]
    return EvidenceRef(
        handle=handle,
        clause_id=clause.id,
        role=role,
        normalized_quote=quote,
        raw_quote=quote,
        normalized_span={"start": start, "end": end},
        docling_refs=clause.docling_refs[:4],
        loc=EvidenceLocation(
            page=clause.page_start,
            bbox=clause.bbox_start,
            block_id=clause.block_ids[0] if clause.block_ids else None,
        ),
    )


def _slice_by_compact(text: str, compact_pos: int, compact_len: int) -> str:
    counter = 0
    start = 0
    end = len(text)
    seen = 0
    target_end = compact_pos + compact_len
    for i, ch in enumerate(text):
        if not ch.isspace():
            if seen == compact_pos:
                start = i
            seen += 1
            if seen == target_end:
                end = i + 1
                break
        counter += 1
    return text[start:end]


def _full_scan(rule: Rule) -> bool:
    policy = rule.coverage_policy
    return rule.risk is RiskLevel.high or bool(policy and policy.require_full_scan_for_missing)


def _gather_candidates(parsed: ParsedContract, rule: Rule) -> list[ClauseNode]:
    terms = list(dict.fromkeys(rule.search_hints.keywords + rule.search_hints.synonyms + CATEGORY_TERMS.get(rule.category, [])))
    lowered = [t.lower() for t in terms if t]
    candidates: list[ClauseNode] = []
    for clause in parsed.leaf_clauses():
        haystack = clause.text.lower()
        if any(term in haystack for term in lowered):
            candidates.append(clause)
    return candidates


def _queries_for(rule: Rule) -> list[str]:
    return list(dict.fromkeys(rule.search_hints.keywords + rule.search_hints.synonyms + CATEGORY_TERMS.get(rule.category, [])))


def _exclusion_reason(rule: Rule) -> str:
    reasons = {
        "payment-term-max-60d": "仅涉及付款安排，但未形成明确的付款期限或账期约定",
        "late-payment-interest": "未涉及买方迟延付款情形下的利息或违约金计算方式",
        "confidentiality-term": "提及保密但未约定保密义务的存续期限",
        "ip-ownership": "未形成定制开发成果归甲方所有的知识产权归属安排",
        "acceptance-standard": "未包含具体验收标准与默认验收安排",
        "dispute-resolution": "未包含明确、无冲突的争议解决机构约定",
        "governing-law": "未明确约定适用法律",
        "liability-cap-min": "未约定可量化的违约金上限或赔偿责任限额",
    }
    return reasons.get(rule.id, "不包含满足本规则的支持性约定")


def _negative_evidence(
    rule: Rule,
    parsed: ParsedContract,
    candidates: list[ClauseNode],
    *,
    full_scan: bool,
    reason_override: str | None = None,
    note: str | None = None,
) -> NegativeEvidence:
    reason = reason_override or _exclusion_reason(rule)
    excluded = [
        ExcludedCandidate(clause_id=c.id, heading=c.heading, reason=reason)
        for c in candidates
    ]
    families = list(dict.fromkeys(rule.search_hints.query_families))
    if full_scan:
        default_note = (
            f"已按 {len(families)} 个查询族对全部 {len(parsed.leaf_clauses())} 个可索引条款执行全量扫描，"
            f"命中候选 {len(candidates)} 条并逐条排除；结论仅承诺在本次覆盖范围内未发现支持性约定。"
        )
    else:
        default_note = (
            f"已按 {len(families)} 个查询族检索候选条款，命中 {len(candidates)} 条并逐条排除；"
            "结论仅承诺在本次检索覆盖范围内未发现支持性约定。"
        )
    return NegativeEvidence(
        queries=_queries_for(rule),
        query_families=families,
        excluded=excluded,
        full_scan=full_scan,
        scanned_clause_ids=[c.id for c in parsed.leaf_clauses()] if full_scan else [c.id for c in candidates],
        note=note or default_note,
    )


def _parse_number(raw: str) -> int | None:
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    return _cn_to_int(raw)


@dataclass
class Decision:
    verdict: Verdict
    claim: str
    basis: VerdictBasis = VerdictBasis.present
    clause: ClauseNode | None = None
    quote: str | None = None
    numeric: NumericObservation | None = None
    negative: NegativeEvidence | None = None
    explanation: str | None = None
    reason_code: ReasonCode | None = None
    suggestion: str | None = None
    coverage_status: CoverageStatus = CoverageStatus.sufficient


@dataclass
class HandlerResult:
    decision: Decision
    candidates: list[ClauseNode]
    extra_queries: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Rule handlers
# ---------------------------------------------------------------------------


def _check_payment_term(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    check = rule.check
    assert check.type == "numeric_bound"
    num = rf"{_NUM}(?:\s*[（(]\s*([0-9]+)\s*[）)])?\s*(?:个)?\s*(工作日|自然日|日|天|周|个月|月)"
    patterns = [
        rf"(?:收到|开具|提供|提交)[^。；;\n]{{0,24}}?(?:发票|单据|账单)[^。；;\n]{{0,18}}?{num}\s*内?",
        rf"(?:付款期限|付款周期|账期|支付期限)[^。；;\n]{{0,14}}?(?:为|不超过|是|：|:)?\s*{num}",
        rf"(?:验收合格|验收通过|交付|签收)[^。；;\n]{{0,18}}?{num}\s*内?[^。；;\n]{{0,8}}?(?:支付|付款|结清|付清)",
        rf"{num}\s*内\s*(?:支付|付款|结清|付清)",
        rf"{num}\s*内[^。；;\n]{{0,24}}?(?:支付|付款|结清|付清)",
    ]
    best: tuple[int, int, ClauseNode, str, int, str, str] | None = None
    # (priority: higher better, term days, clause, quote, raw_num, raw_unit)
    for clause in candidates:
        body = clause.body_text
        for pi, pattern in enumerate(patterns):
            for m in re.finditer(pattern, body):
                # "交付房屋，每逾期一日，应当…支付违约金" is a late-delivery penalty,
                # not a payment term. Skip penalty matches instead of reading "一日" as net 1 day.
                if re.search(r"逾期|迟延|延迟|违约金|违约", m.group(0)):
                    continue
                if pi == 4 and re.search(r"仍未支付|未按.{0,8}支付|催告|解除合同", m.group(0)):
                    # A cure period after non-payment (e.g. "催告后 28 天内仍未支付…可解除")
                    # is not the payment term itself.
                    continue
                arabic, cn_parenthetical, unit = m.group(1), m.group(2), m.group(3)
                value = int(cn_parenthetical) if cn_parenthetical else _parse_number(arabic)
                if value is None or value <= 0 or value > 3650:
                    continue
                sentence = _sentence_with(body, re.escape(m.group(0))) or m.group(0)
                x = value
                if pi == 0:
                    base_days = convert_to_base(x, _base_unit(unit))
                    priority = 10
                elif pi == 1:
                    base_days = convert_to_base(x, _base_unit(unit))
                    priority = 12
                elif pi == 2:
                    base_days = convert_to_base(x, _base_unit(unit))
                    priority = 8
                elif pi == 4:
                    base_days = convert_to_base(x, _base_unit(unit))
                    priority = 7
                else:
                    base_days = convert_to_base(x, _base_unit(unit))
                    priority = 5
                if best is None or priority > best[0] or (priority == best[0] and base_days > best[1]):
                    best = (priority, int(base_days), clause, sentence, x, unit, m.group(0))
    if best:
        _, base_days, clause, quote, raw_value, unit, _ = best
        base_unit = _base_unit(unit)
        threshold = convert_to_base(check.value, check.unit)
        satisfied = compare(float(base_days), check.op, threshold)
        numeric = NumericObservation(
            field=check.field,
            raw_value=float(raw_value),
            unit=base_unit,
            value_in_base=float(base_days),
            base_unit="day",
            operator=check.op,
            threshold=threshold,
            satisfied=satisfied,
        )
        label = _display_term(raw_value, unit)
        if satisfied:
            claim = f"约定付款期限为 {label}（折合 {base_days} 天），符合不超过 {threshold:g} 天的要求。"
            return HandlerResult(Decision(verdict=Verdict.ok, claim=claim, clause=clause, quote=quote, numeric=numeric), candidates)
        claim = f"约定付款期限为 {label}（折合 {base_days} 天），超过 {threshold:g} 天上限，存在占用企业现金流风险。"
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim=claim,
                clause=clause,
                quote=quote,
                numeric=numeric,
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(rule, parsed, candidates, full_scan=full_scan)
    verdict = Verdict.missing if rule.on_missing == "missing" else Verdict.violated
    return HandlerResult(
        Decision(
            verdict=verdict,
            basis=VerdictBasis.missing,
            claim="合同未约定明确的付款期限或账期，无法确认是否满足不超过 60 天的要求。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _base_unit(unit: str) -> str:
    return {"工作日": "day", "自然日": "day", "日": "day", "天": "day", "周": "week", "个月": "month", "月": "month"}[unit]


def _display_term(value: int, unit: str) -> str:
    return f"{value} {_UNIT_LABEL.get(unit, unit)}"


def _check_no_full_prepayment(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    violation_patterns = [
        r"(?:合同(?:签订|生效|签署)(?:后|之日起)?|签约后)[^。；\n]{0,14}?(?:支付|预付|一次性支付)[^。；\n]{0,14}?(?:全部|全额|100\s*%|100％)[^。；\n]{0,10}?(?:合同)?(?:价款|款项|货款|费用|服务费|总价)",
        r"(?:全额|100\s*%|100％|全部)[^。；\n]{0,8}?(?:预付|预付款|提前支付|先行支付)",
        r"(?:预付|先行支付|提前支付)[^。；\n]{0,12}?(?:全部|全额|100\s*%|100％)[^。；\n]{0,8}?(?:价款|款项|货款|费用)",
        r"(?:验收前|交货前|发货前|交付前)[^。；\n]{0,16}?(?:支付|付清)[^。；\n]{0,10}?(?:全部|全额|100\s*%|100％)",
        r"(?:全部|全额|100\s*%|100％)[^。；\n]{0,10}?(?:合同)?(?:价款|款项|货款|合同款)[^。；\n]{0,14}?(?:验收前|交货前|发货前|签订后)[^。；\n]{0,8}?(?:支付|付清)",
        r"款到发货|先款后货|发货前付清全部|签订后一次性支付全部",
    ]
    mitigation = re.compile(r"担保|保函|退款|退还|分期|按进度|里程碑|验收合格后|验收通过后|验收后支付|留[存置]?\s*\d+\s*%|质保金")
    for clause in candidates:
        for sentence in _sentences(clause.body_text):
            if any(re.search(p, sentence) for p in violation_patterns):
                if mitigation.search(sentence):
                    continue
                return HandlerResult(
                    Decision(
                        verdict=Verdict.violated,
                        claim="合同要求在验收前无条件支付全部价款，且未设置担保、退款或分期安排。",
                        clause=clause,
                        quote=sentence,
                        suggestion=rule.suggestion_hint,
                    ),
                    candidates,
                )
    negative = _negative_evidence(
        rule,
        parsed,
        candidates,
        full_scan=full_scan,
        reason_override="未发现在验收前无条件全额预付且缺少担保/退款/分期安排的约定",
        note=(
            f"已全量扫描 {len(parsed.leaf_clauses())} 个可索引条款，并对 {len(candidates)} 个含预付款/支付关键词的候选条款逐条排除；"
            "未发现验收前无条件全额预付的反例。"
            if full_scan
            else f"已检索 {len(candidates)} 个候选条款，未发现验收前无条件全额预付的反例。"
        ),
    )
    return HandlerResult(
        Decision(
            verdict=Verdict.ok,
            claim="未发现验收前无条件全额预付的安排；已检索预付款及支付条款并逐条排除。",
            negative=negative,
        ),
        candidates,
    )


def _check_late_payment_interest(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    blank_hit: tuple[ClauseNode, str] | None = None
    for clause in candidates:
        for sentence in _sentences(clause.body_text):
            has_delay = bool(re.search(r"(?:逾期|迟延|延迟)(?:付款|支付)|(?:未按(?:期|时)?支付)|(?:逾期)[^。；\n]{0,8}(?:付款|支付)", sentence))
            has_interest = bool(re.search(r"利息|违约金|滞纳金|万分之|LPR|利率|资金占用费", sentence))
            if not (has_delay and has_interest):
                continue
            rate_match = re.search(r"(?:日万分之[一二三四五六七八九十\d.]+|每日万分之[一二三四五六七八九十\d.]+|万分之[一二三四五六七八九十\d.]+|同期\s*LPR[^。；\n]{0,10}|年利率\s*\d+(?:\.\d+)?\s*%)", sentence)
            if rate_match is None and (_has_blank_amount(sentence) or _has_blank_formula_slot(sentence)):
                if blank_hit is None:
                    blank_hit = (clause, sentence)
                continue
            rate_text = f"（{rate_match.group(0)}）" if rate_match else ""
            return HandlerResult(
                Decision(
                    verdict=Verdict.ok,
                    claim=f"合同已约定买方迟延付款的利息或违约金计算方式{rate_text}。",
                    clause=clause,
                    quote=sentence,
                ),
                candidates,
            )
    if blank_hit is not None:
        clause, sentence = blank_hit
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim="合同提到逾期付款违约金，但利率/金额为空白模板字段，无法计算逾期成本，约定不完整。",
                clause=clause,
                quote=sentence,
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(
        rule,
        parsed,
        candidates,
        full_scan=full_scan,
        note=(
            f"已全量扫描 {len(parsed.leaf_clauses())} 个可索引条款，候选 {len(candidates)} 条，"
            "均为一般违约责任或乙方逾期交付责任，未发现针对买方迟延付款的利息/违约金计算方式。"
        ),
    )
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未约定买方迟延付款时的利息或违约金计算方式，逾期付款缺少约束。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_unilateral_termination(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    patterns = [
        r"(?:甲方|买方|需方)[^。；\n]{0,16}?(?:有权)?(?:随时|单方|单方面|无须通知|无需通知|无需理由|无理由|无需任何理由)[^。；\n]{0,14}?(?:解除|终止)(?:本合同|合同|协议)?",
        r"(?:甲方|买方|需方)[^。；\n]{0,12}?(?:有权|可以)[^。；\n]{0,6}?(?:单方|随时|无条件)(?:解除|终止)",
        r"(?:甲方|买方|需方)有权提前\s*\d+\s*(?:日|天)?\s*(?:书面)?通知[^。；\n]{0,8}?(?:解除|终止)",
    ]
    legitimate = re.compile(
        r"违约|严重违反|重大过错|不可抗力|法定解除|破产|清算|丧失履约能力"
        r"|(?:甲方|买方|需方)(?:或者|或|和|与|及)(?:乙方|卖方|供方)"
        r"|双方(?:均)?|任何一方|任一方"
        r"|乙方.*?(?:同样|同等|亦|也|均)(?:享有|有权)"
    )
    conditional_heading = re.compile(r"(?:有)?(?:下列|以下)(?:情形|情况)之一|有(?:下列|以下)(?:情形|情况)")
    conditional_cause = re.compile(
        r"违约|违反|不履行|不支付|未按|催告|重大(?:泄露|问题|事件|损失|过错)|严重(?:违反|损失)"
        r"|不合格|不符合|不可抗力|破产|清算|法定解除|丧失履约能力|无法履行|不能实现合同目的"
    )
    for clause in candidates:
        for sentence in _sentences(clause.body_text):
            if any(re.search(p, sentence) for p in patterns):
                if legitimate.search(sentence):
                    continue
                # "有下列情形之一的，甲方有权单方解除本合同：(1) 乙方违约…"
                # is a conditional remedy, not a Party-A arbitrary termination right.
                if conditional_heading.search(sentence) and conditional_cause.search(clause.body_text):
                    continue
                return HandlerResult(
                    Decision(
                        verdict=Verdict.violated,
                        claim="合同仅赋予甲方随时或无条件单方解除权，未设置对等权利、提前通知期或合理补偿。",
                        clause=clause,
                        quote=sentence,
                        suggestion=rule.suggestion_hint,
                    ),
                    candidates,
                )
    negative = _negative_evidence(
        rule,
        parsed,
        candidates,
        full_scan=full_scan,
        reason_override="解除权约定以违约、不可抗力或双方对等权利为前提，未发现甲方无理由单方解除反例",
        note=(
            f"已全量扫描 {len(parsed.leaf_clauses())} 个可索引条款，并对 {len(candidates)} 个解除/终止候选条款逐条排除；"
            "未发现仅甲方享有的无理由单方解除权。"
        ),
    )
    return HandlerResult(
        Decision(
            verdict=Verdict.ok,
            claim="未发现仅赋予甲方无理由单方解除权的条款，解除权安排基本对等。",
            negative=negative,
        ),
        candidates,
    )


def _check_liability_cap(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    check = rule.check
    assert check.type == "numeric_bound"
    patterns = [
        r"(?:违约金|赔偿|责任)(?:上限|限额|总额)?[^。；\n]{0,20}?(?:上限|限额|不超过|最高不超过|累计不超过|以)[^。；\n]{0,18}?(?:合同总额|合同总价|合同金额|总价款)?的?\s*(\d+(?:\.\d+)?)\s*[%％]",
        r"(?:违约金|赔偿金|赔偿总额|责任总额)[^。；\n]{0,12}?(?:上限|限额)?(?:为|不超过)?[^。；\n]{0,14}?(?:合同总额|合同总价|合同金额)的\s*(\d+(?:\.\d+)?)\s*[%％]",
        r"(?:违约金|赔偿|责任)(?:上限|限额)[^。；\n]{0,12}?(?:为|不超过)?[^。；\n]{0,10}?(\d+(?:\.\d+)?)\s*[%％]",
    ]
    best: tuple[int, int, ClauseNode, str, float] | None = None
    for clause in candidates:
        text = clause.body_text
        if not re.search(r"违约金|赔偿|责任上限|责任限额|赔偿限额", text):
            continue
        for pi, pattern in enumerate(patterns):
            for m in re.finditer(pattern, text):
                value = float(m.group(1))
                if value <= 0 or value > 300:
                    continue
                sentence = _sentence_with(text, re.escape(m.group(0))) or _sentence_with(text, pattern) or m.group(0)
                # Prefer clauses that explicitly mention a cap / upper limit.
                context = m.group(0)
                score = pi * -1 + (5 if re.search(r"上限|限额|不超过", context) else 0)
                score += 2 if "违约金" in context else 0
                rank = (score, int(value * 100))
                if best is None or rank > (best[0], int(best[4] * 100)):
                    best = (score, int(value * 100), clause, sentence, value)
    if best:
        _, _, clause, quote, value = best
        threshold = convert_to_base(check.value, check.unit)
        satisfied = compare(value, check.op, threshold)
        numeric = NumericObservation(
            field=check.field,
            raw_value=value,
            unit="percent",
            value_in_base=value,
            base_unit="percent",
            operator=check.op,
            threshold=threshold,
            satisfied=satisfied,
        )
        if satisfied:
            return HandlerResult(
                Decision(
                    verdict=Verdict.ok,
                    claim=f"违约金/赔偿上限为合同总额的 {value:g}%，不低于 {threshold:g}% 的最低建议比例。",
                    clause=clause,
                    quote=quote,
                    numeric=numeric,
                ),
                candidates,
            )
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim=f"违约金上限仅为合同总额的 {value:g}%，低于 {threshold:g}% 的最低建议比例，对乙方违约约束不足。",
                clause=clause,
                quote=quote,
                numeric=numeric,
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(rule, parsed, candidates, full_scan=full_scan)
    verdict = Verdict.missing if rule.on_missing == "missing" else Verdict.violated
    return HandlerResult(
        Decision(
            verdict=verdict,
            basis=VerdictBasis.missing,
            claim="未发现可量化的违约金上限或赔偿责任限额约定，无法核对责任限额是否充分。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_confidentiality(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    confidentiality_clauses = [c for c in candidates if re.search(r"保密|商业秘密|机密", c.text)]
    duration_patterns = [
        r"(?:保密期限|保密义务|保密责任)[^。；\n]{0,32}?(?:\d+\s*年|[一二三四五六七八九十]+年|永久|长期|无期限|合同终止后|协议终止后|终止或解除后|解除或终止后|存续|持续有效)",
        r"(?:终止|解除|期限届满)(?:后|之后)[^。；\n]{0,18}?(?:\d+\s*年|[一二三四五六七八九十]+年|永久|长期|继续有效)",
        r"保密期限[^。；\n]{0,12}?(?:为|自)[^。；\n]{0,24}?(?:\d+\s*年|[一二三四五六七八九十]+年|永久|长期)",
        r"(?:直至|直到)[^。；\n]{0,28}?(?:公开|披露|为公众所知|进入公有领域)",
    ]
    for clause in confidentiality_clauses:
        for sentence in _sentences(clause.body_text):
            if any(re.search(p, sentence) for p in duration_patterns) and re.search(
                r"保密|商业秘密|机密|泄露", sentence
            ):
                term = re.search(
                    r"(?:直至|直到)[^。；\n]{0,24}?(?:公开|披露|为公众所知|进入公有领域)"
                    r"|(?:终止|解除|期限届满)(?:后|之后)[^。；\n]{0,14}?(?:\d+\s*年|[一二三四五六七八九十]+年|永久|长期)"
                    r"|永久|长期|\d+\s*年",
                    sentence,
                )
                term_text = term.group(0) if term else "明确期限"
                return HandlerResult(
                    Decision(
                        verdict=Verdict.ok,
                        claim=f"保密条款已明确保密期限（{term_text}），合同终止后的商业秘密保护有据可依。",
                        clause=clause,
                        quote=sentence,
                    ),
                    candidates,
                )
    if confidentiality_clauses:
        # Prefer the clause that explicitly imposes a confidentiality obligation.
        best_clause = max(
            confidentiality_clauses,
            key=lambda c: (
                c.text.count("保密义务"),
                c.text.count("商业秘密"),
                c.text.count("保密"),
                c.text.count("保密") + c.text.count("商业秘密") + c.text.count("机密"),
            ),
        )
        quote = None
        for sentence in _sentences(best_clause.body_text):
            if re.search(r"保密|商业秘密|机密", sentence):
                quote = sentence
                break
        quote = quote or best_clause.body_text.strip().split("\n")[0][:120]
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim="保密条款未明确约定保密期限，商业秘密存续期保护存在缺口。",
                clause=best_clause,
                quote=quote,
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(
        rule,
        parsed,
        candidates,
        full_scan=full_scan,
        note=(
            f"已全量扫描 {len(parsed.leaf_clauses())} 个可索引条款，检索 {len(_queries_for(rule))} 个关键词/同义词，"
            "未发现包含保密义务或保密期限的条款。"
        ),
    )
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未约定保密义务及保密期限，商业秘密与敏感信息缺少合同保护。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_ip_ownership(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    secondary = r"(?:乙方|供方|服务方|受托方|承包方|监理人|设计人|开发方|承揽人)"
    bad_patterns = [
        rf"{secondary}[^。；\n]{{0,10}}?(?:保留|享有|拥有)[^。；\n]{{0,40}}?(?:知识产权|著作权|专利权|版权|全部权利)",
        r"(?:核心算法|底层技术|通用组件|背景技术|基础技术)[^。；\n]{0,24}?(?:全部)?(?:知识产权|著作权)?[^。；\n]{0,10}?(?:归|由)(?:乙方|供方|服务方)(?:所有|享有|保留)",
        r"(?:甲方|买方|委托方)[^。；\n]{0,14}?仅(?:获得|取得|享有)[^。；\n]{0,18}?(?:有限|普通|非独占)(?:使用)?许可",
        rf"(?:知识产权|著作权|版权)[^。；\n]{{0,14}}?(?:归|由){secondary}(?:所有|享有)",
        rf"{secondary}[^。；\n]{{0,24}}?(?:拥有|享有)[^。；\n]{{0,12}}?(?:版权|著作权|知识产权)[^。；\n]{{0,24}}?(?:甲方|委托人|买方)[^。；\n]{{0,12}}?仅(?:有权|获得|享有)?[^。；\n]{{0,10}}?使用",
    ]
    good_patterns = [
        r"(?:定制|开发|交付)成果[^。；\n]{0,24}?(?:知识产权|著作权)[^。；\n]{0,12}?(?:归|由)甲方",
        r"甲方[^。；\n]{0,18}?(?:享有|取得|拥有)[^。；\n]{0,26}?(?:定制|开发|交付)成果[^。；\n]{0,18}?(?:知识产权|著作权)",
        r"甲方(?:独立)?(?:享有|拥有|取得)[^。；\n]{0,30}?(?:全部)?知识产权",
    ]
    ip_term = re.compile(r"知识产权|著作权|版权|专利权|源代码|核心算法|交付成果|开发成果")
    ownership_signal = re.compile(
        r"(?:知识产权|著作权|版权|专利权|专利申请权|技术成果|开发成果|交付成果|研发成果|服务成果|工作成果|软件|作品)"
        r"[^。；\n]{0,16}?(?:归|由)[^。；\n]{0,14}?(?:甲方|乙方|委托人|受托方?|监理人|设计人|承包人|买卖双方|双方|各方|任何一方|对方)?[^。；\n]{0,6}?(?:所有|享有|共有|持有)"
        r"|(?:知识产权|著作权|版权|专利权|专利申请权|技术成果|开发成果|交付成果|研发成果|服务成果|工作成果|软件|作品)[^。；\n]{0,16}?属于"
        r"|(?:知识产权|著作权|版权|专利权)[^。；\n]{0,10}?(?:的)?(?:归属|权属)"
        r"|(?:甲方|乙方|委托人|受托方?|监理人|设计人|承包人|双方|任何一方|各方)[^。；\n]{0,14}?(?:享有|拥有|保留|共有|所有)[^。；\n]{0,12}?(?:知识产权|著作权|版权|专利权)"
        r"|(?:知识产权|著作权|版权|专利权)[^。；\n]{0,12}?(?:许可|转让)"
        r"|(?:许可|转让)[^。；\n]{0,12}?(?:知识产权|著作权|版权|专利权)"
    )

    def _has_substantive_ip_text(clause: ClauseNode) -> bool:
        for line in clause.text.splitlines():
            if not ip_term.search(line):
                continue
            if "□" in line and not re.search(r"归|归属|所有|享有|保留|许可|转让|版权", line):
                continue
            return True
        return False

    ip_clauses = [
        c for c in candidates
        if ip_term.search(c.text) and _has_substantive_ip_text(c)
    ]
    for clause in ip_clauses:
        body = clause.body_text
        for sentence in _sentences(body):
            if any(re.search(p, sentence) for p in bad_patterns):
                if "核心算法" in sentence or "有限使用许可" in sentence:
                    claim = "乙方保留核心算法全部知识产权，甲方仅获得有限使用许可，定制成果权属存在重大缺口。"
                else:
                    claim = "合同将开发成果的知识产权归属乙方或仅给予甲方有限许可，甲方权属保障不足。"
                return HandlerResult(
                    Decision(
                        verdict=Verdict.violated,
                        claim=claim,
                        clause=clause,
                        quote=sentence,
                        suggestion=rule.suggestion_hint,
                    ),
                    candidates,
                )
    for clause in ip_clauses:
        body = clause.body_text
        for sentence in _sentences(body):
            if any(re.search(p, sentence) for p in good_patterns):
                return HandlerResult(
                    Decision(
                        verdict=Verdict.ok,
                        claim="合同约定定制开发成果的知识产权归甲方所有，权属安排基本清晰。",
                        clause=clause,
                        quote=sentence,
                    ),
                    candidates,
                )
    ownership_clauses = [
        c
        for c in ip_clauses
        if any(ownership_signal.search(sentence) for sentence in _sentences(c.body_text))
    ]
    if ownership_clauses:
        clause = ownership_clauses[0]
        ownership_sentences = [
            sentence for sentence in _sentences(clause.body_text) if ownership_signal.search(sentence)
        ]
        preferred = [
            sentence
            for sentence in ownership_sentences
            if re.search(r"成果|作品|软件|开发|定制|设计|代码|报告", sentence)
        ]
        quote = None
        for sentence in preferred + ownership_sentences:
            if "□" in sentence and not re.search(r"归|归属|所有|享有|保留|许可|转让|版权", sentence):
                continue
            quote = sentence
            break
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim="知识产权条款未明确定制开发成果归甲方所有，权属安排存在解释空间。",
                clause=clause,
                quote=quote or clause.body_text.strip().split("\n")[0][:120],
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(rule, parsed, candidates, full_scan=full_scan)
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未约定定制开发成果的知识产权归属，甲方可能无法取得完整权利。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_acceptance(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    acceptance_clauses = [c for c in candidates if "验收" in c.text]
    bad_patterns = [
        r"验收[^。；\n]{0,18}?(?:以|由)甲方(?:单方)?(?:确认|书面确认|验收意见|认定|决定)",
        r"以甲方(?:出具|确认|验收)[^。；\n]{0,12}?为准",
        r"验收标准[^。；\n]{0,18}?(?:由|以)甲方(?:单方)?(?:确定|确认|决定)",
        r"甲方(?:单方|自行|独自)?(?:确认|认定|判断|决定)[^。；\n]{0,14}?验收",
        r"甲方有权(?:单方)?(?:认定|确认)[^。；\n]{0,10}?(?:合格|验收)",
        r"经甲方(?:单方)?(?:确认|认可|同意)后[^。；\n]{0,10}?视为验收",
    ]
    objective = re.compile(r"验收标准|技术指标|功能指标|性能指标|测试用例|测试报告|验收清单")
    deemed = re.compile(
        r"视为验收合格|视为通过验收|视为验收通过|默认验收"
        r"|逾期未(?:提出)?(?:书面)?(?:异议|答复|回复)[^。；\n]{0,16}?(?:视为|即视为)[^。；\n]{0,8}?(?:验收(?:合格|通过)?|通过验收|合格)"
    )
    for clause in acceptance_clauses:
        for sentence in _sentences(clause.body_text):
            if any(re.search(p, sentence) for p in bad_patterns):
                return HandlerResult(
                    Decision(
                        verdict=Verdict.violated,
                        claim="验收标准依赖甲方单方确认，缺少客观指标与默认验收时限，乙方回款节点存在不确定性。",
                        clause=clause,
                        quote=sentence,
                        suggestion=rule.suggestion_hint,
                    ),
                    candidates,
                )
    for clause in acceptance_clauses:
        body = clause.body_text
        if objective.search(body) and deemed.search(body):
            quote = _sentence_with(body, deemed) or _sentence_with(body, objective) or body.split("\n")[0]
            return HandlerResult(
                Decision(
                    verdict=Verdict.ok,
                    claim="验收条款包含客观验收指标，并约定了逾期未提出异议视为验收合格的默认机制。",
                    clause=clause,
                    quote=quote,
                ),
                candidates,
            )
    if acceptance_clauses:
        def _acceptance_rank(clause: ClauseNode) -> tuple[int, int, int]:
            body = clause.body_text
            substance = sum(
                1
                for kw in ("验收标准", "验收期限", "验收合格", "验收通过", "验收方式", "验收程序", "验收指标", "默认验收", "交验", "检验", "验收认可")
                if kw in body
            )
            looks_like_form_note = 1 if re.search(r"本表适用于|附件[一二三四五六七八九十\d]*|设备清单|使用说明", body[:80]) else 0
            return (substance, 0 if looks_like_form_note else 1, body.count("验收"))

        best_clause = max(acceptance_clauses, key=_acceptance_rank)
        body = best_clause.body_text
        quote = (
            _sentence_with(body, r"视为验收合格|视为通过验收|验收标准|验收期限|验收合格|验收通过|交验|检验|验收程序|验收方式|验收指标")
            or _sentence_with(body, r"验收|确认|交付物")
            or body.split("\n")[0]
        )
        if "验收" in body:
            claim = "验收标准约定不完整，未同时设置客观指标与逾期未答复视为验收合格的默认安排。"
        else:
            claim = "合同提及交付验收，但未明确验收标准、验收期限与默认验收安排。"
        return HandlerResult(
            Decision(
                verdict=Verdict.violated,
                claim=claim,
                clause=best_clause,
                quote=quote,
                suggestion=rule.suggestion_hint,
            ),
            candidates,
        )
    negative = _negative_evidence(rule, parsed, candidates, full_scan=full_scan)
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未约定验收标准、验收期限及默认验收安排，交付质量缺少可执行标准。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_dispute(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    specific_arbitration = re.compile(
        r"(?:北京|上海|广州|深圳|杭州|南京|武汉|成都|重庆|西安|天津|青岛|大连|厦门|苏州|郑州|长沙|合肥|福州|济南|昆明|贵阳|南宁|海口|太原|石家庄|沈阳|长春|哈尔滨|南昌|兰州|银川|西宁|乌鲁木齐|呼和浩特|拉萨|无锡|宁波|温州|佛山|东莞|珠海|中国国际经济贸易|深圳国际|上海国际|华南|贸仲|仲裁院|仲裁中心)[^。；\n]{0,12}?仲裁(?:委员会|院|中心)"
    )
    generic_arbitration = re.compile(r"仲裁委员会")
    court_pattern = re.compile(r"人民法院|法院管辖|向[^。；\n]{0,12}法院(?:提起诉讼|起诉)")
    conditional_court = re.compile(r"没有约定|未约定|没有订立|未订立|仲裁协议无效")
    for clause in candidates:
        raw_body = clause.body_text
        body, dropped_unchecked = _strip_unchecked_option_lines(raw_body)
        if _has_blank_dispute_slot(body):
            quote = (
                _sentence_with(body, r"第\s*种|人民法院|仲裁委员会")
                or _sentence_with(body, r"仲裁|法院|诉讼|起诉|争议")
                or body.split("\n")[0]
            )
            return HandlerResult(
                Decision(
                    verdict=Verdict.violated,
                    claim="争议解决条款的选择栏或机构名称为空白模板字段，未明确选定具体的仲裁委员会或管辖法院。",
                    clause=clause,
                    quote=quote,
                    suggestion=rule.suggestion_hint,
                ),
                candidates,
            )
        if dropped_unchecked:
            quote = _sentence_with(body, r"争议|解决方式|下述方式|协商|调解") or dropped_unchecked[0]
            return HandlerResult(
                Decision(
                    verdict=Verdict.violated,
                    claim="争议解决选项为未勾选的空白模板（□ 未选定），未明确约定仲裁机构或管辖法院。",
                    clause=clause,
                    quote=quote,
                    suggestion=rule.suggestion_hint,
                ),
                candidates,
            )
        sentences = _sentences(body)
        arbitration_choice = [s for s in sentences if "仲裁" in s and "仲裁协议" not in s]
        court_choice = [s for s in sentences if court_pattern.search(s) and not conditional_court.search(s)]
        if arbitration_choice and court_choice:
            quote = _sentence_with(body, r"仲裁|法院|诉讼|起诉") or body.split("\n")[0]
            return HandlerResult(
                Decision(
                    verdict=Verdict.violated,
                    claim="争议解决条款同时约定仲裁与诉讼，存在或裁或审冲突，可能导致仲裁条款无效。",
                    clause=clause,
                    quote=quote,
                    suggestion="建议删除诉讼管辖约定，仅保留明确具体的仲裁委员会；或统一改为约定管辖法院。",
                ),
                candidates,
            )
        if "仲裁" in body:
            for sentence in sentences:
                if "仲裁" not in sentence:
                    continue
                if "仲裁协议" in sentence and "仲裁委员会" not in sentence:
                    continue
                if generic_arbitration.search(sentence) and not specific_arbitration.search(sentence):
                    return HandlerResult(
                        Decision(
                            verdict=Verdict.violated,
                            claim="仲裁机构名称表述不完整，建议明确具体仲裁委员会。",
                            clause=clause,
                            quote=sentence,
                            suggestion=rule.suggestion_hint,
                        ),
                        candidates,
                    )
                if specific_arbitration.search(sentence) or specific_arbitration.search(body):
                    quote = sentence if specific_arbitration.search(sentence) else (_sentence_with(body, specific_arbitration) or sentence)
                    return HandlerResult(
                        Decision(
                            verdict=Verdict.ok,
                            claim="合同已约定明确具体的仲裁机构，争议解决方式清晰。",
                            clause=clause,
                            quote=quote,
                        ),
                        candidates,
                    )
        if "专用条件" in body and re.search(r"仲裁|人民法院|法院", body):
            quote = _sentence_with(body, r"人民法院|仲裁协议|专用条件") or body.split("\n")[0]
            return HandlerResult(
                Decision(
                    verdict=Verdict.violated,
                    claim="争议解决条款仅指向未填写的《专用条件》或附条件诉讼，未明确具体仲裁委员会或管辖法院。",
                    clause=clause,
                    quote=quote,
                    suggestion=rule.suggestion_hint,
                ),
                candidates,
            )
        if court_choice:
            quote = court_choice[0]
            return HandlerResult(
                Decision(
                    verdict=Verdict.ok,
                    claim="合同已约定诉讼管辖法院，争议解决路径明确。",
                    clause=clause,
                    quote=quote,
                ),
                candidates,
            )
    negative = _negative_evidence(rule, parsed, candidates, full_scan=full_scan)
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未约定争议解决方式及管辖机构，发生纠纷时管辖地存在不确定性。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


def _check_governing_law(rule: Rule, parsed: ParsedContract) -> HandlerResult:
    candidates = _gather_candidates(parsed, rule)
    full_scan = _full_scan(rule)
    for clause in candidates:
        body = clause.body_text
        for sentence in _sentences(body):
            if re.search(r"适用[^。；\n]{0,24}?(?:中华人民共和国|中国)(?:大陆)?的?法律", sentence):
                return HandlerResult(
                    Decision(
                        verdict=Verdict.ok,
                        claim="合同明确约定适用中华人民共和国法律，准据法清晰。",
                        clause=clause,
                        quote=sentence,
                    ),
                    candidates,
                )
            if re.search(r"适用[^。；\n]{0,24}?(?:香港|澳门|台湾|英国|美国|新加坡|开曼|外国)[^。；\n]{0,8}?的?法律", sentence):
                return HandlerResult(
                    Decision(
                        verdict=Verdict.violated,
                        claim="合同约定适用境外法律，可能增加甲方对合同解释与执行的不确定性。",
                        clause=clause,
                        quote=sentence,
                        suggestion=rule.suggestion_hint,
                    ),
                    candidates,
                )
    negative = _negative_evidence(
        rule,
        parsed,
        candidates,
        full_scan=full_scan,
        note=(
            f"已{'全量扫描' if full_scan else '检索'} {len(parsed.leaf_clauses()) if full_scan else len(candidates)} 个条款，"
            "未发现明确约定适用中华人民共和国法律的表述。"
        ),
    )
    return HandlerResult(
        Decision(
            verdict=Verdict.missing,
            basis=VerdictBasis.missing,
            claim="合同未明确约定适用法律，跨境或多方履约时准据法存在不确定性。",
            negative=negative,
            suggestion=rule.suggestion_hint,
        ),
        candidates,
    )


HANDLERS: dict[str, Callable[[Rule, ParsedContract], HandlerResult]] = {
    "payment-term-max-60d": _check_payment_term,
    "no-full-prepayment": _check_no_full_prepayment,
    "late-payment-interest": _check_late_payment_interest,
    "unilateral-termination": _check_unilateral_termination,
    "liability-cap-min": _check_liability_cap,
    "confidentiality-term": _check_confidentiality,
    "ip-ownership": _check_ip_ownership,
    "acceptance-standard": _check_acceptance,
    "dispute-resolution": _check_dispute,
    "governing-law": _check_governing_law,
}


# ---------------------------------------------------------------------------
# Finding assembly & review outcome
# ---------------------------------------------------------------------------


@dataclass
class RiskItem:
    id: str
    sort_order: int
    clause_label: str
    clause_no: str | None
    title: str
    category: str
    risk_level: str
    description: str
    clause_text: str
    rule_id: str
    rule_title: str
    verdict: str
    evidence: list[dict[str, Any]]
    negative: dict[str, Any] | None
    coverage: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sortOrder": self.sort_order,
            "clauseLabel": self.clause_label,
            "clauseNo": self.clause_no,
            "title": self.title,
            "category": self.category,
            "riskLevel": self.risk_level,
            "description": self.description,
            "clauseText": self.clause_text,
            "ruleId": self.rule_id,
            "ruleTitle": self.rule_title,
            "verdict": self.verdict,
            "evidence": self.evidence,
            "negativeEvidence": self.negative,
            "coverage": self.coverage,
        }


@dataclass
class SuggestionItem:
    id: str
    risk_id: str
    item_no: str
    title: str
    content: str
    detail: str
    priority: int
    adopted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "riskId": self.risk_id,
            "itemNo": self.item_no,
            "title": self.title,
            "content": self.content,
            "detail": self.detail,
            "priority": self.priority,
            "adopted": self.adopted,
        }


@dataclass
class ReviewOutcome:
    contract_id: str | None
    playbook_id: str
    playbook_sha256: str
    findings: list[Finding]
    risks: list[RiskItem]
    suggestions: list[SuggestionItem]
    risk_score: int
    risk_level: str
    counts: dict[str, int]
    types: list[dict[str, Any]]
    elapsed_ms: int
    version: str = "0.4.1"

    @property
    def findings_json(self) -> list[dict[str, Any]]:
        return [f.model_dump(mode="json", by_alias=True) for f in self.findings]


def _build_finding(
    rule: Rule,
    parsed: ParsedContract,
    result: HandlerResult,
    *,
    index: int,
    handle_seed: str,
) -> Finding:
    d = result.decision
    full_scan = _full_scan(rule)
    families = list(dict.fromkeys(rule.search_hints.query_families))
    evidence: list[EvidenceRef] = []
    if d.clause is not None and d.quote:
        evidence.append(
            make_evidence(parsed, d.clause, d.quote, rule_id=rule.id, role=EvidenceRole.supports, handle_seed=handle_seed)
        )
    coverage = CoverageSummary(
        status=d.coverage_status,
        query_families=families,
        full_scan=full_scan,
        candidate_count=len(result.candidates),
    )
    finding_id = f"fd_{hashlib.sha1(f'{handle_seed}|{rule.id}'.encode()).hexdigest()[:10]}"
    finding = Finding(
        id=finding_id,
        rule_id=rule.id,
        rule_title=rule.title,
        category=rule.category,
        check_type=rule.check.type,
        verdict=d.verdict,
        risk=rule.risk,
        claim=d.claim,
        reason_code=d.reason_code,
        explanation=d.explanation,
        basis=d.basis,
        evidence=evidence,
        negative_evidence=d.negative,
        coverage=coverage,
        numeric=d.numeric,
        created_by="model",
        suggestion=d.suggestion or (rule.suggestion_hint if d.verdict in {Verdict.violated, Verdict.missing} else None),
    )
    return validate_finding_against_rule(finding, rule)


def _clause_no(clause: ClauseNode | None) -> str | None:
    if clause is None:
        return None
    if clause.number:
        return clause.number
    m = re.search(r"第\s*([0-9.]+)\s*条", clause.text)
    return m.group(1) if m else None


def _risk_from_finding(finding: Finding, parsed: ParsedContract, index: int, contract_id: str | None) -> RiskItem:
    supports = [e for e in finding.evidence if e.role is EvidenceRole.supports]
    clause = parsed.clause(supports[0].clause_id) if supports else None
    clause_no = _clause_no(clause)
    clause_label = f"第 {clause_no} 条" if clause_no else "合同全文"
    title = (clause.title if clause and clause.title else finding.rule_title)
    category = CATEGORY_LABELS.get(finding.category, finding.category)
    rid = f"rk_{finding.id}_{index}"
    return RiskItem(
        id=rid,
        sort_order=index,
        clause_label=clause_label,
        clause_no=clause_no,
        title=title,
        category=category,
        risk_level=finding.risk.value,
        description=finding.claim,
        clause_text=clause.text if clause else "（缺失型结论，无对应条款原文）",
        rule_id=finding.rule_id,
        rule_title=finding.rule_title,
        verdict=finding.verdict.value,
        evidence=[e.model_dump(mode="json", by_alias=True) for e in supports],
        negative=finding.negative_evidence.model_dump(mode="json", by_alias=True) if finding.negative_evidence else None,
        coverage=finding.coverage.model_dump(mode="json", by_alias=True),
    )


def compute_risk_score(high: int, medium: int, low: int) -> int:
    raw = 100 - high * 6 - max(0, medium - 2) * 1.5 - low * 0.3
    if high == 0 and medium <= 1:
        raw = max(raw, 88)
    return int(max(30, min(98, round(raw))))


def overall_risk_level(high: int, medium: int) -> str:
    if high >= 1:
        return "high"
    if medium >= 2:
        return "medium"
    return "low"


@dataclass
class FindingSummary:
    risks: list[RiskItem]
    suggestions: list[SuggestionItem]
    counts: dict[str, int]
    risk_score: int
    risk_level: str
    types: list[dict[str, Any]]


def summarize_findings(
    findings: list[Finding],
    parsed: ParsedContract,
    contract_id: str | None = None,
) -> FindingSummary:
    """Derive risks, suggestions and score from finalized findings.

    Shared by the deterministic engine and the Pydantic AI agent runtime so both
    paths produce identical report/workbench structures.
    """
    risk_findings = [f for f in findings if f.verdict in {Verdict.violated, Verdict.missing}]
    priority = {RiskLevel.high: 0, RiskLevel.medium: 1, RiskLevel.low: 2}
    ordered = sorted(risk_findings, key=lambda f: (priority[f.risk], f.rule_id))
    risks: list[RiskItem] = []
    suggestions: list[SuggestionItem] = []
    for idx, finding in enumerate(ordered):
        risk = _risk_from_finding(finding, parsed, idx, contract_id)
        risks.append(risk)
        content = finding.suggestion or "建议结合交易背景复核该条款，必要时咨询专业律师。"
        suggestions.append(
            SuggestionItem(
                id=f"sg_{finding.id}_{idx}",
                risk_id=risk.id,
                item_no=f"{idx + 1:02d}",
                title=f"{risk.clause_label} · {finding.rule_title}",
                content=content,
                detail=f"{risk.description}\n\n修改建议：{content}\n\n原条款定位：{risk.clause_label} {risk.title}。",
                priority=idx + 1,
            )
        )

    counts = {"high": 0, "medium": 0, "low": 0}
    for risk in risks:
        counts[risk.risk_level] += 1
    score = compute_risk_score(counts["high"], counts["medium"], counts["low"])
    level = overall_risk_level(counts["high"], counts["medium"])

    type_counts: dict[str, int] = {}
    for risk in risks:
        type_counts[risk.category] = type_counts.get(risk.category, 0) + 1
    type_colors = ["cyan", "blue", "purple", "green", "amber"]
    types = [
        {"name": name, "count": count, "color": type_colors[i % len(type_colors)]}
        for i, (name, count) in enumerate(sorted(type_counts.items(), key=lambda kv: -kv[1]))
    ]
    return FindingSummary(
        risks=risks,
        suggestions=suggestions,
        counts=counts,
        risk_score=score,
        risk_level=level,
        types=types,
    )


def review_contract(
    parsed: ParsedContract,
    playbook: Playbook | None = None,
    *,
    handle_seed: str | None = None,
    contract_id: str | None = None,
) -> ReviewOutcome:
    """Run every playbook rule and return one validated finding per rule."""
    started = time.perf_counter()
    book = playbook or load_playbook()
    seed = handle_seed if handle_seed is not None else parsed.sha256[:12]

    findings: list[Finding] = []
    for index, rule in enumerate(book.rules):
        handler = HANDLERS.get(rule.id)
        if handler is None:
            # Unknown rule kinds are never silently skipped: close them as runtime abstentions.
            finding = Finding(
                id=f"fd_{hashlib.sha1(f'{seed}|{rule.id}'.encode()).hexdigest()[:10]}",
                rule_id=rule.id,
                rule_title=rule.title,
                category=rule.category,
                check_type=rule.check.type,
                verdict=Verdict.needs_human,
                risk=rule.risk,
                claim="当前确定性引擎尚未实现该规则，转人工复核。",
                reason_code=ReasonCode.verifier_rejected,
                explanation="no deterministic handler registered for rule",
                basis=VerdictBasis.not_applicable,
                coverage=CoverageSummary(
                    status=CoverageStatus.partial,
                    query_families=list(rule.search_hints.query_families),
                    full_scan=False,
                    candidate_count=0,
                ),
                created_by="runtime",
            )
            validate_finding_against_rule(finding, rule)
            findings.append(finding)
            continue
        result = handler(rule, parsed)
        finding = _build_finding(rule, parsed, result, index=index, handle_seed=seed)
        findings.append(finding)

    summary = summarize_findings(findings, parsed, contract_id)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return ReviewOutcome(
        contract_id=contract_id,
        playbook_id=book.id,
        playbook_sha256=book.sha256(),
        findings=findings,
        risks=summary.risks,
        suggestions=summary.suggestions,
        risk_score=summary.risk_score,
        risk_level=summary.risk_level,
        counts=summary.counts,
        types=summary.types,
        elapsed_ms=max(elapsed_ms, 1),
    )
