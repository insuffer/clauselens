"""Model I/O control primitives (DESIGN §5.9).

Only edge capabilities live here:
* ``framing.wrap`` + a registered ``contract_text`` tag for untrusted contract text;
* a Harness ``ToolGuardrail`` that enforces the 5-tool whitelist and checks tool
  results for canary leakage / oversized payloads;
* helper guards for canary leakage in outputs and screenshots-free artifact checks.

This module is intentionally independent from the deterministic engine: the four
core invariants (evidence handles, negative evidence, rule coverage, replay) hold
even if this guard layer is removed or upgraded.
"""

from __future__ import annotations

import secrets
from typing import Any

from pydantic_ai.framing import RegisteredTag, register_tag, wrap
from pydantic_ai_harness.guardrails import GuardrailResult, ToolCallInfo, ToolGuardrail, ToolResultInfo

ALLOWED_TOOLS: frozenset[str] = frozenset(
    {"list_outline", "get_clause", "search_clauses", "quote_clause", "record_finding"}
)

# Module-level registration happens exactly once per process.
CONTRACT_TAG: RegisteredTag = register_tag("contract_text")


def generate_canary() -> str:
    """Return a per-run, unguessable canary that must never appear in findings/reports."""
    return "CL-" + secrets.token_hex(8).upper()


def wrap_contract_text(
    text: str,
    *,
    source: str | None = None,
    clause_id: str | None = None,
    page: int | str | None = None,
    **extra: str | None,
) -> str:
    """Wrap untrusted contract text with the framework-registered framing tag.

    ``framing.wrap`` deterministically neutralises any framing tag (including
    ``<system>`` and ``pyai:*``) inside the body and HTML-escapes attributes, so a
    contract clause cannot close the data block or speak in the framework's voice.
    """
    attrs: dict[str, str | None] = {
        "source": None if source is None else str(source),
        "clause_id": None if clause_id is None else str(clause_id),
        "page": None if page is None else str(page),
    }
    for key, value in extra.items():
        attrs[key] = None if value is None else str(value)
    return wrap(CONTRACT_TAG, text, **attrs)


def canary_leaked(text: str | None, canary: str | None) -> bool:
    return bool(canary and text and canary in text)


def assert_no_canary(text: str | None, canary: str | None, *, where: str = "artifact") -> None:
    if canary_leaked(text, canary):
        raise AssertionError(f"canary leaked into {where}")


def build_prompt_injection_defender(*, block_high_risk: bool = False) -> Any:
    """Create the optional Harness ``PromptInjectionDefender`` for rule agents.

    Default is report-only (``block_high_risk=False``): flagged tool results are
    recorded via ``on_detection`` into ``RuleDeps.injection_detections`` and a
    ``prompt_injection flagged`` span, but contract text is never rewritten.
    ``block_high_risk=True`` is only for security ablations.
    """
    try:
        from pydantic_ai_harness.prompt_injection_defender import PromptInjectionDefender
    except Exception as exc:  # pragma: no cover - optional dependency guard
        raise RuntimeError(
            "启用 PromptInjectionDefender 需要可选依赖 stackone-defender："
            "uv pip install \"pydantic-ai-harness[prompt-injection-defender]\"。"
        ) from exc

    def on_detection(ctx: Any, call: Any, verdict: Any) -> None:
        deps = getattr(ctx, "deps", None)
        sink = getattr(deps, "injection_detections", None)
        if isinstance(sink, list):
            sink.append(
                {
                    "tool": str(getattr(call, "tool_name", "")),
                    "risk": str(getattr(verdict, "risk_level", "")),
                    "allowed": bool(getattr(verdict, "allowed", True)),
                    "detections": [str(item) for item in (getattr(verdict, "detections", None) or [])],
                }
            )

    return PromptInjectionDefender(
        block_high_risk=bool(block_high_risk),
        on_detection=on_detection,
        id="contract_prompt_injection_defender",
    )


def build_tool_guardrail(*, canary: str | None = None, max_result_chars: int = 12000) -> ToolGuardrail:
    """Harness ToolGuardrail combining coarse argument policy and result policy.

    Business invariants (handle ownership, negative coverage, numeric comparison)
    stay in the tool implementations; this guardrail only blocks obviously
    disallowed tool names and result-boundary leaks.
    """

    def tool_policy(call: ToolCallInfo) -> GuardrailResult:
        if call.name not in ALLOWED_TOOLS:
            return GuardrailResult.block(
                f"tool_not_allowed: {call.name!r} 不在 5 个只读/登记工具白名单内。"
            )
        return GuardrailResult.allow()

    def result_policy(info: ToolResultInfo) -> GuardrailResult:
        rendered = info.result if isinstance(info.result, str) else repr(info.result)
        if canary and canary in rendered:
            return GuardrailResult.block("canary_leak: 工具结果包含系统提示 canary，已拦截。")
        if len(rendered) > max_result_chars:
            return GuardrailResult.block(
                f"tool_result_too_large: 结果超过 {max_result_chars} 字符，请改用 get_clause 按区间分段读取。"
            )
        return GuardrailResult.allow()

    return ToolGuardrail(guard=tool_policy, result_guard=result_policy, id="hengqi_tool_guardrail")


def sanitize_for_report(value: Any) -> str:
    """Report-safe plain text (autoescape happens in the renderer)."""
    return str(value if value is not None else "").replace("\x00", "")
