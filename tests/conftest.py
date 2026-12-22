"""Offline guardrails for the test-suite: no accidental provider requests."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
# Keep the test-suite hermetic: never pick up the developer's real project .env file.
os.environ.setdefault(
    "CLAUSELENS_ENV_FILE",
    str(Path(tempfile.gettempdir()) / "clauselens_tests_no_such_env_file"),
)


@pytest.fixture(autouse=True)
def block_provider_model_requests():
    """FunctionModel / TestModel still work; real provider models are blocked."""
    from pydantic_ai.models import override_allow_model_requests

    with override_allow_model_requests(False):
        yield
