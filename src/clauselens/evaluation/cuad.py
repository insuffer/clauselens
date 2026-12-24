"""CUAD span-extraction evaluation layer (loader + span metrics only).

CUAD (Contract Understanding Atticus Dataset) is 510 English commercial
contracts with expert labels for 41 clause categories, CC BY 4.0
(https://www.atticusprojectai.org/cuad). It is NOT vendored into this
repository: point ``CLAUSELENS_CUAD_PATH`` (or the ``path`` argument) at a
locally downloaded ``CUAD_v1.json`` (SQuAD-style) file.

Boundary: scores here measure English clause-span extraction only. They
say nothing about Chinese contract-review accuracy and must never be
reported as such.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

CUAD_ENV_VAR = "CLAUSELENS_CUAD_PATH"


@dataclass(frozen=True)
class CuadSpan:
    start: int
    end: int
    text: str = ""

    def overlaps(self, other: "CuadSpan") -> bool:
        return self.start < other.end and other.start < self.end

    def iou(self, other: "CuadSpan") -> float:
        inter = max(0, min(self.end, other.end) - max(self.start, other.start))
        union = max(self.end, other.end) - min(self.start, other.start)
        return inter / union if union > 0 else 0.0


@dataclass
class CuadQuestion:
    contract_title: str
    category: str
    question: str
    gold_spans: list[CuadSpan] = field(default_factory=list)
    is_impossible: bool = False


@dataclass
class CuadDataset:
    contracts: dict[str, str]  # title -> full text
    questions: list[CuadQuestion]

    @property
    def categories(self) -> list[str]:
        return sorted({q.category for q in self.questions})


def cuad_path(path: str | Path | None = None) -> Path:
    raw = str(path) if path else os.environ.get(CUAD_ENV_VAR, "").strip()
    if not raw:
        raise FileNotFoundError(
            f"CUAD 数据未配置：下载 CUAD_v1.json 后设置 {CUAD_ENV_VAR} 或传入 path。"
            "数据集不随仓库分发（CC BY 4.0，英文合同）。"
        )
    return Path(raw)


def _category_from_question(question: str) -> str:
    # CUAD questions look like: Highlight the parts (if any) of this contract
    # related to "Governing Law" that should be reviewed by a lawyer.
    marker = 'related to "'
    if marker in question:
        rest = question.split(marker, 1)[1]
        if '"' in rest:
            return rest.split('"', 1)[0]
    return "unknown"


def load_cuad(path: str | Path | None = None) -> CuadDataset:
    """Load a CUAD v1 (SQuAD-style) JSON file from a local path."""
    file_path = cuad_path(path)
    payload = json.loads(file_path.read_text(encoding="utf-8"))
    contracts: dict[str, str] = {}
    questions: list[CuadQuestion] = []
    for entry in payload.get("data", []):
        title = str(entry.get("title", ""))
        for paragraph in entry.get("paragraphs", []):
            context = str(paragraph.get("context", ""))
            contracts.setdefault(title, context)
            for qa in paragraph.get("qas", []):
                spans = [
                    CuadSpan(
                        start=int(ans["answer_start"]),
                        end=int(ans["answer_start"]) + len(str(ans.get("text", ""))),
                        text=str(ans.get("text", "")),
                    )
                    for ans in qa.get("answers", [])
                ]
                question_text = str(qa.get("question", ""))
                questions.append(
                    CuadQuestion(
                        contract_title=title,
                        category=_category_from_question(question_text),
                        question=question_text,
                        gold_spans=spans,
                        is_impossible=bool(qa.get("is_impossible")) or not spans,
                    )
                )
    return CuadDataset(contracts=contracts, questions=questions)


def span_prf(
    gold: Sequence[CuadSpan],
    predicted: Sequence[CuadSpan],
    *,
    mode: str = "overlap",
    iou_threshold: float = 0.5,
) -> dict[str, float]:
    """Precision/recall/F1 for one question's spans.

    mode="exact": span boundaries must match exactly.
    mode="overlap": a prediction counts when it overlaps a gold span
    (greedy one-to-one matching by best IoU); ``iou_threshold`` > 0
    additionally requires that IoU. Empty gold + empty prediction is a
    correct abstention (P=R=F1=1); predicting on an impossible question
    is a false positive.
    """
    if mode not in {"exact", "overlap"}:
        raise ValueError(f"unknown span match mode: {mode}")
    if not gold and not predicted:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0, "tp": 0, "fp": 0, "fn": 0}
    matched_gold: set[int] = set()
    tp = 0
    # Greedy best-IoU matching so one gold span cannot credit two predictions.
    pairs = sorted(
        ((pred.iou(g), pi, gi) for pi, pred in enumerate(predicted) for gi, g in enumerate(gold)),
        reverse=True,
    )
    used_pred: set[int] = set()
    for iou, pi, gi in pairs:
        if pi in used_pred or gi in matched_gold:
            continue
        pred, g = predicted[pi], gold[gi]
        ok = (pred.start, pred.end) == (g.start, g.end) if mode == "exact" else (
            pred.overlaps(g) and iou >= iou_threshold
        )
        if ok:
            tp += 1
            used_pred.add(pi)
            matched_gold.add(gi)
    fp = len(predicted) - tp
    fn = len(gold) - tp
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def evaluate_predictions(
    dataset: CuadDataset,
    predictions: Mapping[tuple[str, str], Iterable[CuadSpan]],
    *,
    mode: str = "overlap",
    iou_threshold: float = 0.5,
) -> dict[str, Any]:
    """Micro-averaged span metrics keyed by (contract_title, category).

    Missing keys are treated as abstentions (no predicted spans).
    """
    totals = {"tp": 0, "fp": 0, "fn": 0}
    per_category: dict[str, dict[str, int]] = {}
    for question in dataset.questions:
        pred = list(predictions.get((question.contract_title, question.category), []))
        result = span_prf(question.gold_spans, pred, mode=mode, iou_threshold=iou_threshold)
        bucket = per_category.setdefault(question.category, {"tp": 0, "fp": 0, "fn": 0})
        for key in totals:
            totals[key] += int(result[key])
            bucket[key] += int(result[key])

    def prf(counts: Mapping[str, int]) -> dict[str, float]:
        tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        return {"precision": precision, "recall": recall, "f1": f1, **counts}

    return {
        "mode": mode,
        "iouThreshold": iou_threshold,
        "questions": len(dataset.questions),
        "contracts": len(dataset.contracts),
        "overall": prf(totals),
        "perCategory": {name: prf(counts) for name, counts in sorted(per_category.items())},
        "boundary": "CUAD 英文合同 span 抽取指标，不代表中文合同审查准确率。",
    }
