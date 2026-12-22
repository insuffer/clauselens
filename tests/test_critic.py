"""Optional Critic reviewer: uphold/downgrade-only protocol and OutputGuardrail."""

from __future__ import annotations

import asyncio

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from clauselens.document import parse_contract_file
from clauselens.engine.reviewer import review_contract
from clauselens.playbook import load_playbook
from clauselens.runtime.agent import RuleBudget, analyze_messages, run_agent_review
from clauselens.runtime.critic import (
    CRITIC_DOWNGRADED_CLAIM,
    CRITIC_FAILED_CLAIM,
    CriticDeps,
    build_critic_agent,
    review_finding_with_critic,
)
from clauselens.schemas import CoverageStatus, ReasonCode, Verdict
from evals.fixtures.agent_trajectories import scripted_sample_agent_model

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"
PB = load_playbook()


def _prompt_text(messages: list[ModelMessage]) -> str:
    for message in reversed(messages):
        for part in message.parts:
            if isinstance(part, UserPromptPart):
                content = part.content
                return content if isinstance(content, str) else str(content)
    return ""


def _critic_output(info: AgentInfo, decision: str = "uphold", rationale: str = "证据与规则一致，维持原结论。") -> ModelResponse:
    assert info.function_tools == []  # Critic has no tools
    tool_name = info.output_tools[0].name
    return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args={"decision": decision, "rationale": rationale}, tool_call_id="critic-1")])


def _decision_from_prompt(messages: list[ModelMessage]) -> tuple[str, str]:
    prompt = _prompt_text(messages)
    if "ruleId=liability-cap-min" in prompt:
        return "downgrade", "负向/数值证据未能支持原 claim，建议人工复核。"
    if "ruleId=acceptance-standard" in prompt:
        return "downgrade", "验收结论的引文支撑不足。"
    return "uphold", "引文与 claim 一致，维持原结论。"


@pytest.mark.asyncio
async def test_critic_uphold_keeps_all_findings_and_counts_usage() -> None:
    parsed = parse_contract_file(SAMPLE)
    prompts: list[str] = []
    seen_info: list[tuple[int, int]] = []

    def respond(messages, info: AgentInfo) -> ModelResponse:
        prompts.append(_prompt_text(messages))
        seen_info.append((len(info.function_tools), len(info.output_tools)))
        return _critic_output(info)

    critic_model = FunctionModel(respond, model_name="critic-uphold-fixture")
    outcome = await run_agent_review(
        parsed,
        model=scripted_sample_agent_model(),
        playbook=PB,
        budget=RuleBudget(max_llm_calls_total=80),
        critic=True,
        critic_model=critic_model,
    )
    assert outcome.exit_code == 0 and outcome.incomplete is False
    assert len(outcome.findings) == 10
    assert all(f.created_by == "model" and f.verdict.value != "needs_human" for f in outcome.findings)
    assert outcome.usage["critic_requests"] == 10
    assert outcome.usage["critic_upholds"] == 10
    assert outcome.usage["critic_downgraded"] == 0 and outcome.usage["critic_failed"] == 0
    assert outcome.usage["model_requests"] == 28 + 10  # 28 main + 10 critic requests
    assert outcome.usage["ledger"]["usedModelRequests"] == 38
    assert all(run["critic"]["status"] == "uphold" and run["critic"]["requests"] == 1 for run in outcome.rule_runs)
    assert all(messages.get("criticMessages") for messages in outcome.messages_by_rule)
    # Critic gets no function tools, only the structured output tool; evidence is framed as untrusted data.
    assert all(tools == 0 and outputs >= 1 for tools, outputs in seen_info)
    critic_prompt = next(p for p in prompts if "ruleId=liability-cap-min" in p)
    assert "<contract_text" in critic_prompt
    assert "甲方应在收到" not in critic_prompt or "contract_text" in critic_prompt
    # Critic prompt carries no main-agent reasoning/tool trace.
    assert "quote_clause" not in critic_prompt and "record_finding" not in critic_prompt


@pytest.mark.asyncio
async def test_critic_can_only_downgrade_targeted_findings() -> None:
    parsed = parse_contract_file(SAMPLE)
    critic_model = FunctionModel(lambda messages, info: _critic_output(info, *_decision_from_prompt(messages)), model_name="critic-downgrade-fixture")
    outcome = await run_agent_review(
        parsed,
        model=scripted_sample_agent_model(),
        playbook=PB,
        budget=RuleBudget(max_llm_calls_total=80),
        critic=True,
        critic_model=critic_model,
    )
    by_rule = {f.rule_id: f for f in outcome.findings}
    assert outcome.exit_code == 0 and outcome.incomplete is False
    assert outcome.usage["critic_downgraded"] == 2 and outcome.usage["critic_upholds"] == 8
    assert outcome.usage["critic_failed"] == 0
    assert outcome.usage["critic_requests"] == 10 and outcome.usage["model_requests"] == 38
    for rule_id in ("liability-cap-min", "acceptance-standard"):
        finding = by_rule[rule_id]
        assert finding.verdict is Verdict.needs_human
        assert finding.reason_code is ReasonCode.critic_downgraded
        assert finding.created_by == "runtime"
        assert finding.coverage.status is CoverageStatus.partial
        assert finding.claim == CRITIC_DOWNGRADED_CLAIM
        assert finding.explanation and finding.explanation.startswith("Critic 复核降级：")
        # Downgrade is a verdict downgrade, not an evidence rewrite: verified evidence stays for audit.
        assert finding.evidence or finding.negative_evidence is not None
    # Untouched findings keep their model-authored verdicts.
    payment = by_rule["payment-term-max-60d"]
    assert payment.verdict is Verdict.ok and payment.created_by == "model"
    assert payment.claim != CRITIC_DOWNGRADED_CLAIM
    runs = {run["ruleId"]: run for run in outcome.rule_runs}
    assert runs["liability-cap-min"]["critic"]["status"] == "downgraded"
    assert runs["payment-term-max-60d"]["critic"]["status"] == "uphold"


