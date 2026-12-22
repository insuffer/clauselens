"""M4 evaluation: Pydantic Evals dataset, domain evaluators, metrics and CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from clauselens.document import parse_contract_file
from clauselens.engine.reviewer import review_contract
from clauselens.evaluation import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    EvalDataError,
    EvalInputs,
    EvalOutput,
    GoldExclusion,
    GoldLabels,
    RuleOutcome,
    build_eval_output,
    build_pydantic_dataset,
    build_run_records,
    compute_metrics,
    enforce_gold_against_playbook,
    load_eval_data,
    run_evaluation,
    run_evaluation_sync,
)
from clauselens.playbook import load_playbook

ROOT = Path(__file__).resolve().parents[1]
EVALS_DIR = ROOT / "evals"
SAMPLE = ROOT / "samples" / "software-development-service.txt"


def _case(
    *,
    case_id: str,
    name: str,
    gold: GoldLabels,
    output: EvalOutput | None,
    source_type: str = "synthetic",
) -> SimpleNamespace:
    metadata = {"caseId": case_id, "sourceType": source_type, "split": "dev"}
    inputs = EvalInputs(case_id=case_id, contract_path="x.txt", source_type=source_type)
    return SimpleNamespace(
        name=name,
        source_case_name=None,
        metadata=metadata,
        inputs=inputs,
        expected_output=gold,
        output=output,
        scores={},
        assertions={},
        labels={},
        metrics={},
        evaluator_failures=[],
    )


def _output(case_id: str, outcomes: list[RuleOutcome], *, source: str = "synthetic") -> EvalOutput:
    counts = {"items": len(outcomes)}
    verdicts = {o.rule_id: o.verdict for o in outcomes}
    self_check = EvalOutput(
        case_id=case_id,
        engine_mode="deterministic",
        rule_count=len(outcomes),
        findings_count=len(outcomes),
        verdicts=verdicts,
        outcomes=outcomes,
        unverified_evidence_count=sum(o.unverified_evidence_count for o in outcomes),
        missing_finding_rule_ids=[o.rule_id for o in outcomes if o.verdict is None],
        schema_invalid_rule_ids=[],
        negative_coverage_failures=[
            o.rule_id for o in outcomes if o.negative_required and not o.negative_complete
        ],
    )
    # Keep the contract-invariant counts internally consistent with the crafted outcomes.
    if any(not o.schema_valid for o in outcomes):
        self_check.schema_invalid_rule_ids = [o.rule_id for o in outcomes if not o.schema_valid]
    self_check.missing_finding_rule_ids = [o.rule_id for o in outcomes if o.verdict is None]
    if source == "real":
        self_check.usage = {"model_requests": 0}
    return self_check


# ---------------------------------------------------------------------------
# Dataset loading & gold validation
# ---------------------------------------------------------------------------


def test_dev_dataset_has_three_labeled_contracts() -> None:
    data = load_eval_data(EVALS_DIR, split="dev")
    assert [case.case_id for case in data.cases] == [
        "synthetic-saas-subscription",
        "synthetic-software-development",
        "synthetic-vendor-purchase",
    ]
    rule_ids = {rule.id for rule in data.playbook.rules}
    assert len(rule_ids) == 10
    for case in data.cases:
        assert case.contract_file.is_file()
        assert case.gold.case_id == case.case_id
        assert set(case.gold.labels) == rule_ids
        assert case.metadata["sourceType"] == "synthetic"
        assert case.metadata["split"] == "dev"
        assert case.inputs.contract_path.startswith("samples/")
    # vendor ip-ownership is deliberately labeled ok and exposes the deterministic engine's over-detection
    vendor = next(c for c in data.cases if c.case_id == "synthetic-vendor-purchase")
    assert vendor.gold.labels["ip-ownership"] == "ok"
    assert vendor.gold.labels["payment-term-max-60d"] == "violated"

    dataset = build_pydantic_dataset(data, name="dev-check")
    assert len(dataset.cases) == 3
    assert dataset.name == "dev-check"
    assert len(dataset.evaluators) == 2
    assert len(dataset.report_evaluators) == 1


def test_load_eval_data_case_filter_and_errors(tmp_path: Path) -> None:
    data = load_eval_data(EVALS_DIR, split="dev", cases=["synthetic-saas-subscription"])
    assert [case.case_id for case in data.cases] == ["synthetic-saas-subscription"]

    with pytest.raises(EvalDataError, match="--case"):
        load_eval_data(EVALS_DIR, split="dev", cases=["no-such-case"])
    with pytest.raises(EvalDataError, match="用例目录不存在"):
        load_eval_data(EVALS_DIR, split="holdout")

    # Missing gold file
    cases_dir = tmp_path / "cases" / "dev"
    gold_dir = tmp_path / "gold" / "dev"
    cases_dir.mkdir(parents=True)
    gold_dir.mkdir(parents=True)
    (cases_dir / "only.yaml").write_text(
        "case_id: only\nsplit: dev\nsource_type: synthetic\ncontract_path: contract.txt\n", encoding="utf-8"
    )
    (tmp_path / "contract.txt").write_text("合同正文", encoding="utf-8")
    with pytest.raises(EvalDataError, match="缺少 gold"):
        load_eval_data(tmp_path, split="dev")

    book = load_playbook()
    all_ids = [rule.id for rule in book.rules]
    labels = {rule_id: "ok" for rule_id in all_ids}

    # Unknown rule label
    bad_unknown = GoldLabels(case_id="x", labels={**labels, "no-such-rule": "ok"})
    with pytest.raises(ValueError, match="不存在的规则"):
        enforce_gold_against_playbook(bad_unknown, book)

    # Missing rule label
    missing = GoldLabels(case_id="x", labels={k: v for k, v in labels.items() if k != all_ids[0]})
    with pytest.raises(ValueError, match="缺少规则标注"):
        enforce_gold_against_playbook(missing, book)

    # Explicit exclusion is allowed and reported, but cannot overlap labels.
    excluded = GoldLabels(
        case_id="x",
        labels={k: v for k, v in labels.items() if k != all_ids[0]},
        exclusions=[GoldExclusion(rule_id=all_ids[0], reason="合成合同该条语义边界不清")],
    )
    enforce_gold_against_playbook(excluded, book)
    assert excluded.excluded_rule_ids == {all_ids[0]}
    overlap = GoldLabels(
        case_id="x",
        labels=labels,
        exclusions=[GoldExclusion(rule_id=all_ids[0], reason="重复")],
    )
    with pytest.raises(ValueError, match="同时标注并排除"):
        enforce_gold_against_playbook(overlap, book)


# ---------------------------------------------------------------------------
# Metric formulas & CI
# ---------------------------------------------------------------------------


def _scenario_runs() -> tuple[list[Any], list[str], dict[str, str]]:
    rule_order = ["r-high", "r-med", "r-low"]
    risks = {"r-high": "high", "r-med": "medium", "r-low": "low"}
    gold_a = GoldLabels(
        case_id="case-a",
        labels={"r-high": "violated", "r-med": "ok", "r-low": "missing"},
    )
    gold_b = GoldLabels(
        case_id="case-b",
        labels={"r-high": "ok", "r-med": "violated", "r-low": "ok"},
    )
    out_a = _output(
        "case-a",
        [
            RuleOutcome(rule_id="r-high", risk="high", verdict="violated", coverage_status="sufficient"),
            RuleOutcome(rule_id="r-med", risk="medium", verdict="violated", coverage_status="sufficient"),
            RuleOutcome(
                rule_id="r-low",
                risk="low",
                verdict="ok",
                coverage_status="partial",
                negative_required=True,
                negative_complete=False,
            ),
        ],
    )
    out_b = _output(
        "case-b",
        [
            RuleOutcome(rule_id="r-high", risk="high", verdict="ok", coverage_status="sufficient"),
            RuleOutcome(
                rule_id="r-med",
                risk="medium",
                verdict="needs_human",
                reason_code="budget_exhausted",
                coverage_status="unknown",
                negative_required=True,
                negative_complete=True,
            ),
            RuleOutcome(rule_id="r-low", risk="low", verdict="ok", coverage_status="sufficient"),
        ],
    )
    cases = [
        _case(case_id="case-a", name="case-a", gold=gold_a, output=out_a, source_type="synthetic"),
        _case(case_id="case-b", name="case-b", gold=gold_b, output=out_b, source_type="real"),
    ]
    return cases, rule_order, risks


def test_metric_formulas_micro_macro_abstention_and_splits() -> None:
    cases, rule_order, risks = _scenario_runs()
    runs = build_run_records(cases, rule_order, risks)
    metrics = compute_metrics(
        runs,
        rule_order=rule_order,
        rule_risks=risks,
        repeat=1,
        bootstrap_resamples=120,
        bootstrap_seed=7,
    )
    c = metrics["counts"]
    assert c["items"] == 6 and c["contracts"] == 2 and c["runs"] == 2
    assert c["goldPositives"] == 3 and c["goldNegatives"] == 3
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (1, 1, 2, 2)
    assert c["predictedPositives"] == 2 and c["exact"] == 3
    assert c["positiveTypeMatches"] == 1 and c["abstentions"] == 1
    assert (c["negativeRequired"], c["negativeFailures"]) == (2, 1)
    assert (c["coverageFailures"], c["coverageUnknown"], c["coveragePartial"]) == (2, 1, 1)
    assert c["invariantOkItems"] == 5
    assert (c["highRiskItems"], c["highRiskGoldPositives"], c["highRiskTp"]) == (2, 1, 1)

    micro = {key: value["value"] for key, value in metrics["micro"].items()}
    assert micro["detectionPrecision"] == 0.5
    assert micro["detectionRecall"] == pytest.approx(1 / 3, abs=1e-6)
    assert micro["detectionF1"] == 0.4
    assert micro["verdictAccuracy"] == 0.5
    assert micro["typeConsistencyRate"] == pytest.approx(1 / 3, abs=1e-6)
    assert micro["highRiskRecall"] == 1.0
    assert micro["negativeFalsePositiveRate"] == pytest.approx(1 / 3, abs=1e-6)
    assert micro["abstentionRate"] == pytest.approx(1 / 6, abs=1e-6)
    assert micro["coverageFailureRate"] == pytest.approx(2 / 6, abs=1e-6)
    assert micro["negativeCoverageFailureRate"] == 0.5
    assert micro["invariantPassRate"] == pytest.approx(5 / 6, abs=1e-6)
    assert metrics["micro"]["detectionRecall"]["numerator"] == 1
    assert metrics["micro"]["detectionRecall"]["denominator"] == 3

    # Wilson CI matches statsmodels proportion_confint for a binomial proportion.
    from statsmodels.stats.proportion import proportion_confint

    expected_wilson = proportion_confint(1, 2, alpha=0.05, method="wilson")
    assert metrics["micro"]["detectionPrecision"]["wilson95"] == pytest.approx(
        [round(float(expected_wilson[0]), 6), round(float(expected_wilson[1]), 6)], abs=1e-6
    )

    assert metrics["macro"]["detectionPrecision"] == {"value": 0.5, "rules": 2}
    assert metrics["macro"]["detectionRecall"] == {"value": pytest.approx(1 / 3, abs=1e-6), "rules": 3}
    assert metrics["macro"]["detectionF1"] == {"value": 0.5, "rules": 2}

    rows = {row["ruleId"]: row for row in metrics["perRule"]}
    assert rows["r-high"]["precision"] == 1.0 and rows["r-high"]["recall"] == 1.0
    assert rows["r-med"]["precision"] == 0.0 and rows["r-med"]["recall"] == 0.0
    assert rows["r-med"]["f1"] == 0.0 and rows["r-med"]["abstentionRate"] == 0.5
    assert rows["r-low"]["precision"] is None and rows["r-low"]["recall"] == 0.0 and rows["r-low"]["f1"] is None
    assert rows["r-low"]["negativeCoverageFailures"] == 1
    assert rows["r-med"]["coverageFailures"] == 1  # unknown -> failure

    assert set(metrics["bySourceType"]) == {"real", "synthetic"}
    assert metrics["bySourceType"]["real"]["counts"]["items"] == 3
    assert metrics["bySourceType"]["real"]["micro"]["abstentionRate"] == pytest.approx(1 / 3, abs=1e-6)
    assert metrics["bySourceType"]["synthetic"]["micro"]["detectionPrecision"] == 0.5
    assert metrics["failureReasons"] == {"budget_exhausted": 1}
    assert metrics["ci"]["clusterUnit"] == "contract" and metrics["ci"]["contracts"] == 2

    # Bootstrap is reproducible for the same seed and returns valid ordered bounds.
    runs2 = build_run_records(_scenario_runs()[0], rule_order, risks)
    metrics2 = compute_metrics(runs2, rule_order=rule_order, rule_risks=risks, repeat=1, bootstrap_resamples=120, bootstrap_seed=7)
    for key in ("detectionPrecision", "detectionRecall", "detectionF1", "verdictAccuracy"):
        ci1 = metrics["micro"][key]["clusterBootstrap95"]
        ci2 = metrics2["micro"][key]["clusterBootstrap95"]
        assert ci1 == ci2
        if ci1 is not None:
            assert ci1[0] <= ci1[1] and 0.0 <= ci1[0] <= 1.0 and 0.0 <= ci1[1] <= 1.0

    analyses = __import__("clauselens.evaluation.metrics", fromlist=["metrics_to_analyses"]).metrics_to_analyses(metrics)
    titles = {getattr(a, "title", None) for a in analyses}
    assert {"Micro metrics and 95% CIs", "Per-rule metrics", "Macro metrics", "Synthetic vs real split", "Failure reasons"} <= titles


def test_build_eval_output_independently_checks_evidence_and_negative_coverage() -> None:
    parsed = parse_contract_file(SAMPLE)
    playbook = load_playbook()
    outcome = review_contract(parsed, playbook)

    clean = build_eval_output(
        case_id="synthetic-software-development",
        engine_mode="deterministic",
        model=None,
        playbook=playbook,
        parsed=parsed,
        findings=outcome.findings,
        elapsed_ms=outcome.elapsed_ms,
    )
    assert clean.rule_count == clean.findings_count == len(clean.outcomes) == 10
    assert clean.evidence_invariants_ok is True
    assert clean.unverified_evidence_count == 0 and not clean.negative_coverage_failures
    assert sum(o.negative_required for o in clean.outcomes) == 2

    # Tamper one quote -> independent verifier must count it as unverified.
    tampered = [f.model_copy(deep=True) for f in outcome.findings]
    with_evidence = next(f for f in tampered if f.evidence)
    with_evidence.evidence[0] = with_evidence.evidence[0].model_copy(update={"normalized_quote": "被篡改的引文"})
    bad_quote = build_eval_output(
        case_id="synthetic-software-development",
        engine_mode="deterministic",
        model=None,
        playbook=playbook,
        parsed=parsed,
        findings=tampered,
    )
    assert bad_quote.unverified_evidence_count >= 1
    assert bad_quote.evidence_invariants_ok is False
    tampered_rule = with_evidence.rule_id
    assert any("quote_span_mismatch" in err for o in bad_quote.outcomes if o.rule_id == tampered_rule for err in o.validation_errors)

    # Drop a finding -> findings_count != rule_count and missing_finding_rule_ids populated.
    missing = build_eval_output(
        case_id="synthetic-software-development",
        engine_mode="deterministic",
        model=None,
        playbook=playbook,
        parsed=parsed,
        findings=outcome.findings[1:],
    )
    assert missing.findings_count == 9 and missing.rule_count == 10
    assert missing.missing_finding_rule_ids == [outcome.findings[0].rule_id]
    assert missing.evidence_invariants_ok is False

    # Empty negative evidence -> negative coverage failure.
    broken_negative = [f.model_copy(deep=True) for f in outcome.findings]
    neg_finding = next(f for f in broken_negative if f.negative_evidence is not None and f.verdict.value == "ok")
    neg_finding.negative_evidence = neg_finding.negative_evidence.model_copy(update={"excluded": []})
    bad_negative = build_eval_output(
        case_id="synthetic-software-development",
        engine_mode="deterministic",
        model=None,
        playbook=playbook,
        parsed=parsed,
        findings=broken_negative,
    )
    assert neg_finding.rule_id in bad_negative.negative_coverage_failures
    assert bad_negative.evidence_invariants_ok is False


# ---------------------------------------------------------------------------
# Pydantic Evals evaluators + report evaluator
# ---------------------------------------------------------------------------


def test_pydantic_evals_evaluators_emit_assertions_scores_and_report_analyses() -> None:
    from pydantic_evals import Case, Dataset
    from pydantic_evals.reporting import ScalarResult, TableResult

    from clauselens.evaluation import (
        ContractMetricsReportEvaluator,
        EvidenceInvariantEvaluator,
        VerdictEvaluator,
    )

    gold = GoldLabels(case_id="case-a", labels={"r-high": "violated", "r-med": "ok", "r-low": "missing"})
    good = _output(
        "case-a",
        [
            RuleOutcome(rule_id="r-low", risk="low", verdict="missing", coverage_status="sufficient", negative_required=True, negative_complete=True),
            RuleOutcome(rule_id="r-med", risk="medium", verdict="ok", coverage_status="sufficient"),
            RuleOutcome(rule_id="r-high", risk="high", verdict="violated", coverage_status="sufficient"),
        ],
    )
    inputs = EvalInputs(case_id="case-a", contract_path="x.txt")
    rule_order = ["r-high", "r-med", "r-low"]
    risks = {"r-high": "high", "r-med": "medium", "r-low": "low"}
    dataset = Dataset(
        name="evaluator-unit",
        cases=[Case(name="case-a", inputs=inputs, expected_output=gold, metadata={"caseId": "case-a", "sourceType": "synthetic"})],
        evaluators=[VerdictEvaluator(), EvidenceInvariantEvaluator()],
        report_evaluators=[ContractMetricsReportEvaluator(rule_order=rule_order, rule_risks=risks, bootstrap_resamples=40)],
    )
    report = dataset.evaluate_sync(lambda _inputs: good, progress=False)
    assert len(report.cases) == 1 and not report.failures and not report.report_evaluator_failures
    case = report.cases[0]
    assert not case.evaluator_failures
    # 3 per-rule verdict assertions + verdict_all_exact + 8 evidence assertions
    assert len(case.assertions) == 12
    assert all(result.value is True for result in case.assertions.values())
    assert case.scores["verdict_accuracy"].value == 1.0
    assert case.scores["detection_precision"].value == 1.0
    assert case.scores["detection_recall"].value == 1.0
    assert case.scores["unverified_evidence_count"].value == 0.0
    assert case.scores["rule_coverage_rate"].value == 1.0
    assert len(report.analyses) >= 10
    assert any(isinstance(a, ScalarResult) for a in report.analyses)
    table_titles = {a.title for a in report.analyses if isinstance(a, TableResult)}
    assert {"Micro metrics and 95% CIs", "Per-rule metrics", "Macro metrics", "Failure reasons"} <= table_titles

    # Negative case: wrong verdict + broken invariants yields false assertions and lower scores.
    bad = _output(
        "case-a",
        [
            RuleOutcome(rule_id="r-high", risk="high", verdict="ok", coverage_status="partial"),
            RuleOutcome(rule_id="r-med", risk="medium", verdict="violated", coverage_status="sufficient"),
            RuleOutcome(rule_id="r-low", risk="low", verdict="needs_human", reason_code="budget_exhausted", coverage_status="unknown", negative_required=True, negative_complete=False),
        ],
    )
    bad.unverified_evidence_count = 1
    bad.negative_coverage_failures = ["r-low"]
    report_bad = Dataset(
        name="evaluator-unit-bad",
        cases=[Case(name="case-a", inputs=inputs, expected_output=gold, metadata={"caseId": "case-a", "sourceType": "synthetic"})],
        evaluators=[VerdictEvaluator(), EvidenceInvariantEvaluator()],
        report_evaluators=[ContractMetricsReportEvaluator(rule_order=rule_order, rule_risks=risks, bootstrap_resamples=20)],
    ).evaluate_sync(lambda _inputs: bad, progress=False)
    case_bad = report_bad.cases[0]
    assert case_bad.assertions["evidence_invariants_ok"].value is False
    assert case_bad.assertions["findings_count_matches_rule_count"].value is True
    assert case_bad.assertions["zero_unverified_evidence"].value is False
    assert case_bad.assertions["negative_evidence_complete"].value is False
    assert case_bad.assertions["verdict:r-high"].value is False
    assert case_bad.scores["verdict_accuracy"].value == 0.0
    assert case_bad.scores["abstention_rate"].value == pytest.approx(1 / 3, abs=1e-6)
    assert case_bad.scores["unverified_evidence_count"].value == 1.0
    assert case_bad.scores["coverage_failure_rate"].value == pytest.approx(2 / 3, abs=1e-6)


# ---------------------------------------------------------------------------
# End-to-end runs (deterministic + fixture agent)
# ---------------------------------------------------------------------------


def test_run_evaluation_deterministic_writes_artifacts_and_expected_metrics(tmp_path: Path) -> None:
    out = tmp_path / "eval-det"
    result = asyncio.run(
        run_evaluation(
            evals_dir=EVALS_DIR,
            split="dev",
            backend="deterministic",
            out_dir=out,
            repeat=1,
            bootstrap_resamples=120,
            progress=False,
        )
    )
    metrics = result.metrics
    counts = metrics["counts"]
    assert metrics["schemaVersion"] == "1.0.0"
    assert metrics["run"]["backend"] == "deterministic" and metrics["run"]["split"] == "dev"
    assert counts["contracts"] == 3 and counts["runs"] == 3 and counts["items"] == 30
    assert counts["goldPositives"] == 13 and counts["goldNegatives"] == 17
    assert (counts["tp"], counts["fp"], counts["fn"], counts["exact"]) == (13, 1, 0, 29)
    assert counts["abstentions"] == 0 and counts["unverifiedEvidence"] == 0
    assert counts["invariantOkItems"] == 30 and counts["taskFailures"] == 0
    micro = {key: value["value"] for key, value in metrics["micro"].items()}
    assert micro["detectionPrecision"] == round(13 / 14, 6)
    assert micro["detectionRecall"] == 1.0
    assert micro["detectionF1"] == round(2 * (13 / 14) / (1 + 13 / 14), 6)
    assert micro["verdictAccuracy"] == round(29 / 30, 6)
    assert micro["typeConsistencyRate"] == 1.0
    assert micro["highRiskRecall"] == 1.0
    assert micro["negativeFalsePositiveRate"] == round(1 / 17, 6)
    assert micro["coverageFailureRate"] == 0.0
    assert micro["negativeCoverageFailureRate"] == 0.0
    assert micro["invariantPassRate"] == 1.0
    assert metrics["macro"]["detectionPrecision"]["value"] == pytest.approx((5 + 2 / 3) / 6, abs=1e-5)
    assert metrics["macro"]["detectionRecall"] == {"value": 1.0, "rules": 6}
    rows = {row["ruleId"]: row for row in metrics["perRule"]}
    assert rows["ip-ownership"]["items"] == 3 and rows["ip-ownership"]["goldPositives"] == 2
    assert rows["ip-ownership"]["fp"] == 1 and rows["ip-ownership"]["precision"] == pytest.approx(2 / 3, abs=1e-6)
    assert rows["ip-ownership"]["recall"] == 1.0
    assert rows["no-full-prepayment"]["precision"] is None and rows["no-full-prepayment"]["recall"] is None
    assert metrics["bySourceType"].keys() == {"synthetic"}
    assert metrics["bySourceType"]["synthetic"]["counts"]["items"] == 30
    assert metrics["failureReasons"] == {}
    assert metrics["passK"]["repeat"] == 1 and metrics["passK"]["pass3ContractExactRate"] is None
    assert metrics["ci"]["clusterUnit"] == "contract" and metrics["ci"]["contracts"] == 3

    for name in ("metrics.json", "report.json", "report.txt", "dataset.json", "manifest.json"):
        assert (out / name).is_file(), name
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["backend"] == "deterministic" and manifest["repeat"] == 1
    assert manifest["caseCount"] == 3 and manifest["itemCount"] == 30
    assert manifest["playbookSha256"] == load_playbook().sha256()
    assert len(manifest["datasetSha256"]) == 64
    report_json = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert len(report_json["cases"]) == 3 and len(report_json["analyses"]) == 16
    assert not report_json["failures"] and not report_json["report_evaluator_failures"]
    assert all(not case.get("evaluator_failures") for case in report_json["cases"])
    dataset_json = json.loads((out / "dataset.json").read_text(encoding="utf-8"))
    assert len(dataset_json["cases"]) == 3
    assert dataset_json["evaluators"] == ["VerdictEvaluator", "EvidenceInvariantEvaluator"]
    assert (out / "report.txt").read_text(encoding="utf-8").strip()


def test_run_evaluation_agent_fixture_backend_and_pass3_repeat(tmp_path: Path) -> None:
    # Real Pydantic AI Agent runtime with the scripted FunctionModel fixture, via Pydantic Evals.
    fixture_out = tmp_path / "eval-fixture"
    fixture_result = run_evaluation_sync(
        evals_dir=EVALS_DIR,
        split="dev",
        backend="agent-fixture",
        cases=["synthetic-software-development"],
        out_dir=fixture_out,
        repeat=1,
        bootstrap_resamples=40,
        progress=False,
    )
    m = fixture_result.metrics
    assert m["counts"]["contracts"] == 1 and m["counts"]["items"] == 10
    assert m["counts"]["taskFailures"] == 0 and m["counts"]["evaluatorFailures"] == 0
    assert m["micro"]["verdictAccuracy"]["value"] == 1.0
    assert m["micro"]["invariantPassRate"]["value"] == 1.0
    assert m["micro"]["negativeCoverageFailureRate"]["value"] == 0.0
    assert m["usage"]["modelRequests"] == 28 and m["usage"]["toolAttempts"] == 18
    assert m["usage"]["inputTokens"] > 0 and m["usage"]["outputTokens"] > 0

    # Deterministic repeat=3 exercises pass^3 aggregation across 9 runs.
    repeat_out = tmp_path / "eval-repeat3"
    repeat_result = asyncio.run(
        run_evaluation(
            evals_dir=EVALS_DIR,
            split="dev",
            backend="deterministic",
            out_dir=repeat_out,
            repeat=3,
            bootstrap_resamples=40,
            progress=False,
        )
    )
    rm = repeat_result.metrics
    assert rm["counts"]["contracts"] == 3 and rm["counts"]["runs"] == 9 and rm["counts"]["items"] == 90
    pk = rm["passK"]
    assert pk["repeat"] == 3 and pk["observedRunsPerCase"] == {"min": 3, "max": 3}
    assert pk["pass3ContractInvariantsRate"] == 1.0
    assert pk["pass3ContractExactRate"] == pytest.approx(2 / 3, abs=1e-6)
    assert pk["pass3FindingStabilityRate"] == 1.0
    assert pk["pass3FindingExactRate"] == pytest.approx(29 / 30, abs=1e-6)
    report_json = json.loads((repeat_out / "report.json").read_text(encoding="utf-8"))
    assert len(report_json["cases"]) == 9
    assert all("[1/3]" in case["name"] or "[2/3]" in case["name"] or "[3/3]" in case["name"] for case in report_json["cases"])


def test_cli_eval_command_deterministic_and_errors(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from clauselens.cli import app

    runner = CliRunner()
    out = tmp_path / "cli-eval"
    result = runner.invoke(
        app,
        [
            "eval",
            "--backend",
            "deterministic",
            "--out",
            str(out),
            "--repeat",
            "3",
            "--bootstrap-resamples",
            "40",
            "--no-progress",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "评测完成" in result.output and "pass^3" in result.output and "Micro" in result.output
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["counts"]["runs"] == 9 and metrics["passK"]["pass3ContractExactRate"] == pytest.approx(2 / 3, abs=1e-6)
    assert metrics["passK"]["pass3ContractInvariantsRate"] == 1.0
    assert (out / "report.txt").is_file() and (out / "report.json").is_file()

    bad_backend = runner.invoke(app, ["eval", "--backend", "nope", "--out", str(tmp_path / "bad")])
    assert bad_backend.exit_code == 1
    bad_case = runner.invoke(app, ["eval", "--case", "no-such-case", "--out", str(tmp_path / "bad2"), "--no-progress"])
    assert bad_case.exit_code == 1 and "评测数据错误" in bad_case.output
