#!/usr/bin/env python
"""Run offline benchmarks on downloaded public contract datasets (CUAD / CCL-DRR / CRRBench).

Expects ``scripts/fetch_online_datasets.py`` to have populated ``data/external/``.
Results are written to ``data/external/benchmark_results.{json,txt}`` (gitignored);
nothing here calls a model API.

Usage:
    python scripts/online_dataset_benchmark.py
    python scripts/online_dataset_benchmark.py --datasets ccl-drr crrbench
    python scripts/online_dataset_benchmark.py --include-docling   # slower PDF check
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sqlite3
import statistics
import sys
import time
import warnings
from collections import Counter
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clauselens.document import DocumentRejected, parse_contract_bytes, parse_contract_file  # noqa: E402
from clauselens.runtime.agent import FTS5ClauseIndex  # noqa: E402

DATA = ROOT / "data" / "external"


def _tokenize(text: str) -> list[str]:
    """Same tokenisation as FTS5ClauseIndex.tokenize (jieba search mode, lowercase, unique)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        import jieba

    jieba.setLogLevel(logging.WARNING)
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in jieba.lcut_for_search(text or ""):
        token = raw.strip().lower()
        if not token or not re.search(r"[\w\u4e00-\u9fff]", token):
            continue
        if token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


# ---------------------------------------------------------------------------
# CCL-DRR: legal-article retrieval with the project's FTS5 + jieba tokenisation
# ---------------------------------------------------------------------------
def benchmark_ccl_drr() -> dict[str, Any]:
    root_candidates = sorted((DATA / "ccl-drr" / "extracted").glob("CCL-DRR-*/candidate_law_4327.json"))
    if not root_candidates:
        return {"error": "CCL-DRR not downloaded"}
    root = root_candidates[0].parent
    t0 = time.perf_counter()
    cands = json.loads((root / "candidate_law_4327.json").read_text(encoding="utf-8"))
    test = json.loads((root / "test.json").read_text(encoding="utf-8"))
    queries = {q["id"]: q["query"] for q in json.loads((root / "test_query.json").read_text(encoding="utf-8"))}
    by_title_num: dict[tuple[str, str], list[int]] = {}
    for c in cands:
        by_title_num.setdefault((c["law_title"], c["article_number"]), []).append(int(c["id"]))

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE VIRTUAL TABLE laws_fts USING fts5(law_id UNINDEXED, title, body, tokenize='unicode61 remove_diacritics 0')"
    )
    for c in cands:
        conn.execute(
            "INSERT INTO laws_fts (law_id, title, body) VALUES (?, ?, ?)",
            (int(c["id"]), " ".join(_tokenize(f"{c['law_title']} {c['article_number']}")), " ".join(_tokenize(c.get("article_content", "")))),
        )
    conn.commit()
    index_seconds = time.perf_counter() - t0

    def search(query: str, k: int = 10) -> list[int]:
        tokens = _tokenize(query)
        if not tokens:
            return []
        match_expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens[:16])
        rows = conn.execute(
            "SELECT law_id, bm25(laws_fts) AS rank FROM laws_fts WHERE laws_fts MATCH ? ORDER BY rank LIMIT ?",
            (match_expr, k),
        ).fetchall()
        return [int(r[0]) for r in rows]

    def gold_id(ref: str) -> int | None:
        m = re.match(r"^(.*?)(第[一二三四五六七八九十百千零〇\d]+条)[：:](.*)$", ref.strip(), re.S)
        if not m:
            return None
        title_raw = m.group(1).strip()
        title = title_raw[1:-1] if title_raw.startswith("《") and title_raw.endswith("》") else title_raw
        ids = by_title_num.get((title, m.group(2).strip()))
        return ids[0] if ids else None

    hits = {1: 0, 5: 0, 10: 0}
    rr = 0.0
    mapped = 0
    per_type: dict[str, dict[str, Any]] = {}
    tq = time.perf_counter()
    for item in test:
        gid = gold_id(item["law_reference"])
        if gid is None:
            continue
        mapped += 1
        ranked = search(queries[item["id"]], 10)
        rank = ranked.index(gid) + 1 if gid in ranked else None
        st = per_type.setdefault(item["contract_type"], {"n": 0, "hit1": 0, "hit5": 0, "hit10": 0})
        st["n"] += 1
        if rank:
            rr += 1.0 / rank
            for k in hits:
                if rank <= k:
                    hits[k] += 1
            if rank <= 1:
                st["hit1"] += 1
            if rank <= 5:
                st["hit5"] += 1
            if rank <= 10:
                st["hit10"] += 1
    query_seconds = time.perf_counter() - tq
    conn.close()
    for st in per_type.values():
        st["recall1"] = round(st["hit1"] / st["n"], 4)
        st["recall5"] = round(st["hit5"] / st["n"], 4)
        st["recall10"] = round(st["hit10"] / st["n"], 4)
    return {
        "dataset": "CCL-DRR (test split, 1946 queries; task: legal article retrieval)",
        "candidate_laws": len(cands),
        "queries_total": len(test),
        "queries_mapped_to_gold_article": mapped,
        "index_seconds": round(index_seconds, 2),
        "query_seconds": round(query_seconds, 2),
        "recall_at": {str(k): {"numerator": v, "denominator": mapped, "value": round(v / mapped, 4)} for k, v in hits.items()},
        "mrr_at_10": round(rr / mapped, 4),
        "per_contract_type": per_type,
        "tool": "same SQLite FTS5 + jieba (lcut_for_search, unique tokens, OR of first 16) as FTS5ClauseIndex",
    }


