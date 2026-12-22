"""SQLite persistence + demo seeding for the 衡契 workbench API."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from . import seed_data as seed
from .engine.reviewer import ReviewOutcome, compute_risk_score, overall_risk_level
from .playbook import load_playbook
from .schemas import Playbook

ROOT_DIR = Path(__file__).resolve().parents[2]
DEMO_NOW = datetime(2026, 12, 22, 10, 0, 0)


def hash_password(password: str) -> str:
    return hashlib.sha256(f"hengqi::{password}".encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def format_updated_label(iso: str, *, is_dynamic: int = 0) -> str:
    if is_dynamic:
        return "刚刚"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    if dt.date() == DEMO_NOW.date():
        return f"今天 {dt.strftime('%H:%M')}"
    if dt.date() == DEMO_NOW.date() - timedelta(days=1):
        return f"昨天 {dt.strftime('%H:%M')}"
    return dt.strftime("%m-%d %H:%M")


def _task_action(status: str) -> tuple[str, str]:
    if status == "completed":
        return "查看报告", "report"
    if status == "reviewing":
        return "查看进度", "progress"
    return "开始审查", "start"


class Store:
    def __init__(self, data_dir: str | Path | None = None):
        configured = data_dir or os.environ.get("CLAUSELENS_DATA_DIR") or (ROOT_DIR / "data")
        self.data_dir = Path(configured)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir = self.data_dir / "uploads"
        self.reports_dir = self.data_dir / "reports"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "hengqi.db"
        self._lock = threading.RLock()
        self.init_db()
        self.seed_if_empty()

    # ------------------------------------------------------------------ infra
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, name TEXT, role TEXT, email TEXT UNIQUE, phone TEXT,
            password_hash TEXT, avatar_initial TEXT, workspace_id TEXT
        );
        CREATE TABLE IF NOT EXISTS workspaces (
            id TEXT PRIMARY KEY, name TEXT, plan TEXT, quota_total INTEGER,
            quota_base_used INTEGER, default_playbook TEXT, standard_version TEXT
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY, user_id TEXT, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS analytics (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS trend (
            month TEXT PRIMARY KEY, sort INTEGER, contracts INTEGER, high_risk INTEGER
        );
        CREATE TABLE IF NOT EXISTS contracts (
            id TEXT PRIMARY KEY, code TEXT UNIQUE, title TEXT, type TEXT, task_type TEXT,
            risk_level TEXT, risk_score INTEGER, status TEXT, counterparty TEXT,
            party_a TEXT, party_b TEXT, amount TEXT, period_start TEXT, period_end TEXT,
            period TEXT, sign_date TEXT, law TEXT, filename TEXT, file_path TEXT,
            raw_text TEXT, summary TEXT, source TEXT, standard_version TEXT,
            word_count INTEGER, clause_count INTEGER, created_by TEXT, created_at TEXT,
            updated_at TEXT, sort_order INTEGER, is_dynamic INTEGER DEFAULT 0,
            featured INTEGER DEFAULT 0, summary_extra_json TEXT, playbook_id TEXT,
            playbook_sha256 TEXT, findings_json TEXT, elapsed_ms INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS risks (
            id TEXT PRIMARY KEY, contract_id TEXT, sort_order INTEGER, clause_label TEXT,
            clause_no TEXT, title TEXT, category TEXT, risk_level TEXT, description TEXT,
            clause_text TEXT, rule_id TEXT, rule_title TEXT, verdict TEXT,
            evidence_json TEXT, negative_json TEXT, coverage_json TEXT,
            adopted INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_risks_contract ON risks(contract_id, sort_order);
        CREATE TABLE IF NOT EXISTS suggestions (
            id TEXT PRIMARY KEY, contract_id TEXT, risk_id TEXT, item_no TEXT,
            title TEXT, content TEXT, detail TEXT, priority INTEGER,
            adopted INTEGER DEFAULT 0, sort_order INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_suggestions_contract ON suggestions(contract_id, priority);
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, contract_id TEXT, round_label TEXT, name TEXT,
            code TEXT, company TEXT, type TEXT, risk_level TEXT, status TEXT,
            progress INTEGER, owner TEXT, updated_at TEXT, updated_label TEXT,
            sort_order INTEGER, source TEXT DEFAULT 'seed'
        );
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY, contract_id TEXT, title TEXT, contract_code TEXT,
            type TEXT, risk_level TEXT, score INTEGER, created_at TEXT,
            created_label TEXT, status TEXT, confirm_status TEXT, sort_order INTEGER
        );
        CREATE TABLE IF NOT EXISTS templates (
            id TEXT PRIMARY KEY, name TEXT, category TEXT, description TEXT,
            clauses_count INTEGER, usage_count INTEGER, updated_at TEXT,
            content TEXT, tags_json TEXT, sort_order INTEGER
        );
        CREATE TABLE IF NOT EXISTS rules (
            rule_id TEXT PRIMARY KEY, sort_order INTEGER, payload_json TEXT,
            enabled INTEGER DEFAULT 1, hit_count INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY, title TEXT, body TEXT, tone TEXT,
            created_label TEXT, read INTEGER DEFAULT 0, link TEXT
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """
        with self._lock, self.connect() as conn:
            conn.executescript(schema)

    # ------------------------------------------------------------------- seed
    def seed_if_empty(self) -> None:
        with self._lock, self.connect() as conn:
            existing = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
            version_row = conn.execute("SELECT value FROM meta WHERE key = 'seed_version'").fetchone()
            current_version = version_row["value"] if version_row else None
            if existing and current_version == seed.SEED_VERSION:
                return
            if existing:
                # Seed dataset changed (e.g. old demo data -> CCL-DRR test data):
                # replace only non-dynamic seed rows and keep user-uploaded contracts.
                self._delete_seed_content(conn)
                conn.execute(
                    "UPDATE workspaces SET quota_total = ?, quota_base_used = ?, default_playbook = ?, standard_version = ?",
                    (
                        seed.WORKSPACE["quotaTotal"],
                        seed.WORKSPACE["quotaBaseUsed"],
                        seed.WORKSPACE["defaultPlaybook"],
                        seed.WORKSPACE["standardVersion"],
                    ),
                )
            else:
                self._insert_base_seed(conn)
            self._ensure_seed_rules(conn)
            self._insert_seed_content(conn)
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('seed_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (seed.SEED_VERSION,),
            )

    def _insert_base_seed(self, conn: sqlite3.Connection) -> None:
        user = seed.USER
        conn.execute(
            "INSERT INTO users (id, name, role, email, phone, password_hash, avatar_initial, workspace_id) VALUES (?,?,?,?,?,?,?,?)",
            (user["id"], user["name"], user["role"], user["email"], user["phone"], hash_password(user["password"]), user["avatarInitial"], user["workspaceId"]),
        )
        ws = seed.WORKSPACE
        conn.execute(
            "INSERT INTO workspaces (id, name, plan, quota_total, quota_base_used, default_playbook, standard_version) VALUES (?,?,?,?,?,?,?)",
            (ws["id"], ws["name"], ws["plan"], ws["quotaTotal"], ws["quotaBaseUsed"], ws["defaultPlaybook"], ws["standardVersion"]),
        )
        for idx, tpl in enumerate(seed.TEMPLATES):
            conn.execute(
                "INSERT INTO templates (id, name, category, description, clauses_count, usage_count, updated_at, content, tags_json, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tpl["id"], tpl["name"], tpl["category"], tpl["description"], tpl["clausesCount"], tpl["usageCount"], tpl["updatedAt"], tpl["content"], _json(tpl["tags"]), idx),
            )
        for key, value in seed.DEFAULT_SETTINGS.items():
            conn.execute("INSERT INTO settings (key, value_json) VALUES (?,?)", (key, _json(value)))

    def _ensure_seed_rules(self, conn: sqlite3.Connection) -> None:
        playbook = load_playbook()
        for idx, rule in enumerate(playbook.rules):
            conn.execute(
                "INSERT OR IGNORE INTO rules (rule_id, sort_order, payload_json, enabled, hit_count) VALUES (?,?,?,?,?)",
                (rule.id, idx, _json(rule.model_dump(mode="json", by_alias=True)), 1, seed.RULE_HIT_COUNTS.get(rule.id, 0)),
            )
            conn.execute(
                "UPDATE rules SET sort_order = ?, payload_json = ?, hit_count = ? WHERE rule_id = ?",
                (idx, _json(rule.model_dump(mode="json", by_alias=True)), seed.RULE_HIT_COUNTS.get(rule.id, 0), rule.id),
            )

    def _delete_seed_content(self, conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM risks WHERE contract_id IN (SELECT id FROM contracts WHERE is_dynamic = 0)")
        conn.execute("DELETE FROM suggestions WHERE contract_id IN (SELECT id FROM contracts WHERE is_dynamic = 0)")
        conn.execute("DELETE FROM tasks WHERE source = 'seed' OR contract_id IN (SELECT id FROM contracts WHERE is_dynamic = 0)")
        conn.execute("DELETE FROM reports WHERE contract_id IN (SELECT id FROM contracts WHERE is_dynamic = 0)")
        conn.execute("DELETE FROM contracts WHERE is_dynamic = 0")
        conn.execute("DELETE FROM notifications")
        conn.execute("DELETE FROM analytics")
        conn.execute("DELETE FROM trend")

    def _insert_seed_content(self, conn: sqlite3.Connection) -> None:
        for key, value in seed.ANALYTICS.items():
            conn.execute("INSERT OR REPLACE INTO analytics (key, value) VALUES (?,?)", (key, _json(value)))
        for idx, row in enumerate(seed.TREND):
            conn.execute("INSERT OR REPLACE INTO trend (month, sort, contracts, high_risk) VALUES (?,?,?,?)", (row["month"], idx, row["contracts"], row["highRisk"]))

        for idx, contract in enumerate(seed.CONTRACTS):
            raw_text = seed.read_seed_contract_raw(contract)
            if not raw_text:
                raise RuntimeError(f"seed contract text missing: {contract['id']} ({contract.get('rawTextFile')})")
            self._insert_seed_contract(conn, contract, idx, raw_text)

        for task in seed.TASKS:
            conn.execute(
                """INSERT INTO tasks (id, contract_id, round_label, name, code, company, type, risk_level, status, progress, owner, updated_at, updated_label, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task["id"], task["contractId"], task["roundLabel"], task["name"], task["code"], task["company"], task["type"], task["riskLevel"], task["status"], task["progress"], task["owner"], task["updatedAt"], task["updatedLabel"], task["sortOrder"]),
            )
        for report in seed.REPORTS:
            conn.execute(
                """INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (report["id"], report["contractId"], report["title"], report["contractCode"], report["type"], report["riskLevel"], report["score"], report["createdAt"], report["createdLabel"], report["status"], report["confirmStatus"], report["sortOrder"]),
            )
        for note in seed.NOTIFICATIONS:
            conn.execute(
                "INSERT INTO notifications (id, title, body, tone, created_label, read, link) VALUES (?,?,?,?,?,?,?)",
                (note["id"], note["title"], note["body"], note["tone"], note["createdLabel"], note["read"], note["link"]),
            )

    def _insert_seed_contract(self, conn: sqlite3.Connection, contract: dict[str, Any], idx: int, raw_text: str) -> None:
        featured = 1 if contract.get("featured") else 0
        findings = contract.get("findingsJson")
        conn.execute(
            """INSERT INTO contracts (id, code, title, type, task_type, risk_level, risk_score, status, counterparty,
                   party_a, party_b, amount, period_start, period_end, period, sign_date, law, filename, file_path,
                   raw_text, summary, source, standard_version, word_count, clause_count, created_by, created_at,
                   updated_at, sort_order, is_dynamic, featured, summary_extra_json, playbook_id, playbook_sha256,
                   findings_json, elapsed_ms)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                contract["id"], contract["code"], contract["title"], contract["type"], contract.get("taskType", contract["type"]),
                contract["riskLevel"], contract["riskScore"], contract["status"], contract["counterparty"], contract["partyA"],
                contract["partyB"], contract["amount"], contract["periodStart"], contract["periodEnd"], contract["period"],
                contract["signDate"], contract["law"], contract["filename"], None, raw_text,
                contract["summary"], contract["source"], contract["standardVersion"], contract["wordCount"], contract["clauseCount"],
                seed.USER["id"], contract["createdAt"], contract["updatedAt"], idx + 1, 0, featured, None,
                contract.get("playbookId", "vendor-purchase-cn"), contract.get("playbookSha256", ""),
                _json(findings) if findings is not None else None, int(contract.get("elapsedMs", 0) or 0),
            ),
        )
        risks = contract.get("risks", [])
        risk_levels = [r["riskLevel"] for r in risks]
        # Ensure the seeded level/score stay coherent with the curated risk set (already tuned).
        del risk_levels
        for risk in risks:
            conn.execute(
                """INSERT INTO risks (id, contract_id, sort_order, clause_label, clause_no, title, category, risk_level,
                       description, clause_text, rule_id, rule_title, verdict, evidence_json, negative_json,
                       coverage_json, adopted)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    risk["id"], contract["id"], risk["sortOrder"], risk["clauseLabel"], risk.get("clauseNo"), risk["title"],
                    risk["category"], risk["riskLevel"], risk["description"], risk["clauseText"], risk["ruleId"],
                    risk["ruleTitle"], risk["verdict"], _json(risk["evidence"]), _json(risk["negativeEvidence"]) if risk.get("negativeEvidence") else None,
                    _json(risk["coverage"]), 0,
                ),
            )
        suggestions = contract.get("suggestions", [])
        if not suggestions:
            suggestions = [
                {
                    "id": f"{contract['id']}_sg_{i + 1:02d}",
                    "riskId": risk["id"],
                    "itemNo": f"{i + 1:02d}",
                    "title": f"{risk['clauseLabel']} · {risk['title']}",
                    "content": risk["_suggestion"],
                    "detail": f"{risk['description']}\n\n修改建议：{risk['_suggestion']}",
                    "priority": i + 1,
                    "adopted": False,
                }
                for i, risk in enumerate(r for r in risks if r.get("_suggestion"))
            ]
        for idx_s, sug in enumerate(suggestions):
            conn.execute(
                """INSERT INTO suggestions (id, contract_id, risk_id, item_no, title, content, detail, priority, adopted, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (sug["id"], contract["id"], sug["riskId"], sug["itemNo"], sug["title"], sug["content"], sug["detail"], sug["priority"], 1 if sug.get("adopted") else 0, idx_s),
            )

    # ------------------------------------------------------------------- auth
    def get_user_for_login(self, account: str) -> dict[str, Any] | None:
        if not account:
            return None
        handle = account.strip().lower()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE lower(email) = ? OR phone = ?", (handle, account.strip())).fetchone()
            return dict(row) if row else None

    def verify_login(self, account: str, password: str) -> dict[str, Any] | None:
        user = self.get_user_for_login(account)
        if not user:
            return None
        if user["password_hash"] != hash_password(password):
            return None
        return user

    def create_session(self, user_id: str) -> str:
        token = "hq_" + uuid.uuid4().hex + uuid.uuid4().hex[:8]
        with self._lock, self.connect() as conn:
            conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?,?,?)", (token, user_id, _now_iso()))
        return token

    def delete_session(self, token: str) -> None:
        with self._lock, self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def get_user_by_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON s.user_id = u.id WHERE s.token = ?", (token,)
            ).fetchone()
            return dict(row) if row else None

    def get_workspace(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM workspaces LIMIT 1").fetchone()
            ws = dict(row) if row else dict(seed.WORKSPACE)
            return ws

    def serialize_user(self, user: dict[str, Any]) -> dict[str, Any]:
        ws = self.get_workspace()
        dynamic = self._dynamic_counts()
        return {
            "id": user["id"],
            "name": user["name"],
            "role": user["role"],
            "email": user["email"],
            "phone": user["phone"],
            "avatarInitial": user["avatar_initial"],
            "company": "星河科技有限公司",
            "workspace": {
                "id": ws["id"],
                "name": ws["name"],
                "plan": ws["plan"],
                "quotaUsed": ws["quota_base_used"] + dynamic["contracts"],
                "quotaTotal": ws["quota_total"],
            },
        }

    def _dynamic_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            contracts = conn.execute("SELECT COUNT(*) AS c FROM contracts WHERE is_dynamic = 1").fetchone()["c"]
            risk_rows = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN r.risk_level='high' THEN 1 ELSE 0 END),0) AS high, "
                "COALESCE(SUM(CASE WHEN r.risk_level='medium' THEN 1 ELSE 0 END),0) AS medium, "
                "COALESCE(SUM(CASE WHEN r.risk_level='low' THEN 1 ELSE 0 END),0) AS low, COUNT(*) AS total "
                "FROM risks r JOIN contracts c ON r.contract_id = c.id WHERE c.is_dynamic = 1"
            ).fetchone()
            return {
                "contracts": contracts,
                "high": risk_rows["high"] or 0,
                "medium": risk_rows["medium"] or 0,
                "low": risk_rows["low"] or 0,
                "risks": risk_rows["total"] or 0,
            }

    # -------------------------------------------------------------- dashboard
    def _task_to_dict(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        action_label, action_kind = _task_action(d["status"])
        return {
            "id": d["id"],
            "contractId": d["contract_id"],
            "roundLabel": d["round_label"],
            "name": d["name"],
            "code": d["code"],
            "company": d["company"],
            "type": d["type"],
            "riskLevel": d["risk_level"],
            "status": d["status"],
            "progress": d["progress"],
            "owner": d["owner"],
            "updatedAt": d["updated_at"],
            "updatedLabel": d["updated_label"],
            "actionLabel": action_label,
            "actionKind": action_kind,
        }

    def dashboard(self, user_name: str | None = None) -> dict[str, Any]:
        dynamic = self._dynamic_counts()
        name = user_name or seed.USER["name"]
        with self.connect() as conn:
            tasks = [self._task_to_dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY sort_order ASC").fetchall()]
            task_total = len(tasks)
            pending_tasks = sum(1 for t in tasks if t["status"] in {"pending", "reviewing"})
            pending_reports = conn.execute("SELECT COUNT(*) AS c FROM reports WHERE risk_level = 'high' AND confirm_status = 'pending'").fetchone()["c"]
            trend_rows = conn.execute("SELECT * FROM trend ORDER BY sort ASC").fetchall()
            ws = conn.execute("SELECT * FROM workspaces LIMIT 1").fetchone()

        monthly_contracts = seed.ANALYTICS["monthlyContracts"] + dynamic["contracts"]
        total_risks = seed.ANALYTICS["riskClauses"] + dynamic["risks"]
        high_risks = seed.ANALYTICS["highRiskClauses"] + dynamic["high"]
        med_risks = seed.RISK_DISTRIBUTION_BASE["medium"] + dynamic["medium"]
        low_risks = seed.RISK_DISTRIBUTION_BASE["low"] + dynamic["low"]
        quota_used = ws["quota_base_used"] + dynamic["contracts"]
        return {
            "greetingTitle": "审查工作台",
            "greeting": f"早上好，{name}。今日有 {pending_tasks} 份合同等待审查，{pending_reports} 份高风险报告待确认。",
            "pendingTasks": pending_tasks,
            "pendingReports": pending_reports,
            "stats": [
                {
                    "key": "monthlyContracts", "label": "本月审查合同", "value": str(monthly_contracts), "unit": "份",
                    "delta": seed.ANALYTICS["monthlyDelta"], "deltaTone": "positive", "icon": "file",
                },
                {
                    "key": "riskClauses", "label": "识别风险条款", "value": str(total_risks), "unit": "条",
                    "delta": f"高风险 {high_risks} 条", "deltaTone": "danger", "icon": "alert",
                },
                {
                    "key": "avgTime", "label": "平均审查用时", "value": seed.ANALYTICS["avgReviewTime"], "unit": seed.ANALYTICS.get("avgReviewUnit", "分:秒"),
                    "delta": seed.ANALYTICS["timeDelta"], "deltaTone": "positive", "icon": "clock",
                },
                {
                    "key": "passRate", "label": "审查通过率", "value": str(seed.ANALYTICS["passRate"]), "unit": "%",
                    "delta": seed.ANALYTICS["passRateDelta"], "deltaTone": "positive", "icon": "shield",
                },
            ],
            "trend": [
                {"month": r["month"], "contracts": r["contracts"], "highRisk": r["high_risk"]}
                for r in trend_rows
            ],
            "riskDistribution": {
                "total": total_risks,
                "high": high_risks,
                "medium": med_risks,
                "low": low_risks,
                "note": (
                    f"共 {total_risks} 条 · 高风险 {high_risks} 条"
                    f"（{round(100 * high_risks / total_risks, 1) if total_risks else 0.0}%）"
                ),
            },
            "recentTasks": tasks[:5],
            "taskTotal": task_total,
            "quota": {"used": quota_used, "total": ws["quota_total"]},
        }

    # -------------------------------------------------------------- contracts
    def _contract_row_to_summary(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        counts = conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN risk_level='high' THEN 1 ELSE 0 END),0) AS high FROM risks WHERE contract_id = ?",
            (row["id"],),
        ).fetchone()
        return {
            "id": row["id"],
            "code": row["code"],
            "title": row["title"],
            "type": row["type"],
            "taskType": row["task_type"],
            "riskLevel": row["risk_level"],
            "riskScore": row["risk_score"],
            "status": row["status"],
            "counterparty": row["counterparty"],
            "amount": row["amount"],
            "period": row["period"],
            "signDate": row["sign_date"],
            "updatedAt": row["updated_at"],
            "updatedLabel": format_updated_label(row["updated_at"], is_dynamic=row["is_dynamic"]),
            "riskCount": counts["total"],
            "highRiskCount": counts["high"] or 0,
            "summary": row["summary"],
            "filename": row["filename"],
            "source": row["source"],
            "isDynamic": bool(row["is_dynamic"]),
        }

    def list_contracts(self, query: str | None = None, risk: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM contracts ORDER BY sort_order ASC, created_at DESC").fetchall()
            items = [self._contract_row_to_summary(conn, row) for row in rows]
        if query:
            q = query.strip().lower()
            items = [i for i in items if q in i["title"].lower() or q in i["code"].lower() or q in i["counterparty"].lower() or q in i["type"].lower()]
        if risk and risk != "all":
            items = [i for i in items if i["riskLevel"] == risk]
        if status and status != "all":
            items = [i for i in items if i["status"] == status]
        return items

    def _risk_rows(self, conn: sqlite3.Connection, contract_id: str) -> list[dict[str, Any]]:
        risk_rows = conn.execute("SELECT * FROM risks WHERE contract_id = ? ORDER BY sort_order ASC", (contract_id,)).fetchall()
        sug_rows = conn.execute("SELECT * FROM suggestions WHERE contract_id = ? ORDER BY priority ASC, sort_order ASC", (contract_id,)).fetchall()
        sug_by_risk = {r["risk_id"]: self._suggestion_to_dict(r) for r in sug_rows}
        risks = []
        for row in risk_rows:
            evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else []
            negative = json.loads(row["negative_json"]) if row["negative_json"] else None
            coverage = json.loads(row["coverage_json"]) if row["coverage_json"] else None
            sug = sug_by_risk.get(row["id"])
            risks.append({
                "id": row["id"],
                "sortOrder": row["sort_order"],
                "clauseLabel": row["clause_label"],
                "clauseNo": row["clause_no"],
                "title": row["title"],
                "category": row["category"],
                "riskLevel": row["risk_level"],
                "description": row["description"],
                "clauseText": row["clause_text"],
                "ruleId": row["rule_id"],
                "ruleTitle": row["rule_title"],
                "verdict": row["verdict"],
                "evidence": evidence,
                "negativeEvidence": negative,
                "coverage": coverage,
                "adopted": bool(row["adopted"]),
                "suggestion": (
                    {"id": sug["id"], "title": sug["title"], "content": sug["content"], "adopted": sug["adopted"]}
                    if sug else None
                ),
            })
        return risks

    @staticmethod
    def _suggestion_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        return {
            "id": d["id"],
            "riskId": d["risk_id"],
            "itemNo": d["item_no"],
            "title": d["title"],
            "content": d["content"],
            "detail": d["detail"],
            "priority": d["priority"],
            "adopted": bool(d["adopted"]),
        }

    def get_contract(self, contract_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
            if row is None:
                return None
            tasks = conn.execute("SELECT * FROM tasks WHERE contract_id = ? ORDER BY sort_order ASC", (contract_id,)).fetchall()
            risks = self._risk_rows(conn, contract_id)
            sug_rows = conn.execute("SELECT * FROM suggestions WHERE contract_id = ? ORDER BY priority ASC, sort_order ASC", (contract_id,)).fetchall()
            suggestions = [self._suggestion_to_dict(r) for r in sug_rows]
        return self._build_contract_detail(row, risks, suggestions, [self._task_to_dict(t) for t in tasks])

    def _build_contract_detail(
        self,
        row: sqlite3.Row,
        risks: list[dict[str, Any]],
        suggestions: list[dict[str, Any]],
        tasks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        counts = {"high": 0, "medium": 0, "low": 0}
        type_counts: dict[str, int] = {}
        high_types: dict[str, int] = {}
        for risk in risks:
            counts[risk["riskLevel"]] += 1
            type_counts[risk["category"]] = type_counts.get(risk["category"], 0) + 1
            if risk["riskLevel"] == "high":
                high_types[risk["category"]] = high_types.get(risk["category"], 0) + 1
        total = len(risks)
        level_text = {"high": "高风险", "medium": "中风险", "low": "低风险"}.get(row["risk_level"], "低风险")
        extra = json.loads(row["summary_extra_json"]) if row["summary_extra_json"] else {}
        colors = ["cyan", "blue", "purple", "green", "amber", "red"]
        top_types = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        types = [
            {"name": name, "count": count, "color": colors[i % len(colors)]}
            for i, (name, count) in enumerate(top_types)
        ]
        word_count = row["word_count"] or 1
        density_value = round(total / (word_count / 1000), 1) if total else 0.0
        percentile = min(92, max(12, round((100 - row["risk_score"]) * 2.2)))
        suggestion_text = {"high": "建议优先处理", "medium": "建议复核后签署", "low": "风险可控，可常规审批"}[row["risk_level"]]
        pending_high = counts["high"]
        if high_types:
            concentration = "高风险集中在" + "与".join([name for name, _ in sorted(high_types.items(), key=lambda kv: -kv[1])[:2]])
        elif top_types:
            concentration = "风险主要集中在" + "与".join([name for name, _ in top_types[:2]])
        else:
            concentration = "未发现需重点关注的实质性风险"
        risk_summary = {
            "total": total,
            "high": counts["high"],
            "medium": counts["medium"],
            "low": counts["low"],
            "levelText": level_text,
            "suggestionText": extra.get("suggestionText", suggestion_text),
            "percentileText": extra.get("percentileText", f"高于 {percentile}% 的同规模合同"),
            "pendingHighText": extra.get("pendingHighText", f"{pending_high} 项高风险条款待确认" if pending_high else "暂无高风险条款待确认"),
            "concentration": extra.get("concentration", concentration),
            "density": extra.get("density", f"{density_value:.1f} 条/千字"),
            "industryComparison": extra.get("industryComparison", "高于行业均值" if density_value >= 3.5 or counts["high"] > 0 else "低于行业均值"),
            "types": types,
        }
        latest_task = tasks[0] if tasks else None
        adopted_count = sum(1 for s in suggestions if s["adopted"])
        return {
            "id": row["id"],
            "code": row["code"],
            "title": row["title"],
            "type": row["type"],
            "taskType": row["task_type"],
            "riskLevel": row["risk_level"],
            "riskScore": row["risk_score"],
            "status": row["status"],
            "summary": row["summary"],
            "parties": {"partyA": row["party_a"], "partyB": row["party_b"]},
            "meta": {
                "code": row["code"],
                "standardVersion": row["standard_version"],
                "filename": row["filename"],
                "owner": seed.USER["name"],
                "wordCount": row["word_count"],
                "clauseCount": row["clause_count"],
                "source": row["source"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "updatedLabel": format_updated_label(row["updated_at"], is_dynamic=row["is_dynamic"]),
                "playbookId": row["playbook_id"],
                "playbookSha256": row["playbook_sha256"],
                "elapsedMs": row["elapsed_ms"],
                "isDynamic": bool(row["is_dynamic"]),
            },
            "basicInfo": [
                {"label": "合同类型", "value": row["type"]},
                {"label": "合同金额", "value": row["amount"]},
                {"label": "合同期限", "value": row["period"]},
                {"label": "合同相对方", "value": row["counterparty"]},
                {"label": "签署日期", "value": row["sign_date"]},
                {"label": "适用法律", "value": row["law"]},
            ],
            "riskSummary": risk_summary,
            "risks": risks,
            "suggestions": suggestions,
            "suggestionTotal": len(suggestions),
            "adoptedCount": adopted_count,
            "tasks": tasks,
            "latestTask": latest_task,
            "exportNote": "预计 30 秒完成 · 保留条款定位与修改留痕",
        }

    def adopt_suggestion(self, contract_id: str, suggestion_id: str, adopted: bool | None = None) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM suggestions WHERE id = ? AND contract_id = ?", (suggestion_id, contract_id)).fetchone()
            if row is None:
                return None
            new_value = (not bool(row["adopted"])) if adopted is None else bool(adopted)
            conn.execute("UPDATE suggestions SET adopted = ? WHERE id = ?", (1 if new_value else 0, suggestion_id))
            conn.execute("UPDATE risks SET adopted = ? WHERE id = ?", (1 if new_value else 0, row["risk_id"]))
        detail = self.get_contract(contract_id)
        if detail is None:
            return None
        suggestion = next((s for s in detail["suggestions"] if s["id"] == suggestion_id), None)
        return {"suggestion": suggestion, "contract": detail}

    def list_tasks(self, query: str | None = None, status: str | None = None, risk: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY sort_order ASC").fetchall()
            items = [self._task_to_dict(r) for r in rows]
        if query:
            q = query.strip().lower()
            items = [i for i in items if q in i["name"].lower() or q in i["code"].lower() or q in i["company"].lower()]
        if status and status != "all":
            if status == "pending":
                items = [i for i in items if i["status"] in {"pending", "reviewing"}]
            else:
                items = [i for i in items if i["status"] == status]
        if risk and risk != "all":
            items = [i for i in items if i["riskLevel"] == risk]
        return items

    def create_review_contract(
        self,
        *,
        outcome: ReviewOutcome,
        metadata: dict[str, Any],
        raw_text: str,
        filename: str,
        file_path: str | None,
        source: str = "上传合同",
        status: str = "completed",
        playbook: Playbook | None = None,
        summary_override: str | None = None,
        notify: bool = True,
    ) -> dict[str, Any]:
        """Persist an upload/pasted review and its report record."""
        now = _now_iso()
        year = datetime.now().year
        new_contract_id = f"ct_{uuid.uuid4().hex[:10]}"
        with self._lock, self.connect() as conn:
            max_row = conn.execute("SELECT MAX(CAST(substr(code, 9) AS INTEGER)) AS m FROM contracts WHERE code LIKE 'HQ-%'").fetchone()
            next_seq = (max_row["m"] or 0) + 1
            code = f"HQ-{year}-{next_seq:04d}"
            min_sort = conn.execute("SELECT COALESCE(MIN(sort_order), 1) AS m FROM contracts").fetchone()["m"]
            sort_order = min_sort - 1
            summary = summary_override or self._compose_review_summary(outcome)
            playbook_sha = playbook.sha256() if playbook else outcome.playbook_sha256
            conn.execute(
                """INSERT INTO contracts (id, code, title, type, task_type, risk_level, risk_score, status, counterparty,
                       party_a, party_b, amount, period_start, period_end, period, sign_date, law, filename, file_path,
                       raw_text, summary, source, standard_version, word_count, clause_count, created_by, created_at,
                       updated_at, sort_order, is_dynamic, featured, summary_extra_json, playbook_id, playbook_sha256,
                       findings_json, elapsed_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    new_contract_id, code, metadata["title"], metadata["type"], metadata["type"],
                    outcome.risk_level, outcome.risk_score, status, metadata.get("counterparty") or metadata.get("partyB") or "待确认",
                    metadata.get("partyA") or "星河科技有限公司", metadata.get("partyB") or "合同相对方",
                    metadata.get("amount") or "未约定", metadata.get("periodStart") or "", metadata.get("periodEnd") or "",
                    metadata.get("period") or "未约定", metadata.get("signDate") or "未约定", metadata.get("law") or "未约定",
                    filename, file_path, raw_text, summary, source, seed.WORKSPACE["standardVersion"],
                    metadata.get("wordCount") or len(raw_text), metadata.get("clauseCount") or 0,
                    seed.USER["id"], now, now, sort_order, 1, 0, None, outcome.playbook_id, playbook_sha,
                    _json(outcome.findings_json), outcome.elapsed_ms,
                ),
            )
            for risk in outcome.risks:
                conn.execute(
                    """INSERT INTO risks (id, contract_id, sort_order, clause_label, clause_no, title, category, risk_level,
                           description, clause_text, rule_id, rule_title, verdict, evidence_json, negative_json,
                           coverage_json, adopted)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f"{new_contract_id}_{risk.id}", new_contract_id, risk.sort_order, risk.clause_label, risk.clause_no,
                        risk.title, risk.category, risk.risk_level, risk.description, risk.clause_text, risk.rule_id,
                        risk.rule_title, risk.verdict, _json(risk.evidence), _json(risk.negative) if risk.negative else None,
                        _json(risk.coverage), 0,
                    ),
                )
            for idx, sug in enumerate(outcome.suggestions):
                conn.execute(
                    """INSERT INTO suggestions (id, contract_id, risk_id, item_no, title, content, detail, priority, adopted, sort_order)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (f"{new_contract_id}_{sug.id}", new_contract_id, f"{new_contract_id}_{sug.risk_id}", sug.item_no, sug.title, sug.content, sug.detail, sug.priority, 0, idx),
                )
            # Task record (new tasks float to the top of the dashboard).
            min_task_sort = conn.execute("SELECT COALESCE(MIN(sort_order), 1) AS m FROM tasks").fetchone()["m"]
            task_id = f"tk_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO tasks (id, contract_id, round_label, name, code, company, type, risk_level, status, progress, owner, updated_at, updated_label, sort_order, source)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task_id, new_contract_id, "第 1 轮 · AI 审查", metadata["title"], code, metadata.get("counterparty") or "待确认", metadata["type"], outcome.risk_level, status, 100 if status == "completed" else 40, seed.USER["name"], now, "刚刚", min_task_sort - 1, "upload"),
            )
            # Report record.
            min_rep_sort = conn.execute("SELECT COALESCE(MIN(sort_order), 1) AS m FROM reports").fetchone()["m"]
            report_id = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (report_id, new_contract_id, f"{metadata['title']} · 审查报告", code, metadata["type"], outcome.risk_level, outcome.risk_score, now, "刚刚", "已生成", "pending" if outcome.risk_level == "high" else "confirmed", min_rep_sort - 1),
            )
            if notify:
                conn.execute(
                    "INSERT INTO notifications (id, title, body, tone, created_label, read, link) VALUES (?,?,?,?,?,?,?)",
                    (f"ntf_{uuid.uuid4().hex[:8]}", "AI 审查已完成", f"{metadata['title']} 已完成审查，共识别 {len(outcome.risks)} 项风险条款。", "high" if outcome.risk_level == "high" else "success", "刚刚", 0, f"/tasks/{new_contract_id}"),
                )
        detail = self.get_contract(new_contract_id)
        assert detail is not None
        return detail

    @staticmethod
    def _compose_review_summary(outcome: ReviewOutcome) -> str:
        total = len(outcome.risks)
        if total == 0:
            return "10 条审查规则均已闭合，未发现需提示的风险条款，可按常规流程签署。"
        high = outcome.counts["high"]
        medium = outcome.counts["medium"]
        low = outcome.counts["low"]
        top = outcome.types[0]["name"] if outcome.types else "合同条款"
        return f"本次共执行 10 条审查规则，识别 {total} 项风险条款（高风险 {high} 项、中风险 {medium} 项、低风险 {low} 项），主要集中在{top}。"

    # ---------------------------------------------------------------- content
    def list_templates(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM templates ORDER BY sort_order ASC").fetchall()
            return [
                {
                    "id": r["id"], "name": r["name"], "category": r["category"], "description": r["description"],
                    "clausesCount": r["clauses_count"], "usageCount": r["usage_count"], "updatedAt": r["updated_at"],
                    "tags": json.loads(r["tags_json"] or "[]"), "content": r["content"],
                }
                for r in rows
            ]

    def list_rules(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM rules ORDER BY sort_order ASC").fetchall()
            result = []
            for r in rows:
                payload = json.loads(r["payload_json"])
                payload["enabled"] = bool(r["enabled"])
                payload["hitCount"] = r["hit_count"]
                payload["checkType"] = payload["check"]["type"]
                result.append(payload)
            return result

    def toggle_rule(self, rule_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM rules WHERE rule_id = ?", (rule_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE rules SET enabled = ? WHERE rule_id = ?", (1 if enabled else 0, rule_id))
        return next((r for r in self.list_rules() if r["id"] == rule_id), None)

    def list_reports(self, risk: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM reports ORDER BY sort_order ASC, created_at DESC").fetchall()
            items = [self._report_to_dict(r) for r in rows]
        if risk and risk != "all":
            items = [i for i in items if i["riskLevel"] == risk]
        if query:
            q = query.strip().lower()
            items = [i for i in items if q in i["title"].lower() or q in i["contractCode"].lower()]
        return items

    def _report_to_dict(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        return {
            "id": d["id"],
            "contractId": d["contract_id"],
            "title": d["title"],
            "contractCode": d["contract_code"],
            "type": d["type"],
            "riskLevel": d["risk_level"],
            "score": d["score"],
            "createdAt": d["created_at"],
            "createdLabel": d["created_label"],
            "status": d["status"],
            "confirmStatus": d["confirm_status"],
        }

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            return self._report_to_dict(row) if row else None

    def ensure_report(self, contract_id: str) -> dict[str, Any]:
        """Ensure a report record exists for a contract (creates one if needed)."""
        now = _now_iso()
        with self._lock, self.connect() as conn:
            contract = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
            if contract is None:
                raise KeyError(contract_id)
            row = conn.execute("SELECT * FROM reports WHERE contract_id = ? ORDER BY sort_order ASC LIMIT 1", (contract_id,)).fetchone()
            if row:
                conn.execute("UPDATE reports SET created_label = created_label WHERE id = ?", (row["id"],))
                return self._report_to_dict(row)
            min_sort = conn.execute("SELECT COALESCE(MIN(sort_order), 1) AS m FROM reports").fetchone()["m"]
            rid = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, contract_id, f"{contract['title']} · 审查报告", contract["code"], contract["task_type"] or contract["type"], contract["risk_level"], contract["risk_score"], now, "刚刚", "已生成", "pending" if contract["risk_level"] == "high" else "confirmed", min_sort - 1),
            )
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (rid,)).fetchone()
            return self._report_to_dict(row)

    def confirm_report(self, report_id: str) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE reports SET confirm_status = 'confirmed' WHERE id = ?", (report_id,))
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            return self._report_to_dict(row)

    def list_notifications(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM notifications ORDER BY rowid ASC").fetchall()
            return [
                {
                    "id": r["id"], "title": r["title"], "body": r["body"], "tone": r["tone"],
                    "createdLabel": r["created_label"], "read": bool(r["read"]), "link": r["link"],
                }
                for r in rows
            ]

    def mark_notifications_read(self, ids: list[str] | None = None) -> None:
        with self._lock, self.connect() as conn:
            if ids is None:
                conn.execute("UPDATE notifications SET read = 1")
            else:
                for nid in ids:
                    conn.execute("UPDATE notifications SET read = 1 WHERE id = ?", (nid,))

    def get_settings(self) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
            return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = set(seed.DEFAULT_SETTINGS.keys())
        with self._lock, self.connect() as conn:
            for key, value in patch.items():
                if key in allowed:
                    conn.execute(
                        "INSERT INTO settings (key, value_json) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                        (key, _json(value)),
                    )
        return self.get_settings()

    def search(self, query: str, limit: int = 8) -> dict[str, Any]:
        q = (query or "").strip().lower()
        if not q:
            return {"contracts": [], "tasks": [], "risks": [], "rules": [], "templates": []}
        with self.connect() as conn:
            contracts = [
                {"id": r["id"], "title": r["title"], "code": r["code"], "riskLevel": r["risk_level"]}
                for r in conn.execute(
                    "SELECT c.id, c.title, c.code, c.risk_level FROM contracts c "
                    "LEFT JOIN risks k ON k.contract_id = c.id "
                    "WHERE lower(c.title) LIKE ? OR lower(c.code) LIKE ? OR lower(c.counterparty) LIKE ? "
                    "OR lower(COALESCE(k.title, '')) LIKE ? OR lower(COALESCE(k.description, '')) LIKE ? "
                    "GROUP BY c.id ORDER BY MIN(c.sort_order) ASC LIMIT ?",
                    (f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", limit),
                ).fetchall()
            ]
            tasks = [
                {"id": r["id"], "contractId": r["contract_id"], "name": r["name"], "code": r["code"], "status": r["status"]}
                for r in conn.execute("SELECT id, contract_id, name, code, status FROM tasks WHERE lower(name) LIKE ? OR lower(code) LIKE ? OR lower(company) LIKE ? LIMIT ?", (f"%{q}%", f"%{q}%", f"%{q}%", limit)).fetchall()
            ]
            risks = [
                {"id": r["id"], "contractId": r["contract_id"], "contractTitle": r["contract_title"], "title": r["title"], "clauseLabel": r["clause_label"], "riskLevel": r["risk_level"], "description": r["description"]}
                for r in conn.execute(
                    "SELECT k.id, k.contract_id, c.title AS contract_title, k.title, k.clause_label, k.risk_level, k.description "
                    "FROM risks k JOIN contracts c ON c.id = k.contract_id "
                    "WHERE lower(k.title) LIKE ? OR lower(k.description) LIKE ? OR lower(k.clause_text) LIKE ? ORDER BY k.sort_order ASC LIMIT ?",
                    (f"%{q}%", f"%{q}%", f"%{q}%", limit),
                ).fetchall()
            ]
            rules = []
            for r in conn.execute("SELECT payload_json FROM rules").fetchall():
                payload = json.loads(r["payload_json"])
                hay = (payload["title"] + payload.get("description", "") + " ".join(payload["searchHints"].get("keywords", []))).lower()
                if q in hay:
                    rules.append({"id": payload["id"], "title": payload["title"], "risk": payload["risk"], "category": payload["category"]})
            rules = rules[:limit]
            templates = [
                {"id": r["id"], "name": r["name"], "category": r["category"], "description": r["description"]}
                for r in conn.execute("SELECT id, name, category, description FROM templates WHERE lower(name) LIKE ? OR lower(category) LIKE ? OR lower(description) LIKE ? LIMIT ?", (f"%{q}%", f"%{q}%", f"%{q}%", limit)).fetchall()
            ]
        return {"contracts": contracts, "tasks": tasks, "risks": risks, "rules": rules, "templates": templates}

    def get_contract_source(self, contract_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, code, title, filename, file_path, raw_text FROM contracts WHERE id = ?", (contract_id,)).fetchone()
            return dict(row) if row else None

    def list_all_contracts_with_risks(self) -> list[dict[str, Any]]:
        """Used by report rendering helpers."""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM contracts ORDER BY sort_order ASC").fetchall()
            return [self._contract_row_to_summary(conn, r) for r in rows]
