"""Tool-governance policy layer for in-process tools and MCP external tools.

Scope, honestly stated: registry + pre-call policy check + audit trail.
In-process rule tools live in ``TOOL_REGISTRY``; MCP external tools live in
``EXTERNAL_TOOL_REGISTRY`` and are called only through
``runtime.mcp_client.GovernedMCPClient`` (stdio, default off). Human
approval channel and per-tenant authorization remain unimplemented, so
approval-gated tools are denied rather than silently approved.

Policy rules enforced before every tool call:
- only registered tools may run (unknown names are denied, fail-closed);
- a tool declared ``requires_approval`` is denied in-process (no approval
  channel exists yet, so approving silently would be fake governance);
- every decision (allow/deny) is appended to the caller's audit list with
  tool name, risk level, side-effect class and decision reason. Arguments
  and contract text are never written to the audit trail.
"""

from __future__ import annotations

import hashlib
import json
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


# MCP external tools. Registration here is the authorization: a tool the
# server offers but that is not listed here is denied (fail-closed), and a
# write/high-risk tool stays denied until a real approval channel exists.
EXTERNAL_TOOL_REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            "lookup_enterprise",
            "medium",
            "read",
            description="MCP 只读企业信息查询（示例 server 为演示数据；结果按不可信文本处理）",
        ),
        ToolSpec(
            "request_enterprise_report",
            "high",
            "write",
            requires_approval=True,
            description="MCP 写操作示例：无审批通道，默认拒绝",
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


def check_tool_call(
    tool_name: str,
    *,
    audit: list[dict[str, object]] | None = None,
    registry: dict[str, ToolSpec] | None = None,
) -> PolicyDecision:
    """Pre-call policy check. Denies unknown and approval-gated tools."""
    spec = (TOOL_REGISTRY if registry is None else registry).get(tool_name)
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
# and per-process. They do NOT provide cross-worker consistency. They now
# guard MCP external-tool calls via runtime.mcp_client. Tenant
# authorization and human approval remain unimplemented.


class CircuitOpenError(RuntimeError):
    """Raised when a tool's circuit breaker is open (fail fast)."""


class IdempotencyConflictError(RuntimeError):
    """Same idempotency key reused with different arguments."""


@dataclass
class ToolGuard:
    """Idempotency + circuit breaker wrapper for one external tool."""

    name: str
    failure_threshold: int = 3
    reset_seconds: float = 60.0
    idempotency_ttl_seconds: float = 600.0
    _failures: int = 0
    _opened_at: float | None = None
    _cache: dict[str, tuple[float, Any, str | None]] = field(default_factory=dict)
    _in_flight: dict[str, tuple[threading.Event, str | None]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _check_circuit(self, now: float) -> None:
        if self._opened_at is None:
            return
        if now - self._opened_at < self.reset_seconds:
            raise CircuitOpenError(f"tool {self.name}: circuit open")
        # Half-open: allow one trial call; success closes, failure reopens.
        self._opened_at = None
        self._failures = self.failure_threshold - 1

    def call(
        self,
        fn: Callable[[], T],
        *,
        idempotency_key: str | None = None,
        fingerprint: str | None = None,
    ) -> T:
        # In-flight dedup: concurrent same-key callers wait for the first
        # execution instead of running fn twice; same key with a different
        # argument fingerprint is a conflict, never a silent replay.
        waiter: threading.Event | None = None
        while True:
            now = time.monotonic()
            with self._lock:
                if idempotency_key:
                    cached = self._cache.get(idempotency_key)
                    if cached and now - cached[0] < self.idempotency_ttl_seconds:
                        if fingerprint is not None and cached[2] is not None and cached[2] != fingerprint:
                            raise IdempotencyConflictError(
                                f"tool {self.name}: idempotency key reused with different arguments"
                            )
                        return cached[1]
                    in_flight = self._in_flight.get(idempotency_key)
                    if in_flight is not None:
                        if fingerprint is not None and in_flight[1] is not None and in_flight[1] != fingerprint:
                            raise IdempotencyConflictError(
                                f"tool {self.name}: idempotency key reused with different arguments"
                            )
                        waiter = in_flight[0]
                    else:
                        waiter = None
                        self._in_flight[idempotency_key] = (threading.Event(), fingerprint)
                self._check_circuit(now)
            if waiter is None:
                break
            waiter.wait(timeout=self.idempotency_ttl_seconds)
        try:
            result = fn()
        except Exception:
            with self._lock:
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._opened_at = time.monotonic()
                if idempotency_key:
                    entry = self._in_flight.pop(idempotency_key, None)
                    if entry:
                        entry[0].set()
            raise
        with self._lock:
            self._failures = 0
            self._opened_at = None
            if idempotency_key:
                self._cache[idempotency_key] = (time.monotonic(), result, fingerprint)
                entry = self._in_flight.pop(idempotency_key, None)
                if entry:
                    entry[0].set()
        return result

    @property
    def circuit_open(self) -> bool:
        return self._opened_at is not None


def argument_fingerprint(arguments: Any) -> str:
    """Stable hash of canonical JSON arguments for idempotency binding."""
    canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
