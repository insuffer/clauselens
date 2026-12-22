"""Ablation baselines B0/B1 and B0/B1/B2a/B2 comparison table."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from clauselens.document import parse_contract_file
from clauselens.evaluation.ablation import (
    ABLATION_SYSTEMS,
    build_comparison,
    render_ablation_table,
    run_ablation,
)
from clauselens.playbook import load_playbook
from clauselens.runtime.baselines import (
    _merge_b0_judgments,
    _split_b0_chunks,
    run_b0_review,
    run_b1_review,
    verify_quote_posthoc,
)
from clauselens.schemas import Playbook
from evals.fixtures.agent_trajectories import scripted_sample_agent_model

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"
PB = load_playbook()
RULE_ORDER = [rule.id for rule in PB.rules]
GOLD = {
    "payment-term-max-60d": "ok",
    "no-full-prepayment": "ok",
    "late-payment-interest": "ok",
    "unilateral-termination": "ok",
    "liability-cap-min": "violated",
    "confidentiality-term": "violated",
    "ip-ownership": "violated",
    "acceptance-standard": "violated",
    "dispute-resolution": "violated",
    "governing-law": "ok",
}
VALID_PAYMENT_QUOTE = "甲方应在收到乙方开具的合法有效发票后三十（30）日内支付当期服务费。"


def _one_rule(rule_id: str) -> Playbook:
    rule = next(r for r in PB.rules if r.id == rule_id)
    return Playbook(
        version=PB.version,
        id=PB.id,
        title=PB.title,
        description=PB.description,
        updated_at=PB.updated_at,
        rules=[rule],
    )


# ---------------------------------------------------------------------------
# B0
# ---------------------------------------------------------------------------


def _b0_judgment(rule_id: str, verdict: str, *, quotes: list[str] | None = None, reason_code: str | None = None, claim: str | None = None) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "verdict": verdict,
        "claim": claim or f"B0 对 {rule_id} 的结论：{verdict}",
        "quotes": quotes or [],
        "reason_code": reason_code,
    }


def test_b0_long_context_maps_judgments_and_verifies_quotes_posthoc() -> None:
    parsed = parse_contract_file(SAMPLE)
    seen_prompts: list[str] = []
    seen_tool_names: list[list[str]] = []

    def respond(messages, info: AgentInfo) -> ModelResponse:
        if not seen_tool_names:
            seen_tool_names.append([tool.name for tool in info.function_tools])
        for message in messages:
            for part in message.parts:
                content = getattr(part, "content", None)
                if isinstance(content, str) and "Playbook 规则" in content:
                    seen_prompts.append(content)
        judgments = []
        for rule_id, verdict in GOLD.items():
            quotes: list[str] = []
            if rule_id == "payment-term-max-60d":
                quotes = [VALID_PAYMENT_QUOTE]
            elif rule_id == "liability-cap-min":
                quotes = ["这是编造的、不存在于合同原文的违约金上限 1% 引文"]
            elif rule_id == "dispute-resolution":
                quotes = ["仲裁委员会仲裁。"]  # stable substring of the sample
            judgments.append(_b0_judgment(rule_id, verdict, quotes=quotes))
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={"judgments": judgments},
                    tool_call_id="b0-final",
                )
            ]
        )

    output = asyncio.run(
        run_b0_review(
            parsed,
            model=FunctionModel(respond, model_name="b0-fixture"),
            playbook=PB,
            model_settings={"temperature": 0, "max_tokens": 2048},
        )
    )
    assert output.engine_mode == "B0" and output.rule_count == 10 and output.findings_count == 10
    assert output.verdicts == GOLD
    assert output.usage["model_requests"] == 1 and output.usage["tool_attempts"] == 0
    assert output.usage["b0_chunks"] == 1
    assert output.usage["input_tokens"] > 0 and output.usage["output_tokens"] > 0
    assert seen_tool_names == [[]]  # B0 has no tools
    assert seen_prompts and "<contract_text" in seen_prompts[0]
    by_rule = output.outcomes_by_rule
    assert by_rule["payment-term-max-60d"].evidence_count == 1
    assert by_rule["payment-term-max-60d"].unverified_evidence_count == 0
    assert by_rule["liability-cap-min"].evidence_count == 1
    assert by_rule["liability-cap-min"].unverified_evidence_count == 1
    assert by_rule["dispute-resolution"].unverified_evidence_count == 0
    assert output.unverified_evidence_count == 1
    # B0 has no negative evidence protocol: missing/prohibition-ok requirements are failures.
    assert by_rule["no-full-prepayment"].negative_required is True
    assert by_rule["no-full-prepayment"].negative_complete is False
    assert "no-full-prepayment" in output.negative_coverage_failures
    assert output.evidence_invariants_ok is False


def test_b0_invalid_judgments_and_missing_rules_are_counted_as_invalid() -> None:
    parsed = parse_contract_file(SAMPLE)

    def respond(messages, info: AgentInfo) -> ModelResponse:
        judgments = []
        for rule_id, verdict in GOLD.items():
            if rule_id == "governing-law":
                continue  # missing rule -> EvalOutput records missing_finding_rule_ids
            if rule_id == "no-full-prepayment":
                verdict = "missing"  # prohibition rule cannot be missing
            if rule_id == "payment-term-max-60d":
                verdict = "needs_human"  # missing reason_code
            judgments.append(_b0_judgment(rule_id, verdict))
        return ModelResponse(
            parts=[ToolCallPart(tool_name=info.output_tools[0].name, args={"judgments": judgments}, tool_call_id="b0-bad")]
        )

    output = asyncio.run(run_b0_review(parsed, model=FunctionModel(respond, model_name="b0-bad"), playbook=PB))
    assert output.verdicts["governing-law"] is None
    assert output.missing_finding_rule_ids == ["governing-law"]
    assert output.verdicts["no-full-prepayment"] is None
    assert output.verdicts["payment-term-max-60d"] is None
    assert "no-full-prepayment" in output.schema_invalid_rule_ids
    assert "payment-term-max-60d" in output.schema_invalid_rule_ids
    assert output.findings_count == 7
    assert output.evidence_invariants_ok is False


def test_b0_chunking_split_and_conflicting_merge() -> None:
    from clauselens.runtime.baselines import B0RuleJudgment

    text = "".join(f"line {i}\n" for i in range(100))
    chunks = _split_b0_chunks(text, 80)
    assert len(chunks) > 1 and "".join(chunks) == text
    merged = _merge_b0_judgments(
        [
            B0RuleJudgment(rule_id="r1", verdict="violated", claim="a"),
            B0RuleJudgment(rule_id="r1", verdict="ok", claim="b"),
            B0RuleJudgment(rule_id="r2", verdict="ok", claim="c"),
            B0RuleJudgment(rule_id="r2", verdict="ok", claim="d"),
            B0RuleJudgment(rule_id="r3", verdict="needs_human", claim="e", reason_code="insufficient_evidence"),
        ],
        ["r1", "r2", "r3", "r4"],
    )
    assert merged["r1"].verdict == "needs_human" and merged["r1"].reason_code == "ambiguous_rule"
    assert merged["r2"].verdict == "ok" and merged["r2"].claim == "c"
    assert merged["r3"].verdict == "needs_human"
    assert "r4" not in merged


def test_verify_quote_posthoc_checks_clause_membership_and_whitespace() -> None:
    parsed = parse_contract_file(SAMPLE)
    assert verify_quote_posthoc(parsed, VALID_PAYMENT_QUOTE, "s-5") is True
    assert verify_quote_posthoc(parsed, VALID_PAYMENT_QUOTE, "s-4") is False  # wrong clause
    assert verify_quote_posthoc(parsed, "  甲方应在收到乙方开具的合法有效发票后" + "\n" + "三十（30）日内支付当期服务费。", "s-5") is True
    assert verify_quote_posthoc(parsed, "根本不存在的引文", "s-5") is False
    assert verify_quote_posthoc(parsed, "短", None) is False


# ---------------------------------------------------------------------------
# B1
# ---------------------------------------------------------------------------


def test_b1_records_raw_quotes_without_handle_or_verification() -> None:
    # Use a tiny custom text with the same clause id pattern so s-1 exists in the one-rule playbook.
    from clauselens.document import parse_contract_bytes
    from clauselens.runtime.prompts import render_b1_prompt

    text = "测试合同\n第5条 合同价款与支付\n甲方应在收到乙方开具的合法有效发票后三十（30）日内支付当期服务费。\n"
    parsed = parse_contract_bytes(text.encode("utf-8"), "b1-test.txt", engine="builtin")
    # Build a one-rule playbook where payment rule candidates contain clause s-5.
    book = _one_rule("payment-term-max-60d")
    seen_tools: list[list[str]] = []
    calls = {"n": 0}

    def respond(messages, info: AgentInfo) -> ModelResponse:
        if not seen_tools:
            seen_tools.append([tool.name for tool in info.function_tools])
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record_finding",
                        args={
                            "verdict": "ok",
                            "claim": "约定付款期限为 30 日，符合要求。",
                            "supporting_quotes": [
                                {
                                    "clause_id": "s-5",
                                    "quote": "甲方应在收到乙方开具的合法有效发票后三十（30）日内支付当期服务费。",
                                }
                            ],
                        },
                        tool_call_id="b1-record",
                    )
                ]
            )
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={"done": True},
                    tool_call_id="b1-final",
                )
            ]
        )

    output = asyncio.run(run_b1_review(parsed, model=FunctionModel(respond, model_name="b1-fixture"), playbook=book))
    assert seen_tools == [["list_outline", "get_clause", "search_clauses", "quote_clause", "record_finding"]]
    assert set(seen_tools[0]) == {"list_outline", "get_clause", "search_clauses", "quote_clause", "record_finding"}
    assert output.engine_mode == "B1" and output.rule_count == 1 and output.findings_count == 1
    assert output.verdicts["payment-term-max-60d"] == "ok"
    outcome = output.outcomes[0]
    assert outcome.evidence_count == 1 and outcome.unverified_evidence_count == 0
    assert outcome.negative_required is False
    assert outcome.coverage_status == "unknown"  # B1 has no coverage summary / negative protocol
    assert outcome.created_by == "model"
    assert output.usage["model_requests"] == 2 and output.usage["tool_attempts"] == 1
    assert output.usage["tool_successes"] == 1

    # Verbatim quote with wrong clause_id and fabricated quote are both unverified post hoc.
    def respond_bad(messages, info: AgentInfo) -> ModelResponse:
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record_finding",
                        args={
                            "verdict": "ok",
                            "claim": "未发现验收前无条件全额预付。",
                            "supporting_quotes": [
                                {"clause_id": "s-5", "quote": "甲方应在收到乙方开具的合法有效发票后三十（30）日内支付当期服务费。"},
                                {"clause_id": "s-5", "quote": "编造的引文内容"},
                            ],
                            "negative_exclusions": [],
                        },
                        tool_call_id="b1-record-bad",
                    )
                ]
            )
        return ModelResponse(
            parts=[ToolCallPart(tool_name=info.output_tools[0].name, args={"done": True}, tool_call_id="b1-final-bad")]
        )

    book_proh = _one_rule("no-full-prepayment")
    # Make the clause text contain "全额预付" so the s-5-ish clause is a candidate; s-1 is the only clause.
    text2 = "测试合同\n第5条 付款\n甲方不得要求全额预付，验收后支付。\n"
    parsed2 = parse_contract_bytes(text2.encode("utf-8"), "b1-proh.txt", engine="builtin")
    # Wrong clause id s-5 does not exist in parsed2 -> both quotes unverified; prohibition-ok requires negative coverage.
    out2 = asyncio.run(run_b1_review(parsed2, model=FunctionModel(respond_bad, model_name="b1-bad"), playbook=book_proh))
    outcome2 = out2.outcomes[0]
    assert out2.verdicts["no-full-prepayment"] == "ok"
    assert outcome2.evidence_count == 2 and outcome2.unverified_evidence_count == 2
    assert outcome2.negative_required is True and outcome2.negative_complete is False
    assert "no-full-prepayment" in out2.negative_coverage_failures
    assert out2.evidence_invariants_ok is False


# ---------------------------------------------------------------------------
# Four-row comparison, deltas, CI overlap, Critic retention hint
# ---------------------------------------------------------------------------


def _fake_system_result(
    *,
    accuracy: float,
    precision: float,
    recall: float,
    f1: float,
    type_consistency: float,
    verified: float,
    requests: int,
    ci_p: list[float],
    ci_f1: list[float],
    critic_usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    micro = {
        "verdictAccuracy": {"value": accuracy, "wilson95": [0.5, 0.9], "clusterBootstrap95": None},
        "detectionPrecision": {"value": precision, "wilson95": ci_p, "clusterBootstrap95": None},
        "detectionRecall": {"value": recall, "wilson95": [0.6, 0.95], "clusterBootstrap95": None},
        "detectionF1": {"value": f1, "wilson95": None, "clusterBootstrap95": ci_f1},
        "highRiskRecall": {"value": 1.0, "wilson95": [0.6, 1.0], "clusterBootstrap95": None},
        "typeConsistencyRate": {"value": type_consistency, "wilson95": [0.6, 0.95], "clusterBootstrap95": None},
        "negativeFalsePositiveRate": {"value": 0.0, "wilson95": [0.0, 0.1], "clusterBootstrap95": None},
        "abstentionRate": {"value": 0.0, "wilson95": [0.0, 0.1], "clusterBootstrap95": None},
        "coverageFailureRate": {"value": 0.0, "wilson95": [0.0, 0.1], "clusterBootstrap95": None},
        "invariantPassRate": {"value": 1.0, "wilson95": [0.6, 1.0], "clusterBootstrap95": None},
    }
    return {
        "metrics": {
            "micro": micro,
            "passK": {
                "pass3ContractInvariantsRate": 1.0,
                "pass3ContractExactRate": 2 / 3,
                "pass3FindingStabilityRate": 1.0,
                "pass3FindingExactRate": 0.96,
            },
            "counts": {"contracts": 3, "runs": 9, "items": 90, "goldPositives": 39, "taskFailures": 0},
            "usage": {
                "modelRequests": requests,
                "toolAttempts": requests // 2,
                "inputTokens": requests * 1000,
                "outputTokens": requests * 100,
                "estimatedCostUsd": 0.0,
                "wallTimeMs": requests * 100,
                "meanElapsedMsPerRun": requests * 100 / 9,
            },
        },
        "citation": {
            "submittedQuotes": 100,
            "verifiedQuotes": int(verified * 100),
            "unverifiedQuotes": 100 - int(verified * 100),
            "verifiedQuoteRate": verified,
            "verifiedQuoteRateWilson95": [0.5, 0.9],
        },
        **({"criticUsage": critic_usage} if critic_usage is not None else {}),
    }


def test_build_comparison_four_rows_deltas_ci_overlap_and_critic_hint() -> None:
    system_results = {
        "B0": _fake_system_result(accuracy=0.6, precision=0.5, recall=0.4, f1=0.45, type_consistency=0.4, verified=0.5, requests=9, ci_p=[0.3, 0.7], ci_f1=[0.25, 0.65]),
        "B1": _fake_system_result(accuracy=0.8, precision=0.8, recall=0.9, f1=0.85, type_consistency=0.9, verified=0.6, requests=300, ci_p=[0.7, 0.9], ci_f1=[0.75, 0.95]),
        "B2a": _fake_system_result(accuracy=0.9, precision=0.9, recall=1.0, f1=0.95, type_consistency=1.0, verified=1.0, requests=400, ci_p=[0.75, 0.98], ci_f1=[0.85, 1.0]),
        "B2": _fake_system_result(accuracy=0.9, precision=0.9, recall=1.0, f1=0.95, type_consistency=1.0, verified=1.0, requests=500, ci_p=[0.75, 0.98], ci_f1=[0.85, 1.0]),
    }
    comparison = build_comparison(system_results)
    assert comparison["order"] == list(ABLATION_SYSTEMS)
    rows = comparison["rows"]
    assert [row["system"] for row in rows] == ["B0", "B1", "B2a", "B2"]
    assert rows[0]["deltaVsPrevious"] is None
    row_b1 = rows[1]
    assert row_b1["deltaVsPrevious"]["previousSystem"] == "B0"
    assert row_b1["deltaVsPrevious"]["detectionF1"]["delta"] == pytest.approx(0.4)
    assert row_b1["deltaVsPrevious"]["detectionPrecision"]["ciOverlap"] is True  # [0.3,0.7] and [0.7,0.9] touch at 0.7
    row_b2a = rows[2]
    assert row_b2a["deltaVsPrevious"]["previousSystem"] == "B1"
    assert row_b2a["deltaVsPrevious"]["verifiedQuoteRate"]["delta"] == pytest.approx(0.4)
    assert row_b2a["deltaVsPrevious"]["detectionPrecision"]["ciOverlap"] is True  # [0.75,0.98] overlaps [0.7,0.9]
    assert row_b2a["cost"]["avgModelRequestsPerRun"] == pytest.approx(400 / 9, abs=0.01)
    decision = comparison["criticDecision"]
    assert decision["humanCitationSupport"].startswith("not_measured")
    assert "no automated detection precision/F1 gain" in decision["recommendation"]
    assert "Critic should be removed or kept disabled" in decision["recommendation"]
    table = render_ablation_table(comparison)
    assert "System" in table and "B0" in table and "B2a" in table and "B2" in table
    assert "Critic 去留" in table and "ΔF1" in table
    assert table.count("\n") >= 5


def test_build_comparison_identifies_positive_critic_gain() -> None:
    system_results = {
        "B2a": _fake_system_result(accuracy=0.8, precision=0.7, recall=0.9, f1=0.79, type_consistency=0.9, verified=1.0, requests=400, ci_p=[0.5, 0.85], ci_f1=[0.6, 0.9]),
        "B2": _fake_system_result(
            accuracy=0.95,
            precision=0.95,
            recall=0.95,
            f1=0.95,
            type_consistency=1.0,
            verified=1.0,
            requests=500,
            ci_p=[0.9, 0.99],
            ci_f1=[0.9, 0.99],
            critic_usage={"criticRequests": 90, "criticUpholds": 80, "criticDowngraded": 10, "criticFailed": 0},
        ),
    }
    comparison = build_comparison(system_results)
    decision = comparison["criticDecision"]
    assert "automated detection precision/F1 gain observed" in decision["recommendation"]
    assert decision["deltas"]["detectionPrecision"]["ciOverlap"] is False
    assert decision["b2"]["criticUsage"]["criticDowngraded"] == 10


def test_build_comparison_no_critic_interventions_attributes_delta_to_run_variance() -> None:
    # Zero downgrades/failures: Critic literally changed nothing, so a higher B2 accuracy is noise.
    system_results = {
        "B2a": _fake_system_result(accuracy=0.922, precision=1.0, recall=0.974, f1=0.987, type_consistency=0.82, verified=1.0, requests=387, ci_p=[0.9, 1.0], ci_f1=[0.94, 1.0]),
        "B2": _fake_system_result(
            accuracy=0.933,
            precision=1.0,
            recall=0.974,
            f1=0.987,
            type_consistency=0.85,
            verified=1.0,
            requests=489,
            ci_p=[0.9, 1.0],
            ci_f1=[0.94, 1.0],
            critic_usage={"criticRequests": 90, "criticUpholds": 90, "criticDowngraded": 0, "criticFailed": 0},
        ),
    }
    comparison = build_comparison(system_results)
    decision = comparison["criticDecision"]
    assert "Critic made no interventions" in decision["recommendation"]
    assert "run-to-run variance" in decision["recommendation"]
    assert "keep Critic disabled/remove" in decision["recommendation"]
    assert decision["b2"]["criticUsage"] == {
        "criticRequests": 90,
        "criticUpholds": 90,
        "criticDowngraded": 0,
        "criticFailed": 0,
    }
    table = render_ablation_table(comparison)
    assert "B2 Critic 调用：90 请求 / 90 uphold / 0 downgrade / 0 failed" in table


# ---------------------------------------------------------------------------
# Runner smoke test (offline B2a with scripted FunctionModel)
# ---------------------------------------------------------------------------


def test_run_ablation_b2a_with_scripted_model_on_single_case(tmp_path: Path) -> None:
    out = tmp_path / "ablation-b2a"
    result = asyncio.run(
        run_ablation(
            evals_dir=ROOT / "evals",
            split="dev",
            systems=["B2a"],
            repeat=1,
            max_concurrency=1,
            out_dir=out,
            model=scripted_sample_agent_model(),
            cases=["synthetic-software-development"],
            progress=False,
            bootstrap_resamples=40,
        )
    )
    payload = json.loads((out / "ablation.json").read_text(encoding="utf-8"))
    assert payload["run"]["systems"] == ["B2a"] and payload["run"]["repeat"] == 1
    assert payload["run"]["executedSystems"] == ["B2a"] and payload["run"]["reusedSystems"] == []
    assert payload["run"]["systemSources"] == {"B2a": "executed"}
    system = payload["systems"]["B2a"]
    assert system["metrics"]["counts"]["contracts"] == 1 and system["metrics"]["counts"]["items"] == 10
    assert system["metrics"]["micro"]["verdictAccuracy"]["value"] == 1.0
    assert system["citation"]["verifiedQuoteRate"] == 1.0
    assert system["metrics"]["usage"]["modelRequests"] == 28
    assert system["metrics"]["usage"]["toolAttempts"] == 18
    assert "criticDecision" not in payload["comparison"]
    assert (out / "ablation.txt").is_file() and (out / "manifest.json").is_file()
    for name in ("metrics.json", "report.json", "report.txt", "dataset.json"):
        assert (out / "systems" / "b2a" / name).is_file(), name
    assert "B2a" in result["table"]

    # A second invocation with --reuse-existing must not re-run B2a and records provenance.
    reused = asyncio.run(
        run_ablation(
            evals_dir=ROOT / "evals",
            split="dev",
            systems=["B2a"],
            repeat=1,
            max_concurrency=1,
            out_dir=out,
            model=scripted_sample_agent_model(),
            cases=["synthetic-software-development"],
            progress=False,
            bootstrap_resamples=40,
            reuse_existing=True,
        )
    )
    reused_payload = json.loads((out / "ablation.json").read_text(encoding="utf-8"))
    assert reused_payload["run"]["executedSystems"] == []
    assert reused_payload["run"]["reusedSystems"] == ["B2a"]
    assert reused_payload["run"]["systemSources"] == {"B2a": "reused"}
    assert reused["ablation"]["systems"]["B2a"]["metrics"]["usage"]["modelRequests"] == 28