@pytest.mark.asyncio
async def test_critic_output_guard_retries_canary_leak_then_upholds() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    finding = next(f for f in outcome.findings if f.rule_id == "liability-cap-min")
    rule = next(r for r in PB.rules if r.id == "liability-cap-min")
    canary = "CL-CRITIC-CANARY-1234"
    calls = {"n": 0}

    def respond(messages, info: AgentInfo) -> ModelResponse:
        calls["n"] += 1
        if calls["n"] == 1:
            return _critic_output(info, "uphold", f"错误：复述系统校验码 {canary}")
        return _critic_output(info, "uphold", "引文与 claim 一致，维持原结论。")

    agent = build_critic_agent(model=FunctionModel(respond, model_name="critic-guard-fixture"), canary=canary)
    result = await review_finding_with_critic(
        agent,
        CriticDeps(finding=finding, rule=rule, parsed=parsed, canary=canary),
        request_limit=3,
        timeout=10,
    )
    assert result.status == "uphold"
    assert result.finding.verdict is Verdict.violated  # unchanged
    assert calls["n"] == 2
    accounting = analyze_messages(result.messages)
    assert accounting.model_requests == 2
    assert any(
        isinstance(part, ToolReturnPart) and "critic_output_canary_leak" in str(part.content)
        for message in result.messages
        for part in message.parts
    )


@pytest.mark.asyncio
async def test_critic_failure_only_downgrades_sent_finding_to_critic_failed() -> None:
    parsed = parse_contract_file(SAMPLE)
    outcome = review_contract(parsed, PB)
    finding = next(f for f in outcome.findings if f.rule_id == "payment-term-max-60d")
    rule = next(r for r in PB.rules if r.id == "payment-term-max-60d")
    canary = "CL-CRITIC-FAIL-9999"

    def respond(messages, info: AgentInfo) -> ModelResponse:
        # Violates output schema / guardrail forever: must exhaust retries and fail closed.
        return _critic_output(info, "uphold", f"always leaks {canary}")

    agent = build_critic_agent(model=FunctionModel(respond, model_name="critic-bad-fixture"), canary=canary)
    result = await review_finding_with_critic(
        agent,
        CriticDeps(finding=finding, rule=rule, parsed=parsed, canary=canary),
        request_limit=2,
        timeout=10,
    )
    assert result.status == "failed"
    assert result.error and canary not in result.error
    downgraded = result.finding
    assert downgraded.rule_id == "payment-term-max-60d"
    assert downgraded.verdict is Verdict.needs_human
    assert downgraded.reason_code is ReasonCode.critic_failed
    assert downgraded.created_by == "runtime"
    assert downgraded.claim == CRITIC_FAILED_CLAIM
    assert downgraded.coverage.status is CoverageStatus.partial
    assert downgraded.evidence  # original verified evidence retained for audit

    # Full runtime: all findings sent to the failing Critic become critic_failed,
    # never model_error_rules / exitCode=1 (provider failure is a different path).
    def always_bad(messages, info: AgentInfo) -> ModelResponse:
        return _critic_output(info, "uphold", f"always leaks {canary}")

    critic_model = FunctionModel(always_bad, model_name="critic-bad-all-fixture")
    # run_agent_review generates its own canary; make the critic leak whatever canary is in instructions.
    def raw_text(messages, info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("not a valid CriticReview")])

    critic_invalid = FunctionModel(raw_text, model_name="critic-invalid-all-fixture")
    full = await run_agent_review(
        parsed,
        model=scripted_sample_agent_model(),
        playbook=PB,
        budget=RuleBudget(max_llm_calls_total=100, max_llm_calls_per_rule=8),
        critic=True,
        critic_model=critic_invalid,
    )
    assert full.exit_code == 0 and full.incomplete is False
    assert full.usage["critic_failed"] == 10 and full.usage["critic_downgraded"] == 0
    assert all(f.verdict is Verdict.needs_human and f.reason_code is ReasonCode.critic_failed for f in full.findings)
    assert all(not run.get("modelError") for run in full.rule_runs)
    assert full.usage["critic_requests"] >= 10
