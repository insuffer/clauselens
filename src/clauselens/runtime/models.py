"""Model configuration loading and Pydantic AI model resolution.

No custom provider abstraction: model identifiers are resolved by Pydantic AI's
own ``infer_model`` (OpenAI, Anthropic, Google, Groq, …) and credentials come
from the provider SDK's standard environment variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic_ai.models import Model, infer_model

from .budget import RuleBudget

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = ROOT_DIR / "configs" / "models.yaml"
DEFAULT_ENV_PATH = ROOT_DIR / ".env"


def load_local_env(path: str | Path | None = None, *, override: bool = False) -> dict[str, str]:
    """Load simple KEY=VALUE pairs from the project ``.env`` into ``os.environ``.

    Existing non-empty environment variables win unless ``override=True``.
    The file is optional; missing or empty values are ignored. This is a tiny
    parser (no interpolation) intentionally kept free of extra dependencies.
    """
    env_path = Path(path) if path else DEFAULT_ENV_PATH
    loaded: dict[str, str] = {}
    if not env_path.exists():
        return loaded
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return loaded
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not key or not value or not key.replace("_", "").isalnum():
            continue
        if override or not os.environ.get(key):
            os.environ[key] = value
            loaded[key] = value
    return loaded


@dataclass
class AgentModelConfig:
    model: str
    model_settings: dict[str, Any] = field(default_factory=dict)
    budget: RuleBudget = field(default_factory=RuleBudget)
    config_path: str | None = None
    agent_name: str = "rule_reviewer"


def load_agent_config(
    config_path: str | Path | None = None,
    *,
    model_override: str | None = None,
) -> AgentModelConfig:
    load_local_env()
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    agent_name = str(raw.get("default_agent") or "rule_reviewer")
    agents = raw.get("agents") or {}
    agent_cfg = agents.get(agent_name) or {}
    spec = (
        (model_override or "").strip()
        or os.environ.get("CLAUSELENS_MODEL", "").strip()
        or str(agent_cfg.get("model") or "openai-chat:gpt-4.1-mini")
    )
    settings = dict(agent_cfg.get("model_settings") or {})
    budget = RuleBudget.from_mapping(raw.get("budget") or {})
    return AgentModelConfig(
        model=spec,
        model_settings=settings,
        budget=budget,
        config_path=str(path) if path.exists() else None,
        agent_name=agent_name,
    )


def resolve_agent_model(spec: Model | str) -> Model:
    """Resolve a provider:model string through Pydantic AI's registry."""
    if isinstance(spec, Model):
        return spec
    load_local_env()
    try:
        return infer_model(spec)
    except Exception as exc:  # pragma: no cover - depends on installed providers / env
        raise RuntimeError(
            f"无法初始化模型 {spec!r}：{exc}。请确认已安装对应 provider 依赖，并设置其 API Key 环境变量"
            "（例如 OPENAI_API_KEY）；也可用 --model 或 CLAUSELENS_MODEL 指定其他模型。"
        ) from exc
