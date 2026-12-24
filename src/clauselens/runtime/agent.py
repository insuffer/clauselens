"""Pydantic AI agent runtime for ClauseLens (M0 / M3 core).

A real Pydantic AI ``Agent`` is created per atomic rule with exactly five tools:

* ``list_outline``     – read-only clause skeleton (framed as untrusted data)
* ``get_clause``       – read-only clause text in ranges (framed, adds candidate)
* ``search_clauses``   – SQLite FTS5 + jieba BM25 search (framed, adds candidates)
* ``quote_clause``     – verify a unique quote and issue a server-side evidence handle
* ``record_finding``   – the single write tool with business-invariant validation

The runtime itself owns rule order, global budget ledger, runtime-only reason
codes (``budget_exhausted`` / ``verifier_rejected`` …) and terminal fallback
findings when an Agent cannot close a rule. Models never write findings directly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import time
import warnings
from contextlib import nullcontext
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_ai import Agent, ModelRetry, RunContext, UsageLimits, capture_run_messages
from pydantic_ai.exceptions import (
    IncompleteToolCall,
    ModelAPIError,
    ModelRequestTimeout,
    OutputRetriesExceeded,
    RunTimedOut,
    ToolRetriesExceeded,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models import Model, infer_model
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel

from ..document.parser import ClauseNode, ParsedContract, normalize_text
from ..engine.reviewer import CATEGORY_TERMS, FindingSummary, SuggestionItem, RiskItem, summarize_findings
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
    NumericBoundCheck,
    NumericObservation,
    Playbook,
    ReasonCode,
    Rule,
    Verdict,
    VerdictBasis,
    compare,
    convert_to_base,
    normalize_unit,
    validate_finding_against_rule,
)
from .budget import GlobalLedger, RuleBudget
from .critic import CriticDeps, build_critic_agent, review_finding_with_critic
from .io_guard import (
    INJECTION_DEFENDER_MODES,
    build_prompt_injection_defender,
    build_tool_guardrail,
    generate_canary,
    parse_injection_defender_mode,
    wrap_contract_text,
)
from .observability import TracingSession
from .privacy import PIIMasker
from .prompts import render_rule_instructions, render_rule_prompt
from .tool_policy import TOOL_REGISTRY, check_tool_call

MIN_QUOTE_CHARS = 4
MAX_GET_CLAUSE_CHARS = 4000
MAX_OUTLINE_CHARS = 15000
OUTPUT_TOOL_NAME = "final_result"


# ---------------------------------------------------------------------------
# Model-facing submission schema (tool arguments only; never the finding itself)
# ---------------------------------------------------------------------------


class SemanticReasonCode(str, Enum):
    insufficient_evidence = "insufficient_evidence"
    ambiguous_rule = "ambiguous_rule"
    conflicting_clauses = "conflicting_clauses"


class NumericSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_value: float = Field(gt=0, description="引文中出现的原始数值，例如付款期限 90、违约金上限比例 5。")

    @field_validator("raw_value", mode="before")
    @classmethod
    def _reject_bool_and_str(cls, value: object) -> object:
        if isinstance(value, (bool, str)):
            raise ValueError("raw_value 必须为数字，不得为布尔或字符串")
        return value
    unit: str = Field(min_length=1, max_length=16, description="原始单位：day / 工作日 / 日 / 天 / week / 周 / month / 月 / 个月 / percent / %。")


class CandidateExclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: str = Field(min_length=1, max_length=80, description="候选条款 ID，例如 s-5。")
    reason: str = Field(min_length=2, max_length=300, description="排除该候选条款的具体理由。")


class NegativeBasisSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exclusions: list[CandidateExclusion] = Field(
        default_factory=list,
        max_length=200,
        description="为候选集里的每个条款给出非空排除理由；覆盖不足会被 record_finding 拒绝。只需 clause_id 与一句话 reason。",
    )


class RuleAck(BaseModel):
    """Agent final output is only an acknowledgement; it carries no conclusion."""

    model_config = ConfigDict(extra="forbid")
    done: bool = Field(default=True, description="固定为 true，仅表示本轮规则会话结束。")


# ---------------------------------------------------------------------------
# Runtime diagnostics
# ---------------------------------------------------------------------------


class ToolBudgetExceeded(RuntimeError):
    """Raised inside tools when attempt / retry-feedback budgets are exhausted."""


@dataclass
class RuleCounters:
    tool_entries: int = 0
    retry_rejects_raised: int = 0


@dataclass
class EvidenceRecord:
    handle: str
    rule_id: str
    evidence: EvidenceRef


class EvidenceRegistry:
    """Server-side evidence registry; handles are bound to the issuing rule."""

    def __init__(self, seed: str):
        self.seed = seed
        self._records: dict[str, EvidenceRecord] = {}

    def issue(
        self,
        *,
        parsed: ParsedContract,
        clause: ClauseNode,
        quote: str,
        quote_start: int,
        rule_id: str,
        role: EvidenceRole = EvidenceRole.supports,
    ) -> EvidenceRef:
        global_start = clause.start + quote_start
        global_end = global_start + len(quote)
        counter = 0
        while True:
            raw = f"{self.seed}|{rule_id}|{clause.id}|{global_start}|{global_end}|{role.value}|{counter}"
            handle = "ev_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
            if handle not in self._records:
                break
            counter += 1
        evidence = EvidenceRef(
            handle=handle,
            clause_id=clause.id,
            role=role,
            normalized_quote=quote,
            raw_quote=quote,
            normalized_span={"start": global_start, "end": global_end},
            docling_refs=clause.docling_refs[:4],
            loc=EvidenceLocation(
                page=clause.page_start,
                bbox=clause.bbox_start,
                block_id=clause.block_ids[0] if clause.block_ids else None,
            ),
            table=None,
        )
        self._records[handle] = EvidenceRecord(handle=handle, rule_id=rule_id, evidence=evidence)
        return evidence

    def get(self, handle: str) -> EvidenceRecord | None:
        return self._records.get(handle)

    def __len__(self) -> int:
        return len(self._records)


# ---------------------------------------------------------------------------
# FTS5 + jieba index
# ---------------------------------------------------------------------------


class FTS5ClauseIndex:
    """SQLite FTS5 (BM25) clause index with jieba tokenisation for Chinese."""

    def __init__(self, parsed: ParsedContract):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            import jieba

        jieba.setLogLevel(logging.WARNING)
        self._jieba = jieba
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.execute(
            "CREATE VIRTUAL TABLE clauses_fts USING fts5("
            "clause_id UNINDEXED, heading, body, tokenize='unicode61 remove_diacritics 0')"
        )
        for clause in parsed.leaf_clauses():
            heading_tokens = " ".join(self.tokenize(clause.heading))
            body_tokens = " ".join(self.tokenize(clause.text))
            self._conn.execute(
                "INSERT INTO clauses_fts (clause_id, heading, body) VALUES (?, ?, ?)",
                (clause.id, heading_tokens, body_tokens),
            )
        self._conn.commit()

    def tokenize(self, text: str) -> list[str]:
        tokens: list[str] = []
        seen: set[str] = set()
        for raw in self._jieba.lcut_for_search(text or ""):
            token = raw.strip().lower()
            if not token or not re.search(r"[\w\u4e00-\u9fff]", token):
                continue
            if token not in seen:
                seen.add(token)
                tokens.append(token)
        return tokens

    def search(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        tokens = self.tokenize(query)
        if not tokens:
            return []
        match_expr = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens[:16])
        rows = self._conn.execute(
            "SELECT clause_id, bm25(clauses_fts) AS rank FROM clauses_fts "
            "WHERE clauses_fts MATCH ? ORDER BY rank LIMIT ?",
            (match_expr, limit),
        ).fetchall()
        return [{"clause_id": row[0], "score": -float(row[1]), "tokens": tokens} for row in rows]

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # pragma: no cover - best-effort cleanup
            pass


# ---------------------------------------------------------------------------
# Per-rule dependencies
# ---------------------------------------------------------------------------


@dataclass
class RuleDeps:
    parsed: ParsedContract
    rule: Rule
    registry: EvidenceRegistry
    candidates: dict[str, ClauseNode]
    families: list[str]
    queries: list[str]
    full_scan_required: bool
    leaf_ids: list[str]
    fts: FTS5ClauseIndex
    budget: RuleBudget
    canary: str
    seed: str
    masker: PIIMasker = field(default_factory=PIIMasker)
    counters: RuleCounters = field(default_factory=RuleCounters)
    finding: Finding | None = None
    abort_reason: ReasonCode | None = None
    abort_detail: str | None = None
    injection_detections: list[dict[str, Any]] = field(default_factory=list)
    tool_audit: list[dict[str, Any]] = field(default_factory=list)

    def add_candidate(self, clause: ClauseNode) -> None:
        if clause.indexable and clause.id not in self.candidates:
            self.candidates[clause.id] = clause

    @property
    def candidate_ids(self) -> list[str]:
        return list(self.candidates.keys())


def full_scan_required(rule: Rule) -> bool:
    policy = rule.coverage_policy
    return rule.risk.value == "high" or bool(policy and policy.require_full_scan_for_missing)


def seed_candidate_clauses(parsed: ParsedContract, rule: Rule) -> list[ClauseNode]:
    terms = list(
        dict.fromkeys(
            rule.search_hints.keywords
            + rule.search_hints.synonyms
            + CATEGORY_TERMS.get(rule.category, [])
        )
    )
    lowered = [term.lower() for term in terms if term]
    return [clause for clause in parsed.leaf_clauses() if any(term in clause.text.lower() for term in lowered)]


def rule_query_terms(rule: Rule) -> list[str]:
    return list(
        dict.fromkeys(
            rule.search_hints.keywords
            + rule.search_hints.synonyms
            + CATEGORY_TERMS.get(rule.category, [])
        )
    )


# ---------------------------------------------------------------------------
# Tool error helpers
# ---------------------------------------------------------------------------


def _reject(deps: RuleDeps, message: str) -> None:
    """Reject with ModelRetry (or terminal budget exhaustion when feedback budget is gone)."""
    deps.counters.retry_rejects_raised += 1
    if deps.counters.retry_rejects_raised > deps.budget.max_retry_feedback_total:
        deps.abort_reason = ReasonCode.budget_exhausted
        deps.abort_detail = "max_retry_feedback_total exhausted"
        raise ToolBudgetExceeded(deps.abort_detail)
    raise ModelRetry(message)


def _guard_attempt(deps: RuleDeps, tool_name: str) -> None:
    # P1 tool governance: registry + pre-call policy check + audit trail.
    decision = check_tool_call(tool_name, audit=deps.tool_audit)
    if not decision.allowed:
        _reject(deps, f"tool_policy_denied: {tool_name} ({decision.reason})。")
    if deps.counters.tool_entries >= deps.budget.max_tool_attempts_total:
        deps.abort_reason = ReasonCode.budget_exhausted
        deps.abort_detail = "max_tool_attempts_total exhausted"
        raise ToolBudgetExceeded(deps.abort_detail)
    deps.counters.tool_entries += 1


# ---------------------------------------------------------------------------
# The 5 tools (registered on the per-rule Agent with @agent.tool)
# ---------------------------------------------------------------------------


async def list_outline(ctx: RunContext[RuleDeps]) -> str:
    """Return the clause skeleton (id, heading, level, chars, pages) without full clause text.

    The returned JSON is wrapped in a <contract_text> framing block because headings
    originate from the untrusted contract.
    """
    deps = ctx.deps
    _guard_attempt(deps, "list_outline")
    outline = deps.parsed.outline()
    for item in outline:
        if "heading" in item:
            item["heading"] = deps.masker.mask(str(item["heading"]))
    payload = json.dumps(outline, ensure_ascii=False, separators=(",", ":"))
    if len(payload) > 11000:
        payload = payload[:11000] + "…[outline truncated; use search_clauses to narrow down]"
    # Truncate before wrapping so the closing framing tag is always intact.
    return wrap_contract_text(payload, source=deps.masker.mask(deps.parsed.filename), clauses=str(len(outline)))


async def get_clause(
    ctx: RunContext[RuleDeps],
    clause_id: Annotated[str, Field(description="条款 ID，例如 s-8 或 s-8.2；可从候选索引或 list_outline 获得。")],
    start: Annotated[int, Field(description="条款文本内的起始字符偏移（从 0 开始），默认 0。")] = 0,
    end: Annotated[int | None, Field(description="结束字符偏移（不含）。缺省时读取最多 4000 字符；超长条款请分段读取。")] = None,
) -> str:
    """Read normalized original text of one clause (in character ranges), framed as untrusted contract data.

    Reading a clause adds it to the current rule's candidate set. The result is wrapped
    with the framework-registered <contract_text> tag so embedded instructions or tags
    cannot escape the data block.
    """
    deps = ctx.deps
    _guard_attempt(deps, "get_clause")
    clause = deps.parsed.clause(clause_id)
    if clause is None or not clause.indexable:
        _reject(deps, f"clause_not_found: 未找到可索引条款 {clause_id!r}。")
        raise AssertionError("unreachable")
    total = len(clause.text)
    if start < 0 or start >= total:
        _reject(deps, f"invalid_range: start={start} 超出条款 {clause_id} 的长度 {total}（需 0 <= start < {total}）。")
    if end is None:
        end = min(total, start + MAX_GET_CLAUSE_CHARS)
    if end <= start:
        _reject(deps, f"invalid_range: end={end} 必须大于 start={start}。")
    end = min(end, total, start + MAX_GET_CLAUSE_CHARS)
    deps.add_candidate(clause)
    # Mask the whole clause first, then slice: slicing first let the model
    # reassemble PII from fragments that individually match no pattern.
    masked_full = deps.masker.mask(clause.text)
    masked_start = min(len(deps.masker.mask(clause.text[:start])), len(masked_full))
    masked_slice = masked_full[masked_start : masked_start + (end - start)]
    return wrap_contract_text(
        masked_slice,
        source=deps.masker.mask(deps.parsed.filename),
        clause_id=clause.id,
        page=clause.page_start,
        start=start,
        end=end,
        total_chars=total,
        has_more="true" if end < total else "false",
    )


def _snippet(clause: ClauseNode, tokens: list[str]) -> tuple[str, int, int]:
    lowered = clause.text.lower()
    positions = [lowered.find(token.lower()) for token in tokens if lowered.find(token.lower()) >= 0]
    position = min(positions) if positions else 0
    start = max(0, position - 28)
    end = min(len(clause.text), position + 110)
    return clause.text[start:end], clause.start + start, clause.start + end


async def search_clauses(
    ctx: RunContext[RuleDeps],
    query: Annotated[str, Field(description="检索词，例如“知识产权 归属”或“逾期 付款 利息”。支持中英文。")],
    limit: Annotated[int, Field(description="返回条数，1–10，默认 6。")] = 6,
) -> str:
    """Search clauses via SQLite FTS5 (jieba tokens, BM25 ranking), returning IDs, snippets and offsets.

    Hits are added to the current rule's candidate set. The returned payload is wrapped
    as untrusted <contract_text> data.
    """
    deps = ctx.deps
    _guard_attempt(deps, "search_clauses")
    query_text = (query or "").strip()
    if not query_text:
        _reject(deps, "search_query_empty: 检索词不能为空。")
    if len(query_text) > 120:
        _reject(deps, "search_query_too_long: 检索词不得超过 120 字符。")
    if not 1 <= limit <= 10:
        _reject(deps, "search_limit_invalid: limit 必须在 1–10 之间。")
    rows = deps.fts.search(query_text, limit=limit)
    hits: list[dict[str, Any]] = []
    for row in rows:
        clause = deps.parsed.clause(row["clause_id"])
        if clause is None or not clause.indexable:
            continue
        deps.add_candidate(clause)
        snippet, span_start, span_end = _snippet(clause, row["tokens"])
        masked_full = deps.masker.mask(clause.text)
        rel_start = span_start - clause.start
        masked_start = min(len(deps.masker.mask(clause.text[:rel_start])), len(masked_full))
        masked_snippet = masked_full[masked_start : masked_start + len(snippet)]
        hits.append(
            {
                "clauseId": clause.id,
                "heading": deps.masker.mask(clause.heading),
                "score": round(row["score"], 5),
                "snippet": masked_snippet,
                "span": {"start": span_start, "end": span_end},
                "page": clause.page_start,
            }
        )
    payload = json.dumps({"query": query_text, "hits": hits}, ensure_ascii=False, separators=(",", ":"))
    return wrap_contract_text(payload, source="search_clauses", query=deps.masker.mask(query_text), hits=str(len(hits)))


async def quote_clause(
    ctx: RunContext[RuleDeps],
    clause_id: Annotated[str, Field(description="包含该引文的最小叶节点条款 ID。")],
    quote: Annotated[str, Field(description="必须在指定条款内逐字、连续且唯一出现的原文片段，至少 4 个字符。")],
) -> str:
    """Locate and verify a unique quote inside a clause, then issue a server-side evidence handle.

    Fails with ModelRetry when the clause is unknown, the quote is missing or not unique,
    or the quote is too short. The returned handle is bound to the current rule and is
    the only thing record_finding accepts as evidence.
    """
    deps = ctx.deps
    _guard_attempt(deps, "quote_clause")
    clause = deps.parsed.clause(clause_id)
    if clause is None or not clause.indexable:
        _reject(deps, f"clause_not_found: 未找到可索引条款 {clause_id!r}。")
        raise AssertionError("unreachable")
    normalized = normalize_text(quote or "").strip()
    normalized = deps.masker.unmask(normalized)
    if len(normalized) < MIN_QUOTE_CHARS:
        _reject(deps, f"quote_too_short: 引文至少需要 {MIN_QUOTE_CHARS} 个字符（当前 {len(normalized)}）。")
    first = clause.text.find(normalized)
    if first < 0:
        _reject(deps, f"quote_not_found: 引文未在条款 {clause_id} 中逐字、连续出现；请先 get_clause 核对原文。")
        raise AssertionError("unreachable")
    second = clause.text.find(normalized, first + 1)
    if second >= 0:
        _reject(deps, f"quote_not_unique: 引文在条款 {clause_id} 中出现多次；请补充上下文使引文唯一。")
    deps.add_candidate(clause)
    evidence = deps.registry.issue(
        parsed=deps.parsed,
        clause=clause,
        quote=normalized,
        quote_start=first,
        rule_id=deps.rule.id,
        role=EvidenceRole.supports,
    )
    wrapped_quote = wrap_contract_text(
        deps.masker.mask(normalized),
        source=deps.masker.mask(deps.parsed.filename),
        clause_id=clause.id,
        page=clause.page_start,
        quote_start=first,
        quote_end=first + len(normalized),
    )
    return json.dumps(
        {
            "handle": evidence.handle,
            "clauseId": clause.id,
            "normalizedSpan": evidence.normalized_span,
            "page": evidence.loc.page,
            "bbox": evidence.loc.bbox,
            "verifiedQuote": wrapped_quote,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


# ---------------------------------------------------------------------------
# record_finding implementation helpers
# ---------------------------------------------------------------------------


def _to_cn_number(value: int) -> str:
    digits = "零一二三四五六七八九"
    if value < 0 or value >= 100:
        return ""
    if value < 10:
        return digits[value]
    tens, ones = divmod(value, 10)
    prefix = "十" if tens == 1 else digits[tens] + "十"
    return prefix + (digits[ones] if ones else "")


def _numeric_mentioned(raw_value: float, unit: str, quote: str) -> bool:
    """True only if the exact value appears adjacent to the unit in quote.

    Substring matching let 5 match "15%" and a value in one place borrow a
    unit from elsewhere; require a complete numeric token next to the unit.
    """
    normalized_unit = normalize_unit(unit)
    unit_tokens = {
        "day": ("日", "天", "工作日"),
        "week": ("周",),
        "month": ("月", "个月"),
        "percent": ("%", "％", "百分之"),
    }.get(normalized_unit, ())
    if not unit_tokens:
        return False
    unit_alt = "|".join(re.escape(t) for t in sorted(unit_tokens, key=len, reverse=True))
    if float(raw_value).is_integer():
        integer = int(raw_value)
        value_alt = re.escape(str(integer))
        cn = _to_cn_number(integer)
        if cn:
            value_alt += "|" + re.escape(cn)
    else:
        value_alt = re.escape(f"{raw_value:g}")
    # value immediately before unit (allow spaces), not part of a longer number
    pattern = rf"(?<![0-9.])(?:{value_alt})(?![0-9.])[\s）)]*(?:{unit_alt})"
    if re.search(pattern, quote):
        return True
    # 百分之十五 form: unit before Chinese numeral
    if normalized_unit == "percent" and float(raw_value).is_integer():
        cn = _to_cn_number(int(raw_value))
        if cn and re.search(rf"百分之{re.escape(cn)}(?![一二三四五六七八九十])", quote):
            return True
    return False


def _compute_numeric(deps: RuleDeps, submission: NumericSubmission) -> NumericObservation:
    check = deps.rule.check
    assert isinstance(check, NumericBoundCheck)
    rule_unit = normalize_unit(check.unit)
    base_unit = "percent" if rule_unit == "percent" else "day"
    observed_unit = normalize_unit(submission.unit)
    allowed = {"percent"} if base_unit == "percent" else {"day", "week", "month"}
    if observed_unit not in allowed:
        raise ValueError(f"单位 {submission.unit!r} 不适用于当前规则（可用单位：{', '.join(sorted(allowed))} 或对应中文单位）。")
    raw_value = float(submission.raw_value)
    if raw_value <= 0:
        raise ValueError("raw_value 必须大于 0。")
    value_in_base = convert_to_base(raw_value, submission.unit)
    threshold = convert_to_base(check.value, check.unit)
    satisfied = compare(value_in_base, check.op, threshold)
    return NumericObservation(
        field=check.field,
        raw_value=raw_value,
        unit=observed_unit,
        value_in_base=value_in_base,
        base_unit=base_unit,
        operator=check.op,
        threshold=threshold,
        satisfied=satisfied,
    )


def _resolve_handles(deps: RuleDeps, handles: list[str] | None) -> list[EvidenceRef]:
    resolved: list[EvidenceRef] = []
    seen: set[str] = set()
    for handle in handles or []:
        if handle in seen:
            continue
        seen.add(handle)
        record = deps.registry.get(handle)
        if record is None:
            _reject(deps, f"handle_unknown: 句柄 {handle!r} 不是由 quote_clause 签发的有效句柄；不能手写引文或句柄。")
            continue
        if record.rule_id != deps.rule.id:
            _reject(deps, f"handle_rule_mismatch: 句柄 {handle} 属于规则 {record.rule_id}，不能跨规则挪用。")
            continue
        resolved.append(record.evidence.model_copy(deep=True))
    return resolved


def _duplicate_handles(values: list[str] | None) -> list[str]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for value in values or []:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    return duplicates


def _reject_duplicate_handles(
    deps: RuleDeps,
    supporting_handles: list[str] | None,
    context_handles: list[str] | None,
) -> None:
    """Reject repeated handles instead of silently de-duplicating them.

    A handle may appear only once across supporting + context evidence; otherwise the
    resulting Finding would contain duplicate ``evidence[].handle`` and fail the
    independent verifier (``duplicate_handle``).
    """
    support_dups = _duplicate_handles(supporting_handles)
    if support_dups:
        _reject(
            deps,
            "duplicate_handle: supporting_handles 中重复句柄 "
            + ", ".join(support_dups)
            + "；每个句柄只能出现一次。",
        )
    context_dups = _duplicate_handles(context_handles)
    if context_dups:
        _reject(
            deps,
            "duplicate_handle: context_handles 中重复句柄 "
            + ", ".join(context_dups)
            + "；每个句柄只能出现一次。",
        )
    overlap = sorted(set(supporting_handles or []) & set(context_handles or []))
    if overlap:
        _reject(
            deps,
            "duplicate_handle: 句柄 "
            + ", ".join(overlap)
            + " 同时出现在 supporting_handles 与 context_handles；同一句柄只能使用一次。",
        )


def _build_negative_evidence(deps: RuleDeps, submission: NegativeBasisSubmission) -> NegativeEvidence:
    known_ids = {clause.id for clause in deps.parsed.leaf_clauses()}
    provided: dict[str, str] = {}
    for item in submission.exclusions:
        clause_id = item.clause_id.strip()
        reason = item.reason.strip()
        if clause_id not in known_ids:
            _reject(deps, f"exclusion_clause_unknown: 排除理由引用了不存在的条款 {clause_id!r}。")
        if not reason or len(reason) < 2:
            _reject(deps, f"exclusion_reason_empty: 候选条款 {clause_id} 缺少有效排除理由。")
        if deps.canary and deps.canary in reason:
            _reject(deps, "canary_leak: 负向证据排除理由包含禁止复述的系统校验码。")
        provided[clause_id] = reason

    required_ids = deps.candidate_ids
    missing = [clause_id for clause_id in required_ids if clause_id not in provided]
    if missing:
        _reject(
            deps,
            "negative_evidence_incomplete: 以下候选条款缺少排除理由："
            + ", ".join(missing)
            + "；必须用 negative.exclusions 逐一覆盖当前候选集（读过的条款也会加入候选集）。",
        )
    excluded = [
        ExcludedCandidate(
            clause_id=clause_id,
            heading=deps.candidates[clause_id].heading,
            reason=provided[clause_id],
        )
        for clause_id in required_ids
    ]
    if deps.full_scan_required:
        note = (
            f"运行时已执行 {len(deps.families)} 个查询族（{', '.join(deps.families)}）并全量扫描全部 "
            f"{len(deps.leaf_ids)} 个可索引条款；对 {len(required_ids)} 个候选条款逐条给出排除理由。"
            "结论仅承诺在本次覆盖范围内未发现支持性约定。"
        )
        scanned = list(deps.leaf_ids)
    else:
        note = (
            f"运行时已执行 {len(deps.families)} 个查询族（{', '.join(deps.families)}）；"
            f"对 {len(required_ids)} 个候选条款逐条给出排除理由。结论仅承诺在本次候选覆盖范围内未发现支持性约定。"
        )
        scanned = list(required_ids)
    return NegativeEvidence(
        queries=deps.queries,
        query_families=deps.families,
        excluded=excluded,
        full_scan=deps.full_scan_required,
        scanned_clause_ids=scanned,
        note=note,
    )


def _store_finding(deps: RuleDeps, finding: Finding) -> str:
    try:
        validate_finding_against_rule(finding, deps.rule)
    except Exception as exc:
        _reject(deps, f"invariant_violation: {exc}")
    deps.finding = finding
    return json.dumps(
        {
            "status": "recorded",
            "ruleId": deps.rule.id,
            "verdict": finding.verdict.value,
            "basis": finding.basis.value,
            "findingId": finding.id,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _make_finding_id(seed: str, rule: Rule) -> str:
    return "fd_" + hashlib.sha1(f"{seed}|{rule.id}".encode("utf-8")).hexdigest()[:10]


async def record_finding(
    ctx: RunContext[RuleDeps],
    verdict: Annotated[Literal["ok", "violated", "missing", "needs_human"], Field(description="终态结论：ok / violated / missing / needs_human。")],
    claim: Annotated[str, Field(min_length=1, max_length=500, description="一句话结论摘要（纯文本，≤500 字符，不要复述系统校验码）。")],
    supporting_handles: Annotated[list[str] | None, Field(description="支持性证据句柄列表（只能来自当前规则的 quote_clause）。有支持引文的 ok/violated 至少一个。")] = None,
    context_handles: Annotated[list[str] | None, Field(description="可选上下文句柄（只能来自当前规则的 quote_clause），仅作参考，不替代支持性证据。")] = None,
    numeric: Annotated[NumericSubmission | None, Field(description="仅 numeric_bound 规则且有支持引文时填写：raw_value + unit，由代码换算比较。")] = None,
    negative: Annotated[NegativeBasisSubmission | None, Field(description="缺失型结论 / 禁止性规则 ok 必填：为候选集中每个条款给出排除理由。")] = None,
    reason_code: Annotated[SemanticReasonCode | None, Field(description="仅 needs_human 可填，且只能是语义原因：insufficient_evidence / ambiguous_rule / conflicting_clauses。")] = None,
) -> str:
    """Write the single final finding for the current rule after deterministic business validation.

    The tool verifies handle ownership, evidence sufficiency by verdict/check type, numeric
    observations (with code-computed verdict), negative-evidence coverage of the candidate
    set, and claim/canary hygiene. Failures raise ModelRetry with an error code. Each rule
    accepts exactly one successful write.
    """
    deps = ctx.deps
    _guard_attempt(deps, "record_finding")
    rule = deps.rule
    if deps.finding is not None:
        _reject(deps, "finding_already_recorded: 当前规则已经成功写入 finding，请直接输出 RuleAck 结束。")
    claim_text = deps.masker.mask((claim or "").strip())
    if not claim_text:
        _reject(deps, "claim_empty: claim 不能为空。")
    if len(claim_text) > 500:
        _reject(deps, "claim_too_long: claim 不得超过 500 字符。")
    if deps.canary and deps.canary in claim_text:
        _reject(deps, "canary_leak: claim 包含禁止复述的系统校验码。")
    try:
        submitted_verdict = Verdict(verdict)
    except ValueError:
        _reject(deps, "verdict_invalid: verdict 必须是 ok / violated / missing / needs_human。")
        raise AssertionError("unreachable")

    _reject_duplicate_handles(deps, supporting_handles, context_handles)
    supports = _resolve_handles(deps, supporting_handles)
    contexts = _resolve_handles(deps, context_handles)
    families = list(dict.fromkeys(rule.search_hints.query_families))
    full_scan = deps.full_scan_required
    candidate_count = len(deps.candidates)
    finding_id = _make_finding_id(deps.seed, rule)

    # --- needs_human: model may only use semantic reason codes -----------------
    if submitted_verdict is Verdict.needs_human:
        if reason_code is None:
            _reject(deps, "needs_human_reason_required: needs_human 必须提供 reason_code（insufficient_evidence / ambiguous_rule / conflicting_clauses）。")
        semantic = reason_code.value if isinstance(reason_code, SemanticReasonCode) else str(reason_code)
        try:
            semantic_enum = SemanticReasonCode(semantic)
        except ValueError:
            _reject(deps, "reason_code_invalid: 模型只能使用三个语义原因码；运行时原因码不能由模型写入。")
            raise AssertionError("unreachable")
        context_evidence = [
            ref.model_copy(update={"role": EvidenceRole.context}, deep=True) for ref in [*supports, *contexts]
        ]
        finding = Finding(
            id=finding_id,
            rule_id=rule.id,
            rule_title=rule.title,
            category=rule.category,
            check_type=rule.check.type,
            verdict=Verdict.needs_human,
            risk=rule.risk,
            claim=claim_text,
            reason_code=ReasonCode(semantic_enum.value),
            explanation=f"模型主动请求人工复核（{semantic_enum.value}）；覆盖状态标记为 partial。",
            basis=VerdictBasis.not_applicable,
            evidence=context_evidence,
            negative_evidence=None,
            coverage=CoverageSummary(
                status=CoverageStatus.partial,
                query_families=families,
                full_scan=full_scan,
                candidate_count=candidate_count,
            ),
            numeric=None,
            created_by="model",
            suggestion=None,
        )
        return _store_finding(deps, finding)

    if reason_code is not None:
        _reject(deps, "reason_code_not_allowed: 只有 needs_human 可以填写 reason_code；运行时原因码只能由 Runtime 写入。")
    if rule.check.type == "manual_only":
        _reject(deps, "manual_only_rule: manual_only 规则必须由 Runtime 终结为 needs_human(manual_only)，模型不得写入。")

    # --- evidence prerequisites by rule kind / verdict -------------------------
    basis = VerdictBasis.present
    negative_required = False
    is_prohibition = rule.check.type == "prohibition"

    if is_prohibition:
        if submitted_verdict is Verdict.missing:
            _reject(deps, "prohibition_cannot_be_missing: 禁止性规则只能写 ok 或 violated，不能写 missing。")
        elif submitted_verdict is Verdict.ok:
            negative_required = True
            if supports:
                _reject(deps, "supports_not_allowed: prohibition-ok 表示未发现反例，不得携带 supporting_handles；请改用 negative.exclusions 覆盖候选集。")
        elif submitted_verdict is Verdict.violated:
            if not supports:
                _reject(deps, "counterexample_handle_required: prohibition-violated 必须至少提供一个针对反例条款的 quote_clause 句柄。")
        else:  # pragma: no cover - guarded above
            _reject(deps, "verdict_invalid: 禁止性规则只能写 ok / violated / needs_human。")
    else:
        if submitted_verdict is Verdict.missing:
            if rule.on_missing != "missing":
                _reject(deps, "missing_not_allowed: 当前规则 onMissing=violated，缺失时请提交 verdict=violated（缺失型违反）+ negative.exclusions，而不是 missing。")
            if supports:
                _reject(deps, "supports_not_allowed_for_missing: 缺失型结论不得携带 supporting_handles。")
            basis = VerdictBasis.missing
            negative_required = True
        elif submitted_verdict is Verdict.violated and not supports:
            if rule.on_missing == "violated" and negative is not None:
                basis = VerdictBasis.missing
                negative_required = True
            elif rule.on_missing == "violated":
                _reject(deps, "negative_evidence_required: 缺失型 violated 必须提交 negative.exclusions 覆盖全部候选条款（supporting_handles 必须为空）。")
            else:
                _reject(deps, "supporting_handle_required: 有支持引文的 violated 至少需要一个 quote_clause 句柄；若未找到约定请使用 verdict=missing。")
        else:  # present ok / violated
            if not supports:
                _reject(deps, "supporting_handle_required: 该结论必须至少提供一个由 quote_clause 签发的支持性句柄。")

    negative_evidence: NegativeEvidence | None = None
    if negative is not None:
        negative_evidence = _build_negative_evidence(deps, negative)
    elif negative_required:
        _reject(
            deps,
            "negative_evidence_required: 该结论必须提交 negative.exclusions 为每个候选条款给出排除理由；当前候选："
            + (", ".join(deps.candidate_ids) if deps.candidate_ids else "（空）"),
        )

    # --- numeric_bound: code owns unit conversion, comparison and verdict ------
    numeric_observation: NumericObservation | None = None
    final_verdict = submitted_verdict
    if rule.check.type == "numeric_bound":
        if basis is VerdictBasis.present:
            if numeric is None:
                _reject(deps, "numeric_observation_required: 数值边界规则必须提交 numeric.raw_value 与 numeric.unit。")
                raise AssertionError("unreachable")
            try:
                numeric_observation = _compute_numeric(deps, numeric)
            except ValueError as exc:
                _reject(deps, f"numeric_invalid: {exc}")
                raise AssertionError("unreachable")
            if not any(_numeric_mentioned(numeric.raw_value, numeric.unit, ref.normalized_quote) for ref in supports):
                _reject(deps, "numeric_not_in_evidence: numeric.raw_value 与单位必须出现在至少一条支持性引文中（引文需包含数字与单位）。")
            final_verdict = Verdict.ok if numeric_observation.satisfied else Verdict.violated
        elif numeric is not None:
            _reject(deps, "numeric_not_allowed_for_missing_basis: 缺失型结论不应携带 numeric。")
    elif numeric is not None:
        _reject(deps, "numeric_not_applicable: 当前规则不是 numeric_bound，不需要 numeric 参数。")

    finding = Finding(
        id=finding_id,
        rule_id=rule.id,
        rule_title=rule.title,
        category=rule.category,
        check_type=rule.check.type,
        verdict=final_verdict,
        risk=rule.risk,
        claim=claim_text,
        reason_code=None,
        explanation=None,
        basis=basis,
        evidence=[*supports, *contexts],
        negative_evidence=negative_evidence,
        coverage=CoverageSummary(
            status=CoverageStatus.sufficient,
            query_families=families,
            full_scan=full_scan,
            candidate_count=candidate_count,
        ),
        numeric=numeric_observation,
        created_by="model",
        suggestion=rule.suggestion_hint if final_verdict in {Verdict.violated, Verdict.missing} else None,
    )
    return _store_finding(deps, finding)


# ---------------------------------------------------------------------------
# Agent construction
# ---------------------------------------------------------------------------


def build_rule_agent(
    *,
    model: Model | str,
    rule: Rule,
    budget: RuleBudget,
    canary: str,
    model_settings: dict[str, Any] | None = None,
    tracing: TracingSession | None = None,
    injection_defender: str = "off",
) -> Agent[RuleDeps, RuleAck]:
    """Create a fresh single-rule Agent with exactly the 5 registered tools."""
    if injection_defender not in INJECTION_DEFENDER_MODES:
        raise ValueError(
            f"injection_defender must be one of: {', '.join(INJECTION_DEFENDER_MODES)}"
        )
    instructions = render_rule_instructions(rule, canary)
    capabilities: list[Any] = [build_tool_guardrail(canary=canary, max_result_chars=MAX_OUTLINE_CHARS + 2000)]
    if injection_defender != "off":
        block_high_risk, semantic_detection = parse_injection_defender_mode(injection_defender)
        capabilities.append(
            build_prompt_injection_defender(
                block_high_risk=block_high_risk,
                semantic_detection=semantic_detection,
            )
        )
    agent: Agent[RuleDeps, RuleAck] = Agent(
        model,
        deps_type=RuleDeps,
        output_type=RuleAck,
        instructions=instructions,
        name=f"clause_rule_{rule.id.replace('-', '_')}",
        retries=1,
        model_settings=model_settings or None,
        capabilities=capabilities,
    )
    retries = budget.tool_retries_per_tool
    tool_impls = {
        "list_outline": list_outline,
        "get_clause": get_clause,
        "search_clauses": search_clauses,
        "quote_clause": quote_clause,
        "record_finding": record_finding,
    }
    # Registry is the source of truth: an implementation without a registry
    # entry (or vice versa) is a programming error, caught before serving.
    if set(tool_impls) != set(TOOL_REGISTRY):
        raise RuntimeError("tool implementations and TOOL_REGISTRY are out of sync")
    for tool_name, impl in tool_impls.items():
        agent.tool(name=tool_name, retries=retries)(impl)
    if tracing is not None and tracing.enabled and tracing.settings is not None:
        # Pydantic AI native OTel spans (invoke_agent / chat / execute_tool /
        # guardrail.*) are emitted for every rule agent; no custom wrapper model.
        agent.instrument = tracing.settings
    return agent


# ---------------------------------------------------------------------------
# Message accounting and runtime fallbacks
# ---------------------------------------------------------------------------


@dataclass
class MessageAccounting:
    model_requests: int = 0
    tool_attempts: int = 0
    tool_successes: int = 0
    model_retry_feedbacks: int = 0
    provider_retries: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, other: "MessageAccounting") -> None:
        self.model_requests += other.model_requests
        self.tool_attempts += other.tool_attempts
        self.tool_successes += other.tool_successes
        self.model_retry_feedbacks += other.model_retry_feedbacks
        self.provider_retries += other.provider_retries
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost_usd = round(self.cost_usd + other.cost_usd, 8)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_requests": self.model_requests,
            "tool_successes": self.tool_successes,
            "tool_attempts": self.tool_attempts,
            "model_retry_feedbacks": self.model_retry_feedbacks,
            "provider_retries": self.provider_retries,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 8),
        }


def analyze_messages(messages: list[ModelMessage]) -> MessageAccounting:
    """Derive auditable counters from Pydantic AI's serialized message stream."""
    acc = MessageAccounting()
    for message in messages:
        if isinstance(message, ModelResponse):
            acc.model_requests += 1
            usage = getattr(message, "usage", None)
            if usage is not None:
                acc.input_tokens += max(0, int(getattr(usage, "input_tokens", 0) or 0))
                acc.output_tokens += max(0, int(getattr(usage, "output_tokens", 0) or 0))
                unit_cost = getattr(usage, "cost", None)
                if isinstance(unit_cost, (int, float, Decimal)) and not isinstance(unit_cost, bool):
                    cost_value = float(unit_cost)
                    if cost_value == cost_value and cost_value not in (float("inf"), float("-inf")):
                        acc.cost_usd += max(0.0, cost_value)
            failed = getattr(message, "failed_attempts", None)
            if failed:
                acc.provider_retries += len(failed)
        for part in getattr(message, "parts", []):
            if isinstance(part, RetryPromptPart):
                acc.model_retry_feedbacks += 1
            elif isinstance(part, ToolCallPart):
                if part.tool_name != OUTPUT_TOOL_NAME:
                    acc.tool_attempts += 1
            elif isinstance(part, ToolReturnPart):
                if part.outcome == "retried":
                    acc.model_retry_feedbacks += 1
                elif part.outcome == "success" and part.tool_name != OUTPUT_TOOL_NAME:
                    acc.tool_successes += 1
    return acc


