"""Playbook loading, validation and hashing."""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

import yaml

from ..schemas import Playbook

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_PLAYBOOK = "vendor-purchase-cn.yaml"


def playbook_dir() -> Path:
    override = os.environ.get("CLAUSELENS_PLAYBOOK_DIR")
    return Path(override) if override else ROOT_DIR / "playbooks"


def load_playbook(path_or_id: str | Path | None = None) -> Playbook:
    """Load and validate a playbook YAML.

    Accepts an explicit file path, a playbook id (e.g. ``vendor-purchase-cn``), or
    ``None`` for the default helper playbook.
    """
    if path_or_id is None:
        path = playbook_dir() / DEFAULT_PLAYBOOK
    else:
        candidate = Path(path_or_id)
        if candidate.exists():
            path = candidate
        else:
            name = str(path_or_id)
            path = playbook_dir() / (name if name.endswith((".yaml", ".yml")) else f"{name}.yaml")
    if not path.exists():
        raise FileNotFoundError(f"playbook not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Playbook.model_validate(raw)


@lru_cache(maxsize=8)
def _cached_default_playbook() -> Playbook:
    return load_playbook(None)


def default_playbook() -> Playbook:
    return _cached_default_playbook().model_copy(deep=True)


def playbook_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
