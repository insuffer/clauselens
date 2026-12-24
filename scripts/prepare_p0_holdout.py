#!/usr/bin/env python
"""Prepare P0-2D holdout v1 freeze artifacts (metadata + blank annotation sheet).

This script does NOT run the review engine on the holdout contracts. It only
verifies public source hashes, parses clauses to confirm coverage, writes a
SHA256SUMS file and creates a blank (human-fillable) silver annotation sheet.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from clauselens.document import parse_contract_file  # noqa: E402
from clauselens.playbook import load_playbook  # noqa: E402
from clauselens.schemas import NumericBoundCheck  # noqa: E402

HOLDOUT_DIR = ROOT / "data" / "external" / "p0-holdout-v1"
OUT_DIR = ROOT / "evals" / "holdout-v1"
EMBEDDED_CONTRACT = ROOT / "samples" / "p0-1d" / "embedded-defects-contract.txt"
CONTRACTS: list[tuple[str, str]] = [
    ("H01", "shandong-fitness-service-2025.docx"),
    ("H02", "zhejiang-furniture-custom-2023.docx"),
    ("H03", "beijing-arts-training-2022.docx"),
    ("H04", "tianjin-exhibition-investment.docx"),
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rule_check_text(rule: Any) -> str:
    check = rule.check
    if check.type == "numeric_bound":
        assert isinstance(check, NumericBoundCheck)
        return f"数值边界：{check.field} {check.op} {check.value:g} {check.unit}"
    if check.type == "assertion":
        return f"语义断言：{check.statement}"
    if check.type == "prohibition":
        return f"禁止性排查：{check.statement}"
    return f"人工复核：{check.statement}"


def prepare(*, force: bool = False, date_label: str | None = None) -> dict[str, Any]:
    manifest_path = HOLDOUT_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_file = {item["file"]: item for item in manifest.get("files", [])}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    annotation_path = OUT_DIR / "annotations-holdout-v1.csv"
    if annotation_path.exists() and not force:
        raise FileExistsError(f"{annotation_path} already exists; pass --force only if you are sure you want to reset it")
    if not EMBEDDED_CONTRACT.exists():
        raise FileNotFoundError(EMBEDDED_CONTRACT)

    contracts: list[dict[str, Any]] = []
    for contract_id, filename in CONTRACTS:
        path = HOLDOUT_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"missing holdout contract: {path}; run scripts/fetch_p0_holdout_contracts.py first")
        info = by_file.get(filename)
        if not info:
            raise RuntimeError(f"{filename} missing from manifest.json")
        digest = _sha256(path)
        if digest != info["sha256"]:
            raise RuntimeError(f"sha256 mismatch for {filename}: {digest} != {info['sha256']}")
        parsed = parse_contract_file(path, engine="builtin")
        ok, issues = parsed.check_coverage()
        if not ok:
            raise RuntimeError(f"coverage invariant failed for {filename}: {issues}")
        contracts.append(
            {
                "contractId": contract_id,
                "file": filename,
                "title": info["title"],
                "sourceUrl": info["source_url"],
                "bytes": path.stat().st_size,
                "sha256": digest,
                "pages": parsed.page_count,
                "leafClauses": len(parsed.leaf_clauses()),
                "chars": len(parsed.canonical_text),
            }
        )

    embedded_sha = _sha256(EMBEDDED_CONTRACT)
    embedded_parsed = parse_contract_file(EMBEDDED_CONTRACT, engine="builtin")
    embedded_info = {
        "contractId": "H05-EMBED",
        "relativePath": EMBEDDED_CONTRACT.relative_to(ROOT).as_posix(),
        "title": "P0-1D 合成埋点缺陷合同（单独分组报告）",
        "sha256": embedded_sha,
        "pages": embedded_parsed.page_count,
        "leafClauses": len(embedded_parsed.leaf_clauses()),
        "chars": len(embedded_parsed.canonical_text),
        "group": "embedded_defects",
    }

    playbook = load_playbook()
    columns = [
        "contract_id",
        "contract_file",
        "contract_title",
        "rule_id",
        "rule_title",
        "rule_risk",
        "rule_check_summary",
        "pass1_verdict",
        "pass1_quote",
        "pass1_note",
        "pass1_date",
        "pass2_verdict",
        "pass2_quote",
        "pass2_note",
        "pass2_date",
        "model_verdict",
        "model_quote",
        "model_note",
        "adjudicated_verdict",
        "adjudication_reason",
        "spec_version",
    ]
    with annotation_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for item in contracts:
            for rule in playbook.rules:
                writer.writerow(
                    {
                        "contract_id": item["contractId"],
                        "contract_file": item["file"],
                        "contract_title": item["title"],
                        "rule_id": rule.id,
                        "rule_title": rule.title,
                        "rule_risk": rule.risk.value,
                        "rule_check_summary": _rule_check_text(rule),
                        "spec_version": "p0-2d-spec-v0",
                    }
                )

    sums_lines: list[str] = []
    for item in contracts:
        sums_lines.append(f"{item['sha256']}  data/external/p0-holdout-v1/{item['file']}")
    sums_lines.append(f"{embedded_sha}  {embedded_info['relativePath']}")
    (OUT_DIR / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

    freeze_meta = {
        "holdoutVersion": "v1",
        "freezeDate": date_label or date.today().isoformat(),
        "specVersion": "p0-2d-spec-v0",
        "evidenceGrade": "替代证据 / silver set（单人两遍盲标 + 模型第二标注 + 本人裁决，非独立人工 gold）",
        "contracts": contracts,
        "embedded": embedded_info,
        "annotationRows": len(contracts) * len(playbook.rules),
        "sourceRepo": manifest.get("repo"),
        "sourceCommit": manifest.get("commit"),
    }
    (OUT_DIR / "freeze_manifest.json").write_text(json.dumps(freeze_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return freeze_meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="overwrite existing blank annotation sheet")
    parser.add_argument("--date", default=None, help="override freeze date (YYYY-MM-DD)")
    args = parser.parse_args()
    meta = prepare(force=args.force, date_label=args.date)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