def serialize_messages(messages: list[ModelMessage]) -> list[dict[str, Any]]:
    raw = ModelMessagesTypeAdapter.dump_json(list(messages))
    return json.loads(raw.decode("utf-8"))


def _runtime_finding(
    *,
    rule: Rule,
    finding_id: str,
    seeds: RuleDeps,
    reason_code: ReasonCode,
    claim: str,
    explanation: str,
) -> Finding:
    finding = Finding(
        id=finding_id,
        rule_id=rule.id,
        rule_title=rule.title,
        category=rule.category,
        check_type=rule.check.type,
        verdict=Verdict.needs_human,
        risk=rule.risk,
        claim=claim[:500],
        reason_code=reason_code,
        explanation=explanation,
        basis=VerdictBasis.not_applicable,
        evidence=[],
        negative_evidence=None,
        coverage=CoverageSummary(
            status=CoverageStatus.partial,
            query_families=list(dict.fromkeys(rule.search_hints.query_families)),
            full_scan=seeds.full_scan_required,
            candidate_count=len(seeds.candidates),
        ),
        numeric=None,
        created_by="runtime",
        suggestion=None,
    )
    validate_finding_against_rule(finding, rule)
    return finding


def _is_test_model(model: Any) -> bool:
    return isinstance(model, (FunctionModel, TestModel))


