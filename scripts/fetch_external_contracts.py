#!/usr/bin/env python
"""Download official Chinese model contracts for local external-data testing.

Source: public mirror ``xyaini/samr-contract-templates`` of the State Administration
for Market Regulation (SAMR) model contract library (全国合同示范文本库, 597 texts).
The mirror itself declares no extra license; the texts are official model contracts
published for reference. Downloaded files are therefore kept under ``data/`` (which
is gitignored) and are NOT committed to this repository. The script records source
paths, file hashes and the pinned commit in ``manifest.json`` for reproducibility.

Usage:
    python scripts/fetch_external_contracts.py
    python scripts/fetch_external_contracts.py --out data/external/samr --force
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

REPO = "xyaini/samr-contract-templates"
PINNED_COMMIT = "7d2bc7fd8668daa7387b3871ab5fe9062f45f1c5"
HEADERS = {"User-Agent": "ClauseLensData/0.4"}

# local_name -> (title keyword in repo path, preferred extension)
TARGETS: dict[str, tuple[str, str]] = {
    "beijing-office-lease-2022.pdf": ("北京市商业办公房屋租赁合同", ".pdf"),
    "shanghai-online-platform-service-2013.pdf": ("上海市网络交易平台经营服务合同", ".pdf"),
    "jingjinji-lease-2023.docx": ("京津冀地区租赁合同", ".docx"),
    "jingjinji-industrial-goods-sale-2023.docx": ("京津冀地区工业品买卖合同", ".docx"),
    "jingjinji-commission-2024.docx": ("京津冀地区委托合同", ".docx"),
    "jilin-house-lease.docx": ("吉林省市场监督管理厅 吉林省住房和城乡建设厅/房屋租赁合同", ".docx"),
    "nds-data-development-2025.docx": ("数据融合开发合同", ".docx"),
    "aqsiq-equipment-supervision-2010.docx": ("设备监理合同", ".docx"),
    "chenglan-2000.docx": ("国家工商总局/承揽合同", ".docx"),
}


def _get(url: str, *, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def _get_json(url: str) -> dict:
    return json.loads(_get(url).decode("utf-8"))


def _find_path(blobs: list[dict], needle: str, suffix: str) -> str | None:
    parts = [p for p in needle.split("/") if p]
    matches = [
        x for x in blobs
        if x["path"].lower().endswith(suffix) and all(p in x["path"] for p in parts)
    ]
    if not matches:
        return None
    return sorted(matches, key=lambda x: len(x["path"]))[0]["path"]


def fetch(out_dir: Path, *, commit: str, force: bool = False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1")
    blobs = [x for x in tree["tree"] if x["type"] == "blob"]
    commit_info = _get_json(f"https://api.github.com/repos/{REPO}/commits/{commit}")
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    files_by_name = {f["file"]: f for f in manifest.get("files", [])}

    for local_name, (needle, suffix) in TARGETS.items():
        target = out_dir / local_name
        if target.exists() and local_name in files_by_name and not force:
            print(f"[skip] {local_name} (exists, {target.stat().st_size} bytes)")
            continue
        repo_path = _find_path(blobs, needle, suffix)
        if repo_path is None:
            print(f"[missing] {local_name}: no match for {needle!r} {suffix}")
            continue
        payload = _get_json(
            f"https://api.github.com/repos/{REPO}/contents/"
            f"{urllib.parse.quote(repo_path, safe='')}?ref={commit}"
        )
        if not isinstance(payload, dict) or "content" not in payload:
            print(f"[error] {local_name}: unexpected GitHub contents payload")
            continue
        data = base64.b64decode(payload["content"])
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        files_by_name[local_name] = {
            "file": local_name,
            "repo_path": repo_path,
            "title": Path(repo_path).stem,
            "bytes": len(data),
            "sha256": digest,
            "source_url": f"https://github.com/{REPO}/blob/{commit}/{urllib.parse.quote(repo_path)}",
        }
        print(f"[download] {local_name} <- {repo_path} ({len(data)} bytes, sha256={digest[:12]})")

    manifest.update(
        {
            "source_repo": f"https://github.com/{REPO}",
            "repo": REPO,
            "default_branch": "main",
            "commit": commit,
            "commit_date": commit_info.get("commit", {}).get("committer", {}).get("date"),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "note": (
                "国家市场监督管理总局合同示范文本库公开文本的 GitHub 镜像；仓库未声明额外许可证。"
                "仅供本地解析/审查鲁棒性测试，data/ 已 gitignore，不提交到本仓库。"
            ),
            "files": [files_by_name[k] for k in sorted(files_by_name)],
        }
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="data/external/samr", help="output directory (default: data/external/samr)")
    parser.add_argument("--commit", default=PINNED_COMMIT, help="pinned upstream commit SHA")
    parser.add_argument("--force", action="store_true", help="re-download files that already exist")
    args = parser.parse_args()
    manifest = fetch(Path(args.out), commit=args.commit, force=args.force)
    print(f"manifest: {Path(args.out) / 'manifest.json'} ({len(manifest['files'])} files)")


if __name__ == "__main__":
    main()
