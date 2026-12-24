#!/usr/bin/env python
"""Download a clean P0-2D holdout batch of official Chinese model contracts.

These four texts are deliberately chosen from the public SAMR template mirror
at a pinned commit and were NOT part of the earlier 30 local dev documents.
Raw texts stay under gitignored ``data/external/p0-holdout-v1/``; only this
fetch script and the freeze metadata/annotation templates are tracked.

Usage:
    python scripts/fetch_p0_holdout_contracts.py
    python scripts/fetch_p0_holdout_contracts.py --force
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPO = "xyaini/samr-contract-templates"
PINNED_COMMIT = "7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5"
HEADERS = {"User-Agent": "ClauseLensData/0.4"}

# local_name -> (title/type, required path keywords)
TARGETS: dict[str, tuple[str, tuple[str, ...]]] = {
    "shandong-fitness-service-2025.docx": (
        "山东省体育健身服务合同（山东省2025版）",
        ("体育健身服务合同", "山东省2025版"),
    ),
    "zhejiang-furniture-custom-2023.docx": (
        "浙江省家具定制合同（浙江省2023版）",
        ("家具定制合同", "浙江省2023版"),
    ),
    "beijing-arts-training-2022.docx": (
        "北京市营利性文化艺术类校外培训服务合同（北京市2022版）",
        ("营利性文化艺术类校外培训服务合同", "北京市2022版"),
    ),
    "tianjin-exhibition-investment.docx": (
        "天津市展览会招商合同",
        ("展览会招商合同", "天津市"),
    ),
}


def _get(url: str, *, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def _find_path(blobs: list[str], keywords: tuple[str, ...]) -> str | None:
    matches = [p for p in blobs if p.lower().endswith(".docx") and all(k in p for k in keywords)]
    if not matches:
        return None
    return sorted(matches, key=lambda p: len(p))[0]


def fetch(out_dir: Path, *, commit: str, force: bool = False) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = json.loads(
        _get(f"https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1").decode("utf-8")
    )
    blobs = [x["path"] for x in tree["tree"] if x["type"] == "blob"]
    manifest_path = out_dir / "manifest.json"
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    files_by_name = {f["file"]: f for f in manifest.get("files", [])}
    for local_name, (title, keywords) in TARGETS.items():
        target = out_dir / local_name
        if target.exists() and local_name in files_by_name and not force:
            print(f"[skip] {local_name} ({target.stat().st_size} bytes)")
            continue
        repo_path = _find_path(blobs, keywords)
        if repo_path is None:
            print(f"[missing] {local_name}: no match for {keywords!r}")
            continue
        payload = json.loads(
            _get(
                f"https://api.github.com/repos/{REPO}/contents/"
                f"{urllib.parse.quote(repo_path, safe='')}?ref={commit}"
            ).decode("utf-8")
        )
        if not isinstance(payload, dict) or "content" not in payload:
            print(f"[error] {local_name}: unexpected GitHub contents payload")
            continue
        data = base64.b64decode(payload["content"])
        if not data.startswith(b"PK"):
            raise RuntimeError(f"{local_name}: downloaded payload is not a DOCX zip ({len(data)} bytes)")
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        files_by_name[local_name] = {
            "file": local_name,
            "repo_path": repo_path,
            "title": title,
            "bytes": len(data),
            "sha256": digest,
            "source_url": f"https://github.com/{REPO}/blob/{commit}/{urllib.parse.quote(repo_path, safe='/')}",
        }
        print(f"[download] {local_name} <- {repo_path} ({len(data)} bytes, sha256={digest[:12]})")

    manifest.update(
        {
            "source_repo": f"https://github.com/{REPO}",
            "repo": REPO,
            "commit": commit,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "purpose": "P0-2D clean silver holdout v1 (4 public template contracts not used in earlier dev/tuning batches).",
            "note": (
                "国家市场监督管理总局合同示范文本库公开文本的 GitHub 镜像；仓库未声明额外许可证。"
                "仅供本项目本地降级评测（silver set，替代证据），不提交原始外部文本到本仓库。"
            ),
            "files": [files_by_name[k] for k in sorted(files_by_name)],
        }
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "data" / "external" / "p0-holdout-v1"))
    parser.add_argument("--commit", default=PINNED_COMMIT)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    manifest = fetch(out, commit=args.commit, force=args.force)
    print(f"manifest: {out / 'manifest.json'} ({len(manifest.get('files', []))} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
