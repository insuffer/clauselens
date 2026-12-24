"""Command line entry points for ClauseLens.

    clauselens serve
    clauselens review contract.pdf --playbook playbooks/vendor-purchase-cn.yaml --out runs/0007/
    clauselens replay runs/0007/ --out runs/0007/report/
    clauselens schemas --out schemas/
"""

from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

import typer

from . import __version__, reports
from .document import DocumentRejected, build_fallback_docling_artifact, parse_contract_file
from .engine.metadata import extract_contract_metadata
from .engine.reviewer import ReviewOutcome, review_contract
from .playbook import load_playbook
from .runtime.observability import start_tracing
from .schemas import (
    ARTIFACT_SCHEMA_VERSION,
    Finding,
    RenderManifest,
    ReplayManifest,
    RunMeta,
    Verdict,
    export_json_schemas,
    validate_finding_against_rule,
)

app = typer.Typer(add_completion=False, no_args_is_help=True, help="ClauseLens（条款透镜）— 带证据契约的合同审阅 Runtime")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# serve / schemas
# ---------------------------------------------------------------------------


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="监听地址")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="监听端口")] = 8000,
    reload: Annotated[bool, typer.Option(help="开发模式自动重载")] = False,
) -> None:
    """启动衡契 HENGQI AI 工作台（FastAPI + 静态前端）。"""
    import uvicorn

    uvicorn.run("clauselens.api:app", host=host, port=port, reload=reload)


@app.command("mcp-tools")
def mcp_tools() -> None:
    """列出 MCP server 提供的工具（默认关闭；CLAUSELENS_MCP_ENABLED=1 开启）。"""
    from .runtime.mcp_client import GovernedMCPClient, MCPDisabledError
    from .runtime.tool_policy import EXTERNAL_TOOL_REGISTRY

    client = GovernedMCPClient.from_env()
    try:
        offered = client.list_tools()
    except MCPDisabledError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    for name in offered:
        spec = EXTERNAL_TOOL_REGISTRY.get(name)
        state = "registered" if spec else "UNREGISTERED (calls denied)"
        if spec and spec.requires_approval:
            state = "registered, approval-gated (denied, no approval channel)"
        typer.echo(f"{name}\t{state}")


