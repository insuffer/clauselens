"""Multi-run stability (pass^k) and cost/latency accounting, offline only.

This module is pure statistics over already-produced run records. It does
not call any model. Real multi-model runs are a manual, budgeted step
(see docs/P1_STATUS.md); mock/offline numbers from tests must never be
reported as real model stability.

Definitions (fixed up front so numbers are comparable):
- An item passes one run when its verdict equals the expected verdict.
  Missing/timeout/error runs count as failures, never dropped.
- pass^k for an item = all k runs pass. pass^k rate = fraction of items
  passing all k runs. k must be identical for every item.
- Agreement = fraction of items whose k verdicts are all identical
  (regardless of correctness).
- Cost: token counts are summed from run records; money is computed only
  when a unit price is explicitly configured, otherwise reported as
  unknown (None) — never invented.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence


@dataclass
class RunRecord:
    item_id: str
    model: str
    verdict: str | None  # None = missing/timeout/error, counts as failure
    expected: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    error: str | None = None


def pass_at_k(records: Sequence[RunRecord], *, k: int | None = None) -> dict[str, Any]:
    """pass^k + agreement per model. Raises if run counts are uneven."""
    by_model_item: dict[str, dict[str, list[RunRecord]]] = defaultdict(lambda: defaultdict(list))
    for record in records:
        by_model_item[record.model][record.item_id].append(record)
    if not by_model_item:
        raise ValueError("no run records")
    result: dict[str, Any] = {}
    for model, items in sorted(by_model_item.items()):
        counts = {len(runs) for runs in items.values()}
        if len(counts) != 1:
            raise ValueError(f"model {model}: uneven run counts per item {sorted(counts)}; pass^k needs fixed k")
        run_k = counts.pop()
        if k is not None and k != run_k:
            raise ValueError(f"model {model}: expected k={k}, got k={run_k}")
        total = len(items)
        all_pass = sum(
            1 for runs in items.values() if all(r.verdict is not None and r.verdict == r.expected for r in runs)
        )
        any_pass = sum(
            1 for runs in items.values() if any(r.verdict is not None and r.verdict == r.expected for r in runs)
        )
        agree = sum(1 for runs in items.values() if len({r.verdict for r in runs}) == 1)
        single = [r for runs in items.values() for r in runs]
        single_rate = (
            sum(1 for r in single if r.verdict is not None and r.verdict == r.expected) / len(single)
            if single
            else 0.0
        )
        result[model] = {
            "k": run_k,
            "items": total,
            "passAtK": all_pass / total if total else 0.0,
            "passAny": any_pass / total if total else 0.0,
            "agreement": agree / total if total else 0.0,
            "singleRunAccuracy": single_rate,
            "errors": sum(1 for r in single if r.verdict is None),
        }
    return result


def cost_latency_summary(
    records: Iterable[RunRecord],
    *,
    price_per_1k_input: float | None = None,
    price_per_1k_output: float | None = None,
    currency: str = "USD",
) -> dict[str, Any]:
    """Per-model token/latency totals; money only with explicit unit prices."""
    by_model: dict[str, list[RunRecord]] = defaultdict(list)
    for record in records:
        by_model[record.model].append(record)
    summary: dict[str, Any] = {}
    for model, runs in sorted(by_model.items()):
        input_tokens = sum(r.input_tokens for r in runs)
        output_tokens = sum(r.output_tokens for r in runs)
        latencies = sorted(r.latency_ms for r in runs)
        cost: float | None = None
        if price_per_1k_input is not None and price_per_1k_output is not None:
            cost = input_tokens / 1000 * price_per_1k_input + output_tokens / 1000 * price_per_1k_output
        summary[model] = {
            "runs": len(runs),
            "inputTokens": input_tokens,
            "outputTokens": output_tokens,
            "totalTokens": input_tokens + output_tokens,
            "latencyMsMean": sum(latencies) / len(latencies) if latencies else 0.0,
            "latencyMsP95": latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0.0,
            "cost": cost,
            "currency": currency if cost is not None else None,
            "costNote": None if cost is not None else "单价未配置，金额未知（不编造）。",
        }
    return summary


def stability_markdown(
    stability: Mapping[str, Mapping[str, Any]],
    costs: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Markdown table for reports; caller must label data provenance."""
    lines = [
        "| 模型 | k | 样本项 | pass^k | 任一通过 | 一致率 | 单次准确率 | 错误/缺失 | 输入 tokens | 输出 tokens | 平均延迟 ms | 成本 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for model, stats in sorted(stability.items()):
        cost = (costs or {}).get(model, {})
        cost_text = (
            f"{cost['cost']:.4f} {cost.get('currency') or ''}".strip()
            if cost.get("cost") is not None
            else "未知（单价未配置）"
        )
        lines.append(
            f"| {model} | {stats['k']} | {stats['items']} | {stats['passAtK']:.1%} | "
            f"{stats['passAny']:.1%} | {stats['agreement']:.1%} | {stats['singleRunAccuracy']:.1%} | "
            f"{stats['errors']} | {cost.get('inputTokens', '-')} | {cost.get('outputTokens', '-')} | "
            f"{cost.get('latencyMsMean', 0):.0f} | {cost_text} |"
        )
    return "\n".join(lines)
