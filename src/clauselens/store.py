"""SQLite persistence + demo seeding for the 衡契 workbench API."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from . import seed_data as seed
from .engine.reviewer import (
    CATEGORY_LABELS,
    ReviewOutcome,
    RiskItem,
    compute_risk_score,
    overall_risk_level,
)
from .playbook import load_playbook
from .schemas import Playbook

ROOT_DIR = Path(__file__).resolve().parents[2]
DEMO_NOW = datetime(2026, 12, 22, 10, 0, 0)
DEFAULT_TENANT = "t_xinghe"
VALID_ROLES = ("admin", "reviewer", "viewer")


_PBKDF2_ITERATIONS = 210_000
SESSION_TTL = timedelta(days=7)


def hash_password(password: str) -> str:
    """Salted PBKDF2-HMAC-SHA256, stored as ``pbkdf2_sha256$iter$salt$digest``."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def _legacy_hash_password(password: str) -> str:
    return hashlib.sha256(f"hengqi::{password}".encode("utf-8")).hexdigest()


def verify_password(password: str, stored: str) -> bool:
    """Verify against current PBKDF2 format or the legacy unsalted SHA-256."""
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _, iterations, salt_hex, digest_hex = stored.split("$", 3)
            digest = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
            )
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(digest.hex(), digest_hex)
    return hmac.compare_digest(_legacy_hash_password(password), stored)


class LegacyPasswordExpired(Exception):
    """Legacy-hash account presented the correct password after the deadline."""


