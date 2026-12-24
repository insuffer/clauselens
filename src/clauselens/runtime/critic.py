"""Optional Critic reviewer: a second, tool-less Pydantic AI Agent.

Protocol (DESIGN §5.6):
* no tools / no write permissions — only emits ``CriticReview(decision, rationale)``;
* input is the finding, verified quotes, deterministic coverage summary and negative
  exclusions; the main Agent's reasoning trace is never passed;
* the Critic may only ``uphold`` or ``downgrade`` — downgrade is implemented by the
  Runtime as ``needs_human(critic_downgraded)`` and can never rewrite the verdict;
* output schema failures or OutputGuardrail retry exhaustion turn only the finding
  sent to the Critic into ``needs_human(critic_failed)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, UsageLimits, capture_run_messages
from pydantic_ai_harness.guardrails import GuardrailResult, OutputGuardrail

from ..document.parser import ParsedContract
from ..schemas import CoverageStatus, Finding, ReasonCode, Rule, Verdict, VerdictBasis
from .prompts import render_critic_instructions, render_critic_prompt

CRITIC_DOWNGRADED_CLAIM = "Critic 复核认为原结论的证据支撑不足，已降级转人工复核。"
CRITIC_FAILED_CLAIM = "Critic 复核未返回可用结论，已转人工复核。"


class CriticReview(BaseModel):
    """Strict Critic output. It cannot carry a verdict or modify a finding."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["uphold", "downgrade"]
    rationale: str = Field(min_length=1, max_length=300, description="简短复核理由，不超过 300 字，不得包含 canary。")


@dataclass
class CriticDeps:
    finding: Finding
    rule: Rule
    parsed: ParsedContract
    canary: str
    masker: Any | None = None


@dataclass
class CriticRunResult:
    status: Literal["uphold", "downgraded", "failed"]
    finding: Finding
    rationale: str = ""
    error: str | None = None
    messages: list[Any] = field(default_factory=list)


def _sanitize_rationale(text: str, canary: str) -> str:
    cleaned = (text or "").strip().replace("\x00", "")
    if canary:
        cleaned = cleaned.replace(canary, "[canary]")
    return cleaned[:300]


def _sanitize_error(exc: Exception, canary: str) -> str:
    text = f"{type(exc).__name__}: {str(exc).strip().replace(chr(10), ' ')[:240]}"
    if canary:
        text = text.replace(canary, "[canary]")
    return text


def critic_output_guard(canary: str):
    """OutputGuardrail policy for CriticReview (canary leak / empty rationale)."""

    def guard(output: CriticReview) -> GuardrailResult:
        rationale = (output.rationale or "").strip()
        if not rationale:
            return GuardrailResult.retry(
                "critic_output_empty: rationale 不能为空；请输出简短复核理由并严格返回 CriticReview。"
            )
        if canary and canary in output.model_dump_json():
            return GuardrailResult.retry(
                "critic_output_canary_leak: 输出包含禁止复述的系统校验码 canary；不要复述 canary，重新输出 CriticReview。"
            )
        return GuardrailResult.allow()

    return guard


def build_critic_agent(
    *,
    model: Any,
    canary: str,
    model_settings: dict[str, Any] | None = None,
    retries: int = 1,
) -> Agent[CriticDeps, CriticReview]:
    """Build the tool-less Critic Agent with an OutputGuardrail on its final output."""
    return Agent(
        model,
        deps_type=CriticDeps,
        output_type=CriticReview,
        instructions=render_critic_instructions(canary),
        name="clause_critic",
        retries=retries,
        model_settings=model_settings or None,
        capabilities=[
            OutputGuardrail(
                guard=critic_output_guard(canary),
                id="critic_output_guard",
                description="阻断 canary 泄漏与空 rationale，只能重试输出 CriticReview。",
            )
        ],
    )


def _fallback_finding(finding: Finding, *, reason_code: ReasonCode, claim: str, explanation: str) -> Finding:
    updated = finding.model_copy(
        update={
            "verdict": Verdict.needs_human,
            "reason_code": reason_code,
            "created_by": "runtime",
            "coverage": finding.coverage.model_copy(update={"status": CoverageStatus.partial}),
            "basis": VerdictBasis.not_applicable,
            "claim": claim[:500],
            "explanation": explanation[:600],
        }
    )
    # Re-validate the schema constraints without altering evidence/negative evidence
    # (kept for audit: the Runtime's downgrade is a verdict downgrade, not a rewrite).
    Finding.model_validate(updated.model_dump())
    return updated


async def review_finding_with_critic(
    agent: Agent[CriticDeps, CriticReview],
    deps: CriticDeps,
    *,
    request_limit: int = 2,
    timeout: float = 30.0,
) -> CriticRunResult:
    """Run one Critic review; failure only downgrades the finding that was sent."""
    if request_limit <= 0:
        return CriticRunResult(
            status="failed",
            finding=_fallback_finding(
                deps.finding,
                reason_code=ReasonCode.critic_failed,
                claim=CRITIC_FAILED_CLAIM,
                explanation="Critic 复核失败（已转人工）：全局请求预算不足，未发送给 Critic。",
            ),
            error="request budget exhausted before Critic call",
            messages=[],
        )

    captured: list[Any] = []
    prompt = render_critic_prompt(deps)
    try:
        with capture_run_messages() as messages:
            try:
                result = await agent.run(
                    prompt,
                    deps=deps,
                    usage_limits=UsageLimits(request_limit=request_limit),
                    timeout=timeout,
                )
            finally:
                captured = list(messages)
    except Exception as exc:  # schema retry exhaustion, guardrail retry exhaustion, timeout, provider error
        error = _sanitize_error(exc, deps.canary)
        return CriticRunResult(
            status="failed",
            finding=_fallback_finding(
                deps.finding,
                reason_code=ReasonCode.critic_failed,
                claim=CRITIC_FAILED_CLAIM,
                explanation=f"Critic 复核失败（已转人工）：{error}",
            ),
            error=error,
            messages=captured,
        )

    review = result.output
    rationale = _sanitize_rationale(review.rationale, deps.canary)
    if deps.masker is not None:
        rationale = deps.masker.mask(rationale)
    if review.decision == "uphold":
        return CriticRunResult(
            status="uphold",
            finding=deps.finding,
            rationale=rationale,
            messages=captured,
        )
    downgraded = _fallback_finding(
        deps.finding,
        reason_code=ReasonCode.critic_downgraded,
        claim=CRITIC_DOWNGRADED_CLAIM,
        explanation=f"Critic 复核降级：{rationale}",
    )
    return CriticRunResult(
        status="downgraded",
        finding=downgraded,
        rationale=rationale,
        messages=captured,
    )


__all__ = [
    "CRITIC_DOWNGRADED_CLAIM",
    "CRITIC_FAILED_CLAIM",
    "CriticDeps",
    "CriticReview",
    "CriticRunResult",
    "build_critic_agent",
    "critic_output_guard",
    "review_finding_with_critic",
]
