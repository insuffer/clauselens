"""FastAPI application for the 衡契 HENGQI AI workbench.

Run locally:
    uvicorn clauselens.api:app --reload --port 8000
or use the built frontend served from ``web/dist`` at http://127.0.0.1:8000/.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import __version__, reports
from .document import DocumentRejected, parse_contract_bytes
from .engine.metadata import extract_contract_metadata
from .engine.reviewer import review_contract
from .playbook import load_playbook
from .runtime.agent import run_agent_review
from .runtime.budget import RuleBudget
from .runtime.code_sender import code_sender_from_env
from .runtime.metrics_lite import MetricsLite, structured_log_line
from .runtime.models import load_agent_config, resolve_agent_model
from .runtime.observability import load_observability_config, start_tracing
from .schemas import Playbook
from .seed_data import DEFAULT_SETTINGS
from .store import DEFAULT_TENANT, ROOT_DIR, LegacyPasswordExpired, Store

DEMO_CODE = "888888"
# The fixed demo code is bound to the seeded demo account only and can be
# switched off entirely for non-demo deployments (CLAUSELENS_DEMO_AUTH=0).
DEMO_ACCOUNT = "lin.zhiyuan@xinghe-tech.cn"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def demo_auth_enabled() -> bool:
    return os.environ.get("CLAUSELENS_DEMO_AUTH", "1").strip().lower() not in {"0", "false", "no", "off"}


def _rate_limit_setting(env_name: str, default: int) -> int:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def enforce_auth_rate_limit(
    request: Request,
    store: Store,
    action: str,
    account: str,
    *,
    limit: int,
    window_seconds: int,
) -> str:
    """Per IP+account sliding-window limit; returns the bucket key.

    Raises 429 with Retry-After when full. X-Forwarded-For is deliberately
    not trusted (no trusted-proxy configuration yet), so behind a reverse
    proxy all clients share the proxy IP bucket combined with the account.
    """
    client_ip = request.client.host if request.client else "unknown"
    key = f"{client_ip}|{account.strip().lower()}"
    retry_after = store.check_and_record_auth_attempt(
        action, key, limit=limit, window_seconds=window_seconds
    )
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="尝试过于频繁，请稍后再试。",
            headers={"Retry-After": str(retry_after)},
        )
    return key


def cors_origins() -> list[str]:
    raw = os.environ.get("CLAUSELENS_CORS_ORIGINS", "").strip()
    if raw:
        # Wildcards are never honored, even if explicitly configured.
        return [
            origin.strip()
            for origin in raw.split(",")
            if origin.strip() and origin.strip() not in {"*", "null"}
        ]
    return [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ]


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    account: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=120)


class CodeLoginRequest(BaseModel):
    account: str = Field(min_length=3, max_length=120)
    code: str = Field(min_length=4, max_length=8)


class SendCodeRequest(BaseModel):
    account: str = Field(min_length=3, max_length=120)


class DemoRequest(BaseModel):
    name: str = Field(default="", max_length=100)
    company: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=2000)


class ForgotRequest(BaseModel):
    account: str = Field(default="", max_length=200)


class AdoptRequest(BaseModel):
    # Explicit value required: a body-less toggle flips back on retry.
    adopted: bool


class ToggleRuleRequest(BaseModel):
    enabled: bool


class NotificationReadRequest(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=1000)


class ManualReviewUpdateRequest(BaseModel):
    note: str = Field(default="", max_length=2000)


class ManualReviewResolveRequest(BaseModel):
    verdict: str = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=2000)


def _sanitize_error(exc: Exception) -> str:
    return re.sub(r"\s+", " ", str(exc)).strip()[:300]


def _active_playbook(store: Store, tenant_id: str = DEFAULT_TENANT) -> Playbook:
    base = load_playbook()
    rules_state = {r["id"]: r["enabled"] for r in store.list_rules(tenant_id)}
    enabled_rules = [r for r in base.rules if rules_state.get(r.id, True)]
    if not enabled_rules:
        enabled_rules = base.rules
    return Playbook(
        version=base.version,
        id=base.id,
        title=base.title,
        description=base.description,
        updated_at=base.updated_at,
        rules=enabled_rules,
    )


def _download_headers(filename: str, disposition: str = "attachment") -> dict[str, str]:
    ascii_fallback = re.sub(r"[^A-Za-z0-9_.-]", "_", filename) or "download"
    return {
        "Content-Disposition": f"{disposition}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}",
        "Access-Control-Expose-Headers": "Content-Disposition",
    }


def create_app(
    data_dir: str | Path | None = None,
    store: Store | None = None,
    *,
    agent_model: Any | None = None,
    agent_budget: RuleBudget | None = None,
    agent_model_settings: dict[str, Any] | None = None,
) -> FastAPI:
    app = FastAPI(
        title="衡契 HENGQI AI · ClauseLens API",
        version=__version__,
        description="合同审阅 Agent 工作台 API：证据句柄、负向证据覆盖、确定性降级与可回链报告。",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["Content-Disposition"],
    )
    app.state.store = store or Store(data_dir=data_dir)
    app.state.metrics = MetricsLite()

    app.state.review_submit_lock = threading.Lock()

    @app.exception_handler(sqlite3.OperationalError)
    async def sqlite_lock_handler(request: Request, exc: sqlite3.OperationalError) -> JSONResponse:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return JSONResponse(
                status_code=503,
                content={"detail": "数据库繁忙，请稍后重试。"},
                headers={"Retry-After": "2"},
            )
        return JSONResponse(status_code=500, content={"detail": "内部错误。"})

    @app.middleware("http")
    async def metrics_and_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            # Record even when the handler raises: unhandled 500s were
            # previously invisible to metrics-lite.
            latency_ms = (time.perf_counter() - started) * 1000
            request.app.state.metrics.record_request(
                request.method, request.url.path, status_code, latency_ms
            )
            if os.environ.get("CLAUSELENS_STRUCTURED_LOG", "1").strip().lower() not in {"0", "false", "off"}:
                logging.getLogger("clauselens.http").info(
                    structured_log_line(
                        method=request.method,
                        path=request.url.path,
                        status=status_code,
                        latency_ms=latency_ms,
                    )
                )
    # Optional injected Pydantic AI model / budget for agent-mode reviews and offline API tests.
    app.state.agent_model = agent_model
    app.state.agent_budget = agent_budget
    app.state.agent_model_settings = agent_model_settings

    # ------------------------------------------------------------------ deps
    def get_store(request: Request) -> Store:
        return request.app.state.store

    def current_token(
        authorization: str | None = Header(default=None),
    ) -> str:
        # Bearer header only: query-string tokens leak into logs and history.
        if authorization and authorization.lower().startswith("bearer "):
            return authorization.split(" ", 1)[1].strip()
        raise HTTPException(status_code=401, detail="未登录或登录已过期，请重新登录。")

    def current_user(
        token: str = Depends(current_token),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        user = store.get_user_by_token(token)
        if user is None:
            raise HTTPException(status_code=401, detail="登录状态已失效，请重新登录。")
        return user

    def require_roles(*roles: str):
        def checker(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
            role = user.get("role_code") or "viewer"
            if role not in roles:
                raise HTTPException(status_code=403, detail="当前账号角色无权执行此操作。")
            return user

        return checker

    def tenant_of(user: dict[str, Any]) -> str:
        return user.get("tenant_id") or DEFAULT_TENANT

    def audit(
        store: Store,
        user: dict[str, Any],
        action: str,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            store.log_audit(
                action=action,
                tenant_id=tenant_of(user),
                actor_id=user.get("id"),
                target_type=target_type,
                target_id=target_id,
                metadata=metadata,
            )
        except Exception:  # noqa: BLE001 - business already committed
            # Returning 500 here made clients retry and duplicate committed
            # work. Log loudly instead; audit gap is visible in server logs.
            logging.getLogger("clauselens.audit").exception("audit write failed: %s", action)

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    def health(store: Store = Depends(get_store)) -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "hengqi-api",
            "version": __version__,
            "engine": "clause-lens-deterministic-v0.4.1",
            "playbook": "vendor-purchase-cn",
        }

    @app.get("/api/metrics-lite")
    def metrics_lite(request: Request, user: dict[str, Any] = Depends(require_roles("admin"))) -> dict[str, Any]:
        # Admin-only operational snapshot; no contract text or credentials.
        return request.app.state.metrics.snapshot()

    # ------------------------------------------------------------------ auth
    @app.post("/api/auth/login")
    def login(payload: LoginRequest, request: Request, store: Store = Depends(get_store)) -> dict[str, Any]:
        bucket = enforce_auth_rate_limit(
            request, store, "login", payload.account,
            limit=_rate_limit_setting("CLAUSELENS_RATE_LIMIT_LOGIN", 10), window_seconds=900,
        )
        try:
            user = store.verify_login(payload.account.strip(), payload.password)
        except LegacyPasswordExpired:
            raise HTTPException(
                status_code=403,
                detail="密码已过期（旧版密码哈希已过迁移截止日期），请重置密码后登录。",
            ) from None
        if user is None:
            raise HTTPException(status_code=401, detail="邮箱/手机号或密码不正确。")
        store.clear_auth_attempts("login", bucket)
        token = store.create_session(user["id"])
        store.log_audit(
            action="auth.login",
            tenant_id=user.get("tenant_id") or DEFAULT_TENANT,
            actor_id=user["id"],
            target_type="user",
            target_id=user["id"],
            metadata={"method": "password"},
        )
        return {"token": token, "user": store.serialize_user(user)}

    @app.post("/api/auth/send-code")
    def send_code(payload: SendCodeRequest, request: Request, store: Store = Depends(get_store)) -> dict[str, Any]:
        enforce_auth_rate_limit(
            request, store, "send-code", payload.account,
            limit=_rate_limit_setting("CLAUSELENS_RATE_LIMIT_SEND_CODE", 5), window_seconds=3600,
        )
        # Generic response either way: never reveal whether an account exists.
        # The fixed demo code is only ever returned for the seeded demo
        # account while demo auth is enabled; real accounts get no code here
        # (no SMS/email provider is wired up yet).
        account = payload.account.strip()
        if demo_auth_enabled() and account.lower() == DEMO_ACCOUNT:
            return {"ok": True, "message": "验证码已发送（演示环境）。", "demoCode": DEMO_CODE}
        sender = code_sender_from_env()
        if sender.channel != "null":
            # Opt-in pipeline (dev log sender by default choice): generate +
            # store hashed, hand to sender. Response stays generic either
            # way; log sender never delivers or logs the code itself.
            existing = store.get_user_for_login(account)
            if existing is not None:
                code = f"{secrets.randbelow(1_000_000):06d}"
                store.create_auth_code(existing["id"], code)
                sender.send(account, code)
        return {"ok": True, "message": "如该账号已注册，验证码将发送至绑定的邮箱/手机号。"}

    @app.post("/api/auth/login-code")
    def login_code(payload: CodeLoginRequest, request: Request, store: Store = Depends(get_store)) -> dict[str, Any]:
        bucket = enforce_auth_rate_limit(
            request, store, "login-code", payload.account,
            limit=_rate_limit_setting("CLAUSELENS_RATE_LIMIT_LOGIN_CODE", 10), window_seconds=900,
        )
        account = payload.account.strip()
        user = store.get_user_for_login(account)
        demo_ok = (
            demo_auth_enabled() and account.lower() == DEMO_ACCOUNT and payload.code.strip() == DEMO_CODE
        )
        stored_ok = bool(user) and not demo_ok and store.consume_auth_code(user["id"], payload.code)
        if not demo_ok and not stored_ok:
            raise HTTPException(status_code=401, detail="验证码不正确或已过期。")
        if user is None:
            raise HTTPException(status_code=401, detail="验证码不正确或已过期。")
        token = store.create_session(user["id"])
        store.log_audit(
            action="auth.login",
            tenant_id=user.get("tenant_id") or DEFAULT_TENANT,
            actor_id=user["id"],
            target_type="user",
            target_id=user["id"],
            metadata={"method": "code"},
        )
        store.clear_auth_attempts("login-code", bucket)
        return {"token": token, "user": store.serialize_user(user)}

    @app.post("/api/auth/logout")
    def logout(
        user: dict[str, Any] = Depends(current_user),
        token: str = Depends(current_token),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        store.delete_session(token)
        audit(store, user, "auth.logout", target_type="user", target_id=user["id"])
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        return {"user": store.serialize_user(user)}

    @app.post("/api/auth/demo-request")
    def demo_request(payload: DemoRequest) -> dict[str, Any]:
        if not payload.name.strip() or not (payload.phone.strip() or payload.email.strip()):
            raise HTTPException(status_code=422, detail="请填写联系人姓名以及手机号或邮箱。")
        return {
            "ok": True,
            "message": "预约信息已提交，产品顾问将在 1 个工作日内与您联系。",
        }

    @app.post("/api/auth/forgot")
    def forgot(payload: ForgotRequest, request: Request, store: Store = Depends(get_store)) -> dict[str, Any]:
        enforce_auth_rate_limit(
            request, store, "forgot", payload.account or "-",
            limit=_rate_limit_setting("CLAUSELENS_RATE_LIMIT_FORGOT", 5), window_seconds=3600,
        )
        # Identical wording whether or not the account exists (no enumeration).
        return {"ok": True, "message": "若该账号已注册，重置链接已发送至绑定邮箱（演示环境不会真实发送邮件）。"}

    # ------------------------------------------------------------- dashboard
    @app.get("/api/dashboard")
    def dashboard(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        data = store.dashboard(user["name"], tenant_id=tenant_of(user))
        data["user"] = store.serialize_user(user)
        return data

    # ------------------------------------------------------------- contracts
    @app.get("/api/contracts")
    def contracts(
        q: str | None = Query(default=None),
        risk: str | None = Query(default=None),
        status: str | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = store.list_contracts(query=q, risk=risk, status=status, tenant_id=tenant_of(user))
        return {"items": items, "total": len(items)}

    @app.get("/api/contracts/{contract_id}")
    def contract_detail(
        contract_id: str,
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        detail = store.get_contract(contract_id, tenant_id=tenant_of(user))
        if detail is None:
            raise HTTPException(status_code=404, detail="未找到该合同或审查任务。")
        return detail

    @app.post("/api/contracts/{contract_id}/suggestions/{suggestion_id}/adopt")
    def adopt_suggestion(
        contract_id: str,
        suggestion_id: str,
        payload: AdoptRequest,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        result = store.adopt_suggestion(
            contract_id,
            suggestion_id,
            payload.adopted,
            tenant_id=tenant_of(user),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="未找到该合同或修改建议。")
        audit(
            store,
            user,
            "suggestion.adopt",
            target_type="suggestion",
            target_id=suggestion_id,
            metadata={"contractId": contract_id, "adopted": bool(result["suggestion"]["adopted"])},
        )
        return result

    @app.post("/api/reviews")
    async def create_review(
        request: Request,
        file: UploadFile | None = File(default=None),
        text: str | None = Form(default=None),
        title: str | None = Form(default=None),
        counterparty: str | None = Form(default=None),
        contract_type: str | None = Form(default=None, alias="type"),
        mode: str | None = Form(default=None),
        budget: str | None = Form(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        review_mode = (mode or "deterministic").strip().lower()
        if review_mode not in {"deterministic", "agent"}:
            raise HTTPException(status_code=422, detail="mode 只能为 deterministic 或 agent。")
        budget_overrides: dict[str, Any] | None = None
        if budget:
            try:
                parsed_budget = json.loads(budget)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="budget 必须为 JSON 对象，例如 {\"maxLlmCallsPerRule\": 12}。") from exc
            if not isinstance(parsed_budget, dict):
                raise HTTPException(status_code=422, detail="budget 必须为 JSON 对象，例如 {\"maxLlmCallsPerRule\": 12}。")
            try:
                # Validate type/finiteness/ceilings here; the operator-limit
                # check runs against the real budget in agent mode.
                RuleBudget(**RuleBudget._CEILINGS).with_overrides(parsed_budget)  # noqa: SLF001
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"预算参数无效：{_sanitize_error(exc)}") from exc
            budget_overrides = parsed_budget
        if file is None and not (text and text.strip()):
            raise HTTPException(status_code=422, detail="请上传合同文件（PDF/DOCX/TXT）或粘贴合同正文。")

        display_filename: str
        saved_path: str | None = None
        if file is not None:
            original_name = file.filename or "合同文件"
            suffix = Path(original_name).suffix.lower()
            if suffix not in {".pdf", ".docx", ".txt", ".md", ".markdown"}:
                raise HTTPException(
                    status_code=422,
                    detail="仅支持 PDF、DOCX、TXT、Markdown 格式的合同文件（不支持旧版 .doc、图片或压缩包）。",
                )
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="文件超过 50MB 上限，请压缩或拆分后重新上传。")
                chunks.append(chunk)
            data = b"".join(chunks)
            display_filename = Path(original_name).name
            stored_name = f"{uuid.uuid4().hex[:12]}{suffix}"
            saved_file = store.uploads_dir / stored_name
            saved_file.write_bytes(data)
            saved_path = str(saved_file)
        else:
            body = (text or "").strip()
            if len(body) < 20:
                raise HTTPException(status_code=422, detail="合同正文过短，请至少粘贴 20 个字符的合同文本。")
            if len(body.encode("utf-8")) > 1024 * 1024:
                raise HTTPException(status_code=413, detail="粘贴文本超过 1MB 上限，请改用文件上传。")
            data = body.encode("utf-8")
            display_filename = f"{(title or '粘贴文本').strip()[:40] or '粘贴文本'}.txt"
            saved_file = store.uploads_dir / f"{uuid.uuid4().hex[:12]}.txt"
            saved_file.write_bytes(data)
            saved_path = str(saved_file)

        tenant_id_early = tenant_of(user)
        idem_key = (idempotency_key or "").strip()[:200] or None
        idem_fingerprint = hashlib.sha256(
            data + f"|{review_mode}|{title or ''}|{counterparty or ''}".encode()
        ).hexdigest()
        if idem_key:
            if not store.claim_review_idempotency(tenant_id_early, idem_key, idem_fingerprint):
                existing = store.get_review_idempotency(tenant_id_early, idem_key)
                if existing and existing["request_fingerprint"] != idem_fingerprint:
                    Path(saved_path).unlink(missing_ok=True)
                    raise HTTPException(status_code=409, detail="Idempotency-Key 已用于不同内容的请求。")
                Path(saved_path).unlink(missing_ok=True)
                if existing and existing["contract_id"]:
                    replay = store.get_contract(existing["contract_id"], tenant_id=tenant_id_early)
                    if replay is not None:
                        return {
                            "contract": replay,
                            "elapsedMs": 0,
                            "mode": review_mode,
                            "message": "该请求已提交过，返回首次审查结果（幂等回放）。",
                            "idempotentReplay": True,
                        }
                raise HTTPException(status_code=409, detail="相同请求正在处理中，请稍后重试。")

        def _fail_cleanup() -> None:
            # Failed reviews must not leave orphan uploads (contract PII)
            # or a stuck idempotency claim behind.
            if saved_path:
                Path(saved_path).unlink(missing_ok=True)
            if idem_key:
                store.release_review_idempotency(tenant_id_early, idem_key)

        try:
            parsed = parse_contract_bytes(data, display_filename)
        except DocumentRejected as exc:
            _fail_cleanup()
            raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc), "pages": exc.pages}) from exc
        except Exception as exc:  # pragma: no cover - defensive
            _fail_cleanup()
            raise HTTPException(status_code=400, detail=f"文档解析失败：{_sanitize_error(exc)}") from exc

        tenant_id = tenant_of(user)
        playbook = _active_playbook(store, tenant_id)
        metadata = extract_contract_metadata(
            parsed.canonical_text,
            filename=display_filename,
            title_hint=title,
            counterparty_hint=counterparty,
            type_hint=contract_type,
        )
        metadata["clauseCount"] = len(parsed.leaf_clauses())
        seed = hashlib.sha256(data).hexdigest()[:12]

        if review_mode == "agent":
            injected_model = request.app.state.agent_model
            tracing = None
            critic_enabled = False
            critic_model_spec: Any = None
            try:
                obs_cfg = load_observability_config()
                if obs_cfg.exporter in {"console", "otlp"}:
                    # API has no run artifact directory; only remote/console exporters are useful.
                    tracing = start_tracing(obs_cfg)
                if injected_model is not None:
                    model_instance = resolve_agent_model(injected_model)
                    budget = (request.app.state.agent_budget or RuleBudget().with_env_overrides()).with_overrides(budget_overrides)
                    model_settings = request.app.state.agent_model_settings or {}
                else:
                    agent_cfg = load_agent_config()
                    model_instance = resolve_agent_model(agent_cfg.model)
                    budget = (request.app.state.agent_budget or agent_cfg.budget).with_overrides(budget_overrides)
                    model_settings = request.app.state.agent_model_settings or agent_cfg.model_settings
                    critic_enabled = agent_cfg.critic_enabled
                    critic_model_spec = (
                        resolve_agent_model(agent_cfg.critic_model)
                        if critic_enabled and agent_cfg.critic_model
                        else None
                    )
                agent_outcome = await run_agent_review(
                    parsed,
                    model=model_instance,
                    playbook=playbook,
                    budget=budget,
                    handle_seed=seed,
                    model_settings=model_settings,
                    tracing=tracing,
                    critic=critic_enabled,
                    critic_model=critic_model_spec,
                )
            except HTTPException:
                _fail_cleanup()
                raise
            except ValueError as exc:
                _fail_cleanup()
                raise HTTPException(status_code=422, detail=f"预算参数无效：{_sanitize_error(exc)}") from exc
            except Exception as exc:
                _fail_cleanup()
                raise HTTPException(status_code=503, detail=f"Agent 模式不可用：{_sanitize_error(exc)}") from exc
            finally:
                if tracing is not None:
                    tracing.shutdown()
            if agent_outcome.exit_code == 1:
                _fail_cleanup()
                first_error = next((run.get("error") for run in agent_outcome.rule_runs if run.get("error")), "model request failed")
                raise HTTPException(
                    status_code=502,
                    detail=f"Agent 模型请求失败，未生成审查结论：{_sanitize_error(str(first_error))}",
                )
            detail = store.create_review_contract(
                outcome=agent_outcome,
                metadata=metadata,
                raw_text=parsed.canonical_text,
                filename=display_filename,
                file_path=saved_path,
                source="粘贴文本" if file is None else "上传合同",
                playbook=playbook,
                tenant_id=tenant_id,
                actor_id=user["id"],
                actor_name=user["name"],
            )
            if idem_key:
                store.complete_review_idempotency(tenant_id, idem_key, detail["id"])
            audit(
                store,
                user,
                "review.create",
                target_type="contract",
                target_id=detail["id"],
                metadata={
                    "mode": "agent",
                    "engineMode": agent_outcome.engine_mode,
                    "exitCode": agent_outcome.exit_code,
                    "manualReviewCount": len(detail.get("manualReviews", [])),
                },
            )
            request.app.state.metrics.record_review(
                model_requests=int(agent_outcome.usage.get("model_requests", 0) or 0),
                input_tokens=int(agent_outcome.usage.get("input_tokens", 0) or 0),
                output_tokens=int(agent_outcome.usage.get("output_tokens", 0) or 0),
            )
            budget_message = (
                f"Agent 审查完成：执行 {len(agent_outcome.findings)} 条规则，"
                f"识别 {len(agent_outcome.risks)} 项风险条款（模型请求 {agent_outcome.usage['model_requests']} 次）。"
            )
            if agent_outcome.exit_code == 3:
                budget_hits = sum(1 for run in agent_outcome.rule_runs if run.get("reasonCode") == "budget_exhausted")
                if budget_hits:
                    budget_message = (
                        f"Agent 审查未完全闭合：执行 {len(agent_outcome.findings)} 条规则，"
                        f"其中 {budget_hits} 条因预算耗尽转人工复核，已生成 {len(detail.get('manualReviews', []))} 项待人工复核。"
                    )
                else:
                    budget_message = (
                        f"Agent 审查未完全闭合：执行 {len(agent_outcome.findings)} 条规则，"
                        f"全部转人工复核（{len(detail.get('manualReviews', []))} 项待处理），未形成自动结论。"
                    )
            return {
                "contract": detail,
                "elapsedMs": agent_outcome.elapsed_ms,
                "mode": "agent",
                "usage": agent_outcome.usage,
                "exitCode": agent_outcome.exit_code,
                "budget": budget.to_camel_dict(),
                "message": budget_message,
            }

        try:
            outcome = review_contract(parsed, playbook, handle_seed=seed)
        except Exception as exc:  # pragma: no cover - engine bug guard
            _fail_cleanup()
            raise HTTPException(status_code=500, detail=f"审查引擎执行失败：{_sanitize_error(exc)}") from exc

        detail = store.create_review_contract(
            outcome=outcome,
            metadata=metadata,
            raw_text=parsed.canonical_text,
            filename=display_filename,
            file_path=saved_path,
            source="粘贴文本" if file is None else "上传合同",
            playbook=playbook,
            tenant_id=tenant_id,
            actor_id=user["id"],
            actor_name=user["name"],
        )
        if idem_key:
            store.complete_review_idempotency(tenant_id, idem_key, detail["id"])
        audit(
            store,
            user,
            "review.create",
            target_type="contract",
            target_id=detail["id"],
            metadata={
                "mode": "deterministic",
                "engineMode": "deterministic",
                "manualReviewCount": len(detail.get("manualReviews", [])),
            },
        )
        request.app.state.metrics.record_review()
        return {
            "contract": detail,
            "elapsedMs": outcome.elapsed_ms,
            "mode": "deterministic",
            "message": f"审查完成：共执行 {len(outcome.findings)} 条规则，识别 {len(outcome.risks)} 项风险条款。",
        }

    # ------------------------------------------------------------------ tasks
    @app.get("/api/tasks")
    def tasks(
        q: str | None = Query(default=None),
        status: str | None = Query(default=None),
        risk: str | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = store.list_tasks(query=q, status=status, risk=risk, tenant_id=tenant_of(user))
        return {"items": items, "total": len(items)}

    # -------------------------------------------------------------- templates
    @app.get("/api/templates")
    def templates(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        items = store.list_templates(tenant_id=tenant_of(user))
        return {"items": items, "total": len(items)}

    # ------------------------------------------------------------------ rules
    @app.get("/api/rules")
    def rules(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        playbook = load_playbook()
        items = store.list_rules(tenant_id=tenant_of(user))
        return {"items": items, "total": len(items), "playbookId": playbook.id, "playbookTitle": playbook.title, "sha256": playbook.sha256(), "updatedAt": playbook.updated_at}

    @app.put("/api/rules/{rule_id}")
    def toggle_rule(
        rule_id: str,
        payload: ToggleRuleRequest,
        user: dict[str, Any] = Depends(require_roles("admin")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        updated = store.toggle_rule(rule_id, payload.enabled, tenant_id=tenant_of(user))
        if updated is None:
            raise HTTPException(status_code=404, detail="未找到该审查规则。")
        audit(
            store,
            user,
            "rule.toggle",
            target_type="rule",
            target_id=rule_id,
            metadata={"enabled": payload.enabled},
        )
        return {"rule": updated}

    # ---------------------------------------------------------------- reports
    @app.get("/api/reports")
    def reports_list(
        risk: str | None = Query(default=None),
        q: str | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = store.list_reports(risk=risk, query=q, tenant_id=tenant_of(user))
        return {"items": items, "total": len(items)}

    @app.post("/api/contracts/{contract_id}/report")
    def generate_report(
        contract_id: str,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        try:
            report = store.ensure_report(contract_id, tenant_id=tenant_of(user))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="未找到该合同，无法生成报告。") from exc
        audit(
            store,
            user,
            "report.generate",
            target_type="report",
            target_id=report["id"],
            metadata={"contractId": contract_id},
        )
        return {"report": report, "message": "审查报告已生成，可导出 PDF / Word / HTML。"}

    @app.post("/api/reports/{report_id}/confirm")
    def confirm_report(
        report_id: str,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        existing = store.get_report(report_id, tenant_id=tenant_of(user))
        if existing is None:
            raise HTTPException(status_code=404, detail="未找到该审查报告。")
        snapshot = store.get_contract(existing["contractId"], tenant_id=tenant_of(user))
        try:
            report = store.confirm_report(report_id, tenant_id=tenant_of(user), snapshot=snapshot)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="仍有未完成的人工复核项，完成后再确认报告。") from exc
        if report is None:
            raise HTTPException(status_code=404, detail="未找到该审查报告。")
        audit(
            store,
            user,
            "report.confirm",
            target_type="report",
            target_id=report_id,
            metadata={"contractId": report["contractId"]},
        )
        return {"report": report}

    @app.get("/api/reports/{report_id}/download")
    def download_report(
        report_id: str,
        format: str = Query(default="pdf", pattern="^(pdf|word|docx|html)$"),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> Response:
        report = store.get_report(report_id, tenant_id=tenant_of(user))
        if report is None:
            raise HTTPException(status_code=404, detail="未找到该审查报告。")
        # Confirmed reports download the frozen snapshot, not live data.
        detail = store.get_report_snapshot(report_id, tenant_id=tenant_of(user)) or store.get_contract(
            report["contractId"], tenant_id=tenant_of(user)
        )
        if detail is None:
            raise HTTPException(status_code=404, detail="报告关联的合同不存在。")
        safe_title = re.sub(r"[\\/:*?\"<>|]", "_", detail["title"])
        if format == "pdf":
            data = reports.render_report_pdf(detail)
            filename = f"{safe_title}_审查报告.pdf"
            media = "application/pdf"
        elif format in {"word", "docx"}:
            data = reports.render_report_docx(detail)
            filename = f"{safe_title}_审查报告.docx"
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            data = reports.render_report_html(detail).encode("utf-8")
            filename = f"{safe_title}_审查报告.html"
            media = "text/html; charset=utf-8"
        audit(
            store,
            user,
            "report.export",
            target_type="report",
            target_id=report_id,
            metadata={"format": format, "contractId": report["contractId"]},
        )
        return Response(content=data, media_type=media, headers=_download_headers(filename))

    @app.get("/api/contracts/{contract_id}/download")
    def download_contract(
        contract_id: str,
        format: str = Query(default="word", pattern="^(word|docx|txt|original)$"),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> Response:
        detail = store.get_contract(contract_id, tenant_id=tenant_of(user))
        source = store.get_contract_source(contract_id, tenant_id=tenant_of(user))
        if detail is None or source is None:
            raise HTTPException(status_code=404, detail="未找到该合同文件。")
        audit(
            store,
            user,
            "contract.export",
            target_type="contract",
            target_id=contract_id,
            metadata={"format": format},
        )
        raw_text = source.get("raw_text") or ""
        safe_title = re.sub(r"[\\/:*?\"<>|]", "_", detail["title"])
        file_path = source.get("file_path")
        original_name = source.get("filename") or f"{safe_title}.txt"
        original_suffix = Path(original_name).suffix.lower()

        if format == "original" and file_path and Path(file_path).is_file():
            data = Path(file_path).read_bytes()
            media = {
                ".pdf": "application/pdf",
                ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ".txt": "text/plain; charset=utf-8",
                ".md": "text/markdown; charset=utf-8",
            }.get(original_suffix, "application/octet-stream")
            return Response(content=data, media_type=media, headers=_download_headers(original_name))

        if format in {"word", "docx"}:
            data = reports.render_contract_docx(detail["title"], raw_text)
            filename = f"{safe_title}.docx"
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            return Response(content=data, media_type=media, headers=_download_headers(filename))

        if format == "txt":
            data = reports.render_contract_text(detail["title"], raw_text, detail["code"])
            return Response(content=data, media_type="text/plain; charset=utf-8", headers=_download_headers(f"{safe_title}.txt"))

        # original requested but no stored file (seeded contracts): return generated DOCX
        data = reports.render_contract_docx(detail["title"], raw_text)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers=_download_headers(f"{safe_title}.docx"),
        )

    # ---------------------------------------------------------- notifications
    @app.get("/api/notifications")
    def notifications(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        items = store.list_notifications(tenant_id=tenant_of(user))
        return {"items": items, "unread": sum(1 for n in items if not n["read"])}

    @app.post("/api/notifications/read")
    def read_notifications(
        payload: NotificationReadRequest | None = None,
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        store.mark_notifications_read(payload.ids if payload else None, tenant_id=tenant_of(user))
        items = store.list_notifications(tenant_id=tenant_of(user))
        return {"items": items, "unread": sum(1 for n in items if not n["read"])}

    # --------------------------------------------------------------- settings
    @app.get("/api/settings")
    def get_settings(user: dict[str, Any] = Depends(current_user), store: Store = Depends(get_store)) -> dict[str, Any]:
        return {"settings": store.get_settings(tenant_id=tenant_of(user)), "user": store.serialize_user(user), "defaults": DEFAULT_SETTINGS}

    @app.put("/api/settings")
    def update_settings(
        payload: dict[str, Any],
        user: dict[str, Any] = Depends(require_roles("admin")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        try:
            settings = store.update_settings(payload or {}, tenant_id=tenant_of(user))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        audit(
            store,
            user,
            "settings.update",
            target_type="settings",
            target_id=tenant_of(user),
            metadata={"keys": sorted((payload or {}).keys())},
        )
        return {"settings": settings, "message": "设置已保存。"}

    # ---------------------------------------------------------- manual review
    @app.get("/api/manual-reviews")
    def manual_reviews(
        status: str | None = Query(default=None),
        contract_id: str | None = Query(default=None, alias="contractId"),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        if status and status not in {"pending", "in_review", "resolved", "all"}:
            raise HTTPException(status_code=422, detail="status 只能为 pending / in_review / resolved / all。")
        items = store.list_manual_reviews(
            tenant_id=tenant_of(user),
            status=status,
            contract_id=contract_id,
        )
        return {
            "items": items,
            "total": len(items),
            "counts": {
                "pending": sum(1 for i in items if i["status"] == "pending"),
                "inReview": sum(1 for i in items if i["status"] == "in_review"),
                "resolved": sum(1 for i in items if i["status"] == "resolved"),
            },
        }

    @app.post("/api/manual-reviews/{item_id}/claim")
    def claim_manual_review(
        item_id: str,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        try:
            item = store.claim_manual_review(item_id, user["name"], tenant_id=tenant_of(user))
        except ValueError as exc:
            detail = "该人工复核项已被他人认领。" if str(exc) == "manual_review_claimed" else "该人工复核项已解决，不能重复认领。"
            raise HTTPException(status_code=409, detail=detail) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该人工复核项。")
        audit(
            store,
            user,
            "manual_review.claim",
            target_type="manual_review",
            target_id=item_id,
            metadata={"contractId": item["contractId"], "ruleId": item["ruleId"]},
        )
        return {"item": item}

    @app.patch("/api/manual-reviews/{item_id}")
    def update_manual_review(
        item_id: str,
        payload: ManualReviewUpdateRequest,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        try:
            item = store.update_manual_review(item_id, note=payload.note, tenant_id=tenant_of(user))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="该人工复核项已解决，不能再修改备注。") from exc
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该人工复核项。")
        audit(
            store,
            user,
            "manual_review.note",
            target_type="manual_review",
            target_id=item_id,
            metadata={"contractId": item["contractId"], "ruleId": item["ruleId"]},
        )
        return {"item": item}

    @app.post("/api/manual-reviews/{item_id}/resolve")
    def resolve_manual_review(
        item_id: str,
        payload: ManualReviewResolveRequest,
        user: dict[str, Any] = Depends(require_roles("admin", "reviewer")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        verdict = payload.verdict.strip().lower()
        if verdict not in {"ok", "violated", "missing"}:
            raise HTTPException(status_code=422, detail="verdict 只能为 ok / violated / missing。")
        try:
            result = store.resolve_manual_review(
                item_id,
                verdict=verdict,
                note=payload.note,
                resolved_by=user["name"],
                tenant_id=tenant_of(user),
            )
        except ValueError as exc:
            if str(exc) == "manual_review_claimed":
                raise HTTPException(status_code=409, detail="该人工复核项已被他人认领，不能代为处理。") from exc
            message = "该人工复核项已解决，不能重复处理。" if str(exc) == "manual_review_resolved" else "verdict 参数无效。"
            raise HTTPException(status_code=409 if str(exc) == "manual_review_resolved" else 422, detail=message) from exc
        except KeyError as exc:
            raise HTTPException(status_code=409, detail="该复核项关联的风险记录不存在。") from exc
        if result is None:
            raise HTTPException(status_code=404, detail="未找到该人工复核项。")
        audit(
            store,
            user,
            "manual_review.resolve",
            target_type="manual_review",
            target_id=item_id,
            metadata={
                "contractId": result["contractId"],
                "ruleId": result["ruleId"],
                "previousVerdict": result["previousVerdict"],
                "resolvedVerdict": result["resolvedVerdict"],
            },
        )
        return result

    # ----------------------------------------------------------------- audit
    @app.get("/api/audit-logs")
    def audit_logs(
        limit: int = Query(default=100, ge=1, le=500),
        action: str | None = Query(default=None),
        user: dict[str, Any] = Depends(require_roles("admin")),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = store.list_audit_logs(tenant_of(user), limit=limit, action=action)
        return {"items": items, "total": len(items)}

    # ----------------------------------------------------------------- search
    @app.get("/api/search")
    def search(
        q: str = Query(default="", max_length=120),
        user: dict[str, Any] = Depends(current_user),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        return store.search(q, limit=6, tenant_id=tenant_of(user))

    # ------------------------------------------------------ serve frontend SPA
    dist_dir = Path(os.environ.get("HENGQI_WEB_DIST") or (ROOT_DIR / "web" / "dist"))
    if dist_dir.exists():
        app.state.dist_dir = dist_dir

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> Response:
            if full_path.startswith("api/") or full_path == "api":
                return JSONResponse(status_code=404, content={"detail": "接口不存在。"})
            base = (dist_dir / full_path).resolve()
            if full_path and base.is_file() and base.is_relative_to(dist_dir.resolve()):
                return FileResponse(base)
            index_file = dist_dir / "index.html"
            if index_file.exists():
                return FileResponse(index_file)
            return JSONResponse(status_code=404, content={"detail": "前端尚未构建，请运行 npm run build。"})
    else:
        @app.get("/", include_in_schema=False)
        def root_hint() -> dict[str, Any]:
            return {
                "service": "衡契 HENGQI AI · ClauseLens API",
                "docs": "/docs",
                "hint": "前端尚未构建。开发模式请运行 cd web && npm run dev（http://127.0.0.1:5173）。",
            }

    return app


app = create_app()


def run() -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run("clauselens.api:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), reload=False)


if __name__ == "__main__":  # pragma: no cover
    run()