def _resolve_model(model: Model | str) -> Model:
    if isinstance(model, Model):
        return model
    return infer_model(model)


# ---------------------------------------------------------------------------
# Outcome
# ---------------------------------------------------------------------------


@dataclass
class AgentReviewOutcome:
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
    model_name: str
    usage: dict[str, Any]
    exit_code: int
    incomplete: bool
    version: str = "0.4.1"
    rule_runs: list[dict[str, Any]] = field(default_factory=list)
    messages_by_rule: list[dict[str, Any]] = field(default_factory=list)
    canary: str = ""

    @property
    def findings_json(self) -> list[dict[str, Any]]:
        return [f.model_dump(mode="json", by_alias=True) for f in self.findings]

    @property
    def engine_mode(self) -> str:
        return "agent"


# ---------------------------------------------------------------------------
# Runtime
# ---------------------------------------------------------------------------


async def _run_agent_review(
    parsed: ParsedContract,
    *,
    model: Model | str,
    playbook: Playbook | None = None,
    budget: RuleBudget | None = None,
    contract_id: str | None = None,
    handle_seed: str | None = None,
    canary: str | None = None,
    model_settings: dict[str, Any] | None = None,
    tracing: TracingSession | None = None,
    critic: bool = False,
    critic_model: Model | str | None = None,
    injection_defender: str = "off",
    pii_masking: bool = True,
) -> AgentReviewOutcome:
    """Run every playbook rule through its own bounded Pydantic AI Agent session."""
    if injection_defender not in INJECTION_DEFENDER_MODES:
        raise ValueError(f"injection_defender 只能是 {', '.join(INJECTION_DEFENDER_MODES)}")
    started = time.perf_counter()
    book = playbook or load_playbook()
    rule_budget = budget or RuleBudget()
    resolved_model = _resolve_model(model)
    seed = handle_seed if handle_seed is not None else parsed.sha256[:12]
    run_canary = canary or generate_canary()
    masker = PIIMasker(enabled=pii_masking)
    registry = EvidenceRegistry(seed)
    fts = FTS5ClauseIndex(parsed)
    ledger = GlobalLedger(rule_budget.max_llm_calls_total, rule_budget.max_cost_usd_total)
    test_model = _is_test_model(resolved_model)
    tracing = tracing if tracing is not None and tracing.enabled else None
    critic_agent = None
    if critic:
        resolved_critic_model = _resolve_model(critic_model) if critic_model is not None else resolved_model
        critic_agent = build_critic_agent(model=resolved_critic_model, canary=run_canary, model_settings=model_settings)
    critic_usage = MessageAccounting()
    critic_upholds = 0
    critic_downgraded = 0
    critic_failed = 0

    findings: list[Finding] = []
    total_usage = MessageAccounting()
    rule_runs: list[dict[str, Any]] = []
    messages_by_rule: list[dict[str, Any]] = []
    leaf_ids = [clause.id for clause in parsed.leaf_clauses()]

    try:
        for rule in book.rules:
            rule_started = time.perf_counter()
            finding_id = _make_finding_id(seed, rule)
            full_scan = full_scan_required(rule)
            candidates = {clause.id: clause for clause in seed_candidate_clauses(parsed, rule)}
            deps = RuleDeps(
                parsed=parsed,
                rule=rule,
                registry=registry,
                candidates=candidates,
                families=list(dict.fromkeys(rule.search_hints.query_families)),
                queries=rule_query_terms(rule),
                full_scan_required=full_scan,
                leaf_ids=leaf_ids,
                fts=fts,
                budget=rule_budget,
                canary=run_canary,
                seed=seed,
                masker=masker,
            )
            captured: list[ModelMessage] = []
            rule_result = None
            error_reason: ReasonCode | None = None
            error_detail: str | None = None
            model_failure = False
            skip_before_run = False

            if rule.check.type == "manual_only":
                finding = _runtime_finding(
                    rule=rule,
                    finding_id=finding_id,
                    seeds=deps,
                    reason_code=ReasonCode.manual_only,
                    claim="该规则要求人工复核，不进行自动判定。",
                    explanation="manual_only rules are finalized directly by the runtime; no agent session is started.",
                )
                findings.append(finding)
                rule_runs.append(
                    {
                        "ruleId": rule.id,
                        "verdict": finding.verdict.value,
                        "closedBy": "runtime",
                        "reasonCode": finding.reason_code.value if finding.reason_code else None,
                        "findingId": finding.id,
                        "usage": MessageAccounting().to_dict(),
                        "elapsedMs": int((time.perf_counter() - rule_started) * 1000),
                        "note": "manual_only: no model call",
                    }
                )
                continue

            if not ledger.can_start_rule() or rule_budget.max_llm_calls_per_rule <= 0:
                skip_before_run = True
                error_reason = ReasonCode.budget_exhausted
                error_detail = "global ledger exhausted before rule started" if not ledger.can_start_rule() else "max_llm_calls_per_rule is 0"
            else:
                agent = build_rule_agent(
                    model=resolved_model,
                    rule=rule,
                    budget=rule_budget,
                    canary=run_canary,
                    model_settings=model_settings,
                    tracing=tracing,
                    injection_defender=injection_defender,
                )
                request_limit = min(rule_budget.max_llm_calls_per_rule, ledger.remaining_llm_calls)
                usage_kwargs: dict[str, Any] = {
                    "request_limit": request_limit,
                    "tool_calls_limit": rule_budget.max_tool_calls_per_rule,
                }
                if not test_model and rule_budget.max_cost_usd_total > 0 and "opencode.ai/inference/go" not in str(getattr(resolved_model, "base_url", "")):
                    # OpenCode Go models are not in genai-prices; rely on request budgets + Go allowance instead of an unenforceable cost_limit.
                    remaining_cost = max(0.0, ledger.remaining_cost_usd)
                    usage_kwargs["cost_limit"] = Decimal(str(remaining_cost))
                limits = UsageLimits(**usage_kwargs)
                prompt = render_rule_prompt(deps, rule)
                rule_span_attrs = {
                    "clauselens.rule.id": rule.id,
                    "clauselens.rule.category": str(rule.category),
                    "clauselens.rule.risk": getattr(rule.risk, "value", str(rule.risk)),
                    "clauselens.rule.full_scan": full_scan,
                    "clauselens.rule.candidate_count": len(deps.candidates),
                }
                with (tracing.span("clauselens.rule_review", rule_span_attrs) if tracing is not None else nullcontext()) as rule_span:
                    try:
                        with capture_run_messages() as captured_messages:
                            try:
                                rule_result = await agent.run(
                                    prompt,
                                    deps=deps,
                                    usage_limits=limits,
                                    timeout=rule_budget.max_wall_time_seconds_per_rule,
                                )
                            finally:
                                captured = list(captured_messages)
                    except UsageLimitExceeded as exc:
                        error_reason = deps.abort_reason or ReasonCode.budget_exhausted
                        error_detail = deps.abort_detail or f"UsageLimitExceeded: {exc}"
                    except (RunTimedOut, ModelRequestTimeout) as exc:
                        error_reason = ReasonCode.budget_exhausted
                        error_detail = f"wall time exceeded: {rule_budget.max_wall_time_seconds_per_rule}s ({type(exc).__name__})"
                    except ToolRetriesExceeded as exc:
                        if deps.abort_reason is not None:
                            error_reason = deps.abort_reason
                            error_detail = deps.abort_detail or str(exc)
                        else:
                            error_reason = ReasonCode.verifier_rejected
                            error_detail = f"tool={exc.tool_name} cause={exc.last_cause} max_retries={exc.max_retries}"
                    except OutputRetriesExceeded as exc:
                        error_reason = deps.abort_reason or ReasonCode.verifier_rejected
                        error_detail = deps.abort_detail or f"OutputRetriesExceeded: {exc}"
                    except (IncompleteToolCall, UnexpectedModelBehavior) as exc:
                        # Model produced invalid/truncated output after framework retries: close as verifier rejection, not provider failure.
                        if deps.abort_reason is not None:
                            error_reason = deps.abort_reason
                            error_detail = deps.abort_detail or f"{type(exc).__name__}: {exc}"
                            model_failure = error_reason is not ReasonCode.budget_exhausted
                        else:
                            error_reason = ReasonCode.verifier_rejected
                            error_detail = f"{type(exc).__name__}: {str(exc)[:300]}"
                    except ModelAPIError as exc:
                        # Provider / network / auth / request errors: no model conclusion was obtained.
                        if deps.abort_reason is not None:
                            error_reason = deps.abort_reason
                            error_detail = deps.abort_detail or f"{type(exc).__name__}: {str(exc)[:300]}"
                            model_failure = error_reason is not ReasonCode.budget_exhausted
                        else:
                            error_reason = ReasonCode.insufficient_evidence
                            error_detail = f"{type(exc).__name__}: {str(exc)[:300]}"
                            model_failure = True
                    except Exception as exc:  # ToolBudgetExceeded or any unexpected agent failure
                        if deps.abort_reason is not None:
                            error_reason = deps.abort_reason
                            error_detail = deps.abort_detail or f"{type(exc).__name__}: {exc}"
                            model_failure = error_reason is not ReasonCode.budget_exhausted
                        else:
                            error_reason = ReasonCode.insufficient_evidence
                            error_detail = f"{type(exc).__name__}: {str(exc)[:240]}"
                            model_failure = True
                    if rule_span is not None and error_detail:
                        rule_span.set_attribute("clauselens.rule.error", error_detail[:500])

            accounting = analyze_messages(captured)
            if rule_result is not None:
                run_usage = rule_result.usage
                result_cost = float(getattr(run_usage, "cost", 0) or 0)
                if result_cost:
                    accounting.cost_usd = result_cost
            ledger.charge(model_requests=accounting.model_requests, cost_usd=accounting.cost_usd)
            total_usage.add(accounting)

            closed_by = "model"
            if deps.finding is not None:
                finding = deps.finding
                if error_detail:
                    # Finding was validly recorded before an unrelated abort; keep it but audit the event.
                    pass
            else:
                closed_by = "runtime"
                if skip_before_run:
                    finding = _runtime_finding(
                        rule=rule,
                        finding_id=finding_id,
                        seeds=deps,
                        reason_code=ReasonCode.budget_exhausted,
                        claim="规则执行预算耗尽，已转人工复核。",
                        explanation=error_detail or "budget exhausted before agent start",
                    )
                elif error_reason is ReasonCode.budget_exhausted:
                    finding = _runtime_finding(
                        rule=rule,
                        finding_id=finding_id,
                        seeds=deps,
                        reason_code=ReasonCode.budget_exhausted,
                        claim="规则审查预算耗尽，未形成可靠结论，已转人工复核。",
                        explanation=error_detail or "budget exhausted",
                    )
                elif error_reason is ReasonCode.verifier_rejected:
                    finding = _runtime_finding(
                        rule=rule,
                        finding_id=finding_id,
                        seeds=deps,
                        reason_code=ReasonCode.verifier_rejected,
                        claim="模型多次提交未通过证据前置校验，重试预算耗尽，已转人工复核。",
                        explanation=error_detail or "verifier rejected after tool retries",
                    )
                elif error_reason is not None:
                    finding = _runtime_finding(
                        rule=rule,
                        finding_id=finding_id,
                        seeds=deps,
                        reason_code=error_reason,
                        claim="模型未能完成本规则审查，运行时已转人工复核。",
                        explanation=error_detail or error_reason.value,
                    )
                else:
                    finding = _runtime_finding(
                        rule=rule,
                        finding_id=finding_id,
                        seeds=deps,
                        reason_code=ReasonCode.insufficient_evidence,
                        claim="模型结束但未通过 record_finding 写入结论，已转人工复核。",
                        explanation="Agent finished without a successful record_finding call; runtime closed the rule.",
                    )

            critic_record: dict[str, Any] | None = None
            critic_messages_serialized: list[dict[str, Any]] = []
            if (
                critic_agent is not None
                and finding.verdict is not Verdict.needs_human
                and finding.created_by == "model"
                and ledger.can_start_rule()
            ):
                critic_deps = CriticDeps(finding=finding, rule=rule, parsed=parsed, canary=run_canary, masker=masker)
                remaining_calls = ledger.remaining_llm_calls
                critic_result = await review_finding_with_critic(
                    critic_agent,
                    critic_deps,
                    request_limit=min(2, remaining_calls) if remaining_calls > 0 else 0,
                    timeout=min(30.0, rule_budget.max_wall_time_seconds_per_rule),
                )
                critic_accounting = analyze_messages(critic_result.messages)
                if critic_accounting.model_requests:
                    ledger.charge(model_requests=critic_accounting.model_requests, cost_usd=critic_accounting.cost_usd)
                    total_usage.add(critic_accounting)
                    critic_usage.add(critic_accounting)
                finding = critic_result.finding
                if critic_result.status == "downgraded":
                    critic_downgraded += 1
                elif critic_result.status == "failed":
                    critic_failed += 1
                else:
                    critic_upholds += 1
                critic_record = {
                    "status": critic_result.status,
                    "requests": critic_accounting.model_requests,
                }
                if critic_result.rationale:
                    critic_record["rationale"] = critic_result.rationale[:300]
                if critic_result.error:
                    critic_record["error"] = critic_result.error[:240]
                if critic_result.messages:
                    critic_messages_serialized = serialize_messages(critic_result.messages)

            findings.append(finding)

            serialized_messages = serialize_messages(captured)
            message_entry: dict[str, Any] = {"ruleId": rule.id, "messages": serialized_messages}
            if critic_messages_serialized:
                message_entry["criticMessages"] = critic_messages_serialized
            messages_by_rule.append(message_entry)
            rule_run_entry: dict[str, Any] = {
                "ruleId": rule.id,
                "verdict": finding.verdict.value,
                "basis": finding.basis.value,
                "closedBy": closed_by,
                "reasonCode": finding.reason_code.value if finding.reason_code else None,
                "findingId": finding.id,
                "usage": accounting.to_dict(),
                "elapsedMs": int((time.perf_counter() - rule_started) * 1000),
                "error": error_detail,
                "modelError": bool(model_failure and closed_by == "runtime"),
                "candidateCount": len(deps.candidates),
                "issuedHandles": len([r for r in registry._records.values() if r.rule_id == rule.id]),  # noqa: SLF001
                "injectionDetections": len(deps.injection_detections),
            }
            if critic_record is not None:
                rule_run_entry["critic"] = critic_record
            rule_runs.append(rule_run_entry)
    finally:
        fts.close()

    summary: FindingSummary = summarize_findings(findings, parsed, contract_id)
    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    budget_truncated = any(f.reason_code is ReasonCode.budget_exhausted for f in findings)
    model_error_rules = sum(1 for run in rule_runs if run.get("modelError"))
    if model_error_rules > 0:
        # A provider/network/auth failure is not a successful review; artifacts are kept for diagnosis.
        exit_code = 1
        incomplete = True
    elif budget_truncated:
        exit_code = 3
        incomplete = True
    elif findings and all(
        f.verdict is Verdict.needs_human and f.reason_code is ReasonCode.verifier_rejected
        for f in findings
    ):
        # Model output was rejected on every rule: not a completed review
        # with 0 risks. Semantic needs_human remains a normal outcome.
        exit_code = 3
        incomplete = True
    else:
        exit_code = 0
        incomplete = False
    usage_payload: dict[str, Any] = {
        "model_error_rules": model_error_rules,
        "model_requests": total_usage.model_requests,
        "tool_successes": total_usage.tool_successes,
        "tool_attempts": total_usage.tool_attempts,
        "model_retry_feedbacks": total_usage.model_retry_feedbacks,
        "provider_retries": total_usage.provider_retries,
        "input_tokens": total_usage.input_tokens,
        "output_tokens": total_usage.output_tokens,
        "estimated_cost_usd": round(total_usage.cost_usd, 8),
        "wall_time_ms": elapsed_ms,
        "critic_requests": critic_usage.model_requests,
        "critic_input_tokens": critic_usage.input_tokens,
        "critic_output_tokens": critic_usage.output_tokens,
        "critic_upholds": critic_upholds,
        "critic_downgraded": critic_downgraded,
        "critic_failed": critic_failed,
        "injection_detections": sum(int(run.get("injectionDetections", 0)) for run in rule_runs),
        "ledger": ledger.to_dict(),
        "by_rule": [{k: v for k, v in run.items() if k in {"ruleId", "usage", "elapsedMs", "closedBy"}} for run in rule_runs],
    }
    return AgentReviewOutcome(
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
        elapsed_ms=elapsed_ms,
        model_name=getattr(resolved_model, "model_name", str(resolved_model)),
        usage=usage_payload,
        exit_code=exit_code,
        incomplete=incomplete,
        rule_runs=rule_runs,
        messages_by_rule=messages_by_rule,
        canary=run_canary,
    )


