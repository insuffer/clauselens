"""P0-3 / P0-4 regression tests: RBAC + tenant isolation + PII masking + audit + manual review + budgets."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from clauselens.api import create_app
from clauselens.document import parse_contract_bytes, parse_contract_file
from clauselens.playbook import load_playbook
from clauselens.runtime.agent import run_agent_review
from clauselens.runtime.budget import RuleBudget
from clauselens.runtime.privacy import PIIMasker
from clauselens.schemas import Playbook, Verdict
from clauselens.store import DEFAULT_TENANT, Store, hash_password

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"
PB = load_playbook()


def _one_rule(rule_id: str) -> Playbook:
    rule = next(r for r in PB.rules if r.id == rule_id)
    return Playbook(version=PB.version, id=PB.id, title=PB.title, description=PB.description, updated_at=PB.updated_at, rules=[rule])


def _insert_user(
    store: Store,
    *,
    user_id: str,
    name: str,
    email: str,
    phone: str,
    password: str,
    role_code: str,
    tenant_id: str = DEFAULT_TENANT,
    workspace_id: str = "ws_xinghe",
) -> None:
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO users (id, name, role, email, phone, password_hash, avatar_initial, workspace_id, tenant_id, role_code) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (user_id, name, role_code, email, phone, hash_password(password), name[0], workspace_id, tenant_id, role_code),
        )


def _login(client: TestClient, account: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"account": account, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# ---------------------------------------------------------------------------
# P0-3: PII masking
# ---------------------------------------------------------------------------


def test_pii_masker_masks_required_types_and_roundtrips() -> None:
    masker = PIIMasker()
    raw = (
        "联系电话 13800138000，邮箱 zhang.san@example.com，身份证 110101199001011234，"
        "银行卡 6222021234567890123，住址：北京市朝阳区建国路88号。"
    )
    masked = masker.mask(raw)
    for value in ("13800138000", "zhang.san@example.com", "110101199001011234", "6222021234567890123", "北京市朝阳区建国路88号"):
        assert value not in masked
    assert re.search(r"\[PHONE_[0-9A-F]{6}\]", masked)
    assert re.search(r"\[EMAIL_[0-9A-F]{6}\]", masked)
    assert re.search(r"\[ID_[0-9A-F]{6}\]", masked)
    assert re.search(r"\[BANK_[0-9A-F]{6}\]", masked)
    assert re.search(r"\[ADDRESS_[0-9A-F]{6}\]", masked)
    assert masker.unmask(masked) == raw
    # Same value maps to a stable token within the run.
    assert masker.mask("再次联系 13800138000") == "再次联系 " + re.search(r"\[PHONE_[0-9A-F]{6}\]", masked).group(0)
    assert PIIMasker(enabled=False).mask(raw) == raw


@pytest.mark.asyncio
async def test_agent_inputs_are_masked_while_local_evidence_stays_raw() -> None:
    text = (
        "技术开发合同\n"
        "第1条 知识产权归属（联系人电话13800138000）\n"
        "乙方保留本项目全部知识产权，甲方仅获得有限使用许可。"
        "联系人电话13800138000，邮箱zhang.san@example.com，身份证110101199001011234，"
        "银行卡6222021234567890123，住址：北京市朝阳区建国路88号。\n"
    )
    parsed = parse_contract_bytes(text.encode("utf-8"), "pii-contract.txt")
    clause = next(c for c in parsed.leaf_clauses() if "13800138000" in c.text)
    raw_values = ("13800138000", "zhang.san@example.com", "110101199001011234", "6222021234567890123", "北京市朝阳区建国路88号")
    visible_texts: list[str] = []
    tool_state = {"stage": 0}

    def _all_visible(messages: list[ModelMessage]) -> str:
        chunks: list[str] = []
        for message in messages:
            for part in message.parts:
                content = getattr(part, "content", None)
                if isinstance(content, str):
                    chunks.append(content)
                elif content is not None:
                    chunks.append(json.dumps(content, ensure_ascii=False, default=str))
        return "\n".join(chunks)

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        visible = _all_visible(messages)
        visible_texts.append(visible)
        for value in raw_values:
            assert value not in visible, f"raw PII sent to model: {value}"
        returns = [
            p
            for m in messages
            for p in m.parts
            if isinstance(p, ToolReturnPart) and p.tool_name != (info.output_tools[0].name if info.output_tools else "final_result")
        ]
        if not returns:
            return ModelResponse(parts=[ToolCallPart(tool_name="get_clause", args={"clause_id": clause.id}, tool_call_id="c1")])
        last = returns[-1]
        if last.tool_name == "get_clause" and last.outcome == "success":
            content = str(last.content)
            for token_prefix in ("[PHONE_", "[EMAIL_", "[ID_", "[BANK_", "[ADDRESS_"):
                assert token_prefix in content
            match = re.search(r"许可。联系人电话\[PHONE_[0-9A-F_]+\]", content)
            assert match is not None
            tool_state["stage"] = 1
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="quote_clause",
                        args={"clause_id": clause.id, "quote": match.group(0)},
                        tool_call_id="c2",
                    )
                ]
            )
        if last.tool_name == "quote_clause" and last.outcome == "success":
            handle = json.loads(str(last.content))["handle"]
            tool_state["stage"] = 2
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record_finding",
                        args={
                            "verdict": "violated",
                            "claim": "乙方保留全部知识产权，甲方仅获得有限使用许可。",
                            "supporting_handles": [handle],
                        },
                        tool_call_id="c3",
                    )
                ]
            )
        output_name = info.output_tools[0].name if info.output_tools else "final_result"
        return ModelResponse(parts=[ToolCallPart(tool_name=output_name, args={"done": True}, tool_call_id="c4")])

    outcome = await run_agent_review(
        parsed,
        model=FunctionModel(respond, model_name="pii-fixture"),
        playbook=_one_rule("ip-ownership"),
    )
    assert tool_state["stage"] == 2
    assert outcome.exit_code == 0
    finding = outcome.findings[0]
    assert finding.verdict is Verdict.violated and finding.created_by == "model"
    # Local evidence stores the original raw quote after unmasking.
    assert finding.evidence[0].normalized_quote == "许可。联系人电话13800138000"
    assert parsed.canonical_text.strip() == text.strip()
    assert all(value in parsed.canonical_text for value in raw_values)
    seen_all = "\n".join(visible_texts)
    assert all(token_prefix in seen_all for token_prefix in ("[PHONE_", "[EMAIL_", "[ID_", "[BANK_", "[ADDRESS_"))
    serialized = json.dumps(outcome.messages_by_rule, ensure_ascii=False)
    assert "[PHONE_" in serialized
    for value in raw_values:
        assert value not in serialized


# ---------------------------------------------------------------------------
# P0-3: RBAC + tenant isolation + audit
# ---------------------------------------------------------------------------


def test_rbac_viewer_and_reviewer_permissions(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    _insert_user(store, user_id="u_rev", name="复核员", email="reviewer@xinghe-tech.cn", phone="13900000002", password="reviewerpass", role_code="reviewer")
    _insert_user(store, user_id="u_view", name="只读员", email="viewer@xinghe-tech.cn", phone="13900000003", password="viewerpass", role_code="viewer")
    client = TestClient(create_app(store=store))
    viewer = _login(client, "viewer@xinghe-tech.cn", "viewerpass")
    reviewer = _login(client, "reviewer@xinghe-tech.cn", "reviewerpass")

    res = client.post("/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "hengqi2025"})
    assert res.status_code == 200 and res.json()["user"]["permissionRole"] == "admin"

    # Viewer: read allowed, every mutation denied.
    assert client.get("/api/contracts", headers=viewer).json()["total"] == 7
    assert client.get("/api/manual-reviews", headers=viewer).status_code == 200
    detail = client.get("/api/contracts/ct_ccl_01", headers=viewer).json()
    suggestion_id = detail["suggestions"][0]["id"]
    assert client.post("/api/reviews", headers=viewer, data={"text": "服务合同\n第1条 付款\n甲方应在收到发票后90日内支付。"}).status_code == 403
    assert client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=viewer, json={"adopted": True}).status_code == 403
    assert client.post("/api/reports/rep_ccl_01/confirm", headers=viewer).status_code == 403
    assert client.put("/api/rules/payment-term-max-60d", headers=viewer, json={"enabled": False}).status_code == 403
    assert client.put("/api/settings", headers=viewer, json={"reviewStance": "conservative"}).status_code == 403

    # Reviewer: review work allowed, admin-only settings/rules denied.
    created = client.post("/api/reviews", headers=reviewer, data={"text": "服务合同\n第1条 付款\n甲方应在收到发票后90日内支付。"})
    assert created.status_code == 200, created.text
    assert client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=reviewer, json={"adopted": True}).status_code == 200
    assert client.post("/api/reports/rep_ccl_01/confirm", headers=reviewer).status_code == 200
    assert client.put("/api/rules/payment-term-max-60d", headers=reviewer, json={"enabled": False}).status_code == 403
    assert client.put("/api/settings", headers=reviewer, json={"reviewStance": "conservative"}).status_code == 403


def test_tenant_isolation_across_api_and_store(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    with store.connect() as conn:
        conn.execute("INSERT INTO tenants (id, name, created_at) VALUES ('t_other', '其他租户', '2026-12-22T10:00:00')")
        conn.execute(
            "INSERT INTO workspaces (id, name, plan, quota_total, quota_base_used, default_playbook, standard_version, tenant_id) "
            "VALUES ('ws_other', '其他租户', '企业版', 100, 0, 'vendor-purchase-cn', 'v0.4.1', 't_other')"
        )
        seed_contract = dict(conn.execute("SELECT * FROM contracts WHERE id = 'ct_ccl_01'").fetchone())
        seed_contract.update({
            "id": "ct_other",
            "code": "HQ-2026-9001",
            "title": "异租户合同",
            "tenant_id": "t_other",
            "is_dynamic": 1,
            "sort_order": 0,
            "source": "异租户上传",
        })
        cols = ", ".join(seed_contract)
        conn.execute(
            f"INSERT INTO contracts ({cols}) VALUES ({','.join('?' for _ in seed_contract)})",
            tuple(seed_contract.values()),
        )
        conn.execute(
            "INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order, tenant_id) "
            "VALUES ('rep_other', 'ct_other', '异租户合同 · 审查报告', 'HQ-2026-9001', '技术开发', 'high', 80, '2026-12-22T10:00:00', '刚刚', '已生成', 'pending', 0, 't_other')"
        )
    _insert_user(
        store,
        user_id="u_other",
        name="他租户管理员",
        email="other@example.com",
        phone="13900000001",
        password="otherpass",
        role_code="admin",
        tenant_id="t_other",
        workspace_id="ws_other",
    )
    client = TestClient(create_app(store=store))
    default_admin = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    other_admin = _login(client, "other@example.com", "otherpass")

    other_contracts = client.get("/api/contracts", headers=other_admin).json()
    assert other_contracts["total"] == 1 and other_contracts["items"][0]["id"] == "ct_other"
    assert client.get("/api/contracts/ct_ccl_01", headers=other_admin).status_code == 404
    assert client.get("/api/contracts/ct_ccl_01/download", headers=other_admin).status_code == 404
    assert client.get("/api/reports/rep_ccl_01/download", headers=other_admin).status_code == 404
    assert client.post("/api/reports/rep_ccl_01/confirm", headers=other_admin).status_code == 404
    assert client.post("/api/contracts/ct_ccl_01/suggestions/does-not-matter/adopt", headers=other_admin, json={"adopted": True}).status_code == 404
    assert client.get("/api/contracts/ct_other", headers=default_admin).status_code == 404
    assert client.get("/api/reports/rep_other/download", headers=default_admin).status_code == 404
    assert client.post("/api/reports/rep_other/confirm", headers=default_admin).status_code == 404

    # Lists/search/settings/templates/rules/audit are tenant-scoped.
    other_search = client.get("/api/search", params={"q": "知识产权"}, headers=other_admin).json()
    assert other_search["contracts"] == [] and other_search["risks"] == [] and other_search["rules"] == []
    assert client.get("/api/templates", headers=other_admin).json()["total"] == 0
    assert client.get("/api/rules", headers=other_admin).json()["total"] == 0
    assert client.put("/api/rules/payment-term-max-60d", headers=other_admin, json={"enabled": False}).status_code == 404
    assert "reviewStance" not in client.get("/api/settings", headers=other_admin).json()["settings"]
    assert client.get("/api/audit-logs", headers=other_admin).json()["items"][0]["tenantId"] == "t_other"
    default_audit = client.get("/api/audit-logs", headers=default_admin).json()["items"]
    assert all(item["tenantId"] == DEFAULT_TENANT for item in default_audit)
    assert all(item["actorId"] != "u_other" for item in default_audit)


def test_audit_logs_record_actions_without_content_and_prune(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    client = TestClient(create_app(store=store))
    auth = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    marker = "审计日志不得出现这段合同正文甲乙丙丁"
    created = client.post("/api/reviews", headers=auth, data={"text": f"服务合同\n第1条 付款\n{marker}，付款期限90日。"})
    assert created.status_code == 200, created.text
    contract_id = created.json()["contract"]["id"]
    detail = client.get("/api/contracts/ct_ccl_01", headers=auth).json()
    suggestion_id = detail["suggestions"][0]["id"]
    assert client.post(f"/api/contracts/ct_ccl_01/suggestions/{suggestion_id}/adopt", headers=auth, json={"adopted": True}).status_code == 200
    assert client.post("/api/reports/rep_ccl_01/confirm", headers=auth).status_code == 200
    assert client.get("/api/reports/rep_ccl_01/download?format=html", headers=auth).status_code == 200
    assert client.get("/api/contracts/ct_ccl_01/download?format=txt", headers=auth).status_code == 200
    assert client.put("/api/rules/payment-term-max-60d", headers=auth, json={"enabled": False}).status_code == 200
    assert client.put("/api/rules/payment-term-max-60d", headers=auth, json={"enabled": True}).status_code == 200
    assert client.put("/api/settings", headers=auth, json={"reviewStance": "conservative"}).status_code == 200
    assert client.post("/api/auth/logout", headers=auth).status_code == 200

    # Query audit as a fresh admin session.
    admin = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    logs = client.get("/api/audit-logs", headers=admin).json()["items"]
    actions = {item["action"] for item in logs}
    assert {
        "auth.login",
        "auth.logout",
        "review.create",
        "suggestion.adopt",
        "report.confirm",
        "report.export",
        "contract.export",
        "rule.toggle",
        "settings.update",
    } <= actions
    review_log = next(item for item in logs if item["action"] == "review.create" and item["targetId"] == contract_id)
    assert review_log["metadata"]["mode"] == "deterministic"
    assert review_log["metadata"]["engineMode"] == "deterministic"
    dumped = json.dumps(logs, ensure_ascii=False)
    assert marker not in dumped
    assert "乙方保留核心算法" not in dumped

    # Retention: rows older than dataRetentionDays (180 default) are pruned on new audit writes.
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO audit_logs (tenant_id, actor_id, action, target_type, target_id, metadata_json, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (DEFAULT_TENANT, "u_001", "legacy.old", "contract", "ct_old", "{}", "2000-01-01T00:00:00"),
        )
    store.log_audit(action="test.retention", tenant_id=DEFAULT_TENANT, actor_id="u_001")
    remaining = store.list_audit_logs(DEFAULT_TENANT, limit=500)
    assert all(item["action"] != "legacy.old" for item in remaining)
    assert any(item["action"] == "test.retention" for item in remaining)


# ---------------------------------------------------------------------------
# P0-4: budgets, manual review queue
# ---------------------------------------------------------------------------


def test_budget_overrides_env_and_validation(monkeypatch) -> None:
    base = RuleBudget()
    assert (base.max_llm_calls_per_rule, base.max_tool_calls_per_rule, base.max_tool_attempts_total) == (12, 24, 36)
    assert (base.max_wall_time_seconds_per_rule, base.max_llm_calls_total) == (120.0, 120)
    override = base.with_overrides({"maxLlmCallsPerRule": 5, "max_wall_time_seconds_per_rule": 30})
    assert override.max_llm_calls_per_rule == 5 and override.max_wall_time_seconds_per_rule == 30.0
    assert override.max_tool_calls_per_rule == 24
    with pytest.raises(ValueError):
        base.with_overrides({"unknownField": 1})
    with pytest.raises(ValueError):
        base.with_overrides({"maxLlmCallsPerRule": None})

    monkeypatch.setenv("CLAUSELENS_MAX_LLM_CALLS_PER_RULE", "7")
    monkeypatch.setenv("CLAUSELENS_MAX_WALL_TIME_SECONDS_PER_RULE", "45")
    env_budget = base.with_env_overrides()
    assert env_budget.max_llm_calls_per_rule == 7 and env_budget.max_wall_time_seconds_per_rule == 45.0
    monkeypatch.setenv("CLAUSELENS_MAX_LLM_CALLS_PER_RULE", "not-a-number")
    with pytest.raises(ValueError):
        base.with_env_overrides()


def test_agent_budget_request_override_and_exhaustion_requires_manual_review(tmp_path: Path) -> None:
    from evals.fixtures.agent_trajectories import scripted_sample_agent_model

    store = Store(tmp_path / "agent-budget")
    model = scripted_sample_agent_model()
    client = TestClient(create_app(store=store, agent_model=model))
    auth = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    files = {"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")}

    bad_json = client.post("/api/reviews", headers=auth, files=files, data={"mode": "agent", "budget": "{"})
    assert bad_json.status_code == 422
    bad_key = client.post("/api/reviews", headers=auth, files=files, data={"mode": "agent", "budget": "{\"surprise\": 1}"})
    assert bad_key.status_code == 422

    ok = client.post(
        "/api/reviews",
        headers=auth,
        files={"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")},
        data={"mode": "agent", "budget": json.dumps({"maxLlmCallsTotal": 60, "maxWallTimeSecondsPerRule": 45})},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["exitCode"] == 0
    assert body["budget"]["maxLlmCallsTotal"] == 60
    assert body["budget"]["maxWallTimeSecondsPerRule"] == 45
    assert body["budget"]["maxLlmCallsPerRule"] == 12
    assert body["budget"]["maxToolCallsPerRule"] == 24
    assert body["budget"]["maxToolAttemptsTotal"] == 36

    # Per-request override lowering the budget must surface exitCode=3 + manual review items, never silent success.
    exhausted = client.post(
        "/api/reviews",
        headers=auth,
        files={"file": ("agent-software.txt", SAMPLE.read_bytes(), "text/plain")},
        data={"mode": "agent", "budget": json.dumps({"maxLlmCallsPerRule": 1})},
    )
    assert exhausted.status_code == 200, exhausted.text
    payload = exhausted.json()
    assert payload["exitCode"] == 3
    assert payload["budget"]["maxLlmCallsPerRule"] == 1
    assert "未完全闭合" in payload["message"] and "人工复核" in payload["message"]
    contract = payload["contract"]
    assert len(contract["manualReviews"]) >= 1
    assert all(item["status"] == "pending" for item in contract["manualReviews"])
    assert any(r["verdict"] == "needs_human" for r in contract["risks"])


def test_manual_review_queue_claim_note_resolve_and_audit(tmp_path: Path) -> None:
    parsed = parse_contract_file(SAMPLE)

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = [
            p for m in messages for p in m.parts
            if isinstance(p, ToolReturnPart) and p.tool_name != (info.output_tools[0].name if info.output_tools else "final_result")
        ]
        if not returns:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="record_finding",
                        args={"verdict": "needs_human", "claim": "证据不足，转人工复核。", "reason_code": "insufficient_evidence"},
                        tool_call_id="c1",
                    )
                ]
            )
        output_name = info.output_tools[0].name if info.output_tools else "final_result"
        return ModelResponse(parts=[ToolCallPart(tool_name=output_name, args={"done": True}, tool_call_id="c2")])

    outcome = asyncio.run(
        run_agent_review(
            parsed,
            model=FunctionModel(respond, model_name="manual-fixture"),
            playbook=_one_rule("payment-term-max-60d"),
        )
    )
    assert outcome.findings[0].verdict is Verdict.needs_human
    assert outcome.findings[0].reason_code is not None and outcome.findings[0].reason_code.value == "insufficient_evidence"

    store = Store(tmp_path / "manual-data")
    detail = store.create_review_contract(
        outcome=outcome,
        metadata={
            "title": "人工复核测试合同",
            "type": "技术服务",
            "counterparty": "测试供应商",
            "partyA": "星河科技有限公司",
            "partyB": "测试供应商",
            "amount": "未约定",
            "period": "未约定",
            "signDate": "未约定",
            "law": "未约定",
            "wordCount": len(parsed.canonical_text),
            "clauseCount": len(parsed.leaf_clauses()),
        },
        raw_text=parsed.canonical_text,
        filename="manual.txt",
        file_path=None,
    )
    contract_id = detail["id"]
    assert len(detail["manualReviews"]) == 1
    item = detail["manualReviews"][0]
    assert item["status"] == "pending" and item["reasonCode"] == "insufficient_evidence"
    assert item["ruleId"] == "payment-term-max-60d"
    assert any(r["ruleId"] == "payment-term-max-60d" and r["verdict"] == "needs_human" for r in detail["risks"])
    with store.connect() as conn:
        original_findings = conn.execute("SELECT findings_json FROM contracts WHERE id = ?", (contract_id,)).fetchone()["findings_json"]
    assert json.loads(original_findings)[0]["verdict"] == "needs_human"

    _insert_user(store, user_id="u_view2", name="只读员", email="viewer2@xinghe-tech.cn", phone="13900000004", password="viewerpass", role_code="viewer")
    client = TestClient(create_app(store=store))
    admin = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    viewer = _login(client, "viewer2@xinghe-tech.cn", "viewerpass")

    listing = client.get("/api/manual-reviews", params={"status": "pending"}, headers=admin).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == item["id"]
    assert listing["counts"]["pending"] == 1
    assert client.post(f"/api/manual-reviews/{item['id']}/claim", headers=viewer).status_code == 403
    assert client.post(f"/api/manual-reviews/{item['id']}/resolve", headers=viewer, json={"verdict": "violated"}).status_code == 403

    claimed = client.post(f"/api/manual-reviews/{item['id']}/claim", headers=admin)
    assert claimed.status_code == 200
    assert claimed.json()["item"]["status"] == "in_review" and claimed.json()["item"]["assignee"] == "林知远"
    noted = client.patch(f"/api/manual-reviews/{item['id']}", headers=admin, json={"note": "核对付款条款原文中"})
    assert noted.status_code == 200 and noted.json()["item"]["note"] == "核对付款条款原文中"
    invalid = client.post(f"/api/manual-reviews/{item['id']}/resolve", headers=admin, json={"verdict": "dismissed"})
    assert invalid.status_code == 422
    resolved = client.post(
        f"/api/manual-reviews/{item['id']}/resolve",
        headers=admin,
        json={"verdict": "violated", "note": "人工确认付款期限条款存在风险"},
    )
    assert resolved.status_code == 200, resolved.text
    result = resolved.json()
    assert result["previousVerdict"] == "needs_human" and result["resolvedVerdict"] == "violated"
    assert result["item"]["status"] == "resolved"
    assert result["item"]["resolvedVerdict"] == "violated"
    assert result["item"]["note"] == "人工确认付款期限条款存在风险"
    assert client.post(f"/api/manual-reviews/{item['id']}/resolve", headers=admin, json={"verdict": "ok"}).status_code == 409

    detail_after = client.get(f"/api/contracts/{contract_id}", headers=admin).json()
    risk = next(r for r in detail_after["risks"] if r["ruleId"] == "payment-term-max-60d")
    assert risk["verdict"] == "violated"
    assert detail_after["manualReviews"][0]["status"] == "resolved"
    with store.connect() as conn:
        after_findings = conn.execute("SELECT findings_json FROM contracts WHERE id = ?", (contract_id,)).fetchone()["findings_json"]
    assert after_findings == original_findings
    assert json.loads(after_findings)[0]["verdict"] == "needs_human"

    logs = client.get("/api/audit-logs", headers=admin).json()["items"]
    resolve_log = next(item for item in logs if item["action"] == "manual_review.resolve")
    assert resolve_log["metadata"]["previousVerdict"] == "needs_human"
    assert resolve_log["metadata"]["resolvedVerdict"] == "violated"
    assert {"manual_review.claim", "manual_review.note", "manual_review.resolve"} <= {item["action"] for item in logs}
    assert "乙方保留核心算法" not in json.dumps(logs, ensure_ascii=False)


def test_existing_needs_human_rows_backfill_manual_review_queue(tmp_path: Path) -> None:
    store = Store(tmp_path / "backfill")
    with store.connect() as conn:
        seed_contract = dict(conn.execute("SELECT * FROM contracts WHERE id = 'ct_ccl_01'").fetchone())
        seed_contract.update({"id": "ct_backfill", "code": "HQ-2026-9100", "title": "历史导入合同", "is_dynamic": 1})
        seed_contract["findings_json"] = json.dumps(
            [{"ruleId": "payment-term-max-60d", "verdict": "needs_human", "reasonCode": "budget_exhausted"}]
        )
        cols = ", ".join(seed_contract)
        conn.execute(f"INSERT INTO contracts ({cols}) VALUES ({','.join('?' for _ in seed_contract)})", tuple(seed_contract.values()))
        conn.execute(
            "INSERT INTO risks (id, contract_id, sort_order, clause_label, title, category, risk_level, description, clause_text, "
            "rule_id, rule_title, verdict, evidence_json, negative_json, coverage_json, adopted) "
            "VALUES ('rk_backfill', 'ct_backfill', 0, '规则未闭合', '待人工复核', '付款结算', 'high', '历史 needs_human', "
            "'条款原文', 'payment-term-max-60d', '付款期限', 'needs_human', '[]', NULL, ?, 0)",
            (json.dumps({"status": "partial"}),),
        )
    reopened = Store(tmp_path / "backfill")
    items = reopened.list_manual_reviews(tenant_id=DEFAULT_TENANT, contract_id="ct_backfill")
    assert len(items) == 1
    assert items[0]["status"] == "pending" and items[0]["reasonCode"] == "budget_exhausted"
    assert items[0]["ruleId"] == "payment-term-max-60d"


# ---------------------------------------------------------------------------
# Auth hardening: demo-code scope, password hashing, session expiry, CORS
# ---------------------------------------------------------------------------


def test_demo_code_only_for_demo_account_and_can_be_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path / "demo-auth")
    _insert_user(
        store,
        user_id="u_real",
        name="王五",
        email="wang.wu@example.com",
        phone="13900139000",
        password="real-pass-123",
        role_code="reviewer",
    )
    client = TestClient(create_app(store=store))
    # Non-demo and unknown accounts: generic response, no code, no enumeration.
    for account in ("wang.wu@example.com", "nobody@example.com"):
        sent = client.post("/api/auth/send-code", json={"account": account})
        assert sent.status_code == 200 and "demoCode" not in sent.json()
        assert (
            client.post("/api/auth/login-code", json={"account": account, "code": "888888"}).status_code
            == 401
        )
    # Demo account keeps the one-click demo flow while demo auth is enabled.
    sent = client.post("/api/auth/send-code", json={"account": "lin.zhiyuan@xinghe-tech.cn"})
    assert sent.json()["demoCode"] == "888888"
    # Disabled: even the demo account cannot use the fixed code.
    monkeypatch.setenv("CLAUSELENS_DEMO_AUTH", "0")
    sent = client.post("/api/auth/send-code", json={"account": "lin.zhiyuan@xinghe-tech.cn"})
    assert "demoCode" not in sent.json()
    assert (
        client.post(
            "/api/auth/login-code",
            json={"account": "lin.zhiyuan@xinghe-tech.cn", "code": "888888"},
        ).status_code
        == 401
    )
    # Login failure must not leak the demo password.
    bad = client.post(
        "/api/auth/login", json={"account": "lin.zhiyuan@xinghe-tech.cn", "password": "wrong"}
    )
    assert bad.status_code == 401 and "hengqi2025" not in bad.text


def test_query_token_rejected_and_cors_allowlist(tmp_path: Path) -> None:
    client = TestClient(create_app(store=Store(tmp_path / "cors")))
    headers = _login(client, "lin.zhiyuan@xinghe-tech.cn", "hengqi2025")
    token = headers["Authorization"].split(" ", 1)[1]
    assert client.get(f"/api/auth/me?token={token}").status_code == 401
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    evil = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example"
    local = client.get("/api/health", headers={"Origin": "http://127.0.0.1:5173"})
    assert local.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
    assert "contracts" not in client.get("/api/health").json()


def test_password_hashing_pbkdf2_and_legacy_upgrade(tmp_path: Path) -> None:
    import hashlib

    store = Store(tmp_path / "pw")
    stored = hash_password("s3cret-pass")
    assert stored.startswith("pbkdf2_sha256$")
    assert hash_password("s3cret-pass") != stored  # salted
    legacy = hashlib.sha256("hengqi::legacy-pass".encode("utf-8")).hexdigest()
    _insert_user(
        store,
        user_id="u_legacy",
        name="赵六",
        email="zhao.liu@example.com",
        phone="13700137000",
        password="placeholder",
        role_code="viewer",
    )
    with store.connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = 'u_legacy'", (legacy,))
    assert store.verify_login("zhao.liu@example.com", "wrong") is None
    assert store.verify_login("zhao.liu@example.com", "legacy-pass") is not None
    upgraded = store.get_user_for_login("zhao.liu@example.com")["password_hash"]
    assert upgraded.startswith("pbkdf2_sha256$")
    assert store.verify_login("zhao.liu@example.com", "legacy-pass") is not None


def test_session_token_expires(tmp_path: Path) -> None:
    store = Store(tmp_path / "session")
    user = store.get_user_for_login("lin.zhiyuan@xinghe-tech.cn")
    token = store.create_session(user["id"])
    assert store.get_user_by_token(token)["id"] == user["id"]
    with store.connect() as conn:
        stored = [row["token"] for row in conn.execute("SELECT token FROM sessions").fetchall()]
    assert token not in stored  # only the hash is persisted
    with store.connect() as conn:
        conn.execute("UPDATE sessions SET created_at = '2020-01-01T00:00:00'")
    assert store.get_user_by_token(token) is None
    with store.connect() as conn:
        remaining = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()["c"]
    assert remaining == 0
