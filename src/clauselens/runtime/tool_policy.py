"""Minimal tool-governance policy layer for the in-process rule tools (P1).

Scope, honestly stated: this is a registry + pre-call policy check + audit
trail for the five in-process tools. It is NOT MCP and does not govern
external systems; external-tool approval/idempotency/circuit-breaking stay
planned until an external tool actually exists to govern.

Policy rules enforced before every tool call:
- only registered tools may run (unknown names are denied, fail-closed);
- a tool declared ``requires_approval`` is denied in-process (no approval
  channel exists yet, so approving silently would be fake governance);
- every decision (allow/deny) is appended to the caller's audit list with
  tool name, risk level, side-effect class and decision reason. Arguments
  and contract text are never written to the audit trail.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, TypeVar

T = TypeVar("T")

RiskLevel = Literal["low", "medium", "high"]
SideEffect = Literal["read", "write"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    risk: RiskLevel
    side_effect: SideEffect
    requires_approval: bool = False
    description: str = ""


TOOL_REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("list_outline", "low", "read", description="Clause skeleton, no full text"),
        ToolSpec("get_clause", "low", "read", description="Read one clause in ranges"),
        ToolSpec("search_clauses", "low", "read", description="FTS5 BM25 clause search"),
        ToolSpec("quote_clause", "medium", "read", description="Verify quote, issue evidence handle"),
        ToolSpec(
            "record_finding",
            "high",
            "write",
            description="Single write tool; business invariants validated server-side",
        ),
    )
}


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    tool: str
    reason: str
    risk: RiskLevel | None = None
    side_effect: SideEffect | None = None

    def to_audit_entry(self) -> dict[str, object]:
        return {
            "tool": self.tool,
            "decision": "allow" if self.allowed else "deny",
            "reason": self.reason,
            "risk": self.risk,
            "sideEffect": self.side_effect,
        }


def check_tool_call(tool_name: str, *, audit: list[dict[str, object]] | None = None) -> PolicyDecision:
    """Pre-call policy check. Denies unknown and approval-gated tools."""
    spec = TOOL_REGISTRY.get(tool_name)
    if spec is None:
        decision = PolicyDecision(False, tool_name, "unregistered_tool")
    elif spec.requires_approval:
        decision = PolicyDecision(False, tool_name, "approval_required_no_channel", spec.risk, spec.side_effect)
    else:
        decision = PolicyDecision(True, tool_name, "registered", spec.risk, spec.side_effect)
    if audit is not None:
        audit.append(decision.to_audit_entry())
    return decision


# ---------------------------------------------------------------------------
# External-tool guard primitives (process-local, for future external tools)
# ---------------------------------------------------------------------------
# Honest scope: idempotency cache and circuit breaker below are in-memory
# and per-process. They do NOT provide cross-worker consistency and are
# not wired to any external tool yet (none exists). They exist so the
# first external tool lands behind tested primitives instead of ad-hoc
# retries. Tenant authorization and human approval remain unimplemented.


class CircuitOpenError(RuntimeError):
    """Raised when a tool's circuit breaker is open (fail fast)."""


@dataclass
class ToolGuard:
    """Idempotency + circuit breaker wrapper for one external tool."""

    name: str
    failure_threshold: int = 3
    reset_seconds: float = 60.0
    idempotency_ttl_seconds: float = 600.0
    _failures: int = 0
    _opened_at: float | None = None
    _cache: dict[str, tuple[float, Any]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _check_circuit(self, now: float) -> None:
        if self._opened_at is None:
            return
        if now - self._opened_at < self.reset_seconds:
            raise CircuitOpenError(f"tool {self.name}: circuit open")
        # Half-open: allow one trial call; success closes, failure reopens.
        self._opened_at = None
        self._failures = self.failure_threshold - 1

    def call(self, fn: Callable[[], T], *, idempotency_key: str | None = None) -> T:
        now = time.monotonic()
        with self._lock:
            if idempotency_key:
                cached = self._cache.get(idempotency_key)
                if cached and now - cached[0] < self.idempotency_ttl_seconds:
                    return cached[1]
            self._check_circuit(now)
        try:
            result = fn()
        except Exception:
            with self._lock:
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._opened_at = time.monotonic()
            raise
        with self._lock:
            self._failures = 0
            self._opened_at = None
            if idempotency_key:
                self._cache[idempotency_key] = (time.monotonic(), result)
        return result

    @property
    def circuit_open(self) -> bool:
        return self._opened_at is not None
