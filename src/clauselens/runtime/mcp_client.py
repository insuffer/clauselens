"""Governed MCP client: external tools behind the tool-policy layer.

Chain enforced for every call:
  default-off gate -> registry check (fail-closed, approval-gated denied)
  -> ToolGuard (idempotency + circuit breaker) -> stdio MCP subprocess
  (no shell, scrubbed environment, locked cwd, hard timeout)
  -> result size cap + framing as untrusted text -> audit entry
  (tool/decision/reason only; arguments and contract text never audited).

Configuration (environment):
- ``CLAUSELENS_MCP_ENABLED=1`` explicitly enables; anything else = off.
- ``CLAUSELENS_MCP_COMMAND``: JSON array, e.g.
  ``["python", "-m", "my_mcp_server"]``. Parsed as argv, never via shell.
  Default: the in-repo example server (demo fixture data, not real
  business-registration data).
- ``CLAUSELENS_MCP_TIMEOUT_SECONDS``: per-call timeout (default 15).

Honest scope: stdio transport only; no remote MCP auth, no approval UI,
no per-tenant authorization, idempotency/circuit state is per-process.
The subprocess is NOT sandboxed beyond env scrubbing and cwd locking;
only point the command at servers you trust to run locally.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.framing import RegisteredTag, register_tag, wrap

from .tool_policy import EXTERNAL_TOOL_REGISTRY, ToolGuard, argument_fingerprint, check_tool_call

EXTERNAL_RESULT_TAG: RegisteredTag = register_tag("external_tool_result")

MAX_RESULT_CHARS = 12000
_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP", "PYTHONPATH")


class MCPDisabledError(RuntimeError):
    """MCP external tools are disabled (default). Enable explicitly."""


class PolicyDeniedError(RuntimeError):
    """Governance denied the call before it reached the MCP server."""


class MCPTimeoutError(RuntimeError):
    """The MCP server did not answer within the configured timeout."""


@dataclass(frozen=True)
class MCPConfig:
    enabled: bool
    command: tuple[str, ...]
    timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "MCPConfig":
        env = os.environ if env is None else env
        enabled = env.get("CLAUSELENS_MCP_ENABLED", "").strip() in {"1", "true", "yes"}
        raw_command = env.get("CLAUSELENS_MCP_COMMAND", "").strip()
        if raw_command:
            try:
                parsed = json.loads(raw_command)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "CLAUSELENS_MCP_COMMAND must be a JSON array of strings, e.g. "
                    '["python", "-m", "my_mcp_server"]'
                ) from exc
            if (
                not isinstance(parsed, list)
                or not parsed
                or not all(isinstance(part, str) and part for part in parsed)
            ):
                raise ValueError("CLAUSELENS_MCP_COMMAND must be a non-empty JSON array of strings")
            command = tuple(parsed)
        else:
            command = (sys.executable, "-m", "clauselens.mcp_example_server")
        try:
            timeout = float(env.get("CLAUSELENS_MCP_TIMEOUT_SECONDS", "15"))
        except ValueError:
            timeout = 15.0
        return cls(enabled=enabled, command=command, timeout_seconds=max(0.1, timeout))


def _scrubbed_env() -> dict[str, str]:
    """Minimal environment for the MCP subprocess: no API keys leak into it."""
    return {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}


def frame_external_result(tool_name: str, text: str) -> str:
    """Frame an external tool result as untrusted data (injection-safe)."""
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + "\n[truncated by governance layer]"
    return wrap(EXTERNAL_RESULT_TAG, text, source="mcp", tool=tool_name)


@dataclass
class GovernedMCPClient:
    config: MCPConfig
    audit: list[dict[str, object]] = field(default_factory=list)
    failure_threshold: int = 3
    _guards: dict[str, ToolGuard] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "GovernedMCPClient":
        return cls(config=MCPConfig.from_env())

    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise MCPDisabledError(
                "MCP external tools are disabled by default; set CLAUSELENS_MCP_ENABLED=1 to enable"
            )

    def _guard(self, tool_name: str) -> ToolGuard:
        if tool_name not in self._guards:
            self._guards[tool_name] = ToolGuard(tool_name, failure_threshold=self.failure_threshold)
        return self._guards[tool_name]

    async def _session_call(self, tool_name: str | None, arguments: dict[str, Any] | None) -> Any:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=self.config.command[0],
            args=list(self.config.command[1:]),
            env=_scrubbed_env(),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if tool_name is None:
                    result = await session.list_tools()
                    return [tool.name for tool in result.tools]
                # Manifest check: the server must actually offer the
                # registered tool we are about to call (guards against a
                # swapped/renamed server silently changing semantics).
                offered = {tool.name for tool in (await session.list_tools()).tools}
                if tool_name not in offered:
                    raise RuntimeError(
                        f"MCP server does not offer registered tool {tool_name!r} "
                        f"(offers: {sorted(offered)})"
                    )
                return await session.call_tool(
                    tool_name,
                    arguments or {},
                    read_timeout_seconds=self.config.timeout_seconds,
                )

    def _run(self, tool_name: str | None, arguments: dict[str, Any] | None = None) -> Any:
        try:
            return asyncio.run(
                asyncio.wait_for(
                    self._session_call(tool_name, arguments),
                    timeout=self.config.timeout_seconds + 10,
                )
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise MCPTimeoutError(
                f"MCP call timed out after {self.config.timeout_seconds}s"
            ) from exc
        except BaseException as exc:  # SDK wraps timeouts in anyio ExceptionGroups
            leaves: list[BaseException] = []

            def collect(err: BaseException) -> None:
                subs = getattr(err, "exceptions", None)
                if subs:
                    for sub in subs:
                        collect(sub)
                else:
                    leaves.append(err)

            collect(exc)
            if any(
                leaf.__class__.__name__ in {"RequestTimeoutError", "McpError"}
                and "timed out" in str(leaf)
                for leaf in leaves
            ):
                raise MCPTimeoutError(
                    f"MCP call timed out after {self.config.timeout_seconds}s"
                ) from exc
            if len(leaves) == 1 and leaves[0] is not exc:
                raise leaves[0] from exc
            raise

    def list_tools(self) -> list[str]:
        """Tools the server offers (governance still gates each call)."""
        self._require_enabled()
        return self._run(None)

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Governed external-tool call. Result text is framed untrusted."""
        self._require_enabled()
        decision = check_tool_call(tool_name, audit=self.audit, registry=EXTERNAL_TOOL_REGISTRY)
        if not decision.allowed:
            raise PolicyDeniedError(f"tool {tool_name} denied by policy: {decision.reason}")

        def invoke() -> dict[str, Any]:
            result = self._run(tool_name, arguments)
            if getattr(result, "is_error", False):
                # Raised inside the guard so tool errors count toward the
                # circuit breaker instead of being cached as success.
                raise RuntimeError(f"MCP tool {tool_name} returned an error result")
            texts: list[str] = []
            unsupported = 0
            total_chars = 0
            for block in getattr(result, "content", []) or []:
                text = getattr(block, "text", None)
                if isinstance(text, str):
                    total_chars += len(text)
                    if total_chars > MAX_RESULT_CHARS * 4:
                        raise RuntimeError(f"MCP tool {tool_name} result exceeds size cap")
                    texts.append(text)
                else:
                    unsupported += 1
            structured = getattr(result, "structured_content", None)
            if structured is not None:
                serialized = json.dumps(structured, ensure_ascii=False, default=str)
                if len(serialized) > MAX_RESULT_CHARS:
                    # Reject rather than truncate: truncated JSON is corrupt
                    # data, and uncapped structured bypassed the size cap.
                    raise RuntimeError(f"MCP tool {tool_name} structured result exceeds size cap")
            if not texts and structured is None:
                raise RuntimeError(
                    f"MCP tool {tool_name} returned no text/structured content"
                    + (f" ({unsupported} unsupported content block(s))" if unsupported else "")
                )
            raw = "\n".join(texts) if texts else json.dumps(structured, ensure_ascii=False, default=str)
            if structured is None and texts:
                # Many servers return JSON only as text content.
                try:
                    structured = json.loads(texts[0])
                except (json.JSONDecodeError, ValueError):
                    structured = None
                if structured is not None and len(json.dumps(structured, ensure_ascii=False, default=str)) > MAX_RESULT_CHARS:
                    raise RuntimeError(f"MCP tool {tool_name} structured result exceeds size cap")
            return {
                "tool": tool_name,
                "is_error": False,
                "structured": structured,
                "unsupported_content_blocks": unsupported,
                "framed_result": frame_external_result(tool_name, raw),
            }

        return self._guard(tool_name).call(
            invoke,
            idempotency_key=idempotency_key,
            fingerprint=argument_fingerprint(arguments or {}),
        )
