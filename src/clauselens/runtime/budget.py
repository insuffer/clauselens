"""Per-rule and global budget contracts (DESIGN §5.3).

All counters are deliberately separate so that tool successes, total tool
attempts, ModelRetry feedbacks and provider-level retries can be audited
independently instead of collapsed into one opaque number.
"""

from __future__ import annotations

import os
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
    max_llm_calls_per_rule: int = 12
    max_tool_calls_per_rule: int = 24
    max_tool_attempts_total: int = 36
    max_retry_feedback_total: int = 8
    tool_retries_per_tool: int = 2
    max_wall_time_seconds_per_rule: float = 120.0
    max_llm_calls_total: int = 120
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

    _FIELD_ALIASES = {
        "max_llm_calls_per_rule": "maxLlmCallsPerRule",
        "max_tool_calls_per_rule": "maxToolCallsPerRule",
        "max_tool_attempts_total": "maxToolAttemptsTotal",
        "max_retry_feedback_total": "maxRetryFeedbackTotal",
        "tool_retries_per_tool": "toolRetriesPerTool",
        "max_wall_time_seconds_per_rule": "maxWallTimeSecondsPerRule",
        "max_llm_calls_total": "maxLlmCallsTotal",
        "max_cost_usd_total": "maxCostUsdTotal",
    }

    def with_overrides(self, overrides: dict[str, Any] | None) -> "RuleBudget":
        """Return a copy with validated per-request overrides applied.

        Unknown keys and null values are rejected so a typo in an API request
        cannot silently fall back to the default budget.
        """
        if not overrides:
            return self
        if not isinstance(overrides, dict):
            raise ValueError("预算覆盖必须为 JSON 对象。")
        allowed = set(self._FIELD_ALIASES) | set(self._FIELD_ALIASES.values())
        unknown = sorted(str(k) for k in overrides if k not in allowed)
        if unknown:
            raise ValueError(f"未知预算字段：{', '.join(unknown)}")
        values = asdict(self)
        for key, value in overrides.items():
            if value is None:
                raise ValueError(f"预算字段 {key} 不能为空。")
            snake = key
            if key in self._FIELD_ALIASES.values():
                snake = next(k for k, v in self._FIELD_ALIASES.items() if v == key)
            values[snake] = value
        return RuleBudget.from_mapping(values)

    def with_env_overrides(self) -> "RuleBudget":
        """Apply per-process budget overrides without editing YAML.

        Environment variables are opt-in; invalid values fail loudly instead of
        silently falling back to a different budget.
        """
        env = os.environ
        mapping = {
            "max_llm_calls_per_rule": ("CLAUSELENS_MAX_LLM_CALLS_PER_RULE", int),
            "max_tool_calls_per_rule": ("CLAUSELENS_MAX_TOOL_CALLS_PER_RULE", int),
            "max_tool_attempts_total": ("CLAUSELENS_MAX_TOOL_ATTEMPTS_TOTAL", int),
            "max_retry_feedback_total": ("CLAUSELENS_MAX_RETRY_FEEDBACK_TOTAL", int),
            "tool_retries_per_tool": ("CLAUSELENS_TOOL_RETRIES_PER_TOOL", int),
            "max_wall_time_seconds_per_rule": ("CLAUSELENS_MAX_WALL_TIME_SECONDS_PER_RULE", float),
            "max_llm_calls_total": ("CLAUSELENS_MAX_LLM_CALLS_TOTAL", int),
            "max_cost_usd_total": ("CLAUSELENS_MAX_COST_USD_TOTAL", float),
        }
        values = asdict(self)
        for field_name, (env_name, cast) in mapping.items():
            raw = (env.get(env_name) or "").strip()
            if not raw:
                continue
            try:
                values[field_name] = cast(raw)
            except ValueError as exc:
                raise ValueError(f"{env_name} 必须为数字，当前值：{raw!r}") from exc
        return RuleBudget(**values)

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
