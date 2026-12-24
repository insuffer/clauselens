"""Model configuration loading and Pydantic AI model resolution.

No custom provider abstraction: model identifiers are resolved by Pydantic AI's
own ``infer_model`` (OpenAI, Anthropic, Google, Groq, …) and credentials come
from the provider SDK's standard environment variables.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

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
    env_path = Path(path) if path else Path(os.environ.get("CLAUSELENS_ENV_FILE") or DEFAULT_ENV_PATH)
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
    critic_enabled: bool = False
    critic_model: str | None = None


def load_agent_config(
    config_path: str | Path | None = None,
    *,
    model_override: str | None = None,
) -> AgentModelConfig:
    load_local_env()
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if path.exists():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"models 配置顶层必须为映射（mapping），当前为 {type(loaded).__name__}：{path}")
        raw = loaded
    agent_name = str(raw.get("default_agent") or "rule_reviewer")
    agents = raw.get("agents") or {}
    if not isinstance(agents, dict):
        raise ValueError("models 配置 agents 必须为映射")
    agent_cfg = agents.get(agent_name) or {}
    if not isinstance(agent_cfg, dict):
        raise ValueError(f"models 配置 agents.{agent_name} 必须为映射")
    if agent_cfg.get("model") is not None and not isinstance(agent_cfg.get("model"), str):
        raise ValueError(f"models 配置 agents.{agent_name}.model 必须为字符串")
    if agent_cfg.get("model_settings") is not None and not isinstance(agent_cfg.get("model_settings"), dict):
        raise ValueError(f"models 配置 agents.{agent_name}.model_settings 必须为映射")
    if raw.get("budget") is not None and not isinstance(raw.get("budget"), dict):
        raise ValueError("models 配置 budget 必须为映射")
    spec = (
        (model_override or "").strip()
        or os.environ.get("CLAUSELENS_MODEL", "").strip()
        or str(agent_cfg.get("model") or "openai-chat:gpt-4.1-mini")
    )
    settings = dict(agent_cfg.get("model_settings") or {})
    budget = RuleBudget.from_mapping(raw.get("budget") or {}).with_env_overrides()
    critic_cfg = raw.get("critic") or {}
    critic_model_raw = critic_cfg.get("model") if isinstance(critic_cfg, dict) else None
    critic_model = str(critic_model_raw).strip() if critic_model_raw else None
    return AgentModelConfig(
        model=spec,
        model_settings=settings,
        budget=budget,
        config_path=str(path) if path.exists() else None,
        agent_name=agent_name,
        critic_enabled=bool(critic_cfg.get("enabled", False)) if isinstance(critic_cfg, dict) else False,
        critic_model=critic_model or None,
    )


def _normalize_opencode_base_url(base_url: str) -> str:
    """OpenAI SDK expects the versioned base, e.g. ``/inference/go/openai/v1``.

    Accept both the Console "Base URL" form (``https://opencode.ai/inference/go``)
    and the full OpenAI-compatible prefix, normalising to the latter.
    """
    parts = urlsplit(base_url.strip())
    path = parts.path.rstrip("/")
    if parts.netloc.endswith("opencode.ai") and path.startswith("/inference") and not path.endswith("/openai/v1"):
        path = path + "/openai/v1"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def _build_opencode_go_model(spec: str, base_url: str, api_key: str | None) -> Model:
    """Build an OpenAIChatModel with the headers required by OpenCode Go.

    Go requires a stable ``x-opencode-session`` per conversation and a client
    User-Agent; one model instance (one review session) shares these default headers.
    """
    if not api_key:
        raise RuntimeError(
            "OpenCode Go 需要 OPENAI_API_KEY（Console 的 oc_sk_... 个人/服务账号 Key）；请在 .env 中填写。"
        )
    model_id = spec.split(":", 1)[1] if ":" in spec else spec
    if not model_id:
        raise RuntimeError(f"无法从模型标识 {spec!r} 解析模型名。")
    try:
        from openai import AsyncOpenAI
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
    except Exception as exc:  # pragma: no cover - optional dependency guard
        raise RuntimeError(
            "使用 OpenCode Go 需要安装 openai 依赖：uv pip install \"pydantic-ai-slim[openai]\"。"
        ) from exc
    normalized_base = _normalize_opencode_base_url(base_url)
    session_id = "ses_" + secrets.token_hex(12)
    client = AsyncOpenAI(
        api_key=api_key,
        base_url=normalized_base,
        default_headers={
            "User-Agent": "ClauseLens/0.4.1",
            "x-opencode-session": session_id,
        },
    )
    provider = OpenAIProvider(openai_client=client)
    return OpenAIChatModel(model_name=model_id, provider=provider)


def resolve_agent_model(spec: Model | str) -> Model:
    """Resolve a provider:model string through Pydantic AI's registry.

    OpenCode Go endpoints (``https://opencode.ai/inference/go``) are routed through
    Pydantic AI's own ``OpenAIChatModel`` + ``OpenAIProvider`` with the mandatory
    ``x-opencode-session`` / User-Agent headers; everything else goes through
    ``infer_model`` (OpenAI, Anthropic, Google, …).
    """
    if isinstance(spec, Model):
        return spec
    load_local_env()
    base_url = (os.environ.get("OPENAI_BASE_URL") or "").strip()
    if (
        base_url
        and isinstance(spec, str)
        and spec.startswith(("openai-chat:", "openai:"))
        and "opencode.ai" in urlsplit(base_url).netloc
        and "/inference" in urlsplit(base_url).path
    ):
        return _build_opencode_go_model(spec, base_url, os.environ.get("OPENAI_API_KEY"))
    try:
        return infer_model(spec)
    except Exception as exc:  # pragma: no cover - depends on installed providers / env
        raise RuntimeError(
            f"无法初始化模型 {spec!r}：{exc}。请确认已安装对应 provider 依赖，并设置其 API Key 环境变量"
            "（例如 OPENAI_API_KEY）；也可用 --model 或 CLAUSELENS_MODEL 指定其他模型。"
        ) from exc
