"""Lightweight metadata extraction for uploaded contracts.

All values are best-effort hints for the review workspace. Missing metadata never
blocks a review; fields fall back to explicit placeholders.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import PurePath
from typing import Any


def _format_date(raw: str) -> str:
    nums = re.findall(r"\d+", raw)
    if len(nums) < 3:
        return raw.strip()
    y, m, d = (int(x) for x in nums[:3])
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return raw.strip()


def _to_western_amount(raw: str, unit: str | None) -> str | None:
    cleaned = raw.replace(",", "").replace("，", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if unit == "万元":
        value *= 10000
    return f"¥{value:,.0f}"


def infer_contract_type(text: str, filename: str = "") -> str:
    haystack = text[:1500] + " " + filename
    mapping = [
        (("软件开发", "技术服务", "技术开发", "软件许可"), "软件开发与技术服务"),
        (("房屋租赁", "场地租赁", "租赁合同"), "房屋租赁"),
        (("设备维护", "维保", "维护服务"), "服务采购"),
        (("市场推广", "营销", "推广合作", "渠道合作"), "市场营销"),
        (("竞业限制", "保密协议", "劳动合同"), "劳动人事"),
        (("数据处理", "个人信息", "DPA"), "数据合规"),
        (("采购合同", "供货合同", "买卖合同"), "采购合同"),
    ]
    for keywords, label in mapping:
        if any(k in haystack for k in keywords):
            return label
    return "其他合同"


def _guess_title(text: str, filename: str, title_hint: str | None) -> str:
    if title_hint and title_hint.strip():
        return title_hint.strip()[:80]
    first_lines = [ln.strip() for ln in text.splitlines()[:6] if ln.strip()]
    for line in first_lines:
        cleaned = line.strip("《》 ")
        if ("合同" in cleaned or "协议" in cleaned) and len(cleaned) <= 40:
            return cleaned
    stem = PurePath(filename).stem if filename else ""
    return stem[:60] if stem else "未命名合同"


def _guess_parties(text: str, title: str) -> tuple[str, str]:
    head = text[:2500]
    party_a = None
    party_b = None
    m = re.search(r"甲方(?:\s*[（(][^）)]{0,12}[）)])?\s*[：:]\s*([^\n，,；;（(]{2,34})", head)
    if m:
        party_a = m.group(1).strip(" ：:、")
    m = re.search(r"乙方(?:\s*[（(][^）)]{0,12}[）)])?\s*[：:]\s*([^\n，,；;（(]{2,34})", head)
    if m:
        party_b = m.group(1).strip(" ：:、")
    if not party_a:
        party_a = "星河科技有限公司"
    if not party_b:
        party_b = "合同相对方"
    return party_a, party_b


def _guess_amount(text: str) -> str:
    patterns = [
        r"(?:合同(?:总)?金额|合同总价款|合同总价|服务费总额|合同价款|总价款)[^\n。；]{0,16}?(?:人民币|RMB|[¥￥])?[ \t]*([0-9][0-9,，]*(?:\.[0-9]+)?)[ \t]*(万元|元)",
        r"(?:人民币|RMB|[¥￥])[ \t]*([0-9][0-9,，]*(?:\.[0-9]+)?)[ \t]*(万元|元)",
    ]
    for pattern in patterns:
        m = re.search(pattern, text)
        if m:
            formatted = _to_western_amount(m.group(1), m.group(2))
            if formatted:
                return formatted
    return "未约定"


def _guess_period(text: str) -> tuple[str, str, str]:
    pattern = r"(20\d{2})\s*[-年./]\s*(\d{1,2})\s*[-月./]\s*(\d{1,2})\s*日?\s*(?:起)?\s*(?:至|到|—|–|-|~)\s*(20\d{2})\s*[-年./]\s*(\d{1,2})\s*[-月./]\s*(\d{1,2})\s*日?"
    m = re.search(pattern, text)
    if m:
        start = _format_date("-".join(m.group(1, 2, 3)))
        end = _format_date("-".join(m.group(4, 5, 6)))
        return start, end, f"{start} 至 {end}"
    m2 = re.search(r"(?:合同期限|服务期限|有效期|租赁期限)[^\n。；]{0,8}?(?:为|共|系)?\s*(\d{1,3}\s*(?:个月|日|天)|[一二三四五六七八九十\d]{1,3}\s*年)", text)
    if m2:
        return "", "", m2.group(0)
    return "", "", "未约定"


def _guess_sign_date(text: str) -> str:
    m = re.search(r"(?:签署日期|签订日期|签署时间|签订时间|签约日期)[：:\s]*(20\d{2})\s*[-年./]\s*(\d{1,2})\s*[-月./]\s*(\d{1,2})", text)
    if m:
        return _format_date("-".join(m.group(1, 2, 3)))
    return "未约定"


def _guess_law(text: str) -> str:
    if re.search(r"适用[^。；\n]{0,16}?(?:中华人民共和国|中国)(?:大陆)?法律", text):
        return "中华人民共和国法律"
    m = re.search(r"适用[^。；\n]{0,16}?([^，。；\n]{2,18}?法律)", text)
    return m.group(1).strip() if m else "未约定"


def extract_contract_metadata(
    text: str,
    *,
    filename: str = "",
    title_hint: str | None = None,
    counterparty_hint: str | None = None,
    type_hint: str | None = None,
) -> dict[str, Any]:
    title = _guess_title(text, filename, title_hint)
    party_a, party_b = _guess_parties(text, title)
    counterparty = (counterparty_hint or "").strip() or (party_b if party_b != "合同相对方" else "待确认")
    contract_type = (type_hint or "").strip() or infer_contract_type(text, filename)
    start, end, period = _guess_period(text)
    sign_date = _guess_sign_date(text)
    amount = _guess_amount(text)
    law = _guess_law(text)
    non_space = len(re.sub(r"\s+", "", text))
    summary = (
        f"{party_a} 与 {counterparty} 之间的{contract_type}，"
        f"合同金额 {amount}，合同期限 {period}，适用 {law}。"
    )
    return {
        "title": title,
        "type": contract_type,
        "partyA": party_a,
        "partyB": party_b,
        "counterparty": counterparty,
        "amount": amount,
        "periodStart": start,
        "periodEnd": end,
        "period": period,
        "signDate": sign_date,
        "law": law,
        "summary": summary,
        "wordCount": non_space,
    }
