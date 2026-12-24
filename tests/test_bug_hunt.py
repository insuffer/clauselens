"""Regression tests for the 2026-12-24 deep bug hunt.

Each test pins a reproduced bug: SPA prefix traversal, settings poisoning,
numeric substring matching, PII slice bypass, report freeze, manual-review
exclusivity, review idempotency, ToolGuard in-flight dedup, budget
validation, orphan uploads, parser amplification caps, control chars.
"""

from __future__ import annotations

import io
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clauselens.api import create_app
from clauselens.document.parser import DocumentRejected, normalize_text, parse_contract_bytes
from clauselens.runtime.agent import NumericSubmission, _numeric_mentioned
from clauselens.runtime.budget import RuleBudget
from clauselens.runtime.privacy import PIIMasker
from clauselens.runtime.tool_policy import IdempotencyConflictError, ToolGuard
from clauselens.store import Store

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"


@pytest.fixture()
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data")


@pytest.fixture()
def client(store: Store) -> TestClient:
    return TestClient(create_app(store=store))


@pytest.fixture()
def auth(client: TestClient) -> dict[str, str]:
    res = client.post(
        "/api/auth/login",
        json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# ---------------------------------------------------------------- SPA / auth


def test_spa_sibling_prefix_traversal_blocked(tmp_path: Path, monkeypatch) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    secret_dir = tmp_path / "dist-secret"
    secret_dir.mkdir()
    (secret_dir / "secret.txt").write_text("TOPSECRET", encoding="utf-8")
    monkeypatch.setenv("HENGQI_WEB_DIST", str(dist))
    client = TestClient(create_app(store=Store(tmp_path / "data")))
    for path in ("/..%2fdist-secret%2fsecret.txt", "/%2e%2e/dist-secret/secret.txt"):
        res = client.get(path)
        assert "TOPSECRET" not in res.text


def test_forgot_wording_does_not_enumerate(client: TestClient) -> None:
    known = client.post("/api/auth/forgot", json={"account": "lin.zhiyuan@xinghe-tech.cn"})
    unknown = client.post("/api/auth/forgot", json={"account": "nobody@example.com"})
    assert known.json()["message"] == unknown.json()["message"]


def test_demo_request_field_length_capped(client: TestClient) -> None:
    res = client.post("/api/auth/demo-request", json={"name": "x" * 5000, "phone": "13800138000"})
    assert res.status_code == 422


# ------------------------------------------------------------------- settings


def test_settings_poisoning_rejected(client: TestClient, auth: dict[str, str]) -> None:
    for payload in (
        {"dataRetentionDays": 10_000_000_000},
        {"dataRetentionDays": True},
        {"dataRetentionDays": 1},
        {"workspaceName": [[["deep"]]]},
        {"workspaceName": "x" * 5000},
        {"autoGenerateReport": "yes"},
    ):
        res = client.put("/api/settings", headers=auth, json=payload)
        assert res.status_code == 422, payload
    # Login/audit paths still healthy after the rejected writes.
    assert client.get("/api/settings", headers=auth).status_code == 200
    ok = client.put("/api/settings", headers=auth, json={"dataRetentionDays": 90})
    assert ok.status_code == 200


# -------------------------------------------------------------- numeric / PII


@pytest.mark.parametrize(
    ("value", "unit", "quote", "expected"),
    [
        (5, "percent", "违约金上限为合同总额的15%", False),
        (15, "percent", "违约金上限为合同总额的15%", True),
        (30, "day", "逾期超过130天", False),
        (130, "day", "逾期超过130天", True),
        (1, "month", "期限12个月", False),
        (5.5, "percent", "上限15.5%", False),
        (5, "percent", "第5条约定上限15%", False),
        (30, "day", "发票后三十（30）日内支付", True),
        (15, "percent", "违约金为百分之十五", True),
    ],
)
def test_numeric_mentioned_exact_token(value, unit, quote, expected) -> None:
    assert _numeric_mentioned(value, unit, quote) is expected


def test_numeric_submission_rejects_bool_and_str() -> None:
    with pytest.raises(Exception):
        NumericSubmission(raw_value=True, unit="percent")
    with pytest.raises(Exception):
        NumericSubmission(raw_value="15", unit="percent")


def test_pii_variants_masked() -> None:
    masker = PIIMasker()
    for raw in (
        "138 0013 8000",
        "138-0013-8000",
        "+86-138-0013-8000",
        "008613800138000",
        "（138）00138000",
        "１３８００１３８０００",
        "010-12345678",
        "400-123-4567",
        "a @ example.com",
        "a＠example.com",
    ):
        masked = masker.mask(f"联系 {raw} 结束")
        assert raw not in masked, raw
        assert "00138000" not in masked and "0013" not in masked
    address = masker.mask("地址：北京市朝阳区建国路1号，3栋502室。")
    assert "3栋502室" not in address
    assert "建国路" not in masker.mask("住址北京市海淀区中关村大街27号")


def test_pii_token_not_deterministic_across_maskers() -> None:
    a = PIIMasker().mask("13800138000")
    b = PIIMasker().mask("13800138000")
    assert a != b  # per-run salt: no offline enumeration from the token


# --------------------------------------------------------------------- budget


def test_budget_malformed_and_override_ceiling() -> None:
    for bad in (
        {"maxCostUsdTotal": float("nan")},
        {"maxCostUsdTotal": float("inf")},
        {"maxLlmCallsTotal": [1]},
        {"maxLlmCallsTotal": True},
        {"maxLlmCallsTotal": 1.9},
        {"maxLlmCallsTotal": "12"},
        {"maxLlmCallsTotal": 10**18},
        {"maxCostUsdTotal": 0},  # cannot disable operator cost cap
    ):
        with pytest.raises(ValueError):
            RuleBudget().with_overrides(bad)
    assert RuleBudget().with_overrides({"maxLlmCallsTotal": 10}).max_llm_calls_total == 10


def test_budget_malformed_via_api_is_422_not_500(client: TestClient, auth: dict[str, str]) -> None:
    res = client.post(
        "/api/reviews",
        headers=auth,
        data={"text": SAMPLE.read_text(encoding="utf-8"), "budget": '{"maxLlmCallsTotal": [1]}'},
    )
    assert res.status_code == 422


# ------------------------------------------------------------------ ToolGuard


def test_tool_guard_inflight_dedup_and_fingerprint_conflict() -> None:
    guard = ToolGuard(name="t")
    calls = {"n": 0}

    def slow() -> str:
        calls["n"] += 1
        time.sleep(0.2)
        return f"result-{calls['n']}"

    results: list[str] = []
    threads = [
        threading.Thread(
            target=lambda: results.append(
                guard.call(slow, idempotency_key="k1", fingerprint="fp-a")
            )
        )
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls["n"] == 1
    assert results == ["result-1", "result-1"]
    with pytest.raises(IdempotencyConflictError):
        guard.call(slow, idempotency_key="k1", fingerprint="fp-b")


# ------------------------------------------------------- reviews / idempotency


def test_review_idempotency_replay_and_conflict(
    client: TestClient, auth: dict[str, str], store: Store
) -> None:
    text = SAMPLE.read_text(encoding="utf-8")
    headers = {**auth, "Idempotency-Key": "key-1"}
    first = client.post("/api/reviews", headers=headers, data={"text": text})
    assert first.status_code == 200, first.text
    second = client.post("/api/reviews", headers=headers, data={"text": text})
    assert second.status_code == 200
    assert second.json()["contract"]["id"] == first.json()["contract"]["id"]
    assert second.json().get("idempotentReplay") is True
    conflict = client.post(
        "/api/reviews", headers=headers, data={"text": text + "\n第九十九条 补充约定内容。"}
    )
    assert conflict.status_code == 409


def test_failed_upload_leaves_no_orphan_file(
    client: TestClient, auth: dict[str, str], store: Store
) -> None:
    before = set(store.uploads_dir.iterdir())
    res = client.post(
        "/api/reviews",
        headers=auth,
        files={"file": ("bad.pdf", b"not a pdf at all", "application/pdf")},
    )
    assert res.status_code == 400
    assert set(store.uploads_dir.iterdir()) == before


def test_control_chars_stripped_before_storage(
    client: TestClient, auth: dict[str, str]
) -> None:
    text = "第一条 总则\x00\x01\x02 本合同自签署之日起生效，双方应诚信履行。\n第二条 价款 合同总价为人民币十万元整。"
    res = client.post(
        "/api/reviews",
        headers=auth,
        files={"file": ("c.txt", text.encode("utf-8"), "text/plain")},
    )
    assert res.status_code == 200, res.text
    contract_id = res.json()["contract"]["id"]
    download = client.get(f"/api/contracts/{contract_id}/download?format=word", headers=auth)
    assert download.status_code == 200
    assert normalize_text("a\x00b\x1fc") == "abc"


# --------------------------------------------------------------------- parser


def test_docx_gridspan_cap() -> None:
    from docx import Document

    doc = Document()
    table = doc.add_table(rows=1, cols=1)
    cell = table.cell(0, 0)
    cell.text = "第一条 测试条款内容足够长用于解析。"
    tc_pr = cell._tc.get_or_add_tcPr()
    from docx.oxml.ns import qn
    from lxml import etree

    grid_span = etree.SubElement(tc_pr, qn("w:gridSpan"))
    grid_span.set(qn("w:val"), "100000")
    buf = io.BytesIO()
    doc.save(buf)
    with pytest.raises(DocumentRejected):
        parse_contract_bytes(buf.getvalue(), "bomb.docx")


def test_docx_oversized_part_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "x" * (33 * 1024 * 1024))
    with pytest.raises(DocumentRejected):
        parse_contract_bytes(buf.getvalue(), "bomb.docx")


def test_extracted_char_cap() -> None:
    text = "\n".join(f"第{i}条 条款内容。" + "填充" * 100 for i in range(1, 20000))
    with pytest.raises(DocumentRejected):
        parse_contract_bytes(text.encode("utf-8"), "big.txt")


# ------------------------------------------------- manual review / report freeze


def _seed_manual_item(store: Store, contract_id: str = "ct_ccl_01") -> str:
    import uuid

    item_id = f"mr_{uuid.uuid4().hex[:8]}"
    with store._lock, store.connect() as conn:  # noqa: SLF001
        risk = conn.execute(
            "SELECT rule_id FROM risks WHERE contract_id = ? LIMIT 1", (contract_id,)
        ).fetchone()
        conn.execute(
            "INSERT INTO manual_review_items (id, tenant_id, contract_id, rule_id, rule_title, "
            "reason_code, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (item_id, "t_xinghe", contract_id, risk["rule_id"], "t", "insufficient_evidence",
             "pending", "2026-12-24T00:00:00", "2026-12-24T00:00:00"),
        )
    return item_id


