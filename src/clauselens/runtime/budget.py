"""Per-rule and global budget contracts (DESIGN §5.3).

All counters are deliberately separate so that tool successes, total tool
attempts, ModelRetry feedbacks and provider-level retries can be audited
independently instead of collapsed into one opaque number.
"""

from __future__ import annotations

import math
import os
import threading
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

    _INT_FIELDS = (
        "max_llm_calls_per_rule",
        "max_tool_calls_per_rule",
        "max_tool_attempts_total",
        "max_retry_feedback_total",
        "tool_retries_per_tool",
        "max_llm_calls_total",
    )
    _FLOAT_FIELDS = ("max_wall_time_seconds_per_rule", "max_cost_usd_total")
    # Sane ceilings: overrides may tighten operator config, never raise it
    # to effectively-unlimited values.
    _CEILINGS = {
        "max_llm_calls_per_rule": 1000,
        "max_tool_calls_per_rule": 1000,
        "max_tool_attempts_total": 10000,
        "max_retry_feedback_total": 1000,
        "tool_retries_per_tool": 20,
        "max_llm_calls_total": 100000,
        "max_wall_time_seconds_per_rule": 86400.0,
        "max_cost_usd_total": 100000.0,
    }

    def __post_init__(self) -> None:
        for name in self._INT_FIELDS:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
            if value < 0 or value > self._CEILINGS[name]:
                raise ValueError(f"{name} must be between 0 and {self._CEILINGS[name]}")
        for name in self._FLOAT_FIELDS:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a number")
            if not math.isfinite(float(value)):
                raise ValueError(f"{name} must be finite")
            if float(value) > self._CEILINGS[name]:
                raise ValueError(f"{name} exceeds ceiling {self._CEILINGS[name]}")
        if self.max_wall_time_seconds_per_rule <= 0:
            raise ValueError("max_wall_time_seconds_per_rule must be positive")
        if self.max_cost_usd_total < 0:
            raise ValueError("max_cost_usd_total must be non-negative")

    @classmethod
    def from_mapping(cls, data: dict[str, Any] | None) -> "RuleBudget":
        data = data or {}
        if not isinstance(data, dict):
            raise ValueError("budget must be a JSON object")
        defaults = cls()
        values: dict[str, Any] = {}
        for name in cls._INT_FIELDS:
            camel = cls._FIELD_ALIASES[name]
            raw = _pick(data, name, camel, getattr(defaults, name))
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise ValueError(f"{name} must be an integer")
            values[name] = raw
        for name in cls._FLOAT_FIELDS:
            camel = cls._FIELD_ALIASES[name]
            raw = _pick(data, name, camel, getattr(defaults, name))
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"{name} must be a number")
            values[name] = float(raw)
        return cls(**values)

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
            current = getattr(self, snake)
            # Overrides tighten only: raising above operator config (or
            # turning a finite cost cap into 0=unlimited) is rejected.
            if snake == "max_cost_usd_total" and current > 0 and isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) == 0:
                raise ValueError("max_cost_usd_total override cannot disable the operator cost cap")
            if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) > float(current):
                raise ValueError(f"budget override {key} exceeds operator-configured limit {current}")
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
        if isinstance(max_cost_usd_total, bool) or not math.isfinite(float(max_cost_usd_total)):
            raise ValueError("max_cost_usd_total must be finite")
        self.max_llm_calls_total = max(0, int(max_llm_calls_total))
        self.max_cost_usd_total = max(0.0, float(max_cost_usd_total))
        self.model_requests = 0
        self.estimated_cost_usd = 0.0
        self._lock = threading.Lock()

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
        with self._lock:
            self.model_requests += max(0, int(model_requests))
            if cost_usd and math.isfinite(float(cost_usd)) and cost_usd > 0:
                self.estimated_cost_usd = round(self.estimated_cost_usd + float(cost_usd), 8)

    def to_dict(self) -> dict[str, Any]:
        return {
            "maxLlmCallsTotal": self.max_llm_calls_total,
            "maxCostUsdTotal": self.max_cost_usd_total,
            "usedModelRequests": self.model_requests,
            "remainingLlmCalls": self.remaining_llm_calls,
            "estimatedCostUsd": self.estimated_cost_usd,
        }
