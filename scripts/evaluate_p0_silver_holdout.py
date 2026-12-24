#!/usr/bin/env python
"""Evaluate frozen P0-2D holdout v1 after the user finishes silver annotation.

Inputs:
* `evals/holdout-v1/annotations-holdout-v1.csv` (pass1/pass2/adjudicated columns filled)
* `data/external/p0-holdout-v1/*.docx` (raw contracts, gitignored)
* optional `data/external/p0-holdout-v1/model-annotation/model-second-labels.csv`

Discipline: refuse to run the review engine unless annotations are complete.
Use `--check-only` to inspect missing fields without running any review.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from clauselens.document import parse_contract_file  # noqa: E402
from clauselens.engine.reviewer import review_contract  # noqa: E402
from clauselens.playbook import load_playbook  # noqa: E402

VALID_VERDICTS = {"ok", "violated", "missing", "needs_human"}
RISK_VERDICTS = {"violated", "missing"}


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _load_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _missing_fields(rows: list[dict[str, str]]) -> dict[str, int]:
    required = [
        "pass1_verdict",
        "pass1_date",
        "pass2_verdict",
        "pass2_date",
        "adjudicated_verdict",
        "adjudication_reason",
    ]
    missing = {key: sum(1 for row in rows if not (row.get(key) or "").strip()) for key in required}
    invalid = {
        "invalid_pass1": sum(1 for r in rows if (r.get("pass1_verdict") or "").strip() and (r.get("pass1_verdict") or "").strip() not in VALID_VERDICTS),
        "invalid_pass2": sum(1 for r in rows if (r.get("pass2_verdict") or "").strip() and (r.get("pass2_verdict") or "").strip() not in VALID_VERDICTS),
        "invalid_adjudicated": sum(1 for r in rows if (r.get("adjudicated_verdict") or "").strip() and (r.get("adjudicated_verdict") or "").strip() not in VALID_VERDICTS),
    }
    return {**missing, **invalid}


def _agreement(rows: list[dict[str, str]], col_a: str, col_b: str) -> dict[str, Any]:
    pairs = [
        ((r.get(col_a) or "").strip(), (r.get(col_b) or "").strip())
        for r in rows
        if (r.get(col_a) or "").strip() and (r.get(col_b) or "").strip()
    ]
    if not pairs:
        return {"n": 0, "agree": 0, "rate": None}
    agree = sum(1 for a, b in pairs if a == b)
    return {"n": len(pairs), "agree": agree, "rate": round(agree / len(pairs), 4)}


def evaluate(annotations_path: Path, holdout_dir: Path, model_labels_path: Path | None, *, mode: str) -> dict[str, Any]:
    rows = _load_rows(annotations_path)
    missing = _missing_fields(rows)
    if any(v > 0 for v in missing.values()):
        raise RuntimeError(f"annotations incomplete: {missing}; run --check-only for details")
    if len(rows) != 40:
        raise RuntimeError(f"expected 40 holdout rows (4 contracts x 10 rules), got {len(rows)}")

    model_by_key: dict[tuple[str, str], dict[str, str]] = {}
    if model_labels_path and model_labels_path.exists():
        for row in _load_rows(model_labels_path):
            model_by_key[(row["contract_id"], row["rule_id"])] = row
    for row in rows:
        if not (row.get("model_verdict") or "").strip():
            model_row = model_by_key.get((row["contract_id"], row["rule_id"]))
            if model_row:
                row["model_verdict"] = model_row.get("verdict", "")
                row["model_quote"] = model_row.get("quote", "")
                row["model_note"] = model_row.get("note", "")

    playbook = load_playbook()
    rule_by_id = {rule.id: rule for rule in playbook.rules}
    by_contract: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_contract.setdefault(row["contract_id"], []).append(row)

    contract_results: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    quote_checked_total = 0
    quote_ok_total = 0
    for contract_id, contract_rows in sorted(by_contract.items()):
        filename = contract_rows[0]["contract_file"]
        path = holdout_dir / filename
        parsed = parse_contract_file(path, engine="builtin")
        coverage_ok, issues = parsed.check_coverage()
        if not coverage_ok:
            raise RuntimeError(f"coverage invariant failed for {contract_id}: {issues}")
        outcome = review_contract(parsed, playbook)
        findings = {f.rule_id: f for f in outcome.findings}
        canonical_sq = _squash(parsed.canonical_text)
        items: list[dict[str, Any]] = []
        for row in contract_rows:
            rule_id = row["rule_id"]
            rule = rule_by_id[rule_id]
            expected = (row["adjudicated_verdict"] or "").strip()
            finding = findings.get(rule_id)
            system = finding.verdict.value if finding else "missing_finding"
            exact = system == expected
            expected_risk = expected in RISK_VERDICTS
            system_risk = system in RISK_VERDICTS
            high_risk_miss = bool(rule.risk.value == "high" and expected_risk and not system_risk)
            quote_checks: list[bool] = []
            if finding and system in RISK_VERDICTS:
                for evidence in finding.evidence:
                    quote_checks.append(_squash(evidence.normalized_quote) in canonical_sq)
            if quote_checks:
                quote_checked_total += len(quote_checks)
                quote_ok_total += sum(1 for ok in quote_checks if ok)
            item = {
                "contractId": contract_id,
                "ruleId": rule_id,
                "ruleRisk": rule.risk.value,
                "expectedSilver": expected,
                "systemVerdict": system,
                "exactMatch": exact,
                "expectedRisk": expected_risk,
                "systemRisk": system_risk,
                "highRiskMiss": high_risk_miss,
                "systemQuoteCount": len(quote_checks),
                "systemQuotesVerified": sum(1 for ok in quote_checks if ok),
                "pass1": (row.get("pass1_verdict") or "").strip(),
                "pass2": (row.get("pass2_verdict") or "").strip(),
                "model": (row.get("model_verdict") or "").strip(),
            }
            items.append(item)
            all_items.append(item)
        n = len(items)
        expected_risk_items = [i for i in items if i["expectedRisk"]]
        system_risk_items = [i for i in items if i["systemRisk"]]
        tp_exact = sum(1 for i in items if i["exactMatch"])
        risk_tp = sum(1 for i in expected_risk_items if i["systemRisk"])
        risk_fp = sum(1 for i in system_risk_items if not i["expectedRisk"])
        risk_fn = sum(1 for i in expected_risk_items if not i["systemRisk"])
        contract_results.append(
            {
                "contractId": contract_id,
                "file": filename,
                "n": n,
                "exactMatches": tp_exact,
                "exactMatchRate": round(tp_exact / n, 4) if n else None,
                "silverRiskItems": len(expected_risk_items),
                "systemRiskItems": len(system_risk_items),
                "riskTP": risk_tp,
                "riskFP": risk_fp,
                "riskFN": risk_fn,
                "riskPrecision": round(risk_tp / (risk_tp + risk_fp), 4) if (risk_tp + risk_fp) else None,
                "riskRecall": round(risk_tp / len(expected_risk_items), 4) if expected_risk_items else None,
                "highRiskMisses": sum(1 for i in items if i["highRiskMiss"]),
                "systemQuotesVerified": sum(i["systemQuotesVerified"] for i in items),
                "systemQuotesChecked": sum(i["systemQuoteCount"] for i in items),
                "engineElapsedMs": outcome.elapsed_ms,
            }
        )

    n_total = len(all_items)
    expected_risk_all = [i for i in all_items if i["expectedRisk"]]
    system_risk_all = [i for i in all_items if i["systemRisk"]]
    tp = sum(1 for i in expected_risk_all if i["systemRisk"])
    fp = sum(1 for i in system_risk_all if not i["expectedRisk"])
    fn = sum(1 for i in expected_risk_all if not i["systemRisk"])
    exact_total = sum(1 for i in all_items if i["exactMatch"])
    silver_self = _agreement(rows, "pass1_verdict", "pass2_verdict")
    p1_model = _agreement(rows, "pass1_verdict", "model_verdict")
    p2_model = _agreement(rows, "pass2_verdict", "model_verdict")
    adjudicated_vs_p1 = _agreement(rows, "pass1_verdict", "adjudicated_verdict")
    adjudicated_vs_p2 = _agreement(rows, "pass2_verdict", "adjudicated_verdict")
    adjudicated_vs_model = _agreement(rows, "model_verdict", "adjudicated_verdict")

    return {
        "generatedAt": datetime.now().replace(microsecond=0).isoformat(),
        "mode": mode,
        "holdoutVersion": "v1",
        "evidenceGrade": "替代证据 / silver set（单人两遍盲标 + 模型第二标注 + 本人裁决；非独立人工 gold）",
        "scope": "4 份公开示范文本 × 现有 10 条规则 = 40 项；合成埋点合同单独分组不计入本表",
        "sample": {"contracts": len(by_contract), "items": n_total},
        "annotationAgreement": {
            "pass1_vs_pass2": silver_self,
            "pass1_vs_model": p1_model,
            "pass2_vs_model": p2_model,
            "adjudicated_vs_pass1": adjudicated_vs_p1,
            "adjudicated_vs_pass2": adjudicated_vs_p2,
            "adjudicated_vs_model": adjudicated_vs_model,
            "note": "Small n; report raw agreement only. Silver set is not independent human gold.",
        },
        "systemVsSilver": {
            "n": n_total,
            "exactVerdictMatches": exact_total,
            "exactVerdictRate": round(exact_total / n_total, 4) if n_total else None,
            "riskPrecision": round(tp / (tp + fp), 4) if (tp + fp) else None,
            "riskRecall": round(tp / (tp + fn), 4) if (tp + fn) else None,
            "riskTP": tp,
            "riskFP": fp,
            "riskFN": fn,
            "highRiskMisses": sum(1 for i in all_items if i["highRiskMiss"]),
            "systemQuoteVerbatim": f"{quote_ok_total}/{quote_checked_total}",
            "systemQuoteVerbatimRate": round(quote_ok_total / quote_checked_total, 4) if quote_checked_total else None,
            "confusion": {f"{e}->{s}": c for (e, s), c in sorted(Counter((i["expectedSilver"], i["systemVerdict"]) for i in all_items).items())},
            "note": "risk = verdict in {violated, missing}; exactVerdict compares all four verdicts. Metrics describe current 10 rules on public templates, not legal accuracy.",
        },
        "contracts": contract_results,
        "limitations": [
            "公开示范文本是干净模板，不是已签署真实合同；不能外推真实合同分布。",
            "silver set 由单人两遍 + 模型第二标注 + 本人裁决组成，不是独立人工 gold。",
            "sample n=40 项，仅作冒烟与方向判断，不报告统计显著性/置信区间。",
            "只覆盖项目当前 10 条规则；主体资格、附件一致性、不可抗力等范围外缺陷不在本表。",
        ],
        "items": all_items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", default="evals/holdout-v1/annotations-holdout-v1.csv")
    parser.add_argument("--holdout-dir", default="data/external/p0-holdout-v1")
    parser.add_argument("--model-labels", default="data/external/p0-holdout-v1/model-annotation/model-second-labels.csv")
    parser.add_argument("--mode", default="deterministic", choices=["deterministic"])
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    annotations_path = Path(args.annotations)
    if not annotations_path.is_absolute():
        annotations_path = ROOT / annotations_path
    holdout_dir = Path(args.holdout_dir)
    if not holdout_dir.is_absolute():
        holdout_dir = ROOT / holdout_dir
    model_labels = Path(args.model_labels)
    if not model_labels.is_absolute():
        model_labels = ROOT / model_labels
    rows = _load_rows(annotations_path)
    missing = _missing_fields(rows)
    if args.check_only or any(v > 0 for v in missing.values()):
        print(json.dumps({"rows": len(rows), "missingFields": missing, "complete": not any(v > 0 for v in missing.values())}, ensure_ascii=False, indent=2))
        return 0 if not any(v > 0 for v in missing.values()) else 2
    result = evaluate(annotations_path, holdout_dir, model_labels if model_labels.exists() else None, mode=args.mode)
    out = Path(args.out) if args.out else ROOT / "data" / "external" / "p0-holdout-v1" / f"silver-eval-{args.mode}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: result[k] for k in ("generatedAt", "mode", "holdoutVersion", "evidenceGrade", "scope", "sample", "annotationAgreement", "systemVsSilver", "contracts", "limitations")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