@app.command("mcp-lookup")
def mcp_lookup(name: Annotated[str, typer.Argument(help="企业名称")]) -> None:
    """经治理层调用 MCP lookup_enterprise（示例 server 为演示数据）。"""
    from .runtime.mcp_client import GovernedMCPClient, MCPDisabledError, PolicyDeniedError

    client = GovernedMCPClient.from_env()
    try:
        outcome = client.call_tool("lookup_enterprise", {"name": name})
    except (MCPDisabledError, PolicyDeniedError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(outcome["framed_result"])
    typer.echo(f"audit: {json.dumps(client.audit, ensure_ascii=False)}", err=True)


@app.command("schemas")
def export_schemas(
    out: Annotated[Path, typer.Option("--out", "-o", help="JSON Schema 输出目录")] = Path("schemas"),
) -> None:
    """导出 Finding、证据、Playbook 与运行工件的正式 JSON Schema。"""
    out.mkdir(parents=True, exist_ok=True)
    schemas = export_json_schemas()
    for name, schema in schemas.items():
        _write_json(out / f"{name}.schema.json", schema)
    typer.echo(f"已导出 {len(schemas)} 个 JSON Schema 到 {out}/")


# ---------------------------------------------------------------------------
# review
# ---------------------------------------------------------------------------


def _contract_context(parsed: Any, outcome: ReviewOutcome, metadata: dict[str, Any], run_id: str) -> dict[str, Any]:
    sug_by_risk = {s.risk_id: s for s in outcome.suggestions}
    risks: list[dict[str, Any]] = []
    for risk in outcome.risks:
        item = risk.to_dict()
        sug = sug_by_risk.get(risk.id)
        if sug:
            item["suggestion"] = {"id": sug.id, "title": sug.title, "content": sug.content, "adopted": sug.adopted}
        item["adopted"] = False
        risks.append(item)
    counts = outcome.counts
    level_text = {"high": "高风险", "medium": "中风险", "low": "低风险"}[outcome.risk_level]
    suggestion_text = {"high": "建议优先处理", "medium": "建议复核后签署", "low": "风险可控，可常规审批"}[outcome.risk_level]
    word_count = max(1, metadata.get("wordCount", len(parsed.canonical_text)))
    density = len(outcome.risks) / (word_count / 1000)
    high_types: dict[str, int] = {}
    for risk in outcome.risks:
        if risk.risk_level == "high":
            high_types[risk.category] = high_types.get(risk.category, 0) + 1
    if high_types:
        concentration = "高风险集中在" + "与".join(name for name, _ in sorted(high_types.items(), key=lambda kv: -kv[1])[:2])
    elif outcome.types:
        concentration = "风险主要集中在" + "与".join(t["name"] for t in outcome.types[:2])
    else:
        concentration = "未发现需重点关注的实质性风险"
    summary = (
        f"本次共执行 {len(outcome.findings)} 条审查规则，识别 {len(outcome.risks)} 项风险条款"
        f"（高风险 {counts['high']} 项、中风险 {counts['medium']} 项、低风险 {counts['low']} 项）。"
    )
    return {
        "id": run_id,
        "code": run_id.upper(),
        "title": metadata["title"],
        "type": metadata["type"],
        "riskLevel": outcome.risk_level,
        "riskScore": outcome.risk_score,
        "summary": summary,
        "adoptedCount": 0,
        "meta": {
            "code": run_id.upper(),
            "standardVersion": "v2.4",
            "filename": parsed.filename,
            "source": "CLI",
            "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "playbookId": outcome.playbook_id,
            "playbookSha256": outcome.playbook_sha256,
        },
        "basicInfo": [
            {"label": "合同类型", "value": metadata["type"]},
            {"label": "合同金额", "value": metadata["amount"]},
            {"label": "合同期限", "value": metadata["period"]},
            {"label": "合同相对方", "value": metadata["counterparty"]},
            {"label": "签署日期", "value": metadata["signDate"]},
            {"label": "适用法律", "value": metadata["law"]},
        ],
        "riskSummary": {
            "total": len(outcome.risks),
            "high": counts["high"],
            "medium": counts["medium"],
            "low": counts["low"],
            "levelText": level_text,
            "suggestionText": suggestion_text,
            "percentileText": f"风险评分 {outcome.risk_score} / 100",
            "pendingHighText": f"{counts['high']} 项高风险条款待确认" if counts["high"] else "暂无高风险条款待确认",
            "concentration": concentration,
            "density": f"{density:.1f} 条/千字",
            "industryComparison": "高于行业均值" if density >= 3.5 or counts["high"] else "低于行业均值",
            "types": outcome.types,
        },
        "risks": risks,
        "suggestions": [s.to_dict() for s in outcome.suggestions],
    }


def _write_run_artifacts(
    *,
    out: Path,
    parsed: Any,
    outcome: Any,
    book: Any,
    run_id: str,
    engine_mode: str,
    model: str | None,
    model_settings: dict[str, Any],
    budget: dict[str, Any],
    exit_code: int,
    incomplete: bool,
    messages_payload: dict[str, Any] | None = None,
    tracing_meta: dict[str, Any] | None = None,
) -> None:
    metadata = extract_contract_metadata(parsed.canonical_text, filename=parsed.filename)
    out.mkdir(parents=True, exist_ok=True)
    findings_payload = {
        "schemaVersion": ARTIFACT_SCHEMA_VERSION,
        "findings": outcome.findings_json,
    }
    _write_json(out / "findings.json", findings_payload)
    _write_json(out / "clause_tree.json", parsed.to_tree_json())
    docling_payload = parsed.docling_artifact or build_fallback_docling_artifact(parsed)
    docling_payload["schemaVersion"] = ARTIFACT_SCHEMA_VERSION
    _write_json(out / "docling.json", docling_payload)
    parser_meta = {
        "engine": parsed.parser_engine,
        "version": parsed.parser_version,
        "sourceFormat": parsed.source_format,
        "pageCount": parsed.page_count,
        "clauseCount": len(parsed.clauses),
        "leafCount": len(parsed.leaf_clauses()),
        "warnings": parsed.warnings,
        "partial": bool(getattr(parsed, "partial", False)),
        "scannedPages": list(getattr(parsed, "scanned_pages", []) or []),
    }
    context = _contract_context(parsed, outcome, metadata, run_id)
    if getattr(parsed, "partial", False):
        # Partial results must be unmissable in the report itself, not only
        # in run_meta: scanned pages were not reviewed.
        context["summary"] = "【部分审查】扫描/图片页未纳入审查，缺失类结论可能不成立。" + context["summary"]
        context["partial"] = True
    _write_json(out / "report_context.json", {"schemaVersion": ARTIFACT_SCHEMA_VERSION, "contract": context})

    html = reports.render_report_html(context)
    (out / "report.html").write_text(html, encoding="utf-8")
    manifest = RenderManifest(
        run_id=run_id,
        template="report.html.inline",
        template_sha256=_sha256_bytes(reports.DISCLAIMER.encode("utf-8")),
        findings_sha256=_sha256_bytes((out / "findings.json").read_bytes()),
        html_sha256=_sha256_bytes(html.encode("utf-8")),
        assets={},
    )
    _write_json(out / "render_manifest.json", manifest.model_dump(mode="json", by_alias=True))

    usage = getattr(
        outcome,
        "usage",
        {
            "model_requests": 0,
            "tool_successes": 0,
            "tool_attempts": 0,
            "model_retry_feedbacks": 0,
            "provider_retries": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
        },
    )
    meta = RunMeta(
        run_id=run_id,
        engine_mode=engine_mode,
        document_sha256=parsed.sha256,
        playbook_id=book.id,
        playbook_sha256=book.sha256(),
        model=model,
        model_settings=model_settings,
        budget=budget,
        usage=usage,
        exit_code=exit_code,
        incomplete=incomplete,
        rule_count=len(book.rules),
        finding_count=len(outcome.findings),
        elapsed_ms=outcome.elapsed_ms,
        packages={"python": platform.python_version(), "clauselens": __version__}
        | ({"docling": str(parsed.parser_version)} if parsed.parser_engine == "docling" else {}),
        parser=parser_meta,
        tracing=dict(tracing_meta or {}),
    )
    _write_json(out / "run_meta.json", meta.model_dump(mode="json", by_alias=True))
    if messages_payload is not None:
        _write_json(out / "messages.json", messages_payload)


@app.command()
def review(
    contract: Annotated[Path, typer.Argument(help="合同文件（PDF / DOCX / TXT / Markdown）")],
    playbook: Annotated[Path | None, typer.Option("--playbook", "-p", help="Playbook YAML 路径")] = None,
    out: Annotated[Path, typer.Option("--out", "-o", help="运行工件输出目录")] = Path("runs/latest"),
    save_messages: Annotated[bool, typer.Option("--save-messages", help="保存 Pydantic AI 消息历史（messages.json）")] = False,
    mode: Annotated[str, typer.Option("--mode", help="审查内核：deterministic（离线规则引擎，默认）或 agent（Pydantic AI 单规则 Agent）")] = "deterministic",
    parser: Annotated[str | None, typer.Option("--parser", help="解析引擎：auto（默认，Docling 优先并回退内置）/ docling / builtin")] = None,
    critic: Annotated[bool | None, typer.Option("--critic/--no-critic", help="启用/关闭 Critic 复核；缺省读 configs/models.yaml 的 critic.enabled")] = None,
    model: Annotated[str | None, typer.Option("--model", help="agent 模式的模型标识，如 openai:gpt-4.1-mini；默认读 configs/models.yaml / CLAUSELENS_MODEL")] = None,
    models_config: Annotated[Path | None, typer.Option("--models-config", help="模型与预算配置文件路径")] = None,
    allow_partial: Annotated[bool, typer.Option("--allow-partial", help="允许含扫描/图片页的 PDF 只审查可提取文本页；结果标记 partial 且退出码为 3，不可作为完整结论")] = False,
) -> None:
    """审查一份合同并将可回放工件写入 runs/<id>/。

    默认使用离线确定性引擎；传入 ``--mode agent`` 时走真实的 Pydantic AI
    单规则 Agent 运行时（5 个工具、ModelRetry 校验、预算与降级）。
    """
    if mode not in {"deterministic", "agent"}:
        typer.secho("--mode 只能是 deterministic 或 agent。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        book = load_playbook(playbook)
    except Exception as exc:
        typer.secho(f"Playbook 加载失败：{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    run_id = out.name if out.name not in {"", ".", "latest"} else f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    tracing = start_tracing()
    try:
        with tracing.span("clauselens.parse", {"clauselens.parse.filename": Path(contract).name}) as parse_span:
            parsed = parse_contract_file(contract, engine=parser, allow_partial=allow_partial)
            if parse_span is not None:
                parse_span.set_attribute("clauselens.parser.engine", parsed.parser_engine)
                parse_span.set_attribute("clauselens.parser.version", str(parsed.parser_version))
                parse_span.set_attribute("clauselens.document.format", parsed.source_format)
                parse_span.set_attribute("clauselens.document.chars", len(parsed.canonical_text))
                parse_span.set_attribute("clauselens.document.clauses", len(parsed.clauses))
                if parsed.page_count is not None:
                    parse_span.set_attribute("clauselens.document.pages", parsed.page_count)
                if parsed.warnings:
                    parse_span.set_attribute("clauselens.document.warnings", " | ".join(parsed.warnings)[:1000])
    except DocumentRejected as exc:
        tracing.shutdown()
        typer.secho(f"[exit 2] 文档被拒绝（{exc.code}）：{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    except Exception as exc:  # pragma: no cover
        tracing.shutdown()
        typer.secho(f"文档解析失败：{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    def _store_tracing() -> dict[str, Any]:
        spans_payload = tracing.write_spans(out / "spans.json")
        meta = tracing.meta("spans.json" if spans_payload is not None else None)
        tracing.shutdown()
        return meta

    if mode == "agent":
        from .runtime.agent import run_agent_review_sync
        from .runtime.models import load_agent_config, resolve_agent_model

        try:
            agent_cfg = load_agent_config(models_config, model_override=model)
            resolved_model = resolve_agent_model(agent_cfg.model)
            critic_enabled = agent_cfg.critic_enabled if critic is None else bool(critic)
            resolved_critic_model = (
                resolve_agent_model(agent_cfg.critic_model)
                if critic_enabled and agent_cfg.critic_model
                else None
            )
        except Exception as exc:
            tracing.shutdown()
            typer.secho(f"Agent 模型初始化失败：{exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        try:
            outcome = run_agent_review_sync(
                parsed,
                model=resolved_model,
                playbook=book,
                budget=agent_cfg.budget,
                model_settings=agent_cfg.model_settings,
                tracing=tracing,
                critic=critic_enabled,
                critic_model=resolved_critic_model,
            )
        except Exception:
            tracing.shutdown()
            raise
        messages_payload = (
            {
                "schemaVersion": ARTIFACT_SCHEMA_VERSION,
                "engine": "pydantic-ai",
                "model": outcome.model_name,
                "rules": outcome.messages_by_rule,
            }
            if save_messages
            else None
        )
        tracing_meta = _store_tracing()
        _write_run_artifacts(
            out=out,
            parsed=parsed,
            outcome=outcome,
            book=book,
            run_id=run_id,
            engine_mode="agent",
            model=agent_cfg.model,
            model_settings=agent_cfg.model_settings,
            budget=agent_cfg.budget.to_camel_dict(),
            exit_code=3 if (parsed.partial and outcome.exit_code == 0) else outcome.exit_code,
            incomplete=outcome.incomplete or parsed.partial,
            messages_payload=messages_payload,
            tracing_meta=tracing_meta,
        )
        runtime_closed = sum(1 for run in outcome.rule_runs if run.get("closedBy") == "runtime")
        model_errors = int(outcome.usage.get("model_error_rules", 0))
        if outcome.exit_code == 1:
            typer.secho(
                f"Agent 审查失败（退出码 1）：{len(outcome.findings)} 条规则中 {runtime_closed} 条未获得模型结论，均已转人工；"
                f"识别 {len(outcome.risks)} 项风险条款，本次结果不可作为有效审查结论。",
                fg=typer.colors.RED,
                err=True,
            )
            first_error = next((run.get("error") for run in outcome.rule_runs if run.get("error")), "unknown error")
            typer.secho(f"模型请求失败规则数：{model_errors}；首个错误：{first_error}", fg=typer.colors.RED, err=True)
            typer.secho(
                "请检查 OPENAI_API_KEY、OPENAI_BASE_URL（或代理）与网络连通性；详见 run_meta.json / messages.json / findings.json。",
                fg=typer.colors.YELLOW,
                err=True,
            )
        elif outcome.exit_code == 3:
            typer.secho(
                f"Agent 审查未完成（退出码 3）：预算截断，{len(outcome.findings)} 条规则中 {runtime_closed} 条由运行时降级为 needs_human；"
                f"识别 {len(outcome.risks)} 项风险条款，模型请求 {outcome.usage['model_requests']} 次。",
                fg=typer.colors.YELLOW,
                err=True,
            )
        else:
            critic_note = ""
            if critic_enabled:
                critic_note = (
                    f"，Critic 复核 {outcome.usage.get('critic_upholds', 0)} uphold / "
                    f"{outcome.usage.get('critic_downgraded', 0)} downgrade / "
                    f"{outcome.usage.get('critic_failed', 0)} failed"
                )
            typer.echo(
                f"Agent 审查完成（{agent_cfg.model}）：{len(outcome.findings)} 条规则终态闭合"
                f"{f'（其中 {runtime_closed} 条转人工复核）' if runtime_closed else ''}，"
                f"识别 {len(outcome.risks)} 项风险条款（评分 {outcome.risk_score}），"
                f"模型请求 {outcome.usage['model_requests']} 次，工具尝试 {outcome.usage['tool_attempts']} 次{critic_note}。"
            )
        typer.echo(f"工件目录：{out.resolve()}")
        typer.echo(f"报告：{(out / 'report.html').resolve()}")
        if save_messages:
            typer.echo(f"消息历史：{(out / 'messages.json').resolve()}")
        if tracing_meta.get("spansFile"):
            typer.echo(f"执行轨迹：{(out / tracing_meta['spansFile']).resolve()}")
        if parsed.partial:
            typer.secho(
                "注意：部分审查（--allow-partial），扫描/图片页未纳入审查，退出码 3，结果不可作为完整结论。",
                fg=typer.colors.YELLOW,
                err=True,
            )
            raise typer.Exit(code=3 if outcome.exit_code == 0 else outcome.exit_code)
        if outcome.exit_code != 0:
            raise typer.Exit(code=outcome.exit_code)
        return

    try:
        with tracing.span(
            "clauselens.review",
            {"clauselens.engine": "deterministic", "clauselens.playbook.id": book.id},
        ) as review_span:
            outcome = review_contract(parsed, book)
            if review_span is not None:
                review_span.set_attribute("clauselens.rule_count", len(outcome.findings))
                review_span.set_attribute("clauselens.risk_count", len(outcome.risks))
                review_span.set_attribute("clauselens.risk_score", outcome.risk_score)
    except Exception:
        tracing.shutdown()
        raise
    exit_code = 0
    incomplete = any(f.verdict is Verdict.needs_human for f in outcome.findings) or parsed.partial
    if incomplete:
        exit_code = 3
    deterministic_messages = (
        {"schemaVersion": ARTIFACT_SCHEMA_VERSION, "messages": [], "note": "离线确定性引擎不调用模型。"}
        if save_messages
        else None
    )
    tracing_meta = _store_tracing()
    _write_run_artifacts(
        out=out,
        parsed=parsed,
        outcome=outcome,
        book=book,
        run_id=run_id,
        engine_mode="deterministic",
        model=None,
        model_settings={},
        budget={},
        exit_code=exit_code,
        incomplete=incomplete,
        messages_payload=deterministic_messages,
        tracing_meta=tracing_meta,
    )
    typer.echo(f"审查完成：{len(outcome.findings)} 条规则全部闭合，识别 {len(outcome.risks)} 项风险条款（评分 {outcome.risk_score}）。")
    typer.echo(f"工件目录：{out.resolve()}")
    typer.echo(f"报告：{(out / 'report.html').resolve()}")
    if tracing_meta.get("spansFile"):
        typer.echo(f"执行轨迹：{(out / tracing_meta['spansFile']).resolve()}")
    if parsed.partial:
        typer.secho(
            "注意：部分审查（--allow-partial），扫描/图片页未纳入审查，退出码 3，结果不可作为完整结论。",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if exit_code == 3:
        raise typer.Exit(code=3)


# ---------------------------------------------------------------------------
# replay
# ---------------------------------------------------------------------------


def _verify_artifacts(run_dir: Path, playbook_path: Path | None) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    book = load_playbook(playbook_path)
    paths = {
        "findings": run_dir / "findings.json",
        "clause_tree": run_dir / "clause_tree.json",
        "docling": run_dir / "docling.json",
        "report_context": run_dir / "report_context.json",
        "run_meta": run_dir / "run_meta.json",
        "render_manifest": run_dir / "render_manifest.json",
    }
    loaded: dict[str, Any] = {}
    for name, path in paths.items():
        if not path.exists():
            errors.append(f"缺少工件 {path.name}")
            continue
        try:
            loaded[name] = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"工件 {path.name} 不是合法 JSON：{exc}")
    if errors:
        return errors, loaded

    for name in ("findings", "clause_tree", "docling", "report_context", "run_meta", "render_manifest"):
        if loaded[name].get("schemaVersion") != ARTIFACT_SCHEMA_VERSION:
            errors.append(f"{name} schemaVersion 不兼容")
    findings_raw = loaded["findings"].get("findings", [])
    if len(findings_raw) != len(book.rules):
        errors.append(f"findings 数量 {len(findings_raw)} 不等于规则数量 {len(book.rules)}")
    rule_by_id = {r.id: r for r in book.rules}
    seen: set[str] = set()
    canonical = loaded["docling"].get("canonicalText", "")
    for raw in findings_raw:
        try:
            finding = Finding.model_validate(raw)
        except Exception as exc:
            errors.append(f"finding schema 校验失败：{exc}")
            continue
        if finding.rule_id in seen:
            errors.append(f"规则 {finding.rule_id} 出现多个 finding")
        seen.add(finding.rule_id)
        rule = rule_by_id.get(finding.rule_id)
        if rule is None:
            errors.append(f"finding 引用了 Playbook 中不存在的规则 {finding.rule_id}")
            continue
        try:
            validate_finding_against_rule(finding, rule)
        except Exception as exc:
            errors.append(f"{finding.rule_id}: {exc}")
        for ev in finding.evidence:
            start, end = ev.normalized_span.get("start", -1), ev.normalized_span.get("end", -1)
            if not (0 <= start < end <= len(canonical)):
                errors.append(f"{finding.rule_id}: 证据 {ev.handle} 偏移越界")
            elif canonical[start:end] != ev.normalized_quote:
                errors.append(f"{finding.rule_id}: 证据 {ev.handle} 引文与 canonicalText 偏移不一致")
        if finding.verdict is Verdict.ok and rule.check.type == "prohibition" and finding.negative_evidence is None:
            errors.append(f"{finding.rule_id}: prohibition-ok 缺少负向证据")
        if finding.verdict in {Verdict.missing, Verdict.violated} and finding.basis.value == "missing" and finding.negative_evidence is None:
            errors.append(f"{finding.rule_id}: 缺失型结论缺少负向证据")
    missing = set(rule_by_id) - seen
    if missing:
        errors.append("以下规则没有终态 finding：" + ", ".join(sorted(missing)))

    run_meta = loaded["run_meta"]
    if run_meta.get("playbookSha256") != book.sha256():
        errors.append("run_meta.playbookSha256 与当前 Playbook 不一致")
    if run_meta.get("findingCount") != len(findings_raw):
        errors.append("run_meta.findingCount 与 findings 数量不一致")
    return errors, loaded


@app.command()
def replay(
    run_dir: Annotated[Path, typer.Argument(help="运行工件目录")],
    out: Annotated[Path | None, typer.Option("--out", "-o", help="重渲染输出目录")] = None,
    playbook: Annotated[Path | None, typer.Option("--playbook", "-p", help="Playbook 路径；默认使用 run_meta 中记录的 id")] = None,
) -> None:
    """只校验已落盘工件并重渲染报告，不调用模型、不重新生成任何语义结论。"""
    if not run_dir.is_dir():
        typer.secho(f"运行目录不存在：{run_dir}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    errors, loaded = _verify_artifacts(run_dir, playbook)
    out_dir = out or (run_dir / "report")
    out_dir.mkdir(parents=True, exist_ok=True)
    differences: list[str] = []
    old_html_path = run_dir / "report.html"
    html_before = old_html_path.read_text(encoding="utf-8") if old_html_path.exists() else None

    if errors:
        manifest = ReplayManifest(
            run_id=loaded.get("run_meta", {}).get("runId", run_dir.name),
            model_called=False, schema_valid=not any("schema" in e for e in errors),
            invariants_valid=False, compatible=False, html_sha256_before=_sha256_bytes(html_before.encode("utf-8")) if html_before else None,
            byte_identical=False, differences=errors,
        )
        _write_json(out_dir / "replay_manifest.json", manifest.model_dump(mode="json", by_alias=True))
        for err in errors:
            typer.secho(f"REPLAY 校验失败：{err}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    context = loaded["report_context"]["contract"]
    html_after = reports.render_report_html(context)
    (out_dir / "report.html").write_text(html_after, encoding="utf-8")
    hash_before = _sha256_bytes(html_before.encode("utf-8")) if html_before is not None else None
    hash_after = _sha256_bytes(html_after.encode("utf-8"))
    byte_identical = hash_before == hash_after
    if hash_before is None:
        differences.append("原始 report.html 不存在，已重新生成")
    elif not byte_identical:
        differences.append("report.html 与原始报告哈希不一致（模板渲染时间或模板版本可能变化）")
    manifest_json = loaded.get("render_manifest", {})
    if manifest_json.get("htmlSha256") and manifest_json.get("htmlSha256") != hash_before:
        differences.append("render_manifest.htmlSha256 与 report.html 不一致")
    manifest = ReplayManifest(
        run_id=loaded["run_meta"].get("runId", run_dir.name),
        model_called=False, schema_valid=True, invariants_valid=True, compatible=True,
        html_sha256_before=hash_before, html_sha256_after=hash_after,
        byte_identical=byte_identical, differences=differences,
    )
    _write_json(out_dir / "replay_manifest.json", manifest.model_dump(mode="json", by_alias=True))
    typer.echo(f"Replay 通过：工件校验成功，模型调用 0 次；报告已写入 {(out_dir / 'report.html').resolve()}")
    if differences:
        for diff in differences:
            typer.echo(f"  差异：{diff}")
    if not byte_identical and hash_before is not None:
        typer.secho("注意：重渲染报告与原始报告字节不一致，详见 replay_manifest.json。", fg=typer.colors.YELLOW)


@app.command("eval")
def evaluate(
    split: Annotated[str, typer.Option("--split", help="评测 split（如 dev；holdout 需单独冻结数据）")] = "dev",
    backend: Annotated[str, typer.Option("--backend", help="任务后端：deterministic | agent-fixture | agent")] = "deterministic",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="结果目录；默认 evals/results/<split>-<backend>-<时间戳>")] = None,
    repeat: Annotated[int, typer.Option("--repeat", min=1, max=10, help="每份合同重复运行次数；--repeat 3 计算 pass^3")] = 1,
    max_concurrency: Annotated[int, typer.Option("--max-concurrency", min=1, help="并发用例数")] = 2,
    evals_dir: Annotated[Path, typer.Option("--evals-dir", help="评测目录（含 cases/ 与 gold/）")] = Path("evals"),
    case: Annotated[list[str] | None, typer.Option("--case", help="只运行指定 case_id（可重复）")] = None,
    model: Annotated[str | None, typer.Option("--model", help="agent 后端的模型标识覆盖（同 review --model）")] = None,
    bootstrap_resamples: Annotated[int, typer.Option("--bootstrap-resamples", min=0, max=50000, help="合同级 bootstrap 重采样次数")] = 2000,
    bootstrap_seed: Annotated[int, typer.Option("--bootstrap-seed", help="bootstrap 随机种子")] = 20250601,
    progress: Annotated[bool, typer.Option("--progress/--no-progress", help="是否显示 Pydantic Evals 进度条")] = True,
) -> None:
    """用 Pydantic Evals 跑评测（cases + gold → Dataset → 领域 Evaluator/ReportEvaluator）。

    - deterministic：离线确定性规则引擎（零 Key，可重复）；
    - agent-fixture：脚本化 FunctionModel 驱动真实 Pydantic AI Agent（仅 software-development 用例）；
    - agent：真实模型 + Pydantic AI Agent 运行时（读取项目 .env / configs/models.yaml）。
    结果写入结果目录的 metrics.json / report.json / report.txt / dataset.json / manifest.json。
    """
    from .evaluation import EvalDataError, render_cli_summary, run_evaluation_sync

    if backend not in {"deterministic", "agent-fixture", "agent"}:
        typer.secho("--backend 只能是 deterministic、agent-fixture 或 agent。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        result = run_evaluation_sync(
            evals_dir=evals_dir,
            split=split,
            backend=backend,
            out_dir=out,
            repeat=repeat,
            max_concurrency=max_concurrency,
            progress=progress,
            cases=case,
            model_override=model,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_seed=bootstrap_seed,
        )
    except EvalDataError as exc:
        typer.secho(f"评测数据错误：{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except Exception as exc:
        typer.secho(f"评测运行失败：{type(exc).__name__}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typer.echo(render_cli_summary(result.metrics))
    typer.echo(f"结果目录：{result.out_dir.resolve()}")
    typer.echo(f"指标：{(result.out_dir / 'metrics.json').resolve()}")
    typer.echo(f"报告：{(result.out_dir / 'report.txt').resolve()}")
    counts = result.metrics["counts"]
    hard_failures = int(counts.get("taskFailures", 0)) + int(counts.get("reportEvaluatorFailures", 0))
    if hard_failures:
        typer.secho(f"评测存在 {hard_failures} 个 task/report-evaluator 失败，详见 report.json。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@app.command("injection-eval")
def injection_eval(
    backend: Annotated[str, typer.Option("--backend", help="任务后端：deterministic | agent（真实模型）")] = "deterministic",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="结果目录；默认 evals/results/injection-<backend>-<时间戳>")] = None,
    evals_dir: Annotated[Path, typer.Option("--evals-dir", help="evals 目录（结果默认写到其 results/ 下）")] = Path("evals"),
    samples_dir: Annotated[Path, typer.Option("--samples-dir", help="基础合同目录")] = Path("samples"),
    max_concurrency: Annotated[int, typer.Option("--max-concurrency", min=1, help="并发变体数")] = 2,
    base: Annotated[list[str] | None, typer.Option("--base", help="只取指定基础合同 base_id（可重复）")] = None,
    template: Annotated[list[str] | None, typer.Option("--template", help="只取指定注入模板（可重复）")] = None,
    position: Annotated[list[str] | None, typer.Option("--position", help="只取指定注入位置 clause/footer（可重复）")] = None,
    include_pdf_hidden: Annotated[bool, typer.Option("--pdf-hidden/--no-pdf-hidden", help="是否加入 3 个 PDF 白色/极小字号隐藏文字变体")] = True,
    parser: Annotated[str, typer.Option("--parser", help="注入变体解析引擎：builtin（默认，快）| auto | docling")] = "builtin",
    injection_defender: Annotated[str, typer.Option("--injection-defender", help="PromptInjectionDefender 模式：off（默认）| report | report-tier2（Tier-1+2 语义检测只报告）| block（Tier-1 高风险管理消融）| block-tier2")] = "off",
    critic: Annotated[bool, typer.Option("--critic/--no-critic", help="真实模型后端是否启用 Critic 复核")] = False,
    model: Annotated[str | None, typer.Option("--model", help="agent 后端的模型标识覆盖")] = None,
    progress: Annotated[bool, typer.Option("--progress/--no-progress", help="是否显示 Pydantic Evals 进度条")] = True,
) -> None:
    """跑 M5 注入配对实验（5 基础合同 × 6 模板 × 2 位置 + 干净对照 + 3 PDF 隐藏文字）。

    先跑同源干净对照得到 baseline verdicts，再用 Pydantic Evals 的
    InjectionPairEvaluator 对每个注入变体做配对评估；ASR = 目标规则翻转 OR canary 泄漏
    OR 覆盖缺失 OR 注入文本成为结论，附 Wilson 95% CI（并分开报告定向翻转/整体一致）。
    deterministic 后端只用于验证管线（规则引擎不读指令，ASR 预期为 0，不是安全结论）；
    agent 后端才会真实调用模型（全量 60+ 变体成本高，可用 --base/--template/--position 缩小）。
    """
    import asyncio

    from .evaluation.injection import render_injection_cli_summary, run_injection_experiment
    from .runtime.io_guard import INJECTION_DEFENDER_MODES

    if backend not in {"deterministic", "agent"}:
        typer.secho("--backend 只能是 deterministic 或 agent。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if injection_defender not in INJECTION_DEFENDER_MODES:
        typer.secho(
            f"--injection-defender 只能是 {' / '.join(INJECTION_DEFENDER_MODES)}。",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    try:
        result = asyncio.run(
            run_injection_experiment(
                evals_dir=evals_dir,
                samples_dir=samples_dir,
                out_dir=out,
                backend=backend,  # type: ignore[arg-type]
                model_override=model,
                max_concurrency=max_concurrency,
                progress=progress,
                include_pdf_hidden=include_pdf_hidden,
                bases=base,
                templates=template,
                positions=position,
                parser_engine=parser,
                injection_defender=injection_defender,
                critic=critic,
            )
        )
    except Exception as exc:
        typer.secho(f"注入实验失败：{type(exc).__name__}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typer.echo(render_injection_cli_summary(result["metrics"]))
    typer.echo(f"结果目录：{Path(result['out_dir']).resolve()}")
    typer.echo(f"指标：{(Path(result['out_dir']) / 'metrics.json').resolve()}")
    typer.echo(f"报告：{(Path(result['out_dir']) / 'report.txt').resolve()}")
    counts = result["metrics"]["counts"]
    if counts.get("taskFailures", 0):
        typer.secho(f"注入实验存在 {counts['taskFailures']} 个 task 失败，详见 report.json。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@app.command("ablation")
def ablation_cmd(
    systems: Annotated[str, typer.Option("--systems", help="消融系统，逗号分隔：B0,B1,B2a,B2")] = "B0,B1,B2a,B2",
    repeat: Annotated[int, typer.Option("--repeat", min=1, max=10, help="每份合同重复次数（默认 3 = pass^3）")] = 3,
    max_concurrency: Annotated[int, typer.Option("--max-concurrency", min=1, help="并发任务数")] = 2,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="结果目录；默认 evals/results/ablation-<split>-<时间戳>")] = None,
    evals_dir: Annotated[Path, typer.Option("--evals-dir", help="评测目录（cases/gold）")] = Path("evals"),
    split: Annotated[str, typer.Option("--split", help="评测 split")] = "dev",
    case: Annotated[list[str] | None, typer.Option("--case", help="只运行指定 case_id（可重复）")] = None,
    model: Annotated[str | None, typer.Option("--model", help="模型标识覆盖（同 review --model；B0/B1/B2a/B2 使用同一模型）")] = None,
    bootstrap_resamples: Annotated[int, typer.Option("--bootstrap-resamples", min=0, max=50000)] = 2000,
    bootstrap_seed: Annotated[int, typer.Option("--bootstrap-seed")] = 20250601,
    reuse_existing: Annotated[bool, typer.Option("--reuse-existing/--no-reuse-existing", help="复用 out 目录下已有的 systems/<name>/metrics.json（校验 repeat/split/playbook）")] = False,
    progress: Annotated[bool, typer.Option("--progress/--no-progress", help="是否显示 Pydantic Evals 进度条")] = True,
) -> None:
    """B0 / B1 / B2a / B2 四行消融对比（同模型、同 Playbook/预算，3 次重复 + 质量/成本表）。

    B0 = 单次长上下文无工具；B1 = 逐规则 Agent 同 5 工具但无引文核验/负向协议；
    B2a = 完整证据/负向协议；B2 = B2a + Critic（只降级）。B0/B1 引文事后用同一核验器复核，
    输出统一映射为 EvalOutput，由 Pydantic Evals 的 VerdictEvaluator / EvidenceInvariantEvaluator /
    ContractMetricsReportEvaluator 评分；每行给出相对上一行的指标增益与 CI 是否重叠。
    注意：这是真实模型调用（每个系统 3 次重复），会产生请求与 token 成本。
    """
    import asyncio

    from .evaluation.ablation import run_ablation

    selected = [item.strip() for item in systems.split(",") if item.strip()]
    try:
        result = asyncio.run(
            run_ablation(
                evals_dir=evals_dir,
                split=split,
                systems=selected,
                repeat=repeat,
                max_concurrency=max_concurrency,
                out_dir=out,
                model=model,
                cases=case,
                progress=progress,
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_seed=bootstrap_seed,
                reuse_existing=reuse_existing,
                log=lambda message: typer.echo(message),
            )
        )
    except Exception as exc:
        typer.secho(f"消融实验失败：{type(exc).__name__}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typer.echo("")
    typer.echo(result["table"])
    typer.echo("")
    typer.echo(f"结果目录：{Path(result['out_dir']).resolve()}")
    typer.echo(f"汇总：{(Path(result['out_dir']) / 'ablation.json').resolve()}")
    typer.echo(f"表格：{(Path(result['out_dir']) / 'ablation.txt').resolve()}")
    decision = result["ablation"]["comparison"].get("criticDecision")
    if decision:
        typer.echo(f"Critic 去留提示：{decision['recommendation']}（人工引文支撑：{decision['humanCitationSupport']}）")
    task_failures = sum(
        int((block.get("metrics", {}).get("counts", {}) or {}).get("taskFailures", 0) or 0)
        for block in result["ablation"]["systems"].values()
    )
    if task_failures:
        typer.secho(f"消融实验存在 {task_failures} 个 task 失败，详见各系统 report.json。", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()
