#!/usr/bin/env python
"""Summarize an external Agent batch and compare it with deterministic findings.

Reads ``<out-root>/batch_summary.json`` + each run's ``run_meta.json`` /
``findings.json``, plus an optional deterministic preflight JSON, and emits a
JSON/Markdown summary. Intended for local external-data reports (data/ and
runs/ are gitignored).

Example:
    python scripts/analyze_agent_batch.py \
        --out-root runs/agent-more-20261222 \
        --deterministic data/external/samr-more/deterministic-preflight.json \
        --json-out data/external/samr-more/agent-results-summary.json
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def summarize(out_root: Path, deterministic_path: Path | None) -> dict[str, Any]:
    summary = _load_json(out_root / "batch_summary.json")
    det_by_stem: dict[str, dict[str, Any]] = {}
    if deterministic_path and deterministic_path.exists():
        for row in _load_json(deterministic_path):
            if row.get("ok"):
                det_by_stem[Path(row["file"]).stem] = row

    contracts: list[dict[str, Any]] = []
    total_usage = Counter()
    total_verdicts = Counter()
    total_disagreements = 0
    total_unverified = 0
    for entry in summary.get("results", []):
        stem = Path(entry["file"]).stem
        run_dir = out_root / stem
        meta_path = run_dir / "run_meta.json"
        findings_path = run_dir / "findings.json"
        if not meta_path.exists() or not findings_path.exists():
            contracts.append(
                {
                    "file": entry["file"],
                    "status": entry.get("status"),
                    "exitCode": entry.get("exitCode"),
                    "error": (entry.get("stderr") or "")[:500],
                }
            )
            continue
        meta = _load_json(meta_path)
        findings = _load_json(findings_path).get("findings", [])
        usage = meta.get("usage", {})
        det = det_by_stem.get(stem)
        det_verdicts = {rule: info["verdict"] for rule, info in (det or {}).get("findings", {}).items()}
        verdicts = {f["ruleId"]: f["verdict"] for f in findings}
        disagreements = []
        if det_verdicts:
            for rule in sorted(set(det_verdicts) | set(verdicts)):
                dv, av = det_verdicts.get(rule), verdicts.get(rule)
                if dv != av:
                    f = next((x for x in findings if x["ruleId"] == rule), None)
                    disagreements.append(
                        {
                            "ruleId": rule,
                            "deterministic": dv,
                            "agent": av,
                            "agentClaim": (f or {}).get("claim"),
                            "deterministicClaim": ((det or {}).get("findings", {}).get(rule) or {}).get("claim"),
                            "agentQuotes": [e.get("normalizedQuote", "") for e in ((f or {}).get("evidence") or [])],
                            "deterministicQuote": ((det or {}).get("findings", {}).get(rule) or {}).get("quote", ""),
                        }
                    )
        total_disagreements += len(disagreements)

        # Independent quote check against canonical text saved in clause_tree.json / docling.json.
        canonical = ""
        for name in ("docling.json", "clause_tree.json"):
            path = run_dir / name
            if path.exists():
                payload = _load_json(path)
                canonical = payload.get("canonicalText") or payload.get("canonical_text") or ""
                if canonical:
                    break
        canonical_squashed = _squash(canonical)
        unverified = 0
        for finding in findings:
            refs = list(finding.get("evidence") or [])
            neg = finding.get("negativeEvidence")
            if neg:
                refs.extend(neg.get("evidence") or [])
            for ref in refs:
                quote = ref.get("normalizedQuote") or ""
                if quote and _squash(quote) not in canonical_squashed:
                    unverified += 1
        total_unverified += unverified

        closed_by = Counter(r.get("closedBy") for r in usage.get("by_rule", []))
        model_errors = int(usage.get("model_error_rules", 0) or 0)
        vcounts = Counter(f["verdict"] for f in findings)
        total_verdicts.update(vcounts)
        usage_fields = {
            "model_requests": int(usage.get("model_requests", 0) or 0),
            "tool_attempts": int(usage.get("tool_attempts", 0) or 0),
            "tool_successes": int(usage.get("tool_successes", 0) or 0),
            "model_retry_feedbacks": int(usage.get("model_retry_feedbacks", 0) or 0),
            "provider_retries": int(usage.get("provider_retries", 0) or 0),
            "input_tokens": int(usage.get("input_tokens", 0) or 0),
            "output_tokens": int(usage.get("output_tokens", 0) or 0),
        }
        total_usage.update(usage_fields)
        contracts.append(
            {
                "file": entry["file"],
                "stem": stem,
                "status": entry.get("status"),
                "exitCode": meta.get("exitCode"),
                "incomplete": meta.get("incomplete"),
                "model": meta.get("model"),
                "parser": meta.get("parser"),
                "elapsedMs": meta.get("elapsedMs"),
                "ruleCount": meta.get("ruleCount"),
                "findingCount": meta.get("findingCount"),
                "verdicts": dict(vcounts),
                "closedBy": dict(closed_by),
                "modelErrorRules": model_errors,
                "usage": usage_fields,
                "unverifiedQuotes": unverified,
                "deterministicRiskScore": (det or {}).get("riskScore"),
                "deterministicRiskLevel": (det or {}).get("riskLevel"),
                "deterministicVerdicts": det_verdicts or None,
                "agreement": (10 - len(disagreements)) if det_verdicts else None,
                "disagreements": disagreements,
            }
        )

    valid = [c for c in contracts if "verdicts" in c]
    totals = {
        "contracts": len(contracts),
        "completed": len(valid),
        "failed": sum(1 for c in contracts if c.get("exitCode") not in (0, None)),
        "allRulesClosed": sum(1 for c in valid if c.get("findingCount") == c.get("ruleCount") == 10),
        "totalModelRequests": total_usage["model_requests"],
        "totalToolAttempts": total_usage["tool_attempts"],
        "totalToolSuccesses": total_usage["tool_successes"],
        "totalRetryFeedbacks": total_usage["model_retry_feedbacks"],
        "totalInputTokens": total_usage["input_tokens"],
        "totalOutputTokens": total_usage["output_tokens"],
        "verdicts": dict(total_verdicts),
        "comparedContracts": sum(1 for c in valid if c.get("agreement") is not None),
        "agreements": sum(c.get("agreement", 0) or 0 for c in valid),
        "disagreements": total_disagreements,
        "unverifiedQuotes": total_unverified,
    }
    totals["agreementRate"] = (
        round(totals["agreements"] / (totals["comparedContracts"] * 10), 4)
        if totals["comparedContracts"]
        else None
    )
    return {"totals": totals, "contracts": contracts}


def to_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "| 合同 | 条款 | Agent verdict (ok/violated/missing/needs_human) | 与确定性一致 | 请求 | 工具尝试 | tokens in/out | 耗时(s) | 未核验引文 |",
        "| --- | ---: | --- | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for c in summary["contracts"]:
        if "verdicts" not in c:
            lines.append(f"| `{c['file']}` | — | 失败/缺失 | — | — | — | — | — | — |")
            continue
        v = c["verdicts"]
        leaves = (c.get("parser") or {}).get("leafCount")
        agreement = f"{c['agreement']}/10" if c.get("agreement") is not None else "—"
        u = c["usage"]
        lines.append(
            f"| `{c['file']}` | {leaves if leaves is not None else '—'} | "
            f"{v.get('ok', 0)}/{v.get('violated', 0)}/{v.get('missing', 0)}/{v.get('needs_human', 0)} | "
            f"{agreement} | {u['model_requests']} | {u['tool_attempts']} | "
            f"{u['input_tokens']:,}/{u['output_tokens']:,} | {round((c.get('elapsedMs') or 0) / 1000, 1)} | "
            f"{c['unverifiedQuotes']} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-root", required=True)
    parser.add_argument("--deterministic", default="")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args()
    out_root = Path(args.out_root)
    if not out_root.is_absolute():
        out_root = ROOT / out_root
    det_path = Path(args.deterministic) if args.deterministic else None
    if det_path and not det_path.is_absolute():
        det_path = ROOT / det_path
    summary = summarize(out_root, det_path)
    if args.json_out:
        out = Path(args.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"wrote {out}")
    if args.markdown:
        print(to_markdown(summary))
        print()
    print(json.dumps(summary["totals"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
