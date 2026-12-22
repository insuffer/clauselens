"""Model-free Pydantic AI trajectory fixtures for dev / regression.

These fixtures use ``FunctionModel`` (unaffected by ``ALLOW_MODEL_REQUESTS=False``)
to drive the real Agent runtime through typed tool calls and capture retries,
budget exhaustion and verifier rejections without network or API keys.
"""

from .agent_trajectories import (
    SAMPLE_RULE_SCRIPTS,
    scripted_sample_agent_model,
)

__all__ = ["SAMPLE_RULE_SCRIPTS", "scripted_sample_agent_model"]
