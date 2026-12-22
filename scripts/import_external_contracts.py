#!/usr/bin/env python
"""Import the external SAMR test batch into the local workbench database.

Local-only helper (external contract texts and run artifacts stay under the
gitignored ``data/`` / ``runs/`` folders). It reads:

* ``data/external/samr-more/*.docx`` + ``manifest.json`` (23 contracts)
* ``runs/agent-more-20261222/<stem>/`` for the 12 contracts with real Agent runs
* deterministic review of the remaining 11 contracts

and inserts them as dynamic contracts via ``Store.create_review_contract`` so
they appear in the workbench. Clearly marked test data; rerunning replaces only
contracts whose source starts with ``SAMR 外部测试``.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from clauselens.document.parser import parse_contract_file  # noqa: E402
from clauselens.engine.metadata import extract_contract_metadata  # noqa: E402
from clauselens.engine.reviewer import (  # noqa: E402
    CATEGORY_LABELS,
    ReviewOutcome,
    RiskItem,
    compute_risk_score,
    overall_risk_level,
    review_contract,
    summarize_findings,
)
from clauselens.playbook import load_playbook  # noqa: E402
from clauselens.schemas import Finding, Verdict  # noqa: E402
from clauselens.store import Store  # noqa: E402

SOURCE_PREFIX = "SAMR 外部测试"


def _display_type(title: str) -> str:
    rules = [
        ("数据", "数据服务"),
        ("房屋租赁", "房屋租赁"),
        ("租赁", "房屋租赁"),
        ("建设工程设计", "建设工程设计"),
        ("建设工程监理", "建设工程监理"),
        ("造价咨询", "工程造价咨询"),
        ("农副产品买卖", "买卖合同"),
        ("买卖", "买卖合同"),
        ("委托合同", "委托合同"),
        ("中介合同", "中介合同"),
        ("保管合同", "保管合同"),
        ("承揽合同", "承揽合同"),
        ("加工合同", "加工合同"),
        ("定作合同", "定作合同"),
        ("仓储合同", "仓储合同"),
        ("广告发布", "广告服务"),
        ("校外培训", "教育培训"),
        ("养老", "养老服务"),
        ("物业", "物业服务"),
        ("电商平台", "平台服务"),
        ("驾驶培训", "驾驶培训"),
        ("快递", "快递服务"),
        ("装饰装修", "装饰装修"),
    ]
    for needle, label in rules:
        if needle in title:
            return label
    return "其他合同"


def _clause_from_finding(parsed: Any, finding: Finding) -> Any | None:
    for evidence in finding.evidence:
        clause = parsed.clause(evidence.clause_id)
        if clause is not None:
            return clause
    return None


def _needs_human_risk(parsed: Any, finding: Finding, index: int) -> RiskItem:
    clause = _clause_from_finding(parsed, finding)
    clause_no = None
    if clause is not None:
        if clause.number:
            clause_no = clause.number
        else:
            match = re.search(r"第\s*([0-9.]+)\s*条", clause.text)
            clause_no = match.group(1) if match else None
    clause_label = f"第 {clause_no} 条" if clause_no else "规则未闭合"
    title = clause.title if clause is not None and clause.title else "待人工复核"
    supports = [e.model_dump(mode="json", by_alias=True) for e in finding.evidence]
    return RiskItem(
        id=f"rk_nh_{finding.rule_id}",
        sort_order=index,
        clause_label=clause_label,
        clause_no=clause_no,
        title=title,
        category=CATEGORY_LABELS.get(finding.category, finding.category),
        risk_level=finding.risk.value,
        description=finding.claim,
        clause_text=clause.text if clause is not None else "（needs_human：规则未闭合，无对应条款原文）",
        rule_id=finding.rule_id,
        rule_title=finding.rule_title,
        verdict=finding.verdict.value,
        evidence=supports,
        negative=finding.negative_evidence.model_dump(mode="json", by_alias=True) if finding.negative_evidence else None,
        coverage=finding.coverage.model_dump(mode="json", by_alias=True),
    )


def _outcome_from_agent(parsed: Any, run_dir: Path, playbook: Any) -> tuple[ReviewOutcome, dict[str, Any]]:
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    raw_findings = json.loads((run_dir / "findings.json").read_text(encoding="utf-8"))["findings"]
    findings = [Finding.model_validate(item) for item in raw_findings]
    base = summarize_findings(findings, parsed)
    risks = list(base.risks)
    next_idx = len(risks)
    for finding in findings:
        if finding.verdict is Verdict.needs_human:
            risks.append(_needs_human_risk(parsed, finding, next_idx))
            next_idx += 1
    priority = {"high": 0, "medium": 1, "low": 2}
    risks.sort(key=lambda risk: (priority.get(risk.risk_level, 3), risk.sort_order))
    for idx, risk in enumerate(risks):
        risk.sort_order = idx
    counts = Counter(risk.risk_level for risk in risks)
    risk_score = compute_risk_score(counts["high"], counts["medium"], counts["low"])
    risk_level = overall_risk_level(counts["high"], counts["medium"])
    type_counts = Counter(risk.category for risk in risks)
    colors = ["cyan", "blue", "purple", "green", "amber", "red"]
    types = [
        {"name": name, "count": count, "color": colors[idx % len(colors)]}
        for idx, (name, count) in enumerate(sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0])))
    ]
    verdicts = Counter(f.verdict.value for f in findings)
    usage = meta.get("usage", {})
    summary = (
        f"{SOURCE_PREFIX}（真实 Agent · {meta.get('model', 'unknown')}）："
        f"10 条规则中 ok {verdicts.get('ok', 0)}、violated {verdicts.get('violated', 0)}、"
        f"missing {verdicts.get('missing', 0)}、needs_human {verdicts.get('needs_human', 0)}；"
        f"识别 {len(risks)} 项风险/待复核条款（高风险 {counts['high']} 项、中风险 {counts['medium']} 项、低风险 {counts['low']} 项）。"
        f"模型请求 {usage.get('model_requests', 0)} 次。"
    )
    outcome = ReviewOutcome(
        contract_id=None,
        playbook_id=meta.get("playbookId") or playbook.id,
        playbook_sha256=meta.get("playbookSha256") or playbook.sha256(),
        findings=findings,
        risks=risks,
        suggestions=base.suggestions,
        risk_score=risk_score,
        risk_level=risk_level,
        counts={"high": counts["high"], "medium": counts["medium"], "low": counts["low"]},
        types=types,
        elapsed_ms=int(meta.get("elapsedMs") or 0),
    )
    return outcome, {"summary_override": summary, "source": f"{SOURCE_PREFIX} · Agent"}


def _outcome_deterministic(parsed: Any, playbook: Any) -> tuple[ReviewOutcome, dict[str, Any]]:
    outcome = review_contract(parsed, playbook)
    summary = (
        f"{SOURCE_PREFIX}（确定性引擎）：执行 10 条审查规则，"
        f"识别 {len(outcome.risks)} 项风险条款（高风险 {outcome.counts['high']} 项、中风险 {outcome.counts['medium']} 项、低风险 {outcome.counts['low']} 项）。"
    )
    return outcome, {"summary_override": summary, "source": f"{SOURCE_PREFIX} · 确定性"}


def _clear_imported(store: Store) -> None:
    with store.connect() as conn:
        old_ids = [r["id"] for r in conn.execute("SELECT id FROM contracts WHERE source LIKE ?", (f"{SOURCE_PREFIX}%",)).fetchall()]
        if not old_ids:
            return
        placeholders = ",".join("?" for _ in old_ids)
        for table in ("risks", "suggestions", "tasks", "reports"):
            conn.execute(f"DELETE FROM {table} WHERE contract_id IN ({placeholders})", old_ids)
        conn.execute(f"DELETE FROM contracts WHERE id IN ({placeholders})", old_ids)
        for contract_id in old_ids:
            conn.execute("DELETE FROM notifications WHERE link = ?", (f"/tasks/{contract_id}",))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--external-dir", default="data/external/samr-more")
    parser.add_argument("--agent-runs-dir", default="runs/agent-more-20261222")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    external_dir = Path(args.external_dir)
    if not external_dir.is_absolute():
        external_dir = ROOT / external_dir
    agent_runs_dir = Path(args.agent_runs_dir)
    if not agent_runs_dir.is_absolute():
        agent_runs_dir = ROOT / agent_runs_dir

    manifest = json.loads((external_dir / "manifest.json").read_text(encoding="utf-8"))
    title_by_file = {item["file"]: item["title"] for item in manifest["files"]}
    agent_stems = {
        path.name
        for path in agent_runs_dir.iterdir()
        if path.is_dir() and (path / "findings.json").exists() and (path / "run_meta.json").exists()
    }
    docx_files = sorted(external_dir.glob("*.docx"))
    print(f"files={len(docx_files)} agent_runs={len(agent_stems)}")

    store = Store(data_dir)
    playbook = load_playbook()
    _clear_imported(store)
    imported: list[dict[str, Any]] = []
    for path in docx_files:
        stem = path.stem
        filename = f"{title_by_file.get(path.name, stem)}.docx"
        parsed = parse_contract_file(path, engine="builtin")
        if not parsed.check_coverage()[0]:
            raise RuntimeError(f"coverage invariant failed for {path.name}")
        if stem in agent_stems:
            outcome, extra = _outcome_from_agent(parsed, agent_runs_dir / stem, playbook)
        else:
            outcome, extra = _outcome_deterministic(parsed, playbook)
        title = title_by_file.get(path.name, stem)
        display_type = _display_type(title)
        metadata = extract_contract_metadata(
            parsed.canonical_text,
            filename=filename,
            title_hint=title,
            type_hint=display_type,
        )
        metadata["clauseCount"] = len(parsed.leaf_clauses())
        saved = store.uploads_dir / f"samr-more-{stem}.docx"
        shutil.copyfile(path, saved)
        detail = store.create_review_contract(
            outcome=outcome,
            metadata=metadata,
            raw_text=parsed.canonical_text,
            filename=filename,
            file_path=str(saved),
            source=extra["source"],
            playbook=playbook,
            summary_override=extra["summary_override"],
            notify=False,
        )
        imported.append(
            {
                "id": detail["id"],
                "code": detail["code"],
                "title": detail["title"],
                "type": detail["type"],
                "source": detail["meta"]["source"],
                "riskLevel": detail["riskLevel"],
                "riskScore": detail["riskScore"],
                "riskSummary": detail["riskSummary"],
                "needsHuman": sum(1 for r in detail["risks"] if r["verdict"] == "needs_human"),
            }
        )
        print(
            f"[ok] {detail['code']} {detail['title']} | {detail['meta']['source']} | "
            f"risks={detail['riskSummary']['total']} needs_human={imported[-1]['needsHuman']}"
        )

    print(f"imported={len(imported)}")
    summary_path = external_dir / "workbench-import.json"
    summary_path.write_text(json.dumps({"imported": imported}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"summary: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
