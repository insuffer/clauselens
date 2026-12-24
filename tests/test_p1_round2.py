"""P1 round 2: CUAD layer, pass^k, cross-page tables, bbox provenance,
metrics-lite, code sender pipeline, tool guard, legacy-password deadline."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clauselens import reports
from clauselens.api import create_app
from clauselens.document.parser import TextBlock
from clauselens.document.tables import merge_cross_page_tables
from clauselens.evaluation.cuad import CuadSpan, evaluate_predictions, load_cuad, span_prf
from clauselens.evaluation.stability import RunRecord, cost_latency_summary, pass_at_k, stability_markdown
from clauselens.runtime.code_sender import LogCodeSender, code_sender_from_env, mask_destination
from clauselens.runtime.metrics_lite import MetricsLite, route_template, structured_log_line
from clauselens.runtime.tool_policy import CircuitOpenError, ToolGuard
from clauselens.store import LegacyPasswordExpired, Store, legacy_password_deadline

DEMO = "lin.zhiyuan@xinghe-tech.cn"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(store=Store(tmp_path / "data")))


def _admin_token(client: TestClient) -> str:
    res = client.post("/api/auth/login", json={"account": DEMO, "password": "hengqi2025"})
    assert res.status_code == 200, res.text
    return res.json()["token"]


# --------------------------------------------------------------------- CUAD
def _cuad_fixture(tmp_path: Path) -> Path:
    context = "This Agreement is governed by the laws of Delaware. Term is three years."
    payload = {
        "data": [
            {
                "title": "FixtureCo",
                "paragraphs": [
                    {
                        "context": context,
                        "qas": [
                            {
                                "question": 'Highlight the parts (if any) of this contract related to "Governing Law" that should be reviewed by a lawyer.',
                                "answers": [{"text": "governed by the laws of Delaware", "answer_start": context.index("governed")}],
                                "is_impossible": False,
                            },
                            {
                                "question": 'Highlight the parts (if any) of this contract related to "Non-Compete" that should be reviewed by a lawyer.',
                                "answers": [],
                                "is_impossible": True,
                            },
                        ],
                    }
                ],
            }
        ]
    }
    path = tmp_path / "CUAD_v1.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_cuad_loader_and_span_metrics(tmp_path: Path) -> None:
    dataset = load_cuad(_cuad_fixture(tmp_path))
    assert dataset.categories == ["Governing Law", "Non-Compete"]
    gold = dataset.questions[0].gold_spans[0]
    result = evaluate_predictions(dataset, {("FixtureCo", "Governing Law"): [gold]})
    assert result["overall"]["f1"] == 1.0
    assert "中文" in result["boundary"]
    # Predicting on an impossible question is a false positive.
    fp = evaluate_predictions(dataset, {("FixtureCo", "Non-Compete"): [CuadSpan(0, 4)]})
    assert fp["overall"]["fp"] == 1
    # Exact vs overlap semantics.
    near = CuadSpan(gold.start, gold.end - 2)
    assert span_prf([gold], [near], mode="exact")["tp"] == 0
    assert span_prf([gold], [near], mode="overlap", iou_threshold=0.5)["tp"] == 1
    assert span_prf([], [])["f1"] == 1.0


def test_cuad_path_unconfigured_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUSELENS_CUAD_PATH", raising=False)
    with pytest.raises(FileNotFoundError):
        load_cuad()


# ------------------------------------------------------------------- pass^k
def test_pass_at_k_and_cost_table() -> None:
    records = []
    for item in range(4):
        for run in range(3):
            verdict = "ok" if not (item == 3 and run == 2) else "violated"
            records.append(RunRecord(f"i{item}", "model-a", verdict, "ok", 100, 10, 50.0))
    records.append(RunRecord("i0", "model-b", None, "ok", 0, 0, 0.0, error="timeout"))
    records.append(RunRecord("i0", "model-b", "ok", "ok", 100, 10, 40.0))
    records.append(RunRecord("i0", "model-b", "ok", "ok", 100, 10, 40.0))
    stats = pass_at_k(records)
    assert stats["model-a"]["passAtK"] == pytest.approx(0.75)
    assert stats["model-a"]["agreement"] == pytest.approx(0.75)
    assert stats["model-b"]["errors"] == 1  # missing counts as failure, not dropped
    assert stats["model-b"]["passAtK"] == 0.0
    costs = cost_latency_summary(records)
    assert costs["model-a"]["cost"] is None  # no unit price -> unknown, never invented
    priced = cost_latency_summary(records, price_per_1k_input=1.0, price_per_1k_output=2.0)
    assert priced["model-a"]["cost"] == pytest.approx(1.2 + 0.24)
    table = stability_markdown(stats, costs)
    assert "model-a" in table and "未知" in table
    with pytest.raises(ValueError):
        pass_at_k(records + [RunRecord("i9", "model-a", "ok", "ok")])
    # k=1 degenerates to single-run accuracy; denominator is item count.
    single = [RunRecord(f"i{i}", "m", "ok" if i < 3 else "violated", "ok") for i in range(4)]
    stats1 = pass_at_k(single, k=1)["m"]
    assert stats1["items"] == 4 and stats1["passAtK"] == pytest.approx(0.75)
    assert stats1["passAtK"] == pytest.approx(stats1["singleRunAccuracy"])


# ------------------------------------------------------------- cross-page tbl
def test_cross_page_table_repeated_header_dropped() -> None:
    blocks = [
        TextBlock("第一条 价款", page=1),
        TextBlock("项目 | 金额 | 备注", page=1),
        TextBlock("设备 | 100 | 含税", page=1),
        TextBlock("项目 | 金额 | 备注", page=2),
        TextBlock("安装 | 20 | -", page=2),
        TextBlock("第二条 交付", page=2),
    ]
    merged, warnings = merge_cross_page_tables(blocks)
    texts = [b.text for b in merged]
    assert texts.count("项目 | 金额 | 备注") == 1
    assert "安装 | 20 | -" in texts
    assert any("重复表头已去除" in w for w in warnings)
    # Kept row keeps its own page provenance.
    assert next(b for b in merged if b.text.startswith("安装")).page == 2


def test_cross_page_table_ambiguous_not_merged() -> None:
    blocks = [
        TextBlock("项目 | 金额", page=1),
        TextBlock("设备 | 100", page=1),
        TextBlock("安装 | 20 | 多一列", page=2),
    ]
    merged, warnings = merge_cross_page_tables(blocks)
    assert len(merged) == 3
    assert any("未做合并" in w for w in warnings)


# --------------------------------------------------------------------- bbox
def test_report_html_evidence_page_bbox_attrs(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    detail = store.get_contract("ct_ccl_01")
    assert detail is not None and detail["risks"]
    detail["risks"][0]["evidence"] = [
        {
            "handle": "E1",
            "normalizedQuote": "乙方应于三十日内付款。",
            "loc": {"page": 3, "bbox": [0.1, 0.2, 0.9, 0.25]},
        }
    ]
    html = reports.render_report_html(detail)
    assert 'data-page="3"' in html
    assert 'data-bbox="0.1000,0.2000,0.9000,0.2500"' in html
    assert "第 3 页" in html


# ------------------------------------------------------------------ metrics
def test_metrics_lite_and_structured_log() -> None:
    metrics = MetricsLite()
    metrics.record_request("GET", "/api/contracts/ct_1234567890abcd", 200, 12.0)
    metrics.record_request("GET", "/api/contracts/ct_1234567890abcd", 500, 30.0)
    metrics.record_review(model_requests=5, input_tokens=1000, output_tokens=100)
    snap = metrics.snapshot()
    assert snap["requestsTotal"] == 2 and snap["errors5xx"] == 1
    assert snap["estimatedCost"] is None
    assert snap["inputTokens"] == 1000
    assert route_template("/api/contracts/ct_1234567890abcd") == "/api/contracts/{id}"
    line = json.loads(structured_log_line(method="GET", path="/api/health?token=secret", status=200, latency_ms=1.0))
    assert "secret" not in json.dumps(line)


def test_metrics_lite_admin_only(client: TestClient) -> None:
    assert client.get("/api/metrics-lite").status_code == 401
    token = _admin_token(client)
    res = client.get("/api/metrics-lite", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["requestsTotal"] >= 1


# -------------------------------------------------------------- code sender
def test_code_sender_masking_and_factory() -> None:
    assert mask_destination("lin.zhiyuan@xinghe-tech.cn") == "l***@xinghe-tech.cn"
    assert mask_destination("13812345678") == "138****78"
    assert code_sender_from_env({}).channel == "null"
    assert code_sender_from_env({"CLAUSELENS_CODE_SENDER": "log"}).channel == "log"
    result = LogCodeSender().send(DEMO, "123456")
    assert result.delivered is False  # dev sender never claims delivery


def test_send_code_pipeline_stores_hashed_single_use(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CLAUSELENS_CODE_SENDER", "log")
    res = client.post("/api/auth/send-code", json={"account": "nobody@example.com"})
    assert res.status_code == 200 and "demoCode" not in res.json()
    # Existing non-demo user: code is generated+stored hashed; we cannot read
    # it back (log sender redacts), so verify store mechanics directly.
    store = Store(tmp_path / "data2")
    user = store.get_user_for_login(DEMO)
    assert user is not None
    store.create_auth_code(user["id"], "424242")
    assert store.consume_auth_code(user["id"], "000000") is False
    assert store.consume_auth_code(user["id"], "424242") is True
    assert store.consume_auth_code(user["id"], "424242") is False  # single use


# --------------------------------------------------------------- tool guard
def test_tool_guard_idempotency_and_circuit() -> None:
    guard = ToolGuard("ext", failure_threshold=2, reset_seconds=60)
    calls = {"n": 0}

    def ok() -> str:
        calls["n"] += 1
        return "done"

    assert guard.call(ok, idempotency_key="k1") == "done"
    assert guard.call(ok, idempotency_key="k1") == "done"
    assert calls["n"] == 1  # cached, not re-executed

    def boom() -> str:
        raise RuntimeError("down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            guard.call(boom)
    assert guard.circuit_open
    with pytest.raises(CircuitOpenError):
        guard.call(ok)


# ------------------------------------------------------- legacy pwd deadline
def test_legacy_password_deadline_mechanism(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert legacy_password_deadline({}) is None
    assert legacy_password_deadline({"CLAUSELENS_LEGACY_PASSWORD_DEADLINE": "not-a-date"}) is None
    store = Store(tmp_path / "data")
    user = store.get_user_for_login(DEMO)
    assert user is not None
    legacy = hashlib.sha256("hengqi::hengqi2025".encode()).hexdigest()
    with store.connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (legacy, user["id"]))
    # No deadline configured: transparent upgrade still works, nobody locked.
    monkeypatch.delenv("CLAUSELENS_LEGACY_PASSWORD_DEADLINE", raising=False)
    assert store.verify_login(DEMO, "hengqi2025") is not None
    # Reset to legacy, set a past deadline: correct password -> reset required.
    with store.connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (legacy, user["id"]))
    monkeypatch.setenv("CLAUSELENS_LEGACY_PASSWORD_DEADLINE", "2020-01-01")
    with pytest.raises(LegacyPasswordExpired):
        store.verify_login(DEMO, "hengqi2025")
    # Wrong password still just fails (no existence leak via the new path).
    assert store.verify_login(DEMO, "wrong") is None


def test_login_legacy_deadline_returns_403(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    store = client.app.state.store  # type: ignore[attr-defined]
    user = store.get_user_for_login(DEMO)
    legacy = hashlib.sha256("hengqi::hengqi2025".encode()).hexdigest()
    with store.connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (legacy, user["id"]))
    monkeypatch.setenv("CLAUSELENS_LEGACY_PASSWORD_DEADLINE", "2020-01-01")
    res = client.post("/api/auth/login", json={"account": DEMO, "password": "hengqi2025"})
    assert res.status_code == 403
    assert "重置密码" in res.json()["detail"]
