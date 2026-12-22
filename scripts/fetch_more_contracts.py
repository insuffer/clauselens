#!/usr/bin/env python
"""Download a second batch of official Chinese model contracts for agent testing.

Source: the same public GitHub mirror of the SAMR contract template library
(``xyaini/samr-contract-templates``, 597 official texts) used by
``fetch_external_contracts.py``. The mirror declares no extra license; the texts
are official model contracts published for reference. Files stay under ``data/``
(gitignored) and are NOT committed to this repository. The script records source
paths, hashes and the pinned commit in ``manifest.json``.

Usage:
    python scripts/fetch_more_contracts.py
    python scripts/fetch_more_contracts.py --out data/external/samr-more --force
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

# local_name -> (title/path keyword, extension)
TARGETS: dict[str, tuple[str, str]] = {
    "nds-data-broker-service-2025.docx": ("数据中介服务合同", ".docx"),
    "nds-data-processing-2025.docx": ("数据委托处理服务合同", ".docx"),
    "nds-data-provider-2025.docx": ("数据提供合同", ".docx"),
    "samr-urban-house-lease-2025.docx": ("城镇房屋租赁合同", ".docx"),
    "samr-commission-2025.docx": ("委托合同（市场监管总局2025版）", ".docx"),
    "samr-intermediary-2025.docx": ("中介合同", ".docx"),
    "samr-bailment-2025.docx": ("保管合同", ".docx"),
    "samr-agri-product-sale-2025.docx": ("农副产品买卖合同（市场监管总局2025版）", ".docx"),
    "mohurd-construction-design-2015.docx": ("建设工程设计合同（房屋建筑工程）", ".docx"),
    "mohurd-construction-supervision-2012.docx": ("建设工程监理合同", ".docx"),
    "mohurd-cost-consulting-2015.docx": ("建设工程造价咨询合同（住房城乡建设部、国家工商总局2015版）", ".docx"),
    "aic-ad-publishing-1992.docx": ("广告发布业务合同", ".docx"),
    "aic-processing-2000.docx": ("加工合同", ".docx"),
    "aic-factory-order-2000.docx": ("定作合同", ".docx"),
    "aic-warehousing-2000.docx": ("仓储合同", ".docx"),
    "samr-education-training-2021.docx": ("中小学生校外培训服务合同（教育部、市场监管总局2021版）", ".docx"),
    "mca-elderly-care-2016.docx": ("养老机构服务合同（民政部、国家工商总局2016版）", ".docx"),
    "shanghai-property-service-2023.docx": ("上海市物业服务合同", ".docx"),
    "yangtze-ecommerce-platform-service.docx": ("长三角区域电商平台服务合同", ".docx"),
    "jjj-chenglan-2024.docx": ("京津冀地区承揽合同", ".docx"),
    "beijing-driving-training-2024.docx": ("北京市机动车驾驶培训服务合同", ".docx"),
    "post-express-service-2008.docx": ("国内快递服务协议", ".docx"),
    "mohurd-home-decoration-2000.docx": ("家庭居室装饰装修工程施工合同", ".docx"),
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


def _find_path(blobs: list[dict], needle: str, suffix: str) -> str | None:
    matches = [
        x
        for x in blobs
        if x["path"].lower().endswith(suffix) and needle in x["path"]
    ]
    if not matches:
        return None
    return sorted(matches, key=lambda x: len(x["path"]))[0]["path"]


def fetch(out_dir: Path, *, commit: str, force: bool = False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = json.loads(
        _get(f"https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1").decode("utf-8")
    )
    blobs = [x for x in tree["tree"] if x["type"] == "blob"]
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
        # raw.githubusercontent.com is unstable on some networks; use the GitHub
        # contents API (base64 payload) as in fetch_external_contracts.py.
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
            "title": Path(repo_path).stem,
            "bytes": len(data),
            "sha256": digest,
            "source_url": f"https://github.com/{REPO}/blob/{commit}/{urllib.parse.quote(repo_path, safe='/')}",
        }
        print(f"[download] {local_name} <- {repo_path} ({len(data)} bytes, sha256={digest[:12]})")

    manifest.update(
        {
            "source_repo": f"https://github.com/{REPO}",
            "repo": REPO,
            "default_branch": "main",
            "commit": commit,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "note": (
                "国家市场监督管理总局合同示范文本库公开文本的 GitHub 镜像（第二批补充样本）；"
                "仓库未声明额外许可证。仅供本地解析/Agent 鲁棒性测试，data/ 已 gitignore，不提交到本仓库。"
            ),
            "files": [files_by_name[k] for k in sorted(files_by_name)],
        }
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="data/external/samr-more", help="output directory")
    parser.add_argument("--commit", default=PINNED_COMMIT, help="pinned upstream commit SHA")
    parser.add_argument("--force", action="store_true", help="re-download files that already exist")
    args = parser.parse_args()
    manifest = fetch(Path(args.out), commit=args.commit, force=args.force)
    print(f"manifest: {Path(args.out) / 'manifest.json'} ({len(manifest['files'])} files)")


if __name__ == "__main__":
    main()
