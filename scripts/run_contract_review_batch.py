#!/usr/bin/env python
"""Run ClauseLens deterministic or Agent reviews over a batch of contracts.

Designed for external contract batches stored under ``data/`` (gitignored):
invokes the real CLI per contract, keeps each run's artifacts in
``runs/<batch>/<stem>/`` and writes a ``batch_summary.json``.

Example:
    python scripts/run_contract_review_batch.py data/external/samr-more \
        --out-root runs/agent-more-20261222 --mode agent --parser builtin \
        --pattern "*.docx" --workers 3 --skip-existing
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_one(contract: Path, out_dir: Path, *, mode: str, parser: str, timeout: int, skip_existing: bool) -> dict:
    meta_path = out_dir / "run_meta.json"
    if skip_existing and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("engineMode") == mode and meta.get("exitCode") == 0:
                return {
                    "file": contract.name,
                    "path": str(contract),
                    "outDir": str(out_dir),
                    "status": "skipped",
                    "exitCode": 0,
                    "elapsedSeconds": None,
                    "stdout": "",
                    "stderr": "",
                }
        except Exception:
            pass
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [
        sys.executable,
        "-m",
        "clauselens",
        "review",
        str(contract),
        "--mode",
        mode,
        "--parser",
        parser,
        "--out",
        str(out_dir),
        "--save-messages",
    ]
    started = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        code = 124
    elapsed = round(time.perf_counter() - started, 1)
    return {
        "file": contract.name,
        "path": str(contract),
        "outDir": str(out_dir),
        "status": "timeout" if timed_out else ("ok" if code == 0 else "failed"),
        "exitCode": code,
        "elapsedSeconds": elapsed,
        "stdout": stdout.strip(),
        "stderr": stderr.strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+", help="contract files or directories")
    parser.add_argument("--out-root", required=True, help="root directory for per-contract run artifacts")
    parser.add_argument("--mode", choices=["deterministic", "agent"], default="agent")
    parser.add_argument("--parser-engine", default="builtin", help="parser engine (builtin/auto/docling)")
    parser.add_argument("--pattern", default="*.docx", help="glob when an input is a directory")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=900, help="per-contract timeout in seconds")
    parser.add_argument("--skip-existing", action="store_true", help="reuse existing successful artifacts")
    args = parser.parse_args()

    files: list[Path] = []
    for raw in args.inputs:
        path = Path(raw)
        if not path.is_absolute():
            path = ROOT / path
        if path.is_dir():
            files.extend(sorted(path.glob(args.pattern)))
        elif path.exists():
            files.append(path)
        else:
            print(f"[warn] input not found: {path}", file=sys.stderr)
    if not files:
        print("no input contracts", file=sys.stderr)
        return 1

    out_root = Path(args.out_root)
    if not out_root.is_absolute():
        out_root = ROOT / out_root
    out_root.mkdir(parents=True, exist_ok=True)

    jobs = [(f, out_root / f.stem) for f in files]
    results: list[dict] = []
    started = datetime.now(timezone.utc)
    print(f"batch: {len(jobs)} contracts, mode={args.mode}, parser={args.parser_engine}, workers={args.workers}")
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_map = {
            pool.submit(
                _run_one,
                contract,
                out_dir,
                mode=args.mode,
                parser=args.parser_engine,
                timeout=args.timeout,
                skip_existing=args.skip_existing,
            ): contract
            for contract, out_dir in jobs
        }
        for future in as_completed(future_map):
            result = future.result()
            results.append(result)
            print(
                f"[{result['status']}] {result['file']} exit={result['exitCode']} "
                f"elapsed={result['elapsedSeconds']}s",
                flush=True,
            )
            if result["stderr"]:
                print("  stderr:", result["stderr"][:400].replace("\n", " | "), flush=True)
            if result["stdout"]:
                print("  stdout:", result["stdout"][:300].replace("\n", " | "), flush=True)

    results.sort(key=lambda item: item["file"])
    summary = {
        "startedAt": started.isoformat(),
        "finishedAt": datetime.now(timezone.utc).isoformat(),
        "mode": args.mode,
        "parser": args.parser_engine,
        "outRoot": str(out_root),
        "total": len(results),
        "ok": sum(1 for r in results if r["status"] in {"ok", "skipped"}),
        "failed": sum(1 for r in results if r["status"] not in {"ok", "skipped"}),
        "results": results,
    }
    summary_path = out_root / "batch_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"summary: {summary_path} (ok={summary['ok']}/{summary['total']})")
    return 0 if summary["failed"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