# ---------------------------------------------------------------------------
# CUAD: parse all 510 SEC contracts, gold-span granularity, FTS5 retrieval
# ---------------------------------------------------------------------------
def benchmark_cuad(*, include_docling: bool = False) -> dict[str, Any]:
    p = DATA / "cuad" / "CUAD_v1.json"
    if not p.exists():
        return {"error": "CUAD not downloaded"}
    d = json.loads(p.read_text(encoding="utf-8"))
    contracts = d["data"]
    parse_ok = coverage_ok = 0
    failures: list[tuple[str, str]] = []
    leaf_counts: list[int] = []
    newline_counts: list[int] = []
    single_leaf = 0
    auto_share: list[float] = []
    non_auto_leaves = 0
    max_leaf_chars: list[int] = []
    total_answers = contained_answers = contained_small = 0
    contained_leaf_sizes: list[int] = []
    per_category = Counter()
    per_category_contained = Counter()
    parse_seconds = 0.0

    q_total = q_eval = 0
    no_contained_leaf = 0
    hits = {1: 0, 5: 0}
    rr = 0.0
    hits_cat = {1: 0, 5: 0}
    rr_cat = 0.0
    per_cat_ret: dict[str, dict[str, int]] = {}
    ret_seconds = 0.0

    for c in contracts:
        title = c["title"]
        context = c["paragraphs"][0]["context"]
        newline_counts.append(context.count("\n"))
        t0 = time.perf_counter()
        try:
            parsed = parse_contract_bytes(context.encode("utf-8"), f"{title[:80]}.txt", engine="builtin")
        except Exception as exc:  # noqa: BLE001
            failures.append((title, f"{type(exc).__name__}: {str(exc)[:120]}"))
            parse_seconds += time.perf_counter() - t0
            continue
        parse_seconds += time.perf_counter() - t0
        parse_ok += 1
        ok, _ = parsed.check_coverage()
        coverage_ok += 1 if ok else 0
        leaves = parsed.leaf_clauses()
        leaf_counts.append(len(leaves))
        if len(leaves) == 1:
            single_leaf += 1
        auto = sum(1 for x in leaves if x.id.startswith("s-auto-"))
        non_auto_leaves += len(leaves) - auto
        auto_share.append(auto / max(1, len(leaves)))
        max_leaf_chars.append(max((len(x.text) for x in leaves), default=0))

        fts = FTS5ClauseIndex(parsed)
        try:
            for qa in c["paragraphs"][0]["qas"]:
                if qa.get("is_impossible") or not qa.get("answers"):
                    continue
                cat = qa["id"].split("__")[-1]
                gold_leaves: set[str] = set()
                for ans in qa["answers"]:
                    start = ans.get("answer_start")
                    text = ans.get("text", "")
                    if not isinstance(start, int) or start < 0:
                        continue
                    end = start + len(text)
                    total_answers += 1
                    per_category[cat] += 1
                    for leaf in leaves:
                        if leaf.start <= start and end <= leaf.end:
                            gold_leaves.add(leaf.id)
                            contained_answers += 1
                            per_category_contained[cat] += 1
                            contained_leaf_sizes.append(len(leaf.text))
                            if len(leaf.text) <= 2000:
                                contained_small += 1
                            break
                q_total += 1
                if not gold_leaves:
                    no_contained_leaf += 1
                    continue
                q_eval += 1
                st = per_cat_ret.setdefault(cat, {"n": 0, "hit1": 0, "hit5": 0})
                st["n"] += 1
                t1 = time.perf_counter()
                ranked = [x["clause_id"] for x in fts.search(qa["question"], limit=5)]
                ranked_cat = [x["clause_id"] for x in fts.search(cat, limit=5)]
                ret_seconds += time.perf_counter() - t1
                if ranked and ranked[0] in gold_leaves:
                    hits[1] += 1
                    st["hit1"] += 1
                rank = next((i + 1 for i, cid in enumerate(ranked) if cid in gold_leaves), None)
                if rank:
                    rr += 1.0 / rank
                    if rank <= 5:
                        hits[5] += 1
                        st["hit5"] += 1
                if ranked_cat and ranked_cat[0] in gold_leaves:
                    hits_cat[1] += 1
                rank_cat = next((i + 1 for i, cid in enumerate(ranked_cat) if cid in gold_leaves), None)
                if rank_cat:
                    rr_cat += 1.0 / rank_cat
                    if rank_cat <= 5:
                        hits_cat[5] += 1
        finally:
            fts.close()

    pdf_results = []
    pdf_dir = DATA / "cuad" / "pdfs"
    if pdf_dir.exists():
        engines = ("builtin", "docling") if include_docling else ("builtin",)
        for pdf in sorted(pdf_dir.glob("*.pdf")):
            for engine in engines:
                t0 = time.perf_counter()
                try:
                    parsed = parse_contract_file(pdf, engine=engine)
                    leaves = parsed.leaf_clauses()
                    pdf_results.append(
                        {
                            "file": pdf.name,
                            "engine": engine,
                            "ok": True,
                            "chars": len(parsed.canonical_text),
                            "pages": parsed.page_count,
                            "leaves": len(leaves),
                            "auto_leaves": sum(1 for x in leaves if x.id.startswith("s-auto-")),
                            "ms": round((time.perf_counter() - t0) * 1000, 1),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    pdf_results.append({"file": pdf.name, "engine": engine, "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"})

    return {
        "dataset": "CUAD v1 (510 SEC contracts, 41 clause categories, expert answer spans; CC-BY-4.0)",
        "parse": {
            "contracts": len(contracts),
            "parse_ok": parse_ok,
            "coverage_ok": coverage_ok,
            "failures": failures[:10],
            "parse_seconds": round(parse_seconds, 2),
            "context_newline": {
                "min": min(newline_counts),
                "median": statistics.median(newline_counts),
                "max": max(newline_counts),
                "zero_newline": sum(1 for n in newline_counts if n == 0),
            },
            "leaves": {
                "min": min(leaf_counts),
                "median": statistics.median(leaf_counts),
                "mean": round(statistics.mean(leaf_counts), 2),
                "max": max(leaf_counts),
                "single_leaf_contracts": single_leaf,
                "auto_leaf_share_mean": round(statistics.mean(auto_share), 4),
                "non_auto_leaves_total": non_auto_leaves,
            },
            "max_leaf_chars_median": statistics.median(max_leaf_chars),
            "gold_positive_answer_spans": total_answers,
            "gold_answer_spans_contained_in_one_leaf": contained_answers,
            "gold_answer_containment_rate": round(contained_answers / max(1, total_answers), 4),
            "gold_answer_contained_in_leaf_le_2000_chars": contained_small,
            "gold_answer_small_leaf_rate": round(contained_small / max(1, total_answers), 4),
            "containing_leaf_chars_median": statistics.median(contained_leaf_sizes) if contained_leaf_sizes else None,
            "per_category_containment": {
                cat: {"contained": per_category_contained[cat], "total": n, "rate": round(per_category_contained[cat] / n, 4)}
                for cat, n in per_category.most_common()
            },
        },
        "fts5_retrieval": {
            "contracts_indexed": parse_ok,
            "positive_qas_total": q_total,
            "positive_qas_with_gold_span_inside_single_leaf": q_eval,
            "positive_qas_without_single_leaf_gold": no_contained_leaf,
            "retrieval_seconds": round(ret_seconds, 2),
            "question_query": {
                "recall_at_1": round(hits[1] / max(1, q_eval), 4),
                "recall_at_5": round(hits[5] / max(1, q_eval), 4),
                "mrr_at_5": round(rr / max(1, q_eval), 4),
            },
            "category_query": {
                "recall_at_1": round(hits_cat[1] / max(1, q_eval), 4),
                "recall_at_5": round(hits_cat[5] / max(1, q_eval), 4),
                "mrr_at_5": round(rr_cat / max(1, q_eval), 4),
            },
            "per_category_question": {
                cat: {"n": st["n"], "r1": round(st["hit1"] / st["n"], 4), "r5": round(st["hit5"] / st["n"], 4)}
                for cat, st in sorted(per_cat_ret.items(), key=lambda kv: -kv[1]["n"])
            },
            "tool": "clauselens.runtime.agent.FTS5ClauseIndex (jieba + SQLite FTS5 BM25, top-5)",
        },
        "pdf_parse": pdf_results,
    }


# ---------------------------------------------------------------------------
# CRRBench: label integrity + Markdown parse
# ---------------------------------------------------------------------------
def benchmark_crrbench() -> dict[str, Any]:
    roots = sorted((DATA / "crrbench" / "extracted").glob("CRRBench-*"))
    if not roots or not (roots[0] / "risk_labels.csv").exists():
        return {"error": "CRRBench not downloaded"}
    root = roots[0]
    with (root / "risk_labels.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    points = json.loads((root / "contract_general_review_points.json").read_text(encoding="utf-8"))
    titles = [p["Review Point Title"] for p in points]
    valid = True
    validation_errors: list[str] = []
    pos = neg = 0
    pos_per_rule: Counter[str] = Counter()
    scenario: Counter[str] = Counter()
    for r in rows:
        scenario[r["Scenario"]] += 1
        positives: list[str] = []
        for t in titles:
            v = r[f"Rule_{t}"]
            if v == "Risk identified":
                pos += 1
                pos_per_rule[t] += 1
                positives.append(t)
            elif v == "No risk identified":
                neg += 1
            else:
                valid = False
                validation_errors.append(f"bad label {r['ID']}/{t}: {v}")
        if str(r.get("Risk Count", "")).strip() != str(len(positives)):
            valid = False
            validation_errors.append(f"Risk Count mismatch id={r['ID']}: {r.get('Risk Count')} vs {len(positives)}")
        matched = [x for x in str(r.get("Matched Review Points", "")).split("；") if x]
        if sorted(matched) != sorted(positives):
            valid = False
            validation_errors.append(f"Matched Review Points mismatch id={r['ID']}")
        if not (root / r["File Path"]).exists():
            valid = False
            validation_errors.append(f"missing file id={r['ID']}: {r['File Path']}")

    parse_ok = coverage_ok = 0
    leaves: list[int] = []
    auto_share: list[float] = []
    failures: list[tuple[str, str]] = []
    t0 = time.perf_counter()
    for r in rows:
        p = root / r["File Path"]
        if not p.exists():
            continue
        try:
            parsed = parse_contract_bytes(p.read_text(encoding="utf-8").encode("utf-8"), p.name, engine="builtin")
            parse_ok += 1
            ok, _ = parsed.check_coverage()
            coverage_ok += 1 if ok else 0
            ls = parsed.leaf_clauses()
            leaves.append(len(ls))
            auto_share.append(sum(1 for x in ls if x.id.startswith("s-auto-")) / max(1, len(ls)))
        except Exception as exc:  # noqa: BLE001
            failures.append((r["ID"], f"{type(exc).__name__}: {str(exc)[:120]}"))
    parse_seconds = time.perf_counter() - t0
    return {
        "dataset": "CRRBench (40 English Markdown contracts, 20 review points, 800 binary labels)",
        "labels": {
            "contracts": len(rows),
            "review_points": len(titles),
            "positive": pos,
            "negative": neg,
            "total": pos + neg,
            "valid": valid,
            "validation_errors": validation_errors[:10],
            "scenarios": dict(scenario),
            "positives_per_rule": dict(pos_per_rule.most_common()),
            "semantic_overlap_with_project_playbook": {
                "note": "Only 3/20 CRRBench review points overlap conceptually with the project 10-rule Playbook; definitions, protected-party perspective and label granularity (contract-level binary vs 3-way rule verdict) differ, so CRRBench is NOT a direct gold for the project playbook.",
                "points": ["Confidentiality", "Governing law", "Dispute resolution"],
                "positive_labels": {t: pos_per_rule[t] for t in ("Confidentiality", "Governing law", "Dispute resolution")},
            },
        },
        "parse": {
            "contracts": len(rows),
            "parse_ok": parse_ok,
            "coverage_ok": coverage_ok,
            "failures": failures[:10],
            "parse_seconds": round(parse_seconds, 2),
            "leaves": {
                "min": min(leaves) if leaves else None,
                "median": statistics.median(leaves) if leaves else None,
                "mean": round(statistics.mean(leaves), 2) if leaves else None,
                "max": max(leaves) if leaves else None,
                "auto_leaf_share_mean": round(statistics.mean(auto_share), 4) if auto_share else None,
            },
        },
    }


def _render_text(results: dict[str, Any]) -> str:
    lines: list[str] = []
    if "ccl-drr" in results and "error" not in results["ccl-drr"]:
        r = results["ccl-drr"]
        lines.append("== CCL-DRR (legal article retrieval using project FTS5+jieba)")
        lines.append(f"candidates={r['candidate_laws']} mapped_queries={r['queries_mapped_to_gold_article']}/{r['queries_total']}")
        lines.append(
            "R@1={:.4f} R@5={:.4f} R@10={:.4f} MRR@10={:.4f}".format(
                r["recall_at"]["1"]["value"], r["recall_at"]["5"]["value"], r["recall_at"]["10"]["value"], r["mrr_at_10"]
            )
        )
        lines.append("")
    if "cuad" in results and "error" not in results["cuad"]:
        r = results["cuad"]["parse"]
        f = results["cuad"]["fts5_retrieval"]
        lines.append("== CUAD (510 real SEC contracts)")
        lines.append(f"parse_ok={r['parse_ok']}/{r['contracts']} coverage_ok={r['coverage_ok']} failures={len(r['failures'])} parse_s={r['parse_seconds']}")
        lines.append(
            f"leaves median={r['leaves']['median']} mean={r['leaves']['mean']} max={r['leaves']['max']} "
            f"single_leaf={r['leaves']['single_leaf_contracts']} auto_share={r['leaves']['auto_leaf_share_mean']} non_auto={r['leaves']['non_auto_leaves_total']}"
        )
        lines.append(
            f"gold_spans={r['gold_positive_answer_spans']} contained_in_one_leaf={r['gold_answer_spans_contained_in_one_leaf']} "
            f"({r['gold_answer_containment_rate']}) contained_in_leaf<=2000chars={r['gold_answer_contained_in_leaf_le_2000_chars']} ({r['gold_answer_small_leaf_rate']})"
        )
        lines.append(
            f"FTS5 retrieval: positive_qas={f['positive_qas_total']} evaluated={f['positive_qas_with_gold_span_inside_single_leaf']} "
            f"question R@1={f['question_query']['recall_at_1']} R@5={f['question_query']['recall_at_5']} MRR@5={f['question_query']['mrr_at_5']} | "
            f"category R@1={f['category_query']['recall_at_1']} R@5={f['category_query']['recall_at_5']} MRR@5={f['category_query']['mrr_at_5']}"
        )
        for item in results["cuad"].get("pdf_parse") or []:
            lines.append(f"pdf {item['file']} [{item['engine']}] ok={item.get('ok')} leaves={item.get('leaves')} auto={item.get('auto_leaves')} chars={item.get('chars')} ms={item.get('ms')} err={item.get('error','')}")
        lines.append("")
    if "crrbench" in results and "error" not in results["crrbench"]:
        r = results["crrbench"]
        lines.append("== CRRBench (40 Markdown contracts, 20 review points)")
        l = r["labels"]
        lines.append(f"labels={l['positive']} pos / {l['negative']} neg = {l['total']} valid={l['valid']} errors={l['validation_errors'][:3]}")
        lines.append(f"parse_ok={r['parse']['parse_ok']}/{r['parse']['contracts']} coverage_ok={r['parse']['coverage_ok']} auto_share={r['parse']['leaves']['auto_leaf_share_mean']} leaves_median={r['parse']['leaves']['median']}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--datasets", nargs="+", choices=["cuad", "ccl-drr", "crrbench", "all"], default=["all"])
    parser.add_argument("--include-docling", action="store_true", help="also parse CUAD PDFs with Docling (slow first load)")
    args = parser.parse_args()
    selected = ["cuad", "ccl-drr", "crrbench"] if "all" in args.datasets else args.datasets
    runners: dict[str, Callable[[], dict[str, Any]]] = {
        "ccl-drr": benchmark_ccl_drr,
        "cuad": benchmark_cuad,
        "crrbench": benchmark_crrbench,
    }
    results: dict[str, Any] = {}
    for name in selected:
        t0 = time.perf_counter()
        print(f"[run] {name} ...", flush=True)
        if name == "cuad":
            results[name] = benchmark_cuad(include_docling=args.include_docling)
        else:
            results[name] = runners[name]()
        print(f"[done] {name} in {time.perf_counter() - t0:.1f}s", flush=True)
    text = _render_text(results)
    out_dir = DATA
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "benchmark_results.txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
