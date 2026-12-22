"""OpenTelemetry tracing: config, Pydantic AI native spans and local export."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from clauselens.document import parse_contract_file
from clauselens.runtime.agent import run_agent_review
from clauselens.runtime.io_guard import build_tool_guardrail
from clauselens.runtime.observability import (
    ObservabilityConfig,
    load_observability_config,
    start_tracing,
)
from evals.fixtures.agent_trajectories import scripted_sample_agent_model

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"


def test_load_observability_config_matrix() -> None:
    default = load_observability_config({})
    assert default.exporter == "memory" and default.include_content is False

    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "none"}).exporter == "none"
    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "off"}).exporter == "none"
    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "0"}).exporter == "none"
    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "console"}).exporter == "console"
    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "otlp"}).exporter == "otlp"
    # Standard OTLP endpoint env implicitly enables remote export; never automatic otherwise.
    inferred = load_observability_config({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"})
    assert inferred.exporter == "otlp" and inferred.endpoint == "http://127.0.0.1:4318"
    traces = load_observability_config(
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://127.0.0.1:4318/v1/traces",
            "CLAUSELENS_OTEL_INCLUDE_CONTENT": "1",
            "OTEL_SERVICE_NAME": "clauselens-test",
        }
    )
    assert traces.endpoint == "http://127.0.0.1:4318/v1/traces"
    assert traces.include_content is True and traces.service_name == "clauselens-test"
    # Explicit memory overrides a stray OTLP env endpoint.
    assert (
        load_observability_config(
            {"CLAUSELENS_OTEL_EXPORTER": "memory", "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"}
        ).exporter
        == "memory"
    )
    assert load_observability_config({"CLAUSELENS_OTEL_EXPORTER": "bogus"}).exporter == "memory"


def test_disabled_tracing_is_a_noop(tmp_path: Path) -> None:
    session = start_tracing(ObservabilityConfig(exporter="none"))
    assert session.enabled is False
    with session.span("should_not_exist", {"x": 1}) as span:
        assert span is None
    assert session.write_spans(tmp_path / "spans.json") is None
    assert not (tmp_path / "spans.json").exists()
    assert session.meta("spans.json") == {
        "enabled": False,
        "exporter": "none",
        "includeContent": False,
        "pydanticAiInstrumented": False,
        "spanCount": 0,
    }
    session.shutdown()


@pytest.mark.asyncio
async def test_agent_runtime_emits_pydantic_ai_spans_and_writes_local_artifact(tmp_path: Path) -> None:
    parsed = parse_contract_file(SAMPLE)
    tracing = start_tracing(ObservabilityConfig(exporter="memory", include_content=False))
    assert tracing.enabled and tracing.instrumented
    try:
        outcome = await run_agent_review(parsed, model=scripted_sample_agent_model(), tracing=tracing)
    finally:
        # write_spans must be called before shutdown
        payload = tracing.write_spans(tmp_path / "spans.json")
        tracing.shutdown()

    assert outcome.exit_code == 0 and payload is not None
    assert (tmp_path / "spans.json").exists()
    names = [span["name"] for span in payload["spans"]]
    assert payload["spanCount"] == len(payload["spans"]) > 50
    assert "clauselens.review" in names
    assert names.count("clauselens.rule_review") == 10
    assert sum(1 for n in names if n.startswith("invoke_agent ")) == 10
    assert sum(1 for n in names if n.startswith("chat ")) == 28
    assert sum(1 for n in names if n.startswith("execute_tool ")) == 18

    root = next(span for span in payload["spans"] if span["name"] == "clauselens.review")
    assert root["attributes"]["clauselens.engine"] == "agent"
    assert root["attributes"]["clauselens.rule_count"] == 10
    assert root["attributes"]["clauselens.model_requests"] == 28
    assert root["attributes"]["clauselens.exit_code"] == 0

    rule_spans = [span for span in payload["spans"] if span["name"] == "clauselens.rule_review"]
    invoke_spans = [span for span in payload["spans"] if span["name"].startswith("invoke_agent ")]
    rule_ids = {span["spanId"] for span in rule_spans}
    assert all(span["parentSpanId"] in rule_ids for span in invoke_spans)
    assert all(
        span["parentSpanId"] == root["spanId"]
        for span in rule_spans
    )
    chat_spans = [span for span in payload["spans"] if span["name"].startswith("chat ")]
    tool_spans = [span for span in payload["spans"] if span["name"].startswith("execute_tool ")]
    invoke_ids = {span["spanId"] for span in invoke_spans}
    assert all(span["parentSpanId"] in invoke_ids for span in chat_spans)
    assert all(span["parentSpanId"] in invoke_ids for span in tool_spans)
    for span in tool_spans:
        assert span["attributes"]["gen_ai.operation.name"] == "execute_tool"
        assert span["attributes"]["gen_ai.tool.name"] in {
            "list_outline",
            "get_clause",
            "search_clauses",
            "quote_clause",
            "record_finding",
        }
    assert payload["includeContent"] is False
    raw = (tmp_path / "spans.json").read_text(encoding="utf-8")
    # Content is redacted by default: no contract text, no canary, no prompt body.
    assert "甲方应在收到乙方开具的发票后三十" not in raw
    assert outcome.canary not in raw
    assert "render_rule" not in raw

    meta = tracing.meta("spans.json")
    assert meta["enabled"] is True and meta["exporter"] == "memory"
    assert meta["pydanticAiInstrumented"] is True
    assert meta["spanCount"] == payload["spanCount"] and meta["spansFile"] == "spans.json"


@pytest.mark.asyncio
async def test_guardrail_decision_spans_are_exported_without_content_leak(tmp_path: Path) -> None:
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    canary = "CL-GUARDRAILTEST"

    def respond(messages, info):
        if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
            return ModelResponse(parts=[TextPart("done")])
        return ModelResponse(parts=[ToolCallPart(tool_name="get_clause", args={"clause_id": "s-1"}, tool_call_id="c1")])

    tracing = start_tracing(ObservabilityConfig(exporter="memory", include_content=False))
    agent = Agent(
        FunctionModel(respond, model_name="fixture"),
        name="guardrail_probe",
        capabilities=[build_tool_guardrail(canary=canary)],
    )
    agent.instrument = tracing.settings

    @agent.tool_plain(name="get_clause")
    def get_clause(clause_id: str) -> str:
        return f"leaked {canary} in {clause_id}"

    result = await agent.run("hello")
    assert result.output == "done"
    payload = tracing.write_spans(tmp_path / "guard-spans.json")
    tracing.shutdown()
    assert payload is not None
    guard = [span for span in payload["spans"] if span["name"].startswith("guardrail ")]
    assert guard, [span["name"] for span in payload["spans"]]
    blocked = next(span for span in guard if span["name"] == "guardrail blocked tool result")
    assert blocked["attributes"]["pydantic_ai.guardrail.direction"] == "tool result"
    assert blocked["attributes"]["pydantic_ai.guardrail.action"] == "block"
    assert "pydantic_ai.guardrail.guard" in blocked["attributes"]
    raw = (tmp_path / "guard-spans.json").read_text(encoding="utf-8")
    assert canary not in raw  # include_content=False: blocked message/replacement omitted


def test_otlp_exporter_is_opt_in_logs_privacy_warning_and_exports(monkeypatch, tmp_path: Path, caplog) -> None:
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
    import opentelemetry.exporter.otlp.proto.http.trace_exporter as otlp_http

    exported: list = []

    class FakeOTLPExporter(SpanExporter):
        def __init__(self, endpoint=None, **kwargs):
            self.endpoint = endpoint

        def export(self, spans):
            exported.extend(spans)
            return SpanExportResult.SUCCESS

        def shutdown(self):
            return None

        def force_flush(self, timeout_millis=30000):
            return True

    monkeypatch.setattr(otlp_http, "OTLPSpanExporter", FakeOTLPExporter)
    cfg = ObservabilityConfig(
        exporter="otlp", include_content=True, endpoint="http://collector.invalid/v1/traces"
    )
    with caplog.at_level(logging.WARNING, logger="clauselens.observability"):
        session = start_tracing(cfg)
    assert session.enabled and session.exporter == "otlp"
    assert any("可能包含 prompt、工具结果与合同片段" in record.message for record in caplog.records)
    with session.span("clauselens.test_span", {"clauselens.ok": True}):
        pass
    payload = session.write_spans(tmp_path / "spans.json")
    session.shutdown()
    assert payload is not None and payload["spanCount"] == 1
    assert payload["spans"][0]["name"] == "clauselens.test_span"
    assert payload["exporter"] == "otlp" and payload["includeContent"] is True
    assert any(getattr(span, "name", None) == "clauselens.test_span" for span in exported)


def test_cli_writes_spans_artifact_and_respects_none_exporter(tmp_path: Path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from clauselens.cli import app

    runner = CliRunner()
    monkeypatch.delenv("CLAUSELENS_OTEL_EXPORTER", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    out = tmp_path / "with-spans"
    result = runner.invoke(app, ["review", str(SAMPLE), "--out", str(out)])
    assert result.exit_code == 0, result.output
    spans = json.loads((out / "spans.json").read_text(encoding="utf-8"))
    assert spans["spanCount"] >= 2
    assert {span["name"] for span in spans["spans"]} >= {"clauselens.parse", "clauselens.review"}
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["tracing"]["enabled"] is True and meta["tracing"]["exporter"] == "memory"
    assert meta["tracing"]["spansFile"] == "spans.json" and meta["tracing"]["spanCount"] == spans["spanCount"]
    assert meta["parser"]["engine"] == "builtin" and meta["parser"]["sourceFormat"] == "txt"

    monkeypatch.setenv("CLAUSELENS_OTEL_EXPORTER", "none")
    out2 = tmp_path / "no-spans"
    result2 = runner.invoke(app, ["review", str(SAMPLE), "--out", str(out2)])
    assert result2.exit_code == 0, result2.output
    assert not (out2 / "spans.json").exists()
    meta2 = json.loads((out2 / "run_meta.json").read_text(encoding="utf-8"))
    assert meta2["tracing"]["enabled"] is False and meta2["tracing"]["exporter"] == "none"
    assert "spansFile" not in meta2["tracing"]
