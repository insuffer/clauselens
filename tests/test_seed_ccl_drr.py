"""Tests for the committed CCL-DRR workbench test-data seed."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from clauselens import seed_data, seed_ccl_drr
from clauselens.document.parser import parse_contract_bytes
from clauselens.engine.reviewer import review_contract
from clauselens.playbook import load_playbook
from clauselens.store import Store

ROOT = Path(__file__).resolve().parents[1]
CCL_DIR = ROOT / "samples" / "ccl-drr"
CONTRACTS_DIR = CCL_DIR / "contracts"


def _load_source() -> dict:
    return json.loads((CCL_DIR / "source_clauses.json").read_text(encoding="utf-8"))


def test_ccl_drr_source_subset_has_license_and_balanced_clauses() -> None:
    source = _load_source()
    assert source["dataset"] == "CCL-DRR"
    assert source["license"] == "MIT"
    assert "NLPCC 2026" in source["citation"]
    assert "Xiaorui Li" in source["citation"]
    license_text = (CCL_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Copyright (c) 2026 im1129" in license_text

    contracts = source["contracts"]
    clauses = source["clauses"]
    assert len(contracts) == 7
    assert len(clauses) == 84
    assert {c["contract_type"] for c in contracts} == {
        "劳动/用工类合同",
        "金融/借贷类合同",
        "保险/保理类合同",
        "服务/顾问类合同",
        "买卖/交易类合同",
        "租赁/房地产类合同",
        "技术/知识产权类合同",
    }
    assert {c["id"] for c in contracts} == {f"ct_ccl_{i:02d}" for i in range(1, 8)}
    assert {c["code"] for c in contracts} == {f"HQ-2026-{i:04d}" for i in range(1, 8)}
    assert sum(1 for c in contracts if c.get("featured")) == 1

    seen: set[int] = set()
    for contract in contracts:
        refs = contract["clauses"]
        assert len(refs) == 12
        path = CONTRACTS_DIR / contract["filename"]
        text = path.read_text(encoding="utf-8")
        assert contract["title"] in text
        assert contract["code"] in text
        assert "CCL-DRR" in text
        assert "仅用于衡契合同审查工作台测试，不构成正式法律文件" in text
        assert len(re.findall(r"^第\d+条 【[^】]+】$", text, flags=re.M)) == 12
        labels: Counter[str] = Counter()
        for ref in refs:
            clause_id = ref["id"]
            assert clause_id not in seen
            seen.add(clause_id)
            clause = clauses[str(clause_id)]
            assert clause["contract_type"] == contract["contract_type"]
            assert clause["label"] in {"风险高", "模糊不清", "清晰明确无风险"}
            assert clause["law_reference"] and clause["summary"]
            assert clause["analysis"]["甲方"]["risk_level"] and clause["analysis"]["乙方"]["risk_level"]
            assert clause["contract_clause"] in text
            assert ref["heading"] in text
            labels[clause["label"]] += 1
        assert dict(labels) == {"风险高": 4, "模糊不清": 4, "清晰明确无风险": 4}
    assert set(clauses) == {str(cid) for cid in seen}


def test_seed_fixtures_are_real_engine_outputs_on_committed_texts() -> None:
    playbook = load_playbook()
    assert seed_data.SEED_VERSION == seed_ccl_drr.SEED_VERSION == "ccl-drr-7x12-v1"
    assert seed_data.CCL_DRR_SOURCE["license"] == "MIT"
    assert seed_data.CCL_DRR_SOURCE["selectedClauses"] == 84
    assert len(seed_data.CONTRACTS) == 7
    assert len(seed_data.TASKS) == 7
    assert len(seed_data.REPORTS) == 7
    assert len(seed_data.NOTIFICATIONS) == 4
    assert sum(1 for n in seed_data.NOTIFICATIONS if not n["read"]) == 2
    contract_ids = {c["id"] for c in seed_data.CONTRACTS}

    all_risk_ids: set[str] = set()
    all_suggestion_ids: set[str] = set()
    for contract in seed_data.CONTRACTS:
        raw_text = seed_data.read_seed_contract_raw(contract)
        assert raw_text == (CONTRACTS_DIR / contract["filename"]).read_text(encoding="utf-8")
        assert contract["source"] == "CCL-DRR 测试样本"
        assert contract["status"] == "completed"
        parsed = parse_contract_bytes(raw_text.encode("utf-8"), contract["filename"], engine="builtin")
        assert parsed.check_coverage()[0]
        assert contract["clauseCount"] == len(parsed.leaf_clauses()) == 13
        assert contract["wordCount"] == len(re.sub(r"\s+", "", parsed.canonical_text))
        seed = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]
        outcome = review_contract(parsed, playbook, handle_seed=seed)
        assert contract["riskLevel"] == outcome.risk_level
        assert contract["riskScore"] == outcome.risk_score
        assert contract["playbookId"] == outcome.playbook_id
        assert contract["playbookSha256"] == outcome.playbook_sha256
        assert contract["risks"] == [risk.to_dict() for risk in outcome.risks]
        assert contract["suggestions"] == [suggestion.to_dict() for suggestion in outcome.suggestions]
        assert contract["findingsJson"] == outcome.findings_json
        assert len(contract["findingsJson"]) == 10
        assert contract["risks"] and contract["suggestions"]
        assert contract["riskLevel"] == "high"
        assert contract["summary"].startswith("CCL-DRR 测试样本（")
        risk_ids = {risk["id"] for risk in contract["risks"]}
        assert not (risk_ids & all_risk_ids)
        all_risk_ids |= risk_ids
        for risk in contract["risks"]:
            for evidence in risk["evidence"]:
                assert evidence["normalizedQuote"] in risk["clauseText"]
        for suggestion in contract["suggestions"]:
            assert suggestion["riskId"] in risk_ids
            assert suggestion["id"] not in all_suggestion_ids
            all_suggestion_ids.add(suggestion["id"])

    for task in seed_data.TASKS:
        assert task["contractId"] in contract_ids and task["status"] == "completed"
    for report in seed_data.REPORTS:
        assert report["contractId"] in contract_ids
        assert report["confirmStatus"] == "pending"
    for note in seed_data.NOTIFICATIONS:
        if note["link"].startswith("/tasks/"):
            assert note["link"].split("/")[-1] in contract_ids

    risks = [risk for contract in seed_data.CONTRACTS for risk in contract["risks"]]
    findings = [finding for contract in seed_data.CONTRACTS for finding in contract["findingsJson"]]
    level_counts = Counter(risk["riskLevel"] for risk in risks)
    assert len(risks) == 47
    assert dict(level_counts) == {"high": 20, "medium": 21, "low": 6}
    assert seed_data.RISK_DISTRIBUTION_BASE == {"total": 47, "high": 20, "medium": 21, "low": 6}
    assert seed_data.ANALYTICS["monthlyContracts"] == 7
    assert seed_data.ANALYTICS["riskClauses"] == 47
    assert seed_data.ANALYTICS["highRiskClauses"] == 20
    assert seed_data.ANALYTICS["passRate"] == 32.9
    ok_count = sum(1 for finding in findings if finding["verdict"] == "ok")
    assert ok_count == 23 and len(findings) == 70
    assert seed_data.ANALYTICS["avgReviewUnit"] == "毫秒"
    assert len(seed_data.TREND) == 6
    assert sum(point["contracts"] for point in seed_data.TREND) == 7
    assert sum(point["highRisk"] for point in seed_data.TREND) == 20
    assert set(seed_data.RULE_HIT_COUNTS) == {rule.id for rule in playbook.rules}
    assert sum(seed_data.RULE_HIT_COUNTS.values()) == len(risks)


def test_store_migrates_legacy_seed_and_keeps_dynamic_contracts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = Store(data_dir)
    with store.connect() as conn:
        seed_contract = conn.execute("SELECT * FROM contracts WHERE id = 'ct_ccl_01'").fetchone()
        seed_task = conn.execute("SELECT * FROM tasks WHERE id = 'tk_ccl_01'").fetchone()
        seed_report = conn.execute("SELECT * FROM reports WHERE id = 'rep_ccl_01'").fetchone()
        seed_risk = conn.execute("SELECT * FROM risks WHERE contract_id = 'ct_ccl_01' LIMIT 1").fetchone()

        # Simulate an old seed dataset row plus a user-uploaded dynamic contract.
        legacy = dict(seed_contract)
        legacy.update({"id": "ct_legacy", "code": "HQ-2025-0318", "title": "旧演示合同", "is_dynamic": 0})
        self_insert = f"INSERT INTO contracts ({', '.join(legacy)}) VALUES ({','.join('?' for _ in legacy)})"
        conn.execute(self_insert, tuple(legacy.values()))
        conn.execute(
            "INSERT INTO risks (id, contract_id, sort_order, clause_label, title, category, risk_level, description, clause_text, rule_id, rule_title, verdict, evidence_json, coverage_json, adopted) "
            "VALUES ('rk_legacy', 'ct_legacy', 1, '第 1 条', '旧风险', '知识产权', 'high', '旧演示风险', '旧文本', 'ip-ownership', '规则', 'violated', '[]', '{}', 0)"
        )
        conn.execute(
            "INSERT INTO tasks (id, contract_id, round_label, name, code, company, type, risk_level, status, progress, owner, updated_at, updated_label, sort_order, source) "
            "VALUES ('tk_legacy', 'ct_legacy', '第 1 轮 · 初审', '旧演示合同', 'HQ-2025-0318', '旧公司', '技术开发', 'high', 'completed', 100, '林知远', '2025-03-18T14:32:00', '旧', 0, 'seed')"
        )
        conn.execute(
            "INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order) "
            "VALUES ('rep_legacy', 'ct_legacy', '旧演示合同 · 审查报告', 'HQ-2025-0318', '技术开发', 'high', 72, '2025-03-18T14:35:00', '旧', '已生成', 'pending', 0)"
        )

        dynamic = dict(seed_contract)
        dynamic.update({"id": "ct_dynamic", "code": "HQ-2026-0999", "title": "用户上传合同", "is_dynamic": 1, "featured": 0})
        conn.execute(f"INSERT INTO contracts ({', '.join(dynamic)}) VALUES ({','.join('?' for _ in dynamic)})", tuple(dynamic.values()))
        dynamic_risk = dict(seed_risk)
        dynamic_risk.update({"id": "rk_dynamic", "contract_id": "ct_dynamic"})
        conn.execute(f"INSERT INTO risks ({', '.join(dynamic_risk)}) VALUES ({','.join('?' for _ in dynamic_risk)})", tuple(dynamic_risk.values()))
        dynamic_task = dict(seed_task)
        dynamic_task.update({"id": "tk_dynamic", "contract_id": "ct_dynamic", "name": "用户上传合同", "code": "HQ-2026-0999", "source": "upload"})
        conn.execute(f"INSERT INTO tasks ({', '.join(dynamic_task)}) VALUES ({','.join('?' for _ in dynamic_task)})", tuple(dynamic_task.values()))
        dynamic_report = dict(seed_report)
        dynamic_report.update({"id": "rep_dynamic", "contract_id": "ct_dynamic", "contract_code": "HQ-2026-0999", "title": "用户上传合同 · 审查报告"})
        conn.execute(f"INSERT INTO reports ({', '.join(dynamic_report)}) VALUES ({','.join('?' for _ in dynamic_report)})", tuple(dynamic_report.values()))
        conn.execute("DELETE FROM meta WHERE key = 'seed_version'")

    migrated = Store(data_dir)
    with migrated.connect() as conn:
        contract_ids = {r["id"] for r in conn.execute("SELECT id FROM contracts").fetchall()}
        assert "ct_legacy" not in contract_ids
        assert "ct_dynamic" in contract_ids
        assert {f"ct_ccl_{i:02d}" for i in range(1, 8)} <= contract_ids
        assert conn.execute("SELECT COUNT(*) AS c FROM contracts WHERE is_dynamic = 0").fetchone()["c"] == 7
        assert conn.execute("SELECT COUNT(*) AS c FROM risks WHERE contract_id = 'ct_legacy'").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM risks WHERE contract_id = 'ct_dynamic'").fetchone()["c"] == 1
        assert conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE id = 'tk_legacy'").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE id = 'tk_dynamic'").fetchone()["c"] == 1
        assert conn.execute("SELECT COUNT(*) AS c FROM reports WHERE id = 'rep_legacy'").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM reports WHERE id = 'rep_dynamic'").fetchone()["c"] == 1
        version = conn.execute("SELECT value FROM meta WHERE key = 'seed_version'").fetchone()["value"]
        assert version == seed_data.SEED_VERSION
    dash = migrated.dashboard("林知远")
    assert dash["stats"][0]["value"] == "8"
    assert dash["stats"][1]["value"] == str(47 + len(migrated.get_contract("ct_dynamic")["risks"]))
