"""API smoke and contract tests against an isolated temporary store."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from clauselens import seed_data
from clauselens.api import create_app
from clauselens.runtime.budget import RuleBudget
from clauselens.store import Store

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    store = Store(tmp_path / "data")
    app = create_app(store=store)
    return TestClient(app)


@pytest.fixture()
def auth(client: TestClient) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"})
    assert res.status_code == 200, res.text
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _blank_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def test_health_and_authentication(client: TestClient) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "wrong"}).status_code == 401
    bad_code = client.post("/api/auth/login-code", json={"account": "lin.zhiyuan@xinghe-tech.cn", "code": "000000"})
    assert bad_code.status_code == 401
    sent = client.post("/api/auth/send-code", json={"account": "lin.zhiyuan@xinghe-tech.cn"})
    assert sent.status_code == 200 and sent.json()["demoCode"] == "888888"
    code_login = client.post("/api/auth/login-code", json={"account": "lin.zhiyuan@xinghe-tech.cn", "code": "888888"})
    assert code_login.status_code == 200
    token = code_login.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["user"]["name"] == "林知远"
    assert client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_seeded_dashboard_contract(client: TestClient, auth: dict[str, str]) -> None:
    dash = client.get("/api/dashboard", headers=auth).json()
    assert "0 份合同等待审查" in dash["greeting"]
    assert "7 份高风险报告待确认" in dash["greeting"]
    assert [s["value"] for s in dash["stats"]] == ["7", "45", seed_data.ANALYTICS["avgReviewTime"], "35.7"]
    assert [s["unit"] for s in dash["stats"]] == ["份", "条", "毫秒", "%"]
    assert [s["delta"] for s in dash["stats"]] == [
        "CCL-DRR 7 类测试样本",
        "高风险 18 条",
        "确定性引擎本地实测",
        "25/70 条规则通过",
    ]
    assert dash["taskTotal"] == 7 and len(dash["recentTasks"]) == 5
    assert dash["riskDistribution"] == {
        "total": 45, "high": 18, "medium": 21, "low": 6,
        "note": "共 45 条 · 高风险 18 条（40.0%）",
    }
    assert len(dash["trend"]) == 6 and dash["quota"] == {"used": 7, "total": 200}

    detail = client.get("/api/contracts/ct_ccl_01", headers=auth).json()
    assert detail["title"] == "技术开发与知识产权合同（CCL-DRR-01）"
    assert detail["meta"]["source"] == "CCL-DRR 测试样本"
    assert detail["riskScore"] == 88
    summary = detail["riskSummary"]
    assert (summary["total"], summary["high"], summary["medium"], summary["low"]) == (5, 2, 2, 1)
    assert [(t["name"], t["count"]) for t in summary["types"]] == [
        ("责任与赔偿", 2), ("争议解决", 1), ("付款结算", 1), ("知识产权", 1),
    ]
    assert [(r["clauseLabel"], r["title"], r["riskLevel"]) for r in detail["risks"][:5]] == [
        ("第 2 条", "知识产权归属与许可", "high"),
        ("合同全文", "违约金上限不低于合同总额的 20%", "high"),
        ("合同全文", "约定迟延付款利息或违约金", "medium"),
        ("第 4 条", "知识产权瑕疵解除权", "medium"),
        ("合同全文", "明确约定适用中华人民共和国法律", "low"),
    ]
    assert detail["suggestionTotal"] == 5
    assert [s["title"] for s in detail["suggestions"][:2]] == [
        "第 2 条 · 定制开发成果知识产权应归甲方",
        "合同全文 · 违约金上限不低于合同总额的 20%",
    ]
    assert len(detail["risks"][0]["evidence"]) == 1
    assert detail["risks"][0]["evidence"][0]["normalizedQuote"] in detail["risks"][0]["clauseText"]


def test_adopt_suggestion_toggles_and_persists(client: TestClient, auth: dict[str, str]) -> None:
    detail = client.get("/api/contracts/ct_ccl_01", headers=auth).json()
    suggestion_id = detail["suggestions"][0]["id"]
    res = client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=auth, json={"adopted": True})
    assert res.status_code == 200
    body = res.json()
    assert body["suggestion"]["adopted"] is True
    assert body["contract"]["adoptedCount"] == 1
    detail = client.get("/api/contracts/ct_ccl_01", headers=auth).json()
    assert next(s for s in detail["suggestions"] if s["id"] == suggestion_id)["adopted"] is True
    toggled = client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=auth, json={"adopted": False}).json()
    assert toggled["suggestion"]["adopted"] is False
    # Body-less toggle is rejected: retries must not flip the state back.
    assert client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=auth, json={}).status_code == 422
    assert client.post("/api/contracts/ct_ccl_01/suggestions/nope/adopt", headers=auth, json={"adopted": True}).status_code == 404


def test_upload_review_creates_contract_and_updates_analytics(client: TestClient, auth: dict[str, str]) -> None:
    files = {"file": ("软件合同.txt", SAMPLE.read_bytes(), "text/plain")}
    res = client.post("/api/reviews", headers=auth, files=files, data={"title": "接口上传测试合同"})
    assert res.status_code == 200, res.text
    payload = res.json()
    contract = payload["contract"]
    assert contract["title"] == "接口上传测试合同"
    assert contract["meta"]["isDynamic"] is True
    assert contract["riskSummary"]["total"] == 5
    assert (contract["riskSummary"]["high"], contract["riskSummary"]["medium"], contract["riskSummary"]["low"]) == (2, 2, 1)
    assert contract["riskScore"] == 88
    assert len(contract["suggestions"]) == 5
    assert contract["basicInfo"][1] == {"label": "合同金额", "value": "¥12,800,000"}
    assert contract["basicInfo"][2]["value"] == "2025-04-01 至 2026-03-31"
    # Evidence quotes are real substrings of stored clause text.
    first_risk = contract["risks"][0]
    assert first_risk["evidence"]
    assert first_risk["evidence"][0]["normalizedQuote"] in first_risk["clauseText"]
    assert first_risk["coverage"]["status"] == "sufficient"

    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["stats"][0]["value"] == "8"
    assert dash["stats"][1]["value"] == "50"
    assert dash["riskDistribution"]["total"] == 50
    assert dash["quota"]["used"] == 8
    assert dash["taskTotal"] == 8
    assert dash["recentTasks"][0]["name"] == "接口上传测试合同"
    assert dash["recentTasks"][0]["code"] == "HQ-2026-0008"

    reports = client.get("/api/reports", headers=auth).json()["items"]
    assert reports[0]["contractId"] == contract["id"]
    downloaded = client.get(f"/api/reports/{reports[0]['id']}/download?format=pdf", headers=auth)
    assert downloaded.status_code == 200 and downloaded.content.startswith(b"%PDF")
    docx = client.get(f"/api/reports/{reports[0]['id']}/download?format=word", headers=auth)
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    html = client.get(f"/api/reports/{reports[0]['id']}/download?format=html", headers=auth)
    assert html.status_code == 200 and "接口上传测试合同" in html.text

    # Adopting a generated suggestion works with the dynamic IDs.
    suggestion_id = contract["suggestions"][0]["id"]
    adopted = client.post(f"/api/contracts/{contract['id']}/suggestions/{suggestion_id}/adopt", headers=auth, json={"adopted": True})
    assert adopted.status_code == 200 and adopted.json()["contract"]["adoptedCount"] == 1

    # Original uploaded text can be downloaded.
    dl = client.get(f"/api/contracts/{contract['id']}/download?format=original", headers=auth)
    assert dl.status_code == 200 and "第8条 知识产权" in dl.content.decode("utf-8")


def test_paste_text_review(client: TestClient, auth: dict[str, str]) -> None:
    text = (
        "技术服务合同\n甲方：星河科技有限公司\n乙方：测试供应商有限公司\n"
        "第1条 付款\n甲方应在收到发票后90日内支付服务费。\n"
        "第2条 适用法律\n本合同适用中华人民共和国法律。"
    )
    res = client.post("/api/reviews", headers=auth, data={"text": text, "title": "粘贴测试合同", "counterparty": "测试供应商有限公司"})
    assert res.status_code == 200, res.text
    contract = res.json()["contract"]
    assert contract["title"] == "粘贴测试合同"
    assert contract["parties"]["partyB"] == "测试供应商有限公司"
    assert contract["riskSummary"]["total"] >= 5
    payment = next(r for r in contract["risks"] if r["ruleId"] == "payment-term-max-60d")
    assert payment["riskLevel"] == "high" and "90" in payment["description"]


def test_scanned_pdf_and_invalid_inputs_are_rejected(client: TestClient, auth: dict[str, str], monkeypatch) -> None:
    monkeypatch.setenv("CLAUSELENS_PARSER", "builtin")
    files = {"file": ("扫描件.pdf", _blank_pdf(), "application/pdf")}
    res = client.post("/api/reviews", headers=auth, files=files)
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert detail["code"] == "scanned_pdf" and detail["pages"] == [1]
    assert "扫描" in detail["message"]

    bad_ext = client.post("/api/reviews", headers=auth, files={"file": ("contract.doc", b"legacy", "application/msword")})
    assert bad_ext.status_code == 422
    too_short = client.post("/api/reviews", headers=auth, data={"text": "太短"})
    assert too_short.status_code == 422
    empty_upload = client.post("/api/reviews", headers=auth, files={"file": ("empty.txt", b"", "text/plain")})
    assert empty_upload.status_code == 400
    # Nothing was persisted by rejected requests.
    assert client.get("/api/contracts", headers=auth).json()["total"] == 7


def test_reports_contract_download_and_confirm(client: TestClient, auth: dict[str, str]) -> None:
    reports = client.get("/api/reports", headers=auth).json()
    assert reports["total"] == 7
    pending = [r for r in reports["items"] if r["confirmStatus"] == "pending"]
    assert len(pending) == 7
    confirmed = client.post(f"/api/reports/{pending[0]['id']}/confirm", headers=auth)
    assert confirmed.status_code == 200 and confirmed.json()["report"]["confirmStatus"] == "confirmed"
    dash = client.get("/api/dashboard", headers=auth).json()
    assert "6 份高风险报告待确认" in dash["greeting"]

    pdf = client.get("/api/reports/rep_ccl_01/download?format=pdf", headers=auth)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "filename*=UTF-8''" in pdf.headers["content-disposition"]
    word = client.get("/api/reports/rep_ccl_01/download?format=word", headers=auth)
    assert word.status_code == 200 and word.content[:2] == b"PK"
    html = client.get("/api/reports/rep_ccl_01/download?format=html", headers=auth)
    assert html.status_code == 200 and "证据句柄" in html.text and "第 2 条" in html.text
    assert client.get("/api/reports/rep_ccl_01/download?format=exe", headers=auth).status_code == 422

    contract_docx = client.get("/api/contracts/ct_ccl_01/download?format=original", headers=auth)
    assert contract_docx.status_code == 200 and contract_docx.content[:2] == b"PK"
    generated = client.post("/api/contracts/ct_ccl_01/report", headers=auth)
    assert generated.status_code == 200 and generated.json()["report"]["id"] == "rep_ccl_01"
    assert client.post("/api/reports/nope/confirm", headers=auth).status_code == 404


def test_rules_templates_settings_notifications_search(client: TestClient, auth: dict[str, str]) -> None:
    rules = client.get("/api/rules", headers=auth).json()
    assert rules["total"] == 10 and rules["playbookId"] == "vendor-purchase-cn"
    assert all(r["enabled"] for r in rules["items"])
    toggled = client.put("/api/rules/payment-term-max-60d", headers=auth, json={"enabled": False})
    assert toggled.status_code == 200 and toggled.json()["rule"]["enabled"] is False
    # Disabled rules are excluded from the active review playbook but findings still match rule count.
    res = client.post("/api/reviews", headers=auth, data={"text": "服务合同\n第1条 付款\n甲方应在收到发票后90日内支付。"})
    assert res.status_code == 200
    assert len(res.json()["contract"]["risks"]) >= 1
    client.put("/api/rules/payment-term-max-60d", headers=auth, json={"enabled": True})

    templates = client.get("/api/templates", headers=auth).json()
    assert templates["total"] == 6 and "第1条" in templates["items"][0]["content"]
    settings = client.get("/api/settings", headers=auth).json()["settings"]
    assert settings["reviewStance"] == "balanced"
    updated = client.put("/api/settings", headers=auth, json={"reviewStance": "conservative", "notifySms": True}).json()
    assert updated["settings"]["reviewStance"] == "conservative" and updated["settings"]["notifySms"] is True

    notes = client.get("/api/notifications", headers=auth).json()
    # Two seeded unread notifications + the "AI 审查已完成" notification from the review above.
    assert notes["unread"] == 3
    read = client.post("/api/notifications/read", headers=auth, json={"ids": [notes["items"][0]["id"]]}).json()
    assert read["unread"] == 2
    read_all = client.post("/api/notifications/read", headers=auth, json={}).json()
    assert read_all["unread"] == 0

    found = client.get("/api/search", params={"q": "知识产权"}, headers=auth).json()
    assert len(found["contracts"]) >= 1 and len(found["risks"]) >= 1 and len(found["rules"]) >= 1
    assert client.get("/api/search", params={"q": ""}, headers=auth).json()["contracts"] == []


def test_agent_mode_review_endpoint(tmp_path: Path) -> None:
    from evals.fixtures.agent_trajectories import scripted_sample_agent_model

    store = Store(tmp_path / "agent-api-data")
    model = scripted_sample_agent_model()
    app = create_app(store=store, agent_model=model, agent_budget=RuleBudget(max_llm_calls_total=60))
    client = TestClient(app)
    login = client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"})
    auth = {"Authorization": f"Bearer {login.json()['token']}"}

    files = {"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")}
    res = client.post("/api/reviews", headers=auth, files=files, data={"mode": "agent", "title": "Agent 模式 API 合同"})
    assert res.status_code == 200, res.text
    payload = res.json()
    contract = payload["contract"]
    assert payload["mode"] == "agent"
    assert payload["usage"]["model_requests"] == 28
    assert payload["usage"]["tool_attempts"] == 18
    assert payload["exitCode"] == 0
    assert "Agent 审查完成" in payload["message"]
    assert contract["riskSummary"]["total"] == 5
    assert (contract["riskSummary"]["high"], contract["riskSummary"]["medium"], contract["riskSummary"]["low"]) == (2, 2, 1)
    assert contract["riskScore"] == 88
    assert contract["meta"]["isDynamic"] is True
    assert len(contract["suggestions"]) == 5
    assert all(r["coverage"]["status"] == "sufficient" for r in contract["risks"])
    # Non-risk rules (prohibition ok) are closed findings but not in the risk list; all 10 are persisted in findings.json.
    detail_meta = store.get_contract(contract["id"])
    assert detail_meta is not None
    report = client.post(f"/api/contracts/{contract['id']}/report", headers=auth)
    assert report.status_code == 200
    pdf = client.get(f"/api/reports/{report.json()['report']['id']}/download?format=pdf", headers=auth)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    bad_mode = client.post("/api/reviews", headers=auth, data={"mode": "turbo", "text": "合同正文" * 20})
    assert bad_mode.status_code == 422


def test_agent_mode_provider_failure_returns_502_without_creating_contract(tmp_path: Path) -> None:
    from pydantic_ai.exceptions import ModelTimeoutError
    from pydantic_ai.models.function import FunctionModel

    def respond(messages, info):
        raise ModelTimeoutError("gpt-4.1-mini", "Request timed out.")

    store = Store(tmp_path / "agent-api-502")
    app = create_app(store=store, agent_model=FunctionModel(respond, model_name="fixture-timeout"))
    client = TestClient(app)
    login = client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"})
    auth = {"Authorization": f"Bearer {login.json()['token']}"}
    res = client.post("/api/reviews", headers=auth, files={"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")}, data={"mode": "agent"})
    assert res.status_code == 502
    assert "Agent 模型请求失败" in res.json()["detail"]
    assert "ModelTimeoutError" in res.json()["detail"]
    assert len(store.list_contracts()) == 7


def test_agent_mode_missing_model_configuration_returns_503(tmp_path: Path, monkeypatch) -> None:
    # Force an unresolvable provider name in an isolated config to verify graceful API error handling.
    cfg = tmp_path / "models.yaml"
    cfg.write_text("version: 1\ndefault_agent: rule_reviewer\nagents:\n  rule_reviewer:\n    model: 'missing-provider:foo'\n", encoding="utf-8")
    monkeypatch.setattr("clauselens.runtime.models.DEFAULT_CONFIG_PATH", cfg)
    store = Store(tmp_path / "agent-api-503")
    app = create_app(store=store)
    client = TestClient(app)
    login = client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"})
    auth = {"Authorization": f"Bearer {login.json()['token']}"}
    files = {"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")}
    res = client.post("/api/reviews", headers=auth, files=files, data={"mode": "agent"})
    assert res.status_code == 503
    assert "Agent 模式不可用" in res.json()["detail"]


def test_contract_not_found_and_demo_requests(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/api/contracts/does-not-exist", headers=auth).status_code == 404
    assert client.get("/api/contracts/does-not-exist/download", headers=auth).status_code == 404
    assert client.post("/api/auth/demo-request", json={"name": "", "company": "X"}).status_code == 422
    ok = client.post("/api/auth/demo-request", json={"name": "陈律师", "company": "测试律所", "phone": "13800000000"})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    forgot = client.post("/api/auth/forgot", json={"account": "lin.zhiyuan@xinghe-tech.cn"})
    assert forgot.status_code == 200 and "重置链接" in forgot.json()["message"]
