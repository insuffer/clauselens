"""Offline regression tests for the P0-1D / P0-2D downgraded evidence artifacts."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import evaluate_p0_1d_defects  # noqa: E402

from clauselens.playbook import load_playbook  # noqa: E402


def test_embedded_defect_synthetic_contract_catches_all_in_scope_defects() -> None:
    contract = ROOT / "samples" / "p0-1d" / "embedded-defects-contract.txt"
    manifest = ROOT / "samples" / "p0-1d" / "embedded-defects-manifest.csv"
    result = evaluate_p0_1d_defects.evaluate(contract, manifest)
    assert result["passed"] is True
    assert result["summary"]["inScopeDefects"] == 10
    assert result["summary"]["inScopeDetected"] == 10
    assert result["summary"]["inScopeRecall"] == 1.0
    assert result["summary"]["quoteVerified"] == 10
    assert result["summary"]["outOfScopeDefects"] == 2
    by_id = {item["defectId"]: item for item in result["defects"]}
    assert by_id["D11"]["coveredByCurrentRules"] is False
    assert by_id["D12"]["coveredByCurrentRules"] is False
    assert all(item["actual"] == "violated" for item in result["defects"] if item["coveredByCurrentRules"])


def test_holdout_v1_freeze_metadata_and_blank_annotation_sheet_are_consistent() -> None:
    freeze = json.loads((ROOT / "evals" / "holdout-v1" / "freeze_manifest.json").read_text(encoding="utf-8"))
    assert freeze["holdoutVersion"] == "v1"
    assert freeze["specVersion"] == "p0-2d-spec-v0"
    assert freeze["annotationRows"] == 40
    assert [c["contractId"] for c in freeze["contracts"]] == ["H01", "H02", "H03", "H04"]
    assert all(len(c["sha256"]) == 64 for c in freeze["contracts"])
    assert freeze["embedded"]["contractId"] == "H05-EMBED"
    embedded_path = ROOT / freeze["embedded"]["relativePath"]
    assert hashlib.sha256(embedded_path.read_bytes()).hexdigest() == freeze["embedded"]["sha256"]

    sums = (ROOT / "evals" / "holdout-v1" / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(sums) == 5
    assert {line.split("  ", 1)[0] for line in sums} == {
        **{c["sha256"]: None for c in freeze["contracts"]},
        freeze["embedded"]["sha256"]: None,
    }.keys()

    with (ROOT / "evals" / "holdout-v1" / "annotations-holdout-v1.csv").open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 40
    assert {r["contract_id"] for r in rows} == {"H01", "H02", "H03", "H04"}
    assert {r["rule_id"] for r in rows} == {rule.id for rule in load_playbook().rules}
    for row in rows:
        assert row["spec_version"] == "p0-2d-spec-v0"
        assert row["pass1_verdict"] == ""
        assert row["pass2_verdict"] == ""
        assert row["adjudicated_verdict"] == ""
