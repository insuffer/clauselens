"""CLI review → replay round trip and artifact contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
from typer.testing import CliRunner

from clauselens.cli import app

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"
runner = CliRunner()


def test_review_writes_artifacts_and_replay_rebuilds_report(tmp_path: Path) -> None:
    out = tmp_path / "runs" / "0007"
    result = runner.invoke(app, ["review", str(SAMPLE), "--out", str(out)])
    assert result.exit_code == 0, result.output
    for name in ("findings.json", "clause_tree.json", "docling.json", "run_meta.json", "render_manifest.json", "report.html", "report_context.json"):
        assert (out / name).exists(), name

    findings = json.loads((out / "findings.json").read_text(encoding="utf-8"))
    assert findings["schemaVersion"] == "1.0.0"
    assert len(findings["findings"]) == 10
    run_meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert run_meta["ruleCount"] == 10 and run_meta["findingCount"] == 10 and run_meta["exitCode"] == 0
    manifest = json.loads((out / "render_manifest.json").read_text(encoding="utf-8"))
    assert manifest["schemaVersion"] == "1.0.0" and len(manifest["htmlSha256"]) == 64

    replay_out = out / "report"
    replay = runner.invoke(app, ["replay", str(out), "--out", str(replay_out)])
    assert replay.exit_code == 0, replay.output
    replay_manifest = json.loads((replay_out / "replay_manifest.json").read_text(encoding="utf-8"))
    assert replay_manifest["modelCalled"] is False
    assert replay_manifest["schemaValid"] is True and replay_manifest["invariantsValid"] is True
    assert replay_manifest["byteIdentical"] is True
    assert replay_manifest["htmlSha256Before"] == replay_manifest["htmlSha256After"]
    assert (replay_out / "report.html").read_text(encoding="utf-8") == (out / "report.html").read_text(encoding="utf-8")


def test_review_rejects_scanned_pdf_with_exit_code_2(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page()
    pdf_path = tmp_path / "scan.pdf"
    pdf_path.write_bytes(doc.tobytes())
    doc.close()
    result = runner.invoke(app, ["review", str(pdf_path), "--out", str(tmp_path / "run"), "--parser", "builtin"])
    assert result.exit_code == 2
    assert "扫描" in result.output or "scanned_pdf" in result.output


def test_replay_detects_tampered_finding(tmp_path: Path) -> None:
    out = tmp_path / "run"
    assert runner.invoke(app, ["review", str(SAMPLE), "--out", str(out)]).exit_code == 0
    findings_path = out / "findings.json"
    payload = json.loads(findings_path.read_text(encoding="utf-8"))
    payload["findings"].pop()
    findings_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = runner.invoke(app, ["replay", str(out)])
    assert result.exit_code == 1
    manifest = json.loads((out / "report" / "replay_manifest.json").read_text(encoding="utf-8"))
    assert manifest["invariantsValid"] is False and manifest["modelCalled"] is False
    assert any("数量" in d for d in manifest["differences"])


def test_agent_review_cli_uses_runtime_and_writes_messages(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    from clauselens.runtime import agent as agent_mod
    from clauselens.runtime import models as models_mod
    from evals.fixtures.agent_trajectories import scripted_sample_agent_model

    model = scripted_sample_agent_model()

    def fake_run(parsed, **kwargs):
        kwargs.pop("model", None)
        return asyncio.run(agent_mod.run_agent_review(parsed, model=model, **kwargs))

    monkeypatch.setattr(agent_mod, "run_agent_review_sync", fake_run)
    monkeypatch.setattr(models_mod, "resolve_agent_model", lambda spec: model)

    out = tmp_path / "runs" / "agent-0007"
    result = runner.invoke(app, ["review", str(SAMPLE), "--mode", "agent", "--out", str(out), "--save-messages"])
    assert result.exit_code == 0, result.output + repr(result.exception)
    findings = json.loads((out / "findings.json").read_text(encoding="utf-8"))
    assert len(findings["findings"]) == 10
    assert [f["verdict"] for f in findings["findings"]].count("violated") == 5
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["engineMode"] == "agent"
    assert meta["model"] == "openai-chat:gpt-4.1-mini"
    assert meta["modelSettings"] == {"temperature": 0, "max_tokens": 4096}
    assert meta["budget"]["maxLlmCallsPerRule"] == 12
    assert meta["budget"]["maxToolCallsPerRule"] == 24
    assert meta["budget"]["maxToolAttemptsTotal"] == 36
    assert meta["budget"]["maxWallTimeSecondsPerRule"] == 120
    assert meta["budget"]["maxLlmCallsTotal"] == 120
    assert meta["usage"]["model_requests"] == 28
    assert meta["usage"]["tool_successes"] == 18
    assert meta["usage"]["tool_attempts"] == 18
    assert meta["usage"]["model_retry_feedbacks"] == 0
    assert meta["usage"]["provider_retries"] == 0
    assert meta["usage"]["input_tokens"] > 0 and meta["usage"]["output_tokens"] > 0
    assert meta["usage"]["estimated_cost_usd"] == 0.0
    assert meta["exitCode"] == 0 and meta["incomplete"] is False
    assert meta["ruleCount"] == 10 and meta["findingCount"] == 10

    messages = json.loads((out / "messages.json").read_text(encoding="utf-8"))
    assert messages["engine"] == "pydantic-ai"
    assert len(messages["rules"]) == 10
    assert all(rule["messages"] for rule in messages["rules"])
    serialized = json.dumps(messages, ensure_ascii=False)
    assert "quote_clause" in serialized and "record_finding" in serialized

    replay_out = out / "report"
    replay = runner.invoke(app, ["replay", str(out), "--out", str(replay_out)])
    assert replay.exit_code == 0, replay.output
    replay_manifest = json.loads((replay_out / "replay_manifest.json").read_text(encoding="utf-8"))
    assert replay_manifest["byteIdentical"] is True and replay_manifest["modelCalled"] is False


def test_agent_review_cli_without_messages_flag_omits_messages(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    from clauselens.runtime import agent as agent_mod
    from clauselens.runtime import models as models_mod
    from evals.fixtures.agent_trajectories import scripted_sample_agent_model

    model = scripted_sample_agent_model()

    def fake_run(parsed, **kwargs):
        kwargs.pop("model", None)
        return asyncio.run(agent_mod.run_agent_review(parsed, model=model, **kwargs))

    monkeypatch.setattr(agent_mod, "run_agent_review_sync", fake_run)
    monkeypatch.setattr(models_mod, "resolve_agent_model", lambda spec: model)
    out = tmp_path / "no-messages"
    result = runner.invoke(app, ["review", str(SAMPLE), "--mode", "agent", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert (out / "findings.json").exists() and (out / "run_meta.json").exists()
    assert not (out / "messages.json").exists()


def test_agent_review_cli_reports_provider_failure_as_failure(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    from pydantic_ai.exceptions import ModelTimeoutError
    from pydantic_ai.messages import ModelResponse
    from pydantic_ai.models.function import FunctionModel

    from clauselens.runtime import agent as agent_mod
    from clauselens.runtime import models as models_mod

    def respond(messages, info):
        raise ModelTimeoutError("gpt-4.1-mini", "Request timed out.")

    failing_model = FunctionModel(respond, model_name="fixture-provider-timeout")

    def fake_run(parsed, **kwargs):
        kwargs.pop("model", None)
        return asyncio.run(agent_mod.run_agent_review(parsed, model=failing_model, **kwargs))

    monkeypatch.setattr(agent_mod, "run_agent_review_sync", fake_run)
    monkeypatch.setattr(models_mod, "resolve_agent_model", lambda spec: failing_model)
    out = tmp_path / "provider-failure"
    result = runner.invoke(app, ["review", str(SAMPLE), "--mode", "agent", "--out", str(out), "--save-messages"])
    assert result.exit_code == 1
    assert "Agent 审查失败" in result.output and "ModelTimeoutError" in result.output
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["exitCode"] == 1 and meta["incomplete"] is True
    assert meta["usage"]["model_requests"] == 0 and meta["usage"]["model_error_rules"] == 10
    findings = json.loads((out / "findings.json").read_text(encoding="utf-8"))["findings"]
    assert len(findings) == 10
    assert all(f["verdict"] == "needs_human" and f["createdBy"] == "runtime" for f in findings)
    assert "ModelTimeoutError" in findings[0]["explanation"]


def test_opencode_go_model_resolution_sets_required_headers(monkeypatch) -> None:
    from pydantic_ai.models.openai import OpenAIChatModel

    from clauselens.runtime.models import _normalize_opencode_base_url, load_agent_config, resolve_agent_model

    # Console docs give the Go base URL without the OpenAI path; the resolver normalises it.
    assert _normalize_opencode_base_url("https://opencode.ai/inference/go") == "https://opencode.ai/inference/go/openai/v1"
    assert _normalize_opencode_base_url("https://opencode.ai/inference/go/openai/v1/") == "https://opencode.ai/inference/go/openai/v1"

    monkeypatch.setenv("OPENAI_API_KEY", "oc_sk_unit_test_placeholder")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://opencode.ai/inference/go")
    monkeypatch.setenv("CLAUSELENS_MODEL", "openai-chat:deepseek-v4.1-flash")
    cfg = load_agent_config()
    assert cfg.model == "openai-chat:deepseek-v4.1-flash"
    resolved = resolve_agent_model(cfg.model)
    assert isinstance(resolved, OpenAIChatModel)
    assert resolved.model_name == "deepseek-v4.1-flash"
    assert str(resolved.base_url).rstrip("/") == "https://opencode.ai/inference/go/openai/v1"
    client = resolved.provider.client
    headers = dict(client.default_headers)
    assert headers["User-Agent"] == "ClauseLens/0.4.1"
    assert str(headers["x-opencode-session"]).startswith("ses_")
    assert len(str(headers["x-opencode-session"])) == 28


def test_agent_config_and_provider_resolution(monkeypatch) -> None:
    from clauselens.runtime.models import load_agent_config, resolve_agent_model

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-placeholder")
    monkeypatch.delenv("CLAUSELENS_MODEL", raising=False)
    cfg = load_agent_config()
    assert cfg.model == "openai-chat:gpt-4.1-mini"
    assert cfg.model_settings == {"temperature": 0, "max_tokens": 4096}
    assert cfg.budget.max_llm_calls_per_rule == 12 and cfg.budget.max_cost_usd_total == 0.15
    assert cfg.budget.max_tool_calls_per_rule == 24
    assert cfg.budget.max_tool_attempts_total == 36
    assert cfg.budget.max_wall_time_seconds_per_rule == 120
    assert cfg.budget.max_llm_calls_total == 120
    resolved = resolve_agent_model(cfg.model)
    assert type(resolved).__name__ == "OpenAIChatModel"
    # CLI override > env override > config file.
    monkeypatch.setenv("CLAUSELENS_MODEL", "openai-chat:gpt-4.1")
    assert load_agent_config().model == "openai-chat:gpt-4.1"
    assert load_agent_config(model_override="openai-chat:gpt-4.1-mini").model == "openai-chat:gpt-4.1-mini"
    try:
        resolve_agent_model("no-such-provider:model")
    except RuntimeError as exc:
        assert "无法初始化模型" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("unknown provider must fail clearly")


def test_schema_export_command(tmp_path: Path) -> None:
    result = runner.invoke(app, ["schemas", "--out", str(tmp_path / "schemas")])
    assert result.exit_code == 0
    files = sorted(p.name for p in (tmp_path / "schemas").glob("*.json"))
    assert files == [
        "evidence.schema.json",
        "finding.schema.json",
        "negative_evidence.schema.json",
        "playbook.schema.json",
        "render_manifest.schema.json",
        "replay_manifest.schema.json",
        "run_meta.schema.json",
    ]
