"""Deterministic review engine.

This module is the offline, auditable core behind the web workbench. It executes the
same atomically-scoped rules as the LLM runtime, but decides them with explicit
handlers so the demo works with zero API keys. Every finding still goes through the
evidence protocol, coverage policy and ``validate_finding_against_rule`` checks.
"""

from .reviewer import CATEGORY_LABELS, ReviewOutcome, review_contract

__all__ = ["CATEGORY_LABELS", "ReviewOutcome", "review_contract"]
