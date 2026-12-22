#!/usr/bin/env python
"""Download public online contract datasets for local testing (into gitignored ``data/external``).

Datasets
--------
- ``cuad``     : theatticusproject/cuad via hf-mirror (CC-BY-4.0) — 510 real SEC contracts
                 with 41 clause categories and expert answer spans (CUAD_v1.json + 3 PDFs).
- ``ccl-drr``  : im1129/CCL-DRR via codeload (MIT) — Chinese clause/legal-article/risk dataset
                 (train/dev/test JSON + 4,327 candidate laws).
- ``crrbench`` : TimeOverflow/CRRBench via codeload (code MIT; dataset announced for academic
                 research use only) — 40 English Markdown contracts, 20 review points, 800 labels.

Nothing is committed: files live under ``data/`` (gitignored) and each dataset gets a
``manifest.json`` with source URL, license note, size and SHA-256.

Usage:
    python scripts/fetch_online_datasets.py
    python scripts/fetch_online_datasets.py --datasets cuad ccl-drr crrbench --force
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

HEADERS = {"User-Agent": "ClauseLensData/0.4"}
ROOT = Path("data/external")

CUAD_JSON_URL = "https://hf-mirror.com/datasets/theatticusproject/cuad/resolve/main/CUAD_v1/CUAD_v1.json"
CUAD_PDFS = {
    "web-hosting-1997.pdf": "CUAD_v1/full_contract_pdf/Part_III/Hosting/GALACTICOMMTECHNOLOGIESINC_11_07_1997-EX-10.46-WEB HOSTING AGREEMENT.PDF",
    "cooperation-2014.pdf": "CUAD_v1/full_contract_pdf/Part_III/Collaboration/SPIENERGYCO,LTD_07_10_2014-EX-10-Cooperation Agreement of 50MWp Photovoltaic Grid-connected Power Generation Project in Yangqiao of~1.PDF",
    "endorsement-2000.pdf": "CUAD_v1/full_contract_pdf/Part_II/Commercial Contracts (Part II-A)/Endorsement/WOMENSGOLFUNLIMITEDINC_03_29_2000-EX-10.13-ENDORSEMENT AGREEMENT - Intellectual Property Rights                 Confidentiality and Non-Use Obligations Agreement.pdf",
}
CCL_DRR_URL = "https://codeload.github.com/im1129/CCL-DRR/zip/refs/heads/main"
CRRBENCH_URL = "https://codeload.github.com/TimeOverflow/CRRBench/zip/refs/heads/main"

MIN_SIZES = {"cuad": 30_000_000, "ccl-drr": 3_000_000, "crrbench": 100_000}


def _download(url: str, path: Path, *, retries: int = 3, timeout: int = 180) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            tmp = path.with_suffix(path.suffix + ".part")
            total = 0
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    total += len(chunk)
            tmp.replace(path)
            return total
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"download failed for {url}: {last}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_manifest(dataset: str, payload: dict) -> None:
    out = ROOT / dataset / "manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[manifest] {out}")


def fetch_cuad(force: bool = False) -> None:
    base = ROOT / "cuad"
    target = base / "CUAD_v1.json"
    if force or not target.exists() or target.stat().st_size < MIN_SIZES["cuad"]:
        n = _download(CUAD_JSON_URL, target)
        print(f"[cuad] CUAD_v1.json {n} bytes")
    else:
        print(f"[cuad] exists CUAD_v1.json ({target.stat().st_size} bytes)")
    pdf_entries = []
    for local, remote in CUAD_PDFS.items():
        p = base / "pdfs" / local
        if force or not p.exists():
            url = "https://hf-mirror.com/datasets/theatticusproject/cuad/resolve/main/" + urllib.parse.quote(remote, safe="/")
            n = _download(url, p, timeout=60)
            print(f"[cuad] {local} {n} bytes")
        pdf_entries.append({"file": f"pdfs/{local}", "remote": remote, "bytes": p.stat().st_size, "sha256": _sha256(p)})
    _write_manifest(
        "cuad",
        {
            "dataset": "theatticusproject/cuad",
            "source_url": CUAD_JSON_URL,
            "license": "CC-BY-4.0",
            "citation": "Hendrycks et al. (2021) CUAD: An Expert-Annotated NLP Dataset for Legal Contract Review",
            "file": "CUAD_v1.json",
            "bytes": target.stat().st_size,
            "sha256": _sha256(target),
            "pdfs": pdf_entries,
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "note": "English SEC contracts + expert clause annotations; kept under data/ (gitignored), not committed.",
        },
    )


def _fetch_zip_dataset(name: str, url: str, *, license_note: str, min_size: int, force: bool) -> Path:
    base = ROOT / name
    zip_path = base / "repo.zip"
    extract_dir = base / "extracted"
    if force or not zip_path.exists() or zip_path.stat().st_size < min_size:
        n = _download(url, zip_path)
        print(f"[{name}] repo.zip {n} bytes")
        if extract_dir.exists():
            import shutil

            shutil.rmtree(extract_dir)
    else:
        print(f"[{name}] exists repo.zip ({zip_path.stat().st_size} bytes)")
    if not extract_dir.exists():
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(extract_dir)
    _write_manifest(
        name,
        {
            "dataset": name,
            "source_url": url,
            "license": license_note,
            "file": "repo.zip",
            "bytes": zip_path.stat().st_size,
            "sha256": _sha256(zip_path),
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "note": "Kept under data/ (gitignored), not committed.",
        },
    )
    return extract_dir


def fetch_ccl_drr(force: bool = False) -> None:
    _fetch_zip_dataset(
        "ccl-drr",
        CCL_DRR_URL,
        license_note="MIT (dataset); see extracted/CCL-DRR-main/LICENSE",
        min_size=MIN_SIZES["ccl-drr"],
        force=force,
    )


def fetch_crrbench(force: bool = False) -> None:
    _fetch_zip_dataset(
        "crrbench",
        CRRBENCH_URL,
        license_note="MIT (repository code); README states dataset is for academic research purposes only",
        min_size=MIN_SIZES["crrbench"],
        force=force,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=["cuad", "ccl-drr", "crrbench", "all"],
        default=["all"],
        help="datasets to fetch (default: all)",
    )
    parser.add_argument("--force", action="store_true", help="re-download even if files exist")
    args = parser.parse_args()
    selected = ["cuad", "ccl-drr", "crrbench"] if "all" in args.datasets else args.datasets
    if "cuad" in selected:
        fetch_cuad(force=args.force)
    if "ccl-drr" in selected:
        fetch_ccl_drr(force=args.force)
    if "crrbench" in selected:
        fetch_crrbench(force=args.force)
    print("done")


if __name__ == "__main__":
    main()
