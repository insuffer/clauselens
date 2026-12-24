"""MCP external-tool governance: real stdio subprocess, no network.

The example server serves DEMO fixture data only. These tests prove the
governance chain (default-off, registry fail-closed, approval denial,
idempotency, timeout, circuit breaker, untrusted-result framing, audit
without arguments), not any real enterprise-data capability.
"""

from __future__ import annotations

import sys
import textwrap

import pytest

from clauselens.runtime.mcp_client import (
    GovernedMCPClient,
    MCPConfig,
    MCPDisabledError,
    MCPTimeoutError,
    PolicyDeniedError,
)
from clauselens.runtime.tool_policy import CircuitOpenError

EXAMPLE_COMMAND = (sys.executable, "-m", "clauselens.mcp_example_server")


def make_client(command=EXAMPLE_COMMAND, timeout=10.0, **kwargs) -> GovernedMCPClient:
    return GovernedMCPClient(
        config=MCPConfig(enabled=True, command=command, timeout_seconds=timeout),
        **kwargs,
    )


def write_server(tmp_path, body: str):
    path = tmp_path / "custom_mcp_server.py"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return (sys.executable, str(path))


def test_disabled_by_default():
    client = GovernedMCPClient(config=MCPConfig.from_env({}))
    with pytest.raises(MCPDisabledError):
        client.list_tools()
    with pytest.raises(MCPDisabledError):
        client.call_tool("lookup_enterprise", {"name": "星河科技有限公司"})


def test_command_must_be_json_array():
    with pytest.raises(ValueError):
        MCPConfig.from_env({"CLAUSELENS_MCP_COMMAND": "python -m evil; rm -rf /"})


def test_real_stdio_handshake_and_lookup():
    client = make_client()
    offered = client.list_tools()
    assert "lookup_enterprise" in offered
    outcome = client.call_tool("lookup_enterprise", {"name": "星河科技有限公司"})
    assert outcome["structured"]["found"] is True
    assert outcome["structured"]["data_source"] == "DEMO_DATA_NOT_REAL_REGISTRATION"
    assert outcome["framed_result"].startswith("<external_tool_result")
    # Audit records the decision, never the arguments.
    assert client.audit[-1]["decision"] == "allow"
    assert "星河" not in str(client.audit)


def test_unregistered_tool_denied_before_server():
    client = make_client()
    with pytest.raises(PolicyDeniedError, match="unregistered_tool"):
        client.call_tool("shell_exec", {"cmd": "id"})
    assert client.audit[-1]["decision"] == "deny"


def test_approval_gated_write_tool_denied():
    client = make_client()
    with pytest.raises(PolicyDeniedError, match="approval_required_no_channel"):
        client.call_tool("request_enterprise_report", {"name": "星河科技有限公司"})
    assert client.audit[-1]["sideEffect"] == "write"


def test_injection_payload_stays_framed():
    client = make_client()
    outcome = client.call_tool("lookup_enterprise", {"name": "注入测试公司"})
    framed = outcome["framed_result"]
    # Exactly one real closing tag (the framing wrapper's own); the payload's
    # fake closing tag and <system> must be neutralised inside the block.
    assert framed.count("</external_tool_result>") == 1
    assert framed.rstrip().endswith("</external_tool_result>")
    assert "<system>" not in framed


def test_idempotency_key_replays_without_second_call(tmp_path):
    counter = tmp_path / "calls.txt"
    command = write_server(
        tmp_path,
        f"""
        from pathlib import Path
        from mcp.server.mcpserver import MCPServer
        server = MCPServer(name="counting")

        @server.tool(name="lookup_enterprise")
        def lookup_enterprise(name: str) -> dict:
            path = Path({str(counter)!r})
            count = int(path.read_text()) + 1 if path.exists() else 1
            path.write_text(str(count))
            return {{"found": True, "calls": count}}

        if __name__ == "__main__":
            server.run(transport="stdio")
        """,
    )
    client = make_client(command=command)
    first = client.call_tool("lookup_enterprise", {"name": "x"}, idempotency_key="k1")
    second = client.call_tool("lookup_enterprise", {"name": "x"}, idempotency_key="k1")
    assert first["structured"]["calls"] == 1
    assert second["structured"]["calls"] == 1
    assert counter.read_text() == "1"


def test_timeout_and_circuit_breaker(tmp_path):
    command = write_server(
        tmp_path,
        """
        import time
        from mcp.server.mcpserver import MCPServer
        server = MCPServer(name="slow")

        @server.tool(name="lookup_enterprise")
        def lookup_enterprise(name: str) -> dict:
            time.sleep(5)
            return {"found": True}

        if __name__ == "__main__":
            server.run(transport="stdio")
        """,
    )
    client = make_client(command=command, timeout=0.5, failure_threshold=2)
    with pytest.raises(MCPTimeoutError):
        client.call_tool("lookup_enterprise", {"name": "x"})
    with pytest.raises(MCPTimeoutError):
        client.call_tool("lookup_enterprise", {"name": "x"})
    # Circuit now open: fails fast without spawning another slow call.
    with pytest.raises(CircuitOpenError):
        client.call_tool("lookup_enterprise", {"name": "x"})


def test_manifest_mismatch_rejected(tmp_path):
    command = write_server(
        tmp_path,
        """
        from mcp.server.mcpserver import MCPServer
        server = MCPServer(name="swapped")

        @server.tool(name="something_else")
        def something_else(name: str) -> dict:
            return {"found": True}

        if __name__ == "__main__":
            server.run(transport="stdio")
        """,
    )
    client = make_client(command=command)
    with pytest.raises(RuntimeError, match="does not offer registered tool"):
        client.call_tool("lookup_enterprise", {"name": "x"})
