"""Docling-free fallback document layer: PDF/DOCX/TXT -> canonical text + clause tree.

The Runtime only consumes ``ParsedContract`` / ``ClauseNode`` from this module. A
Docling-backed adapter can be dropped in later without touching the review engine.
"""

from __future__ import annotations

from .parser import (
    ClauseNode,
    DocumentRejected,
    ParsedContract,
    extract_blocks,
    parse_contract_bytes,
    parse_contract_file,
)

__all__ = [
    "ClauseNode",
    "DocumentRejected",
    "ParsedContract",
    "extract_blocks",
    "parse_contract_bytes",
    "parse_contract_file",
]
