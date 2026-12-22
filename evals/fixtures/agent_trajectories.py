"""Scripted FunctionModel trajectories for the Pydantic AI rule runtime.

``scripted_sample_agent_model`` drives all 10 rules on
``samples/software-development-service.txt`` to the same conclusions as the
deterministic engine. It is intentionally stateless: each decision is derived
from the messages Pydantic AI has already produced, which keeps fixtures
re-orderable and replayable.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

GENERIC_EXCLUSION_REASON = "经核对，该候选条款不包含本规则所指的支持性约定或反例。"
OUTPUT_TOOL = "final_result"

SAMPLE_RULE_SCRIPTS: dict[str, dict[str, Any]] = {
    "payment-term-max-60d": {
        "quote": {"clause_id": "s-5", "quote": "甲方应在收到乙方开具的合法有效发票后三十（30）日内支付当期服务费。"},
        "record": {
            "verdict": "ok",
            "claim": "约定付款期限为 30 日（折合 30 天），符合不超过 60 天的要求。",
            "numeric": {"raw_value": 30, "unit": "day"},
        },
        "use_handle": True,
    },
    "no-full-prepayment": {
        "quote": None,
        "record": {
            "verdict": "ok",
            "claim": "未发现验收前无条件全额预付的安排；候选支付条款均已排除。",
        },
        "negative_seeds": True,
    },
    "late-payment-interest": {
        "quote": {"clause_id": "s-5", "quote": "甲方逾期付款的，按日万分之五计付逾期付款违约金"},
        "record": {
            "verdict": "ok",
            "claim": "合同已约定买方迟延付款的违约金计算方式（日万分之五）。",
        },
        "use_handle": True,
    },
    "unilateral-termination": {
        "quote": None,
        "record": {
            "verdict": "ok",
            "claim": "未发现仅赋予甲方无理由单方解除权的条款，候选解除条款均已排除。",
        },
        "negative_seeds": True,
    },
    "liability-cap-min": {
        "quote": {"clause_id": "s-6", "quote": "违约金上限仅为合同总额的5%"},
        "record": {
            "verdict": "violated",
            "claim": "违约金上限为合同总额的 5%，低于 20% 的最低建议比例，对乙方违约约束不足。",
            "numeric": {"raw_value": 5, "unit": "percent"},
        },
        "use_handle": True,
    },
    "confidentiality-term": {
        "quote": {"clause_id": "s-12", "quote": "双方应对在合作过程中知悉的对方商业秘密承担保密义务"},
        "record": {
            "verdict": "violated",
            "claim": "保密条款未明确约定保密期限，商业秘密存续期保护存在缺口。",
        },
        "use_handle": True,
    },
    "ip-ownership": {
        "quote": {"clause_id": "s-8", "quote": "乙方保留核心算法及底层组件的全部知识产权，甲方仅获得有限使用许可。"},
        "record": {
            "verdict": "violated",
            "claim": "乙方保留核心算法全部知识产权，甲方仅获得有限使用许可，定制成果权属存在重大缺口。",
        },
        "use_handle": True,
    },
    "acceptance-standard": {
        "quote": {"clause_id": "s-4", "quote": "项目验收标准由甲方单方确认，以甲方出具的书面验收意见为准。"},
        "record": {
            "verdict": "violated",
            "claim": "验收标准依赖甲方单方确认，缺少客观指标与默认验收时限。",
        },
        "use_handle": True,
    },
    "dispute-resolution": {
        "quote": {"clause_id": "s-9", "quote": "协商不成的，提交仲裁委员会仲裁。"},
        "record": {
            "verdict": "violated",
            "claim": "仲裁机构名称表述不完整，建议明确具体仲裁委员会。",
        },
        "use_handle": True,
    },
    "governing-law": {
        "quote": {"clause_id": "s-13", "quote": "本合同的订立、效力、解释、履行及争议解决均适用中华人民共和国法律。"},
        "record": {
            "verdict": "ok",
            "claim": "合同明确约定适用中华人民共和国法律，准据法清晰。",
        },
        "use_handle": True,
    },
}


def _first_user_prompt(messages: list[ModelMessage]) -> str:
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, UserPromptPart):
                    content = part.content
                    if isinstance(content, str):
                        return content
                    return " ".join(str(item) for item in content)
    return ""


def _seed_candidate_ids(prompt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r'"clauseId":"([^"]+)"', prompt)))


def _tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    returns: list[ToolReturnPart] = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart) and part.tool_name != OUTPUT_TOOL:
                returns.append(part)
            elif isinstance(part, RetryPromptPart):
                returns.append(
                    ToolReturnPart(
                        tool_name=part.tool_name or "unknown_tool",
                        content=str(part.content),
                        tool_call_id=part.tool_call_id,
                        outcome="retried",
                        retry=None,
                    )
                )
    return returns


def _last_success(returns: list[ToolReturnPart], tool_name: str) -> ToolReturnPart | None:
    for part in reversed(returns):
        if part.tool_name == tool_name and part.outcome == "success":
            return part
    return None


def _has_retry(returns: list[ToolReturnPart], tool_name: str) -> bool:
    return any(part.tool_name == tool_name and part.outcome == "retried" for part in returns)


def _final_call(info: AgentInfo, call_id: str) -> ModelResponse:
    output_name = info.output_tools[0].name if info.output_tools else OUTPUT_TOOL
    return ModelResponse(parts=[ToolCallPart(tool_name=output_name, args={"done": True}, tool_call_id=call_id)])


def _negative_from_seeds(seed_ids: list[str], reason: str = GENERIC_EXCLUSION_REASON) -> dict[str, Any]:
    return {"exclusions": [{"clause_id": clause_id, "reason": reason} for clause_id in seed_ids]}


def _build_record_args(script: dict[str, Any], handle: str | None, seed_ids: list[str]) -> dict[str, Any]:
    record = dict(script["record"])
    args: dict[str, Any] = {"verdict": record["verdict"], "claim": record["claim"]}
    if script.get("use_handle"):
        if not handle:
            raise RuntimeError("fixture script requires a quote handle but none was issued")
        args["supporting_handles"] = [handle]
    if script.get("negative_seeds"):
        args["negative"] = _negative_from_seeds(seed_ids)
    if record.get("numeric") is not None:
        args["numeric"] = record["numeric"]
    if record.get("negative") is not None:
        args["negative"] = record["negative"]
    if record.get("reason_code") is not None:
        args["reason_code"] = record["reason_code"]
    if record.get("context_handles") is not None:
        args["context_handles"] = record["context_handles"]
    return args


def scripted_sample_agent_model(*, scripts: dict[str, dict[str, Any]] | None = None, model_name: str = "fixture-sample-10") -> FunctionModel:
    """Return a FunctionModel that deterministically closes all 10 sample rules.

    Pass a custom ``scripts`` mapping to override individual rule trajectories
    (for example to claim a wrong numeric verdict or submit missing evidence).
    """
    table = {**SAMPLE_RULE_SCRIPTS, **(scripts or {})}
    seen_tool_names: list[list[str]] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if not seen_tool_names:
            seen_tool_names.append([tool.name for tool in info.function_tools])
        prompt = _first_user_prompt(messages)
        match = re.search(r"ruleId=([a-z0-9-]+)", prompt)
        if match is None:
            return _final_call(info, "call-unknown-rule")
        rule_id = match.group(1)
        script = table[rule_id]
        seed_ids = _seed_candidate_ids(prompt)
        returns = _tool_returns(messages)
        call_index = len(returns) + 1

        quote_spec = script.get("quote")
        handle: str | None = None
        if quote_spec is not None:
            quote_return = _last_success(returns, "quote_clause")
            if quote_return is None:
                # First attempt uses the configured valid quote. (Retry scenarios are separate fixtures.)
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name="quote_clause",
                            args={"clause_id": quote_spec["clause_id"], "quote": quote_spec["quote"]},
                            tool_call_id=f"quote-{call_index}",
                        )
                    ]
                )
            try:
                handle = json.loads(str(quote_return.content))["handle"]
            except Exception:
                handle = None

        record_return = _last_success(returns, "record_finding")
        if record_return is None:
            if _has_retry(returns, "record_finding"):
                # Do not loop on verifier rejection in the happy-path fixture; end and let runtime audit it.
                return _final_call(info, f"final-{call_index}")
            args = _build_record_args(script, handle, seed_ids)
            return ModelResponse(
                parts=[ToolCallPart(tool_name="record_finding", args=args, tool_call_id=f"record-{call_index}")]
            )

        return _final_call(info, f"final-{call_index}")

    model = FunctionModel(respond, model_name=model_name)
    model._fixture_tool_names = seen_tool_names  # type: ignore[attr-defined]
    return model
