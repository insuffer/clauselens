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

from dataclasses import dataclass
from typing import Literal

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