def legacy_password_deadline(environ: dict[str, str] | None = None) -> datetime | None:
    """Configured legacy-hash cutoff, or None (mechanism disabled).

    ``CLAUSELENS_LEGACY_PASSWORD_DEADLINE`` accepts an ISO date/datetime
    (local time). Unset/invalid means disabled: nobody is locked out.
    The deadline itself is a product decision and is deliberately not
    defaulted here.
    """
    env = environ if environ is not None else os.environ
    raw = env.get("CLAUSELENS_LEGACY_PASSWORD_DEADLINE", "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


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
        conn = sqlite3.connect(self.db_path, timeout=5, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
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
        CREATE TABLE IF NOT EXISTS tenants (
            id TEXT PRIMARY KEY, name TEXT, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, name TEXT, role TEXT, email TEXT UNIQUE, phone TEXT,
            password_hash TEXT, avatar_initial TEXT, workspace_id TEXT,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe',
            role_code TEXT NOT NULL DEFAULT 'viewer'
        );
        CREATE TABLE IF NOT EXISTS workspaces (
            id TEXT PRIMARY KEY, name TEXT, plan TEXT, quota_total INTEGER,
            quota_base_used INTEGER, default_playbook TEXT, standard_version TEXT,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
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
            playbook_sha256 TEXT, findings_json TEXT, elapsed_ms INTEGER DEFAULT 0,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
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
            sort_order INTEGER, source TEXT DEFAULT 'seed',
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
        );
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY, contract_id TEXT, title TEXT, contract_code TEXT,
            type TEXT, risk_level TEXT, score INTEGER, created_at TEXT,
            created_label TEXT, status TEXT, confirm_status TEXT, sort_order INTEGER,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
        );
        CREATE TABLE IF NOT EXISTS templates (
            id TEXT PRIMARY KEY, name TEXT, category TEXT, description TEXT,
            clauses_count INTEGER, usage_count INTEGER, updated_at TEXT,
            content TEXT, tags_json TEXT, sort_order INTEGER,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
        );
        CREATE TABLE IF NOT EXISTS rules (
            rule_id TEXT PRIMARY KEY, sort_order INTEGER, payload_json TEXT,
            enabled INTEGER DEFAULT 1, hit_count INTEGER DEFAULT 0,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY, title TEXT, body TEXT, tone TEXT,
            created_label TEXT, read INTEGER DEFAULT 0, link TEXT,
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe'
        );
        CREATE TABLE IF NOT EXISTS settings (
            tenant_id TEXT NOT NULL DEFAULT 't_xinghe',
            key TEXT NOT NULL, value_json TEXT,
            PRIMARY KEY (tenant_id, key)
        );
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT NOT NULL,
            actor_id TEXT,
            action TEXT NOT NULL,
            target_type TEXT,
            target_id TEXT,
            metadata_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_tenant_time ON audit_logs(tenant_id, created_at);
        CREATE TABLE IF NOT EXISTS manual_review_items (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            contract_id TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            rule_title TEXT,
            reason_code TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            assignee TEXT,
            note TEXT,
            resolved_verdict TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(contract_id, rule_id)
        );
        CREATE INDEX IF NOT EXISTS idx_manual_review_tenant_status ON manual_review_items(tenant_id, status);
        CREATE TABLE IF NOT EXISTS review_idempotency (
            tenant_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            contract_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, idempotency_key)
        );
        CREATE TABLE IF NOT EXISTS auth_attempts (
            key_hash TEXT NOT NULL,
            action TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_auth_attempts_key_time ON auth_attempts(key_hash, action, created_at);
        CREATE TABLE IF NOT EXISTS auth_codes (
            user_id TEXT NOT NULL,
            code_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_auth_codes_user ON auth_codes(user_id, expires_at);
        """
        with self._lock, self.connect() as conn:
            conn.executescript(schema)
            self._migrate_schema(conn)

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Additive migration for existing local databases (tenant/RBAC/audit)."""
        conn.execute(
            "INSERT OR IGNORE INTO tenants (id, name, created_at) VALUES (?,?,?)",
            (DEFAULT_TENANT, "星河科技", _now_iso()),
        )
        for table in ("users", "workspaces", "contracts", "tasks", "reports", "templates", "rules", "notifications"):
            cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if "tenant_id" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT '{DEFAULT_TENANT}'")
        report_cols = {row["name"] for row in conn.execute("PRAGMA table_info(reports)").fetchall()}
        if "snapshot_json" not in report_cols:
            conn.execute("ALTER TABLE reports ADD COLUMN snapshot_json TEXT")
        user_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "role_code" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN role_code TEXT NOT NULL DEFAULT 'viewer'")
        conn.execute(
            "UPDATE users SET role_code='admin' WHERE id='u_001' OR (role='法务经理' AND role_code='viewer')"
        )
        conn.execute(f"UPDATE users SET tenant_id='{DEFAULT_TENANT}' WHERE tenant_id IS NULL OR tenant_id=''")
        conn.execute(f"UPDATE workspaces SET tenant_id='{DEFAULT_TENANT}' WHERE tenant_id IS NULL OR tenant_id=''")
        # Legacy settings table used key as the sole primary key; rebuild as per-tenant.
        settings_cols = {row["name"] for row in conn.execute("PRAGMA table_info(settings)").fetchall()}
        if "tenant_id" not in settings_cols:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS settings_v2 (
                       tenant_id TEXT NOT NULL DEFAULT 't_xinghe',
                       key TEXT NOT NULL,
                       value_json TEXT,
                       PRIMARY KEY (tenant_id, key)
                   )"""
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings_v2 (tenant_id, key, value_json) "
                "SELECT ?, key, value_json FROM settings",
                (DEFAULT_TENANT,),
            )
            conn.execute("DROP TABLE settings")
            conn.execute("ALTER TABLE settings_v2 RENAME TO settings")
        for tenant_id, table, columns in (
            (DEFAULT_TENANT, "contracts", "tenant_id"),
            (DEFAULT_TENANT, "tasks", "tenant_id"),
            (DEFAULT_TENANT, "reports", "tenant_id"),
            (DEFAULT_TENANT, "notifications", "tenant_id"),
            (DEFAULT_TENANT, "templates", "tenant_id"),
            (DEFAULT_TENANT, "rules", "tenant_id"),
        ):
            conn.execute(f"UPDATE {table} SET {columns}=? WHERE {columns} IS NULL OR {columns}=''", (tenant_id,))
        # Backfill manual review queue from existing needs_human risk rows.
        self._backfill_manual_reviews(conn)

    def _backfill_manual_reviews(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            """SELECT r.id, r.contract_id, r.rule_id, r.rule_title, r.description, r.verdict,
                      r.evidence_json, r.coverage_json, c.tenant_id,
                      c.findings_json AS contract_findings_json
               FROM risks r JOIN contracts c ON c.id = r.contract_id
               WHERE r.verdict = 'needs_human'"""
        ).fetchall()
        findings_cache: dict[str, dict[str, str]] = {}
        for row in rows:
            reason_code = None
            try:
                coverage = json.loads(row["coverage_json"]) if row["coverage_json"] else {}
                if isinstance(coverage, dict):
                    reason_code = coverage.get("reasonCode") or coverage.get("reason_code")
            except Exception:
                reason_code = None
            if not reason_code:
                contract_id = row["contract_id"]
                if contract_id not in findings_cache:
                    reason_map: dict[str, str] = {}
                    try:
                        findings = json.loads(row["contract_findings_json"]) if row["contract_findings_json"] else []
                        if isinstance(findings, list):
                            for item in findings:
                                if isinstance(item, dict) and item.get("ruleId") and item.get("reasonCode"):
                                    reason_map[str(item["ruleId"])] = str(item["reasonCode"])
                    except Exception:
                        reason_map = {}
                    findings_cache[contract_id] = reason_map
                reason_code = findings_cache[contract_id].get(row["rule_id"])
            existing = conn.execute(
                "SELECT id, reason_code FROM manual_review_items WHERE contract_id=? AND rule_id=?",
                (row["contract_id"], row["rule_id"]),
            ).fetchone()
            if existing:
                if existing["reason_code"] is None and reason_code:
                    conn.execute(
                        "UPDATE manual_review_items SET reason_code = ? WHERE id = ?",
                        (reason_code, existing["id"]),
                    )
                continue
            now = _now_iso()
            conn.execute(
                """INSERT INTO manual_review_items
                   (id, tenant_id, contract_id, rule_id, rule_title, reason_code, status, assignee, note, resolved_verdict, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"mr_{uuid.uuid4().hex[:10]}", row["tenant_id"], row["contract_id"], row["rule_id"],
                    row["rule_title"], reason_code, "pending", None, None, None, now, now,
                ),
            )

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
            self._backfill_manual_reviews(conn)
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('seed_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (seed.SEED_VERSION,),
            )

    def _insert_base_seed(self, conn: sqlite3.Connection) -> None:
        user = seed.USER
        conn.execute(
            "INSERT INTO users (id, name, role, email, phone, password_hash, avatar_initial, workspace_id, tenant_id, role_code) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (user["id"], user["name"], user["role"], user["email"], user["phone"], hash_password(user["password"]), user["avatarInitial"], user["workspaceId"], DEFAULT_TENANT, "admin"),
        )
        ws = seed.WORKSPACE
        conn.execute(
            "INSERT INTO workspaces (id, name, plan, quota_total, quota_base_used, default_playbook, standard_version, tenant_id) VALUES (?,?,?,?,?,?,?,?)",
            (ws["id"], ws["name"], ws["plan"], ws["quotaTotal"], ws["quotaBaseUsed"], ws["defaultPlaybook"], ws["standardVersion"], DEFAULT_TENANT),
        )
        for idx, tpl in enumerate(seed.TEMPLATES):
            conn.execute(
                "INSERT INTO templates (id, name, category, description, clauses_count, usage_count, updated_at, content, tags_json, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tpl["id"], tpl["name"], tpl["category"], tpl["description"], tpl["clausesCount"], tpl["usageCount"], tpl["updatedAt"], tpl["content"], _json(tpl["tags"]), idx),
            )
        for key, value in seed.DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT INTO settings (tenant_id, key, value_json) VALUES (?,?,?)",
                (DEFAULT_TENANT, key, _json(value)),
            )

    def _ensure_seed_rules(self, conn: sqlite3.Connection) -> None:
        playbook = load_playbook()
        for idx, rule in enumerate(playbook.rules):
            conn.execute(
                "INSERT OR IGNORE INTO rules (rule_id, sort_order, payload_json, enabled, hit_count, tenant_id) VALUES (?,?,?,?,?,?)",
                (rule.id, idx, _json(rule.model_dump(mode="json", by_alias=True)), 1, seed.RULE_HIT_COUNTS.get(rule.id, 0), DEFAULT_TENANT),
            )
            conn.execute(
                "UPDATE rules SET sort_order = ?, payload_json = ?, hit_count = ? WHERE rule_id = ?",
                (idx, _json(rule.model_dump(mode="json", by_alias=True)), seed.RULE_HIT_COUNTS.get(rule.id, 0), rule.id),
            )

    def _delete_seed_content(self, conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM manual_review_items WHERE contract_id IN (SELECT id FROM contracts WHERE is_dynamic = 0)")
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
    def check_and_record_auth_attempt(
        self,
        action: str,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> int | None:
        """Sliding-window auth rate limit persisted in SQLite.

        Returns ``None`` when the attempt is allowed (and records it), or the
        number of seconds to wait (Retry-After) when the bucket is full.
        Only a hash of ``key`` (IP + account) is stored, never the raw value.
        ``limit <= 0`` disables the bucket.
        """
        if limit <= 0 or window_seconds <= 0:
            return None
        import math
        import time

        ts = time.time() if now is None else now
        key_hash = hashlib.sha256(f"{action}:{key}".encode("utf-8")).hexdigest()
        with self._lock, self.connect() as conn:
            conn.execute(
                "DELETE FROM auth_attempts WHERE key_hash = ? AND action = ? AND created_at <= ?",
                (key_hash, action, ts - window_seconds),
            )
            rows = conn.execute(
                "SELECT created_at FROM auth_attempts WHERE key_hash = ? AND action = ? ORDER BY created_at",
                (key_hash, action),
            ).fetchall()
            if len(rows) >= limit:
                oldest = float(rows[0]["created_at"])
                return max(1, math.ceil(oldest + window_seconds - ts))
            conn.execute(
                "INSERT INTO auth_attempts (key_hash, action, created_at) VALUES (?,?,?)",
                (key_hash, action, ts),
            )
        return None

    def clear_auth_attempts(self, action: str, key: str) -> None:
        key_hash = hashlib.sha256(f"{action}:{key}".encode("utf-8")).hexdigest()
        with self._lock, self.connect() as conn:
            conn.execute(
                "DELETE FROM auth_attempts WHERE key_hash = ? AND action = ?",
                (key_hash, action),
            )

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
        if not verify_password(password, str(user["password_hash"])):
            return None
        if not str(user["password_hash"]).startswith("pbkdf2_sha256$"):
            deadline = legacy_password_deadline()
            if deadline is not None and datetime.now() >= deadline:
                # Correct password, legacy hash, past the configured cutoff:
                # require reset instead of transparent upgrade. Only reached
                # with valid credentials, so it leaks nothing about accounts.
                raise LegacyPasswordExpired(user["id"])
            # Transparent upgrade of legacy unsalted hashes on successful login.
            with self._lock, self.connect() as conn:
                conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (hash_password(password), user["id"]),
                )
        return user

    # ------------------------------------------------------ verification codes
    @staticmethod
    def _auth_code_hash(user_id: str, code: str) -> str:
        return hashlib.sha256(f"code::{user_id}::{code}".encode("utf-8")).hexdigest()

    def create_auth_code(self, user_id: str, code: str, *, ttl_seconds: int = 600) -> None:
        expires = (datetime.now() + timedelta(seconds=ttl_seconds)).replace(microsecond=0).isoformat()
        with self._lock, self.connect() as conn:
            conn.execute("UPDATE auth_codes SET used = 1 WHERE user_id = ? AND used = 0", (user_id,))
            conn.execute(
                "INSERT INTO auth_codes (user_id, code_hash, expires_at, used, created_at) VALUES (?,?,?,0,?)",
                (user_id, self._auth_code_hash(user_id, code), expires, _now_iso()),
            )

    def consume_auth_code(self, user_id: str, code: str) -> bool:
        """Single-use, expiring check; only the hash is ever stored."""
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT rowid, code_hash, expires_at FROM auth_codes "
                "WHERE user_id = ? AND used = 0 ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row is None or row["expires_at"] < _now_iso():
                return False
            if not hmac.compare_digest(row["code_hash"], self._auth_code_hash(user_id, code.strip())):
                return False
            cursor = conn.execute(
                "UPDATE auth_codes SET used = 1 WHERE rowid = ? AND used = 0", (row["rowid"],)
            )
            return cursor.rowcount == 1

    @staticmethod
    def _session_token_hash(token: str) -> str:
        # Only the hash is persisted: a DB leak must not hand out live sessions.
        # (Pre-existing plaintext sessions are invalidated by this change.)
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_session(self, user_id: str) -> str:
        token = "hq_" + secrets.token_urlsafe(32)
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO sessions (token, user_id, created_at) VALUES (?,?,?)",
                (self._session_token_hash(token), user_id, _now_iso()),
            )
        return token

    def delete_session(self, token: str) -> None:
        with self._lock, self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (self._session_token_hash(token),))

    def get_user_by_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT u.*, s.created_at AS session_created_at FROM sessions s "
                "JOIN users u ON s.user_id = u.id WHERE s.token = ?",
                (self._session_token_hash(token),)
            ).fetchone()
            if row is None:
                return None
            try:
                created = datetime.fromisoformat(str(row["session_created_at"]))
            except ValueError:
                created = None
            if created is None or datetime.now() - created > SESSION_TTL:
                with self._lock:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (self._session_token_hash(token),))
                    conn.commit()
                return None
            user = dict(row)
            user.pop("session_created_at", None)
            return user

    def get_workspace(self, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM workspaces WHERE tenant_id = ? LIMIT 1", (tenant_id,)).fetchone()
            if row:
                return dict(row)
            fallback = dict(seed.WORKSPACE)
            fallback["tenant_id"] = tenant_id
            # Seed dict is camelCase; DB rows are snake_case. Provide both so
            # serialize_user/dashboard never KeyError for workspace-less tenants.
            fallback["quota_total"] = fallback.get("quotaTotal", 0)
            fallback["quota_base_used"] = 0 if tenant_id != DEFAULT_TENANT else seed.WORKSPACE["quotaBaseUsed"]
            fallback["default_playbook"] = fallback.get("defaultPlaybook")
            fallback["standard_version"] = fallback.get("standardVersion")
            return fallback

    def serialize_user(self, user: dict[str, Any]) -> dict[str, Any]:
        tenant_id = user.get("tenant_id") or DEFAULT_TENANT
        ws = self.get_workspace(tenant_id)
        dynamic = self._dynamic_counts(tenant_id)
        return {
            "id": user["id"],
            "name": user["name"],
            "role": user["role"],
            "permissionRole": user.get("role_code") or "viewer",
            "email": user["email"],
            "phone": user["phone"],
            "avatarInitial": user["avatar_initial"],
            "company": ws.get("name") or "星河科技有限公司",
            "workspace": {
                "id": ws["id"],
                "name": ws["name"],
                "plan": ws["plan"],
                "quotaUsed": (ws.get("quota_base_used") or 0) + dynamic["contracts"],
                "quotaTotal": ws["quota_total"],
            },
        }

    def _dynamic_counts(self, tenant_id: str = DEFAULT_TENANT) -> dict[str, int]:
        with self.connect() as conn:
            contracts = conn.execute(
                "SELECT COUNT(*) AS c FROM contracts WHERE is_dynamic = 1 AND tenant_id = ?",
                (tenant_id,),
            ).fetchone()["c"]
            risk_rows = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN r.risk_level='high' THEN 1 ELSE 0 END),0) AS high, "
                "COALESCE(SUM(CASE WHEN r.risk_level='medium' THEN 1 ELSE 0 END),0) AS medium, "
                "COALESCE(SUM(CASE WHEN r.risk_level='low' THEN 1 ELSE 0 END),0) AS low, COUNT(*) AS total "
                "FROM risks r JOIN contracts c ON r.contract_id = c.id WHERE c.is_dynamic = 1 AND c.tenant_id = ?",
                (tenant_id,),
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

    def dashboard(self, user_name: str | None = None, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        dynamic = self._dynamic_counts(tenant_id)
        name = user_name or seed.USER["name"]
        with self.connect() as conn:
            tasks = [self._task_to_dict(r) for r in conn.execute("SELECT * FROM tasks WHERE tenant_id = ? ORDER BY sort_order ASC", (tenant_id,)).fetchall()]
            task_total = len(tasks)
            pending_tasks = sum(1 for t in tasks if t["status"] in {"pending", "reviewing"})
            pending_reports = conn.execute(
                "SELECT COUNT(*) AS c FROM reports WHERE tenant_id = ? AND risk_level = 'high' AND confirm_status = 'pending'",
                (tenant_id,),
            ).fetchone()["c"]
            if tenant_id == DEFAULT_TENANT:
                trend_rows = conn.execute("SELECT * FROM trend ORDER BY sort ASC").fetchall()
            else:
                trend_rows = []
            ws = self.get_workspace(tenant_id)

        base = tenant_id == DEFAULT_TENANT
        monthly_contracts = (seed.ANALYTICS["monthlyContracts"] if base else 0) + dynamic["contracts"]
        total_risks = (seed.ANALYTICS["riskClauses"] if base else 0) + dynamic["risks"]
        high_risks = (seed.ANALYTICS["highRiskClauses"] if base else 0) + dynamic["high"]
        med_risks = (seed.RISK_DISTRIBUTION_BASE["medium"] if base else 0) + dynamic["medium"]
        low_risks = (seed.RISK_DISTRIBUTION_BASE["low"] if base else 0) + dynamic["low"]
        quota_used = (ws.get("quota_base_used") or 0) + dynamic["contracts"]
        return {
            "greetingTitle": "审查工作台",
            "greeting": f"早上好，{name}。今日有 {pending_tasks} 份合同等待审查，{pending_reports} 份高风险报告待确认。",
            "pendingTasks": pending_tasks,
            "pendingReports": pending_reports,
            "stats": [
                {
                    "key": "monthlyContracts", "label": "本月审查合同", "value": str(monthly_contracts), "unit": "份",
                    "delta": seed.ANALYTICS["monthlyDelta"] if base else "本租户数据", "deltaTone": "positive", "icon": "file",
                },
                {
                    "key": "riskClauses", "label": "识别风险条款", "value": str(total_risks), "unit": "条",
                    "delta": f"高风险 {high_risks} 条", "deltaTone": "danger", "icon": "alert",
                },
                {
                    "key": "avgTime", "label": "平均审查用时", "value": (seed.ANALYTICS["avgReviewTime"] if base else "—"), "unit": seed.ANALYTICS.get("avgReviewUnit", "分:秒"),
                    "delta": (seed.ANALYTICS["timeDelta"] if base else "暂无审查记录"), "deltaTone": "positive", "icon": "clock",
                },
                {
                    "key": "passRate", "label": "审查通过率", "value": str(seed.ANALYTICS["passRate"] if base else 0), "unit": "%",
                    "delta": (seed.ANALYTICS["passRateDelta"] if base else "暂无规则样本"), "deltaTone": "positive", "icon": "shield",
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

    def list_contracts(
        self,
        query: str | None = None,
        risk: str | None = None,
        status: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM contracts WHERE tenant_id = ? ORDER BY sort_order ASC, created_at DESC",
                (tenant_id,),
            ).fetchall()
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

    def get_contract(self, contract_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM contracts WHERE id = ? AND tenant_id = ?",
                (contract_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            tasks = conn.execute("SELECT * FROM tasks WHERE contract_id = ? ORDER BY sort_order ASC", (contract_id,)).fetchall()
            risks = self._risk_rows(conn, contract_id)
            sug_rows = conn.execute("SELECT * FROM suggestions WHERE contract_id = ? ORDER BY priority ASC, sort_order ASC", (contract_id,)).fetchall()
            suggestions = [self._suggestion_to_dict(r) for r in sug_rows]
        detail = self._build_contract_detail(row, risks, suggestions, [self._task_to_dict(t) for t in tasks])
        detail["manualReviews"] = self.list_manual_reviews(contract_id=contract_id, tenant_id=tenant_id)
        return detail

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

    def adopt_suggestion(
        self,
        contract_id: str,
        suggestion_id: str,
        adopted: bool | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            contract = conn.execute(
                "SELECT id FROM contracts WHERE id = ? AND tenant_id = ?",
                (contract_id, tenant_id),
            ).fetchone()
            if contract is None:
                return None
            row = conn.execute("SELECT * FROM suggestions WHERE id = ? AND contract_id = ?", (suggestion_id, contract_id)).fetchone()
            if row is None:
                return None
            new_value = (not bool(row["adopted"])) if adopted is None else bool(adopted)
            conn.execute("UPDATE suggestions SET adopted = ? WHERE id = ?", (1 if new_value else 0, suggestion_id))
            conn.execute("UPDATE risks SET adopted = ? WHERE id = ?", (1 if new_value else 0, row["risk_id"]))
        detail = self.get_contract(contract_id, tenant_id=tenant_id)
        if detail is None:
            return None
        suggestion = next((s for s in detail["suggestions"] if s["id"] == suggestion_id), None)
        return {"suggestion": suggestion, "contract": detail}

    def list_tasks(
        self,
        query: str | None = None,
        status: str | None = None,
        risk: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM tasks WHERE tenant_id = ? ORDER BY sort_order ASC", (tenant_id,)).fetchall()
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
        tenant_id: str = DEFAULT_TENANT,
        actor_id: str | None = None,
        actor_name: str | None = None,
    ) -> dict[str, Any]:
        """Persist an upload/pasted review and its report record."""
        now = _now_iso()
        year = datetime.now().year
        new_contract_id = f"ct_{uuid.uuid4().hex[:10]}"
        created_by = actor_id or seed.USER["id"]
        owner_name = actor_name or seed.USER["name"]
        finding_reasons = {
            f.rule_id: (f.reason_code.value if getattr(f, "reason_code", None) else None)
            for f in (getattr(outcome, "findings", None) or [])
        }
        risks_to_persist = list(outcome.risks)
        existing_rule_ids = {risk.rule_id for risk in risks_to_persist}
        extra_needs_human: list[RiskItem] = []
        for finding in (getattr(outcome, "findings", None) or []):
            finding_verdict = getattr(finding.verdict, "value", finding.verdict)
            if finding_verdict != "needs_human" or finding.rule_id in existing_rule_ids:
                continue
            extra_needs_human.append(
                RiskItem(
                    id=f"rk_nh_{finding.rule_id}",
                    sort_order=len(risks_to_persist) + len(extra_needs_human),
                    clause_label="规则未闭合",
                    clause_no=None,
                    title="待人工复核",
                    category=CATEGORY_LABELS.get(finding.category, finding.category),
                    risk_level=finding.risk.value,
                    description=finding.claim,
                    clause_text="（needs_human：规则未闭合，无对应条款原文）",
                    rule_id=finding.rule_id,
                    rule_title=finding.rule_title,
                    verdict="needs_human",
                    evidence=[e.model_dump(mode="json", by_alias=True) for e in finding.evidence],
                    negative=finding.negative_evidence.model_dump(mode="json", by_alias=True) if finding.negative_evidence else None,
                    coverage=finding.coverage.model_dump(mode="json", by_alias=True),
                )
            )
        if extra_needs_human:
            risks_to_persist.extend(extra_needs_human)
            counts = Counter(risk.risk_level for risk in risks_to_persist)
            outcome_risk_score = compute_risk_score(counts["high"], counts["medium"], counts["low"])
            outcome_risk_level = overall_risk_level(counts["high"], counts["medium"])
        else:
            outcome_risk_score = outcome.risk_score
            outcome_risk_level = outcome.risk_level
        with self._lock, self.connect() as conn:
            # Serialize code allocation across processes: MAX+1 read and the
            # insert must be atomic or concurrent creators collide on UNIQUE.
            conn.execute("BEGIN IMMEDIATE")
            max_row = conn.execute("SELECT MAX(CAST(substr(code, 9) AS INTEGER)) AS m FROM contracts WHERE code LIKE 'HQ-%'").fetchone()
            next_seq = (max_row["m"] or 0) + 1
            code = f"HQ-{year}-{next_seq:04d}"
            min_sort = conn.execute(
                "SELECT COALESCE(MIN(sort_order), 1) AS m FROM contracts WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()["m"]
            sort_order = min_sort - 1
            summary = summary_override or self._compose_review_summary(outcome)
            if summary_override is None and extra_needs_human:
                summary = (
                    f"本次共执行 {len(outcome.findings)} 条审查规则，识别 {len(risks_to_persist)} 项风险/待复核条款"
                    f"（其中 {sum(1 for r in risks_to_persist if r.verdict == 'needs_human')} 项转人工复核）。"
                )
            playbook_sha = playbook.sha256() if playbook else outcome.playbook_sha256
            conn.execute(
                """INSERT INTO contracts (id, code, title, type, task_type, risk_level, risk_score, status, counterparty,
                       party_a, party_b, amount, period_start, period_end, period, sign_date, law, filename, file_path,
                       raw_text, summary, source, standard_version, word_count, clause_count, created_by, created_at,
                       updated_at, sort_order, is_dynamic, featured, summary_extra_json, playbook_id, playbook_sha256,
                       findings_json, elapsed_ms, tenant_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    new_contract_id, code, metadata["title"], metadata["type"], metadata["type"],
                    outcome_risk_level, outcome_risk_score, status, metadata.get("counterparty") or metadata.get("partyB") or "待确认",
                    metadata.get("partyA") or "星河科技有限公司", metadata.get("partyB") or "合同相对方",
                    metadata.get("amount") or "未约定", metadata.get("periodStart") or "", metadata.get("periodEnd") or "",
                    metadata.get("period") or "未约定", metadata.get("signDate") or "未约定", metadata.get("law") or "未约定",
                    filename, file_path, raw_text, summary, source, seed.WORKSPACE["standardVersion"],
                    metadata.get("wordCount") or len(raw_text), metadata.get("clauseCount") or 0,
                    created_by, now, now, sort_order, 1, 0, None, outcome.playbook_id, playbook_sha,
                    _json(outcome.findings_json), outcome.elapsed_ms, tenant_id,
                ),
            )
            for risk in risks_to_persist:
                verdict_value = getattr(risk.verdict, "value", risk.verdict)
                conn.execute(
                    """INSERT INTO risks (id, contract_id, sort_order, clause_label, clause_no, title, category, risk_level,
                           description, clause_text, rule_id, rule_title, verdict, evidence_json, negative_json,
                           coverage_json, adopted)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f"{new_contract_id}_{risk.id}", new_contract_id, risk.sort_order, risk.clause_label, risk.clause_no,
                        risk.title, risk.category, risk.risk_level, risk.description, risk.clause_text, risk.rule_id,
                        risk.rule_title, verdict_value, _json(risk.evidence), _json(risk.negative) if risk.negative else None,
                        _json(risk.coverage), 0,
                    ),
                )
                if verdict_value == "needs_human":
                    coverage_dict = risk.coverage if isinstance(risk.coverage, dict) else {}
                    reason_code = finding_reasons.get(risk.rule_id) or coverage_dict.get("reasonCode") or coverage_dict.get("reason_code")
                    conn.execute(
                        """INSERT OR IGNORE INTO manual_review_items
                           (id, tenant_id, contract_id, rule_id, rule_title, reason_code, status, assignee, note, resolved_verdict, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            f"mr_{uuid.uuid4().hex[:10]}", tenant_id, new_contract_id, risk.rule_id,
                            risk.rule_title, reason_code, "pending", None, None, None, now, now,
                        ),
                    )
            for idx, sug in enumerate(outcome.suggestions):
                conn.execute(
                    """INSERT INTO suggestions (id, contract_id, risk_id, item_no, title, content, detail, priority, adopted, sort_order)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (f"{new_contract_id}_{sug.id}", new_contract_id, f"{new_contract_id}_{sug.risk_id}", sug.item_no, sug.title, sug.content, sug.detail, sug.priority, 0, idx),
                )
            # Task record (new tasks float to the top of the dashboard).
            min_task_sort = conn.execute(
                "SELECT COALESCE(MIN(sort_order), 1) AS m FROM tasks WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()["m"]
            task_id = f"tk_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO tasks (id, contract_id, round_label, name, code, company, type, risk_level, status, progress, owner, updated_at, updated_label, sort_order, source, tenant_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task_id, new_contract_id, "第 1 轮 · AI 审查", metadata["title"], code, metadata.get("counterparty") or "待确认", metadata["type"], outcome_risk_level, status, 100 if status == "completed" else 40, owner_name, now, "刚刚", min_task_sort - 1, "upload", tenant_id),
            )
            # Report record.
            min_rep_sort = conn.execute(
                "SELECT COALESCE(MIN(sort_order), 1) AS m FROM reports WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()["m"]
            report_id = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order, tenant_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (report_id, new_contract_id, f"{metadata['title']} · 审查报告", code, metadata["type"], outcome_risk_level, outcome_risk_score, now, "刚刚", "已生成", "pending" if outcome_risk_level == "high" else "confirmed", min_rep_sort - 1, tenant_id),
            )
            if notify:
                conn.execute(
                    "INSERT INTO notifications (id, title, body, tone, created_label, read, link, tenant_id) VALUES (?,?,?,?,?,?,?,?)",
                    (f"ntf_{uuid.uuid4().hex[:8]}", "AI 审查已完成", f"{metadata['title']} 已完成审查，共识别 {len(risks_to_persist)} 项风险条款。", "high" if outcome_risk_level == "high" else "success", "刚刚", 0, f"/tasks/{new_contract_id}", tenant_id),
                )
        detail = self.get_contract(new_contract_id, tenant_id=tenant_id)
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
    def list_templates(self, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM templates WHERE tenant_id = ? ORDER BY sort_order ASC",
                (tenant_id,),
            ).fetchall()
            return [
                {
                    "id": r["id"], "name": r["name"], "category": r["category"], "description": r["description"],
                    "clausesCount": r["clauses_count"], "usageCount": r["usage_count"], "updatedAt": r["updated_at"],
                    "tags": json.loads(r["tags_json"] or "[]"), "content": r["content"],
                }
                for r in rows
            ]

    def list_rules(self, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rules WHERE tenant_id = ? ORDER BY sort_order ASC",
                (tenant_id,),
            ).fetchall()
            result = []
            for r in rows:
                payload = json.loads(r["payload_json"])
                payload["enabled"] = bool(r["enabled"])
                payload["hitCount"] = r["hit_count"]
                payload["checkType"] = payload["check"]["type"]
                result.append(payload)
            return result

    def toggle_rule(
        self,
        rule_id: str,
        enabled: bool,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM rules WHERE rule_id = ? AND tenant_id = ?",
                (rule_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE rules SET enabled = ? WHERE rule_id = ? AND tenant_id = ?",
                (1 if enabled else 0, rule_id, tenant_id),
            )
        return next((r for r in self.list_rules(tenant_id) if r["id"] == rule_id), None)

    def list_reports(
        self,
        risk: str | None = None,
        query: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reports WHERE tenant_id = ? ORDER BY sort_order ASC, created_at DESC",
                (tenant_id,),
            ).fetchall()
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

    def get_report(self, report_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM reports WHERE id = ? AND tenant_id = ?",
                (report_id, tenant_id),
            ).fetchone()
            return self._report_to_dict(row) if row else None

    def ensure_report(self, contract_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        """Ensure a report record exists for a contract (creates one if needed)."""
        now = _now_iso()
        with self._lock, self.connect() as conn:
            contract = conn.execute(
                "SELECT * FROM contracts WHERE id = ? AND tenant_id = ?",
                (contract_id, tenant_id),
            ).fetchone()
            if contract is None:
                raise KeyError(contract_id)
            row = conn.execute(
                "SELECT * FROM reports WHERE contract_id = ? AND tenant_id = ? ORDER BY sort_order ASC LIMIT 1",
                (contract_id, tenant_id),
            ).fetchone()
            if row:
                conn.execute("UPDATE reports SET created_label = created_label WHERE id = ?", (row["id"],))
                return self._report_to_dict(row)
            min_sort = conn.execute(
                "SELECT COALESCE(MIN(sort_order), 1) AS m FROM reports WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()["m"]
            rid = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """INSERT INTO reports (id, contract_id, title, contract_code, type, risk_level, score, created_at, created_label, status, confirm_status, sort_order, tenant_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, contract_id, f"{contract['title']} · 审查报告", contract["code"], contract["task_type"] or contract["type"], contract["risk_level"], contract["risk_score"], now, "刚刚", "已生成", "pending" if contract["risk_level"] == "high" else "confirmed", min_sort - 1, tenant_id),
            )
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (rid,)).fetchone()
            return self._report_to_dict(row)

    def confirm_report(
        self,
        report_id: str,
        tenant_id: str = DEFAULT_TENANT,
        *,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM reports WHERE id = ? AND tenant_id = ?",
                (report_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            if row["confirm_status"] != "confirmed":
                pending = conn.execute(
                    "SELECT COUNT(*) AS c FROM manual_review_items "
                    "WHERE contract_id = ? AND tenant_id = ? AND status != 'resolved'",
                    (row["contract_id"], tenant_id),
                ).fetchone()["c"]
                if pending:
                    raise ValueError("manual_review_pending")
            # Freeze content at confirmation: later data changes must not
            # silently alter a confirmed report's download.
            conn.execute(
                "UPDATE reports SET confirm_status = 'confirmed', "
                "snapshot_json = COALESCE(?, snapshot_json) WHERE id = ? AND tenant_id = ?",
                (_json(snapshot) if snapshot is not None else None, report_id, tenant_id),
            )
            row = conn.execute("SELECT * FROM reports WHERE id = ? AND tenant_id = ?", (report_id, tenant_id)).fetchone()
            return self._report_to_dict(row)

    def get_report_snapshot(self, report_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT snapshot_json FROM reports WHERE id = ? AND tenant_id = ?",
                (report_id, tenant_id),
            ).fetchone()
            if row is None or not row["snapshot_json"]:
                return None
            try:
                data = json.loads(row["snapshot_json"])
            except (TypeError, ValueError):
                return None
            return data if isinstance(data, dict) else None

    # ------------------------------------------------------ review idempotency
    def get_review_idempotency(
        self, tenant_id: str, key: str
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM review_idempotency WHERE tenant_id = ? AND idempotency_key = ?",
                (tenant_id, key),
            ).fetchone()
            return dict(row) if row else None

    def claim_review_idempotency(self, tenant_id: str, key: str, fingerprint: str) -> bool:
        """Atomically claim a key before processing (contract_id='' pending).

        Returns False when the key already exists (replay or in-flight).
        """
        with self._lock, self.connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO review_idempotency "
                "(tenant_id, idempotency_key, request_fingerprint, contract_id, created_at) "
                "VALUES (?,?,?,?,?)",
                (tenant_id, key, fingerprint, "", _now_iso()),
            )
            return cursor.rowcount == 1

    def complete_review_idempotency(self, tenant_id: str, key: str, contract_id: str) -> None:
        with self._lock, self.connect() as conn:
            conn.execute(
                "UPDATE review_idempotency SET contract_id = ? "
                "WHERE tenant_id = ? AND idempotency_key = ?",
                (contract_id, tenant_id, key),
            )

    def release_review_idempotency(self, tenant_id: str, key: str) -> None:
        with self._lock, self.connect() as conn:
            conn.execute(
                "DELETE FROM review_idempotency WHERE tenant_id = ? AND idempotency_key = ? AND contract_id = ''",
                (tenant_id, key),
            )

    def list_notifications(self, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications WHERE tenant_id = ? ORDER BY rowid ASC",
                (tenant_id,),
            ).fetchall()
            return [
                {
                    "id": r["id"], "title": r["title"], "body": r["body"], "tone": r["tone"],
                    "createdLabel": r["created_label"], "read": bool(r["read"]), "link": r["link"],
                }
                for r in rows
            ]

    def mark_notifications_read(
        self,
        ids: list[str] | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> None:
        with self._lock, self.connect() as conn:
            if ids is None:
                conn.execute("UPDATE notifications SET read = 1 WHERE tenant_id = ?", (tenant_id,))
            else:
                for nid in ids:
                    conn.execute(
                        "UPDATE notifications SET read = 1 WHERE id = ? AND tenant_id = ?",
                        (nid, tenant_id),
                    )

    def get_settings(self, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key, value_json FROM settings WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchall()
            return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def update_settings(
        self,
        patch: dict[str, Any],
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any]:
        allowed = set(seed.DEFAULT_SETTINGS.keys())
        # Per-key type/range validation: a poisoned value (huge retention,
        # nested list, 5MB string) previously broke every audited request.
        for key, value in patch.items():
            if key not in allowed:
                continue
            default = seed.DEFAULT_SETTINGS[key]
            if key == "dataRetentionDays":
                if isinstance(value, bool) or not isinstance(value, int) or not 30 <= value <= 3650:
                    raise ValueError("dataRetentionDays 必须为 30–3650 的整数")
            elif isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ValueError(f"{key} 必须为布尔值")
            elif isinstance(default, str):
                if not isinstance(value, str) or len(value) > 200:
                    raise ValueError(f"{key} 必须为不超过 200 字符的字符串")
            elif isinstance(default, int):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError(f"{key} 必须为整数")
        with self._lock, self.connect() as conn:
            for key, value in patch.items():
                if key in allowed:
                    conn.execute(
                        "INSERT INTO settings (tenant_id, key, value_json) VALUES (?,?,?) "
                        "ON CONFLICT(tenant_id, key) DO UPDATE SET value_json = excluded.value_json",
                        (tenant_id, key, _json(value)),
                    )
        return self.get_settings(tenant_id)

    def search(
        self,
        query: str,
        limit: int = 8,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any]:
        q = (query or "").strip().lower()
        if not q:
            return {"contracts": [], "tasks": [], "risks": [], "rules": [], "templates": []}
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        with self.connect() as conn:
            contracts = [
                {"id": r["id"], "title": r["title"], "code": r["code"], "riskLevel": r["risk_level"]}
                for r in conn.execute(
                    "SELECT c.id, c.title, c.code, c.risk_level FROM contracts c "
                    "LEFT JOIN risks k ON k.contract_id = c.id "
                    "WHERE c.tenant_id = ? AND (lower(c.title) LIKE ? ESCAPE '\\' OR lower(c.code) LIKE ? ESCAPE '\\' OR lower(c.counterparty) LIKE ? ESCAPE '\\' "
                    "OR lower(COALESCE(k.title, '')) LIKE ? ESCAPE '\\' OR lower(COALESCE(k.description, '')) LIKE ? ESCAPE '\\') "
                    "GROUP BY c.id ORDER BY MIN(c.sort_order) ASC LIMIT ?",
                    (tenant_id, like, like, like, like, like, limit),
                ).fetchall()
            ]
            tasks = [
                {"id": r["id"], "contractId": r["contract_id"], "name": r["name"], "code": r["code"], "status": r["status"]}
                for r in conn.execute(
                    "SELECT id, contract_id, name, code, status FROM tasks "
                    "WHERE tenant_id = ? AND (lower(name) LIKE ? ESCAPE '\\' OR lower(code) LIKE ? ESCAPE '\\' OR lower(company) LIKE ? ESCAPE '\\') LIMIT ?",
                    (tenant_id, like, like, like, limit),
                ).fetchall()
            ]
            risks = [
                {"id": r["id"], "contractId": r["contract_id"], "contractTitle": r["contract_title"], "title": r["title"], "clauseLabel": r["clause_label"], "riskLevel": r["risk_level"], "description": r["description"]}
                for r in conn.execute(
                    "SELECT k.id, k.contract_id, c.title AS contract_title, k.title, k.clause_label, k.risk_level, k.description "
                    "FROM risks k JOIN contracts c ON c.id = k.contract_id "
                    "WHERE c.tenant_id = ? AND (lower(k.title) LIKE ? ESCAPE '\\' OR lower(k.description) LIKE ? ESCAPE '\\' OR lower(k.clause_text) LIKE ? ESCAPE '\\') "
                    "ORDER BY k.sort_order ASC LIMIT ?",
                    (tenant_id, like, like, like, limit),
                ).fetchall()
            ]
            rules = []
            for r in conn.execute(
                "SELECT payload_json FROM rules WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchall():
                payload = json.loads(r["payload_json"])
                hay = (payload["title"] + payload.get("description", "") + " ".join(payload["searchHints"].get("keywords", []))).lower()
                if q in hay:
                    rules.append({"id": payload["id"], "title": payload["title"], "risk": payload["risk"], "category": payload["category"]})
            rules = rules[:limit]
            templates = [
                {"id": r["id"], "name": r["name"], "category": r["category"], "description": r["description"]}
                for r in conn.execute(
                    "SELECT id, name, category, description FROM templates "
                    "WHERE tenant_id = ? AND (lower(name) LIKE ? ESCAPE '\\' OR lower(category) LIKE ? ESCAPE '\\' OR lower(description) LIKE ? ESCAPE '\\') LIMIT ?",
                    (tenant_id, like, like, like, limit),
                ).fetchall()
            ]
        return {"contracts": contracts, "tasks": tasks, "risks": risks, "rules": rules, "templates": templates}

    def get_contract_source(self, contract_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, code, title, filename, file_path, raw_text FROM contracts WHERE id = ? AND tenant_id = ?",
                (contract_id, tenant_id),
            ).fetchone()
            return dict(row) if row else None

    def list_all_contracts_with_risks(self, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        """Used by report rendering helpers."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM contracts WHERE tenant_id = ? ORDER BY sort_order ASC",
                (tenant_id,),
            ).fetchall()
            return [self._contract_row_to_summary(conn, r) for r in rows]

    # ---------------------------------------------------------- manual review
    @staticmethod
    def _manual_review_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        return {
            "id": d["id"],
            "contractId": d["contract_id"],
            "contractTitle": d.get("contract_title"),
            "contractCode": d.get("contract_code"),
            "ruleId": d["rule_id"],
            "ruleTitle": d["rule_title"],
            "reasonCode": d["reason_code"],
            "status": d["status"],
            "assignee": d["assignee"],
            "note": d["note"],
            "resolvedVerdict": d["resolved_verdict"],
            "createdAt": d["created_at"],
            "updatedAt": d["updated_at"],
        }

    def list_manual_reviews(
        self,
        *,
        tenant_id: str = DEFAULT_TENANT,
        status: str | None = None,
        contract_id: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT m.*, c.title AS contract_title, c.code AS contract_code "
            "FROM manual_review_items m JOIN contracts c ON c.id = m.contract_id "
            "WHERE m.tenant_id = ? AND c.tenant_id = ?"
        )
        params: list[Any] = [tenant_id, tenant_id]
        if status and status != "all":
            sql += " AND m.status = ?"
            params.append(status)
        if contract_id:
            sql += " AND m.contract_id = ?"
            params.append(contract_id)
        sql += (
            " ORDER BY CASE m.status WHEN 'pending' THEN 0 WHEN 'in_review' THEN 1 ELSE 2 END,"
            " m.created_at DESC"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._manual_review_to_dict(r) for r in rows]

    def get_manual_review(self, item_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT m.*, c.title AS contract_title, c.code AS contract_code "
                "FROM manual_review_items m JOIN contracts c ON c.id = m.contract_id "
                "WHERE m.id = ? AND m.tenant_id = ? AND c.tenant_id = ?",
                (item_id, tenant_id, tenant_id),
            ).fetchone()
            return self._manual_review_to_dict(row) if row else None

    def claim_manual_review(
        self,
        item_id: str,
        assignee: str,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM manual_review_items WHERE id = ? AND tenant_id = ?",
                (item_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            if row["status"] == "resolved":
                raise ValueError("manual_review_resolved")
            if row["status"] == "in_review" and row["assignee"] and row["assignee"] != assignee:
                raise ValueError("manual_review_claimed")
            now = _now_iso()
            cursor = conn.execute(
                "UPDATE manual_review_items SET status = 'in_review', assignee = ?, updated_at = ? "
                "WHERE id = ? AND tenant_id = ? AND status != 'resolved' "
                "AND (assignee IS NULL OR assignee = '' OR assignee = ?)",
                (assignee, now, item_id, tenant_id, assignee),
            )
            if cursor.rowcount != 1:
                raise ValueError("manual_review_claimed")
        return self.get_manual_review(item_id, tenant_id)

    def update_manual_review(
        self,
        item_id: str,
        *,
        note: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any] | None:
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM manual_review_items WHERE id = ? AND tenant_id = ?",
                (item_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            if row["status"] == "resolved":
                raise ValueError("manual_review_resolved")
            now = _now_iso()
            conn.execute(
                "UPDATE manual_review_items SET note = ?, updated_at = ? WHERE id = ? AND tenant_id = ? AND status != 'resolved'",
                (note if note is not None else row["note"], now, item_id, tenant_id),
            )
        return self.get_manual_review(item_id, tenant_id)

    def resolve_manual_review(
        self,
        item_id: str,
        *,
        verdict: str,
        note: str | None = None,
        resolved_by: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any] | None:
        if verdict not in {"ok", "violated", "missing"}:
            raise ValueError("invalid_verdict")
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM manual_review_items WHERE id = ? AND tenant_id = ?",
                (item_id, tenant_id),
            ).fetchone()
            if row is None:
                return None
            if row["status"] == "resolved":
                raise ValueError("manual_review_resolved")
            if row["assignee"] and resolved_by and row["assignee"] != resolved_by:
                raise ValueError("manual_review_claimed")
            risk_row = conn.execute(
                "SELECT id, verdict FROM risks WHERE contract_id = ? AND rule_id = ?",
                (row["contract_id"], row["rule_id"]),
            ).fetchone()
            if risk_row is None:
                raise KeyError("risk_not_found")
            previous_verdict = risk_row["verdict"]
            now = _now_iso()
            assignee = row["assignee"] or resolved_by
            final_note = note if note is not None else row["note"]
            conn.execute(
                "UPDATE risks SET verdict = ? WHERE contract_id = ? AND rule_id = ?",
                (verdict, row["contract_id"], row["rule_id"]),
            )
            cursor = conn.execute(
                "UPDATE manual_review_items SET status = 'resolved', resolved_verdict = ?, assignee = ?, "
                "note = ?, updated_at = ? WHERE id = ? AND tenant_id = ? AND status != 'resolved'",
                (verdict, assignee, final_note, now, item_id, tenant_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("manual_review_resolved")
            # Recompute contract score/level from current risk verdicts so
            # resolve-ok no longer leaves a stale high score behind.
            counts = {"high": 0, "medium": 0, "low": 0}
            for r in conn.execute(
                "SELECT risk_level, verdict FROM risks WHERE contract_id = ?", (row["contract_id"],)
            ).fetchall():
                if r["verdict"] in {"violated", "missing", "needs_human"} and r["risk_level"] in counts:
                    counts[r["risk_level"]] += 1
            new_score = compute_risk_score(counts["high"], counts["medium"], counts["low"])
            new_level = overall_risk_level(counts["high"], counts["medium"])
            conn.execute(
                "UPDATE contracts SET risk_score = ?, risk_level = ?, updated_at = ? WHERE id = ? AND tenant_id = ?",
                (new_score, new_level, now, row["contract_id"], tenant_id),
            )
            conn.execute(
                "UPDATE reports SET score = ?, risk_level = ? WHERE contract_id = ? AND tenant_id = ? "
                "AND confirm_status != 'confirmed'",
                (new_score, new_level, row["contract_id"], tenant_id),
            )
        return {
            "item": self.get_manual_review(item_id, tenant_id),
            "contractId": row["contract_id"],
            "ruleId": row["rule_id"],
            "previousVerdict": previous_verdict,
            "resolvedVerdict": verdict,
        }

    # ---------------------------------------------------------------- audit
    @staticmethod
    def _audit_retention_days(conn: sqlite3.Connection, tenant_id: str) -> int:
        row = conn.execute(
            "SELECT value_json FROM settings WHERE tenant_id = ? AND key = 'dataRetentionDays'",
            (tenant_id,),
        ).fetchone()
        if row:
            try:
                value = json.loads(row["value_json"])
                if isinstance(value, bool):
                    return 180
                days = int(value)
                if 30 <= days <= 3650:
                    return days
            except (TypeError, ValueError, OverflowError):
                pass
        return 180

    def log_audit(
        self,
        *,
        action: str,
        tenant_id: str = DEFAULT_TENANT,
        actor_id: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = _now_iso()
        with self._lock, self.connect() as conn:
            conn.execute(
                """INSERT INTO audit_logs (tenant_id, actor_id, action, target_type, target_id, metadata_json, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (tenant_id, actor_id, action, target_type, target_id, _json(metadata or {}), now),
            )
            days = self._audit_retention_days(conn, tenant_id)
            cutoff = (datetime.now() - timedelta(days=days)).replace(microsecond=0).isoformat()
            conn.execute(
                "DELETE FROM audit_logs WHERE tenant_id = ? AND created_at < ?",
                (tenant_id, cutoff),
            )

    def list_audit_logs(
        self,
        tenant_id: str = DEFAULT_TENANT,
        *,
        limit: int = 100,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM audit_logs WHERE tenant_id = ?"
        params: list[Any] = [tenant_id]
        if action:
            sql += " AND action = ?"
            params.append(action)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "id": r["id"],
                    "tenantId": r["tenant_id"],
                    "actorId": r["actor_id"],
                    "action": r["action"],
                    "targetType": r["target_type"],
                    "targetId": r["target_id"],
                    "metadata": json.loads(r["metadata_json"]) if r["metadata_json"] else {},
                    "createdAt": r["created_at"],
                }
                for r in rows
            ]
