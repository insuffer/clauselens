"""Offline guardrails for the test-suite: no accidental provider requests."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")


@pytest.fixture(autouse=True)
def block_provider_model_requests():
    """FunctionModel / TestModel still work; real provider models are blocked."""
    from pydantic_ai.models import override_allow_model_requests

    with override_allow_model_requests(False):
        yield
