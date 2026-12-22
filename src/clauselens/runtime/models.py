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
    try:
        return infer_model(spec)
    except Exception as exc:  # pragma: no cover - depends on installed providers / env
        raise RuntimeError(
            f"无法初始化模型 {spec!r}：{exc}。请确认已安装对应 provider 依赖，并设置其 API Key 环境变量"
            "（例如 OPENAI_API_KEY）；也可用 --model 或 CLAUSELENS_MODEL 指定其他模型。"
        ) from exc
