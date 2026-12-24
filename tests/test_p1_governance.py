"""P1: auth rate limiting, tool-governance policy layer, --allow-partial."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from clauselens.api import create_app
from clauselens.cli import app as cli_app
from clauselens.document import DocumentRejected, parse_contract_bytes
from clauselens.runtime.tool_policy import TOOL_REGISTRY, check_tool_call
from clauselens.store import Store

DEMO = "lin.zhiyuan@xinghe-tech.cn"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(store=Store(tmp_path / "data")))


# ---------------------------------------------------------------- rate limit
def test_login_rate_limit_returns_429_with_retry_after(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUSELENS_RATE_LIMIT_LOGIN", "3")
    for _ in range(3):
        res = client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"})
        assert res.status_code == 401
    res = client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"})
    assert res.status_code == 429
    assert int(res.headers["Retry-After"]) > 0


def test_successful_login_clears_rate_limit_bucket(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUSELENS_RATE_LIMIT_LOGIN", "2")
    assert client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"}).status_code == 401
    ok = client.post("/api/auth/login", json={"account": DEMO, "password": "hengqi2025"})
    assert ok.status_code == 200
    # Bucket cleared on success: two more failures allowed before limiting.
    assert client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"account": DEMO, "password": "wrong"}).status_code == 429


def test_send_code_rate_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUSELENS_RATE_LIMIT_SEND_CODE", "2")
    for _ in range(2):
        assert client.post("/api/auth/send-code", json={"account": DEMO}).status_code == 200
    assert client.post("/api/auth/send-code", json={"account": DEMO}).status_code == 429


def test_rate_limit_store_window_and_hashing(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    assert store.check_and_record_auth_attempt("login", "1.2.3.4|a@b.c", limit=2, window_seconds=60, now=1000.0) is None
    assert store.check_and_record_auth_attempt("login", "1.2.3.4|a@b.c", limit=2, window_seconds=60, now=1001.0) is None
    retry = store.check_and_record_auth_attempt("login", "1.2.3.4|a@b.c", limit=2, window_seconds=60, now=1002.0)
    assert retry == 58
    # Window slides: after expiry the attempt is allowed again.
    assert store.check_and_record_auth_attempt("login", "1.2.3.4|a@b.c", limit=2, window_seconds=60, now=1061.0) is None
    # Raw key is never persisted.
    with store.connect() as conn:
        rows = conn.execute("SELECT key_hash FROM auth_attempts").fetchall()
    assert rows and all("a@b.c" not in r["key_hash"] for r in rows)


# ------------------------------------------------------------- tool policy
def test_tool_registry_covers_five_tools_with_single_write() -> None:
    assert set(TOOL_REGISTRY) == {
        "list_outline", "get_clause", "search_clauses", "quote_clause", "record_finding",
    }
    writes = [name for name, spec in TOOL_REGISTRY.items() if spec.side_effect == "write"]
    assert writes == ["record_finding"]


def test_tool_policy_denies_unregistered_and_audits() -> None:
    audit: list[dict[str, object]] = []
    assert check_tool_call("list_outline", audit=audit).allowed
    denied = check_tool_call("shell_exec", audit=audit)
    assert not denied.allowed and denied.reason == "unregistered_tool"
    assert [e["decision"] for e in audit] == ["allow", "deny"]
    assert audit[1]["tool"] == "shell_exec"


# ------------------------------------------------------------ allow-partial
def _mixed_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    text = (
        "第一条 合同标的\n"
        + "甲方购买乙方设备，规格型号以附件清单为准，数量与单价在附件中逐项列明，双方确认无误。" * 6
        + "\n第二条 价款与支付\n"
        + "合同总价含税，买方在验收合格后三十日内支付全部价款，逾期按日万分之五支付违约金。" * 6
    )
    page.insert_textbox(pymupdf.Rect(50, 50, 550, 780), text, fontsize=11, fontname="china-s")
    doc.new_page()  # blank page = suspected scanned/image page
    data = doc.tobytes()
    doc.close()
    return data


def test_mixed_scanned_pdf_rejected_by_default() -> None:
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(_mixed_pdf(), "mixed.pdf", engine="builtin")
    assert info.value.code == "scanned_pdf"


def test_allow_partial_marks_partial_and_warns() -> None:
    parsed = parse_contract_bytes(_mixed_pdf(), "mixed.pdf", engine="builtin", allow_partial=True)
    assert parsed.partial is True
    assert parsed.scanned_pages == [2]
    assert any("部分审查" in w for w in parsed.warnings)
    assert parsed.clauses


def test_allow_partial_still_rejects_fully_scanned_pdf() -> None:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    with pytest.raises(DocumentRejected):
        parse_contract_bytes(data, "blank.pdf", engine="builtin", allow_partial=True)


def test_cli_allow_partial_exits_3_and_records_partial(tmp_path: Path) -> None:
    contract = tmp_path / "mixed.pdf"
    contract.write_bytes(_mixed_pdf())
    out = tmp_path / "run"
    result = CliRunner().invoke(
        cli_app,
        ["review", str(contract), "--parser", "builtin", "--allow-partial", "--out", str(out)],
    )
    assert result.exit_code == 3, result.output
    import json

    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["parser"]["partial"] is True
    assert meta["parser"]["scannedPages"] == [2]
    assert meta["incomplete"] is True
    assert "部分审查" in (out / "report.html").read_text(encoding="utf-8")
