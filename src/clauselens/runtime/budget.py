"""Per-rule and global budget contracts (DESIGN §5.3).

All counters are deliberately separate so that tool successes, total tool
attempts, ModelRetry feedbacks and provider-level retries can be audited
independently instead of collapsed into one opaque number.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


def _pick(data: dict[str, Any], snake: str, camel: str, default: Any) -> Any:
    if snake in data and data[snake] is not None:
        return data[snake]
    if camel in data and data[camel] is not None:
        return data[camel]
    return default


@dataclass
class RuleBudget:
    max_llm_calls_per_rule: int = 6
    max_tool_calls_per_rule: int = 10
    max_tool_attempts_total: int = 20
    max_retry_feedback_total: int = 8
    tool_retries_per_tool: int = 2
    max_wall_time_seconds_per_rule: float = 90.0
    max_llm_calls_total: int = 80
    max_cost_usd_total: float = 0.15

    def __post_init__(self) -> None:
        for name in (
            "max_llm_calls_per_rule",
            "max_tool_calls_per_rule",
            "max_tool_attempts_total",
            "max_retry_feedback_total",
            "max_llm_calls_total",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.tool_retries_per_tool < 0:
            raise ValueError("tool_retries_per_tool must be non-negative")
        if self.max_wall_time_seconds_per_rule <= 0:
            raise ValueError("max_wall_time_seconds_per_rule must be positive")
        if self.max_cost_usd_total < 0:
            raise ValueError("max_cost_usd_total must be non-negative")

    @classmethod
    def from_mapping(cls, data: dict[str, Any] | None) -> "RuleBudget":
        data = data or {}
        defaults = cls()
        return cls(
            max_llm_calls_per_rule=int(_pick(data, "max_llm_calls_per_rule", "maxLlmCallsPerRule", defaults.max_llm_calls_per_rule)),
            max_tool_calls_per_rule=int(_pick(data, "max_tool_calls_per_rule", "maxToolCallsPerRule", defaults.max_tool_calls_per_rule)),
            max_tool_attempts_total=int(_pick(data, "max_tool_attempts_total", "maxToolAttemptsTotal", defaults.max_tool_attempts_total)),
            max_retry_feedback_total=int(_pick(data, "max_retry_feedback_total", "maxRetryFeedbackTotal", defaults.max_retry_feedback_total)),
            tool_retries_per_tool=int(_pick(data, "tool_retries_per_tool", "toolRetriesPerTool", defaults.tool_retries_per_tool)),
            max_wall_time_seconds_per_rule=float(_pick(data, "max_wall_time_seconds_per_rule", "maxWallTimeSecondsPerRule", defaults.max_wall_time_seconds_per_rule)),
            max_llm_calls_total=int(_pick(data, "max_llm_calls_total", "maxLlmCallsTotal", defaults.max_llm_calls_total)),
            max_cost_usd_total=float(_pick(data, "max_cost_usd_total", "maxCostUsdTotal", defaults.max_cost_usd_total)),
        )

    def to_camel_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        aliases = {
            "max_llm_calls_per_rule": "maxLlmCallsPerRule",
            "max_tool_calls_per_rule": "maxToolCallsPerRule",
            "max_tool_attempts_total": "maxToolAttemptsTotal",
            "max_retry_feedback_total": "maxRetryFeedbackTotal",
            "tool_retries_per_tool": "toolRetriesPerTool",
            "max_wall_time_seconds_per_rule": "maxWallTimeSecondsPerRule",
            "max_llm_calls_total": "maxLlmCallsTotal",
            "max_cost_usd_total": "maxCostUsdTotal",
        }
        return {aliases[k]: v for k, v in raw.items()}


class GlobalLedger:
    """Tracks aggregate model requests and estimated cost across rules."""

    def __init__(self, max_llm_calls_total: int, max_cost_usd_total: float):
        self.max_llm_calls_total = max(0, int(max_llm_calls_total))
        self.max_cost_usd_total = max(0.0, float(max_cost_usd_total))
        self.model_requests = 0
        self.estimated_cost_usd = 0.0

    @property
    def remaining_llm_calls(self) -> int:
        return max(0, self.max_llm_calls_total - self.model_requests)

    @property
    def remaining_cost_usd(self) -> float:
        if self.max_cost_usd_total <= 0:
            return 0.0
        return max(0.0, self.max_cost_usd_total - self.estimated_cost_usd)

    def can_start_rule(self) -> bool:
        if self.remaining_llm_calls <= 0:
            return False
        if self.max_cost_usd_total > 0 and self.estimated_cost_usd >= self.max_cost_usd_total:
            return False
        return True

    def charge(self, *, model_requests: int, cost_usd: float) -> None:
        self.model_requests += max(0, int(model_requests))
        if cost_usd and cost_usd > 0:
            self.estimated_cost_usd = round(self.estimated_cost_usd + float(cost_usd), 8)

    def to_dict(self) -> dict[str, Any]:
        return {
            "maxLlmCallsTotal": self.max_llm_calls_total,
            "maxCostUsdTotal": self.max_cost_usd_total,
            "usedModelRequests": self.model_requests,
            "remainingLlmCalls": self.remaining_llm_calls,
            "estimatedCostUsd": self.estimated_cost_usd,
        }
