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
    result = runner.invoke(app, ["review", str(pdf_path), "--out", str(tmp_path / "run")])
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