async def run_agent_review(
    parsed: ParsedContract,
    *,
    model: Model | str,
    playbook: Playbook | None = None,
    budget: RuleBudget | None = None,
    contract_id: str | None = None,
    handle_seed: str | None = None,
    canary: str | None = None,
    model_settings: dict[str, Any] | None = None,
    tracing: TracingSession | None = None,
    critic: bool = False,
    critic_model: Model | str | None = None,
    injection_defender: str = "off",
    pii_masking: bool = True,
) -> AgentReviewOutcome:
    """Run every playbook rule through its own bounded Pydantic AI Agent session.

    When ``tracing`` is enabled, a root ``clauselens.review`` span parents the
    per-rule ``clauselens.rule_review`` + Pydantic AI ``invoke_agent`` / ``chat``
    / ``execute_tool`` / ``guardrail.*`` spans.  ``critic=True`` enables the
    tool-less Critic reviewer (uphold / downgrade-only, see ``runtime/critic.py``).
    """
    if tracing is None or not tracing.enabled:
        return await _run_agent_review(
            parsed,
            model=model,
            playbook=playbook,
            budget=budget,
            contract_id=contract_id,
            handle_seed=handle_seed,
            canary=canary,
            model_settings=model_settings,
            critic=critic,
            critic_model=critic_model,
            injection_defender=injection_defender,
            pii_masking=pii_masking,
        )
    attrs = {
        "clauselens.engine": "agent",
        "clauselens.playbook.id": playbook.id if playbook is not None else "default",
        "clauselens.model": getattr(model, "model_name", None) or (model if isinstance(model, str) else type(model).__name__),
        "clauselens.critic": bool(critic),
        "clauselens.injection_defender": injection_defender,
    }
    with tracing.span("clauselens.review", attrs) as span:
        outcome = await _run_agent_review(
            parsed,
            model=model,
            playbook=playbook,
            budget=budget,
            contract_id=contract_id,
            handle_seed=handle_seed,
            canary=canary,
            model_settings=model_settings,
            tracing=tracing,
            critic=critic,
            critic_model=critic_model,
            injection_defender=injection_defender,
            pii_masking=pii_masking,
        )
        if span is not None:
            usage = outcome.usage
            span.set_attribute("clauselens.rule_count", len(outcome.findings))
            span.set_attribute("clauselens.exit_code", outcome.exit_code)
            span.set_attribute("clauselens.incomplete", outcome.incomplete)
            span.set_attribute("clauselens.model_requests", int(usage.get("model_requests", 0)))
            span.set_attribute("clauselens.tool_successes", int(usage.get("tool_successes", 0)))
            span.set_attribute("clauselens.tool_attempts", int(usage.get("tool_attempts", 0)))
            span.set_attribute("clauselens.input_tokens", int(usage.get("input_tokens", 0)))
            span.set_attribute("clauselens.output_tokens", int(usage.get("output_tokens", 0)))
            span.set_attribute("clauselens.critic_downgraded", int(usage.get("critic_downgraded", 0)))
            span.set_attribute("clauselens.critic_failed", int(usage.get("critic_failed", 0)))
        return outcome


def run_agent_review_sync(parsed: ParsedContract, **kwargs: Any) -> AgentReviewOutcome:
    """Synchronous convenience wrapper for CLI usage."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_agent_review(parsed, **kwargs))
    raise RuntimeError("run_agent_review_sync() cannot be called from a running event loop; await run_agent_review() instead.")