def test_manual_review_claim_exclusive_and_terminal_immutable(store: Store) -> None:
    item_id = _seed_manual_item(store)
    store.claim_manual_review(item_id, "甲")
    with pytest.raises(ValueError):
        store.claim_manual_review(item_id, "乙")
    with pytest.raises(ValueError):
        store.resolve_manual_review(item_id, verdict="ok", resolved_by="乙")
    store.resolve_manual_review(item_id, verdict="ok", resolved_by="甲")
    with pytest.raises(ValueError):
        store.update_manual_review(item_id, note="改终态备注")


def test_confirm_blocked_by_pending_and_snapshot_frozen(
    client: TestClient, auth: dict[str, str], store: Store
) -> None:
    item_id = _seed_manual_item(store)
    report = client.post("/api/contracts/ct_ccl_01/report", headers=auth).json()["report"]
    blocked = client.post(f"/api/reports/{report['id']}/confirm", headers=auth)
    assert blocked.status_code == 409
    store.claim_manual_review(item_id, "林知远")
    store.resolve_manual_review(item_id, verdict="ok", resolved_by="林知远")
    confirmed = client.post(f"/api/reports/{report['id']}/confirm", headers=auth)
    assert confirmed.status_code == 200, confirmed.text
    first = client.get(f"/api/reports/{report['id']}/download?format=html", headers=auth)
    # Mutate live data after confirmation; download must not change.
    with store._lock, store.connect() as conn:  # noqa: SLF001
        conn.execute("UPDATE contracts SET title = '被篡改的标题' WHERE id = 'ct_ccl_01'")
    second = client.get(f"/api/reports/{report['id']}/download?format=html", headers=auth)
    assert first.content == second.content
    assert "被篡改的标题" not in second.text


def test_workspace_less_tenant_serializes(store: Store) -> None:
    user = {
        "id": "u_x", "name": "x", "role": "r", "role_code": "viewer",
        "email": "x@example.com", "phone": "", "avatar_initial": "x",
        "tenant_id": "t_no_workspace",
    }
    serialized = store.serialize_user(user)
    assert serialized["workspace"]["quotaTotal"] is not None


def test_auth_code_single_use_cas(store: Store) -> None:
    store.create_auth_code("u_001", "123456")
    results: list[bool] = []
    threads = [
        threading.Thread(target=lambda: results.append(store.consume_auth_code("u_001", "123456")))
        for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1
