#!/usr/bin/env python
"""Run the P0-1D synthetic embedded-defect test with the deterministic engine.

The synthetic contract and its manifest live under ``samples/p0-1d/``. The
expected verdicts in the manifest are hand-crafted test expectations for that
synthetic text, not a claim about real-contract accuracy.

Usage:
    python scripts/evaluate_p0_1d_defects.py --out data/external/p0-1d-defect-results.json
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from clauselens.document import parse_contract_file  # noqa: E402
from clauselens.engine.reviewer import review_contract  # noqa: E402
from clauselens.playbook import load_playbook  # noqa: E402


def evaluate(contract_path: Path, manifest_path: Path) -> dict[str, Any]:
    parsed = parse_contract_file(contract_path, engine="builtin")
    coverage_ok, coverage_issues = parsed.check_coverage()
    if not coverage_ok:
        raise RuntimeError(f"coverage invariant failed: {coverage_issues}")
    playbook = load_playbook()
    outcome = review_contract(parsed, playbook)
    findings = {finding.rule_id: finding for finding in outcome.findings}

    rows: list[dict[str, Any]] = []
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for item in csv.DictReader(handle):
            defect_id = (item.get("缺陷编号") or "").strip()
            rule_id = (item.get("规则ID") or "").strip()
            expected = (item.get("预期结论") or "").strip()
            covered = (item.get("是否现有规则覆盖") or "").strip() == "是"
            clause_text = (item.get("原文片段") or "").strip()
            if covered:
                finding = findings.get(rule_id)
                actual = finding.verdict.value if finding else "missing_finding"
                detected = actual == expected
                quote_verified = False
                quote_text = ""
                if finding and finding.evidence:
                    quote_text = finding.evidence[0].normalized_quote
                    quote_verified = bool(quote_text) and quote_text in parsed.canonical_text
                evidence_ok = bool(finding and finding.evidence) if expected in {"ok", "violated"} else True
                local_ok = (not clause_text) or any(
                    clause_text[:16] in clause.text for clause in parsed.leaf_clauses()
                )
                rows.append(
                    {
                        "defectId": defect_id,
                        "category": (item.get("类别") or "").strip(),
                        "ruleId": rule_id,
                        "coveredByCurrentRules": True,
                        "expected": expected,
                        "actual": actual,
                        "detected": detected,
                        "evidencePresent": evidence_ok,
                        "quoteVerified": quote_verified,
                        "quoteText": quote_text,
                        "manifestTextLocated": local_ok,
                    }
                )
            else:
                # Out-of-scope defects are intentionally not asserted to match a rule.
                rule_verdicts = {rid: f.verdict.value for rid, f in findings.items()}
                rows.append(
                    {
                        "defectId": defect_id,
                        "category": (item.get("类别") or "").strip(),
                        "ruleId": "",
                        "coveredByCurrentRules": False,
                        "expected": (item.get("预期结论") or "not_covered").strip(),
                        "actual": "not_covered_by_current_10_rules",
                        "detected": False,
                        "evidencePresent": None,
                        "quoteVerified": None,
                        "quoteText": "",
                        "manifestTextLocated": any(
                            clause_text[:16] in clause.text for clause in parsed.leaf_clauses()
                        )
                        if clause_text
                        else None,
                        "note": "Out-of-scope structural defect; listed to expose rule-coverage boundary, excluded from in-scope recall.",
                        "allRuleVerdicts": rule_verdicts,
                    }
                )

    in_scope = [r for r in rows if r["coveredByCurrentRules"]]
    detected_in_scope = [r for r in in_scope if r["detected"]]
    quote_checked = [r for r in in_scope if r["quoteVerified"] is not None]
    quote_ok = [r for r in quote_checked if r["quoteVerified"]]
    passed = len(detected_in_scope) == len(in_scope) and all(r["evidencePresent"] for r in in_scope)
    return {
        "contract": str(contract_path.relative_to(ROOT)),
        "manifest": str(manifest_path.relative_to(ROOT)),
        "contractSha256": parsed.sha256,
        "parser": "builtin",
        "leafClauses": len(parsed.leaf_clauses()),
        "ruleCount": len(outcome.findings),
        "passed": passed,
        "summary": {
            "inScopeDefects": len(in_scope),
            "inScopeDetected": len(detected_in_scope),
            "inScopeRecall": round(len(detected_in_scope) / len(in_scope), 4) if in_scope else None,
            "quoteVerified": len(quote_ok),
            "quoteChecked": len(quote_checked),
            "outOfScopeDefects": len(rows) - len(in_scope),
        },
        "defects": rows,
        "findings": [
            {
                "ruleId": f.rule_id,
                "verdict": f.verdict.value,
                "claim": f.claim,
                "quotes": [e.normalized_quote for e in f.evidence],
            }
            for f in outcome.findings
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", default="samples/p0-1d/embedded-defects-contract.txt")
    parser.add_argument("--manifest", default="samples/p0-1d/embedded-defects-manifest.csv")
    parser.add_argument("--out", default="data/external/p0-1d-defect-results.json")
    args = parser.parse_args()
    contract_path = Path(args.contract)
    if not contract_path.is_absolute():
        contract_path = ROOT / contract_path
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = ROOT / manifest_path
    result = evaluate(contract_path, manifest_path)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in result["defects"]:
        status = "DETECTED" if item["detected"] else ("OUT_OF_SCOPE" if not item["coveredByCurrentRules"] else "MISSED")
        print(f"{item['defectId']:>3} {status:<12} rule={item['ruleId'] or '-':<26} expected={item['expected']:<12} actual={item['actual']}")
    print(json.dumps(result["summary"], ensure_ascii=False))
    print(f"passed={result['passed']} out={out_path}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
