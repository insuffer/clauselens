"""Document layer: Docling adapter (optional) + builtin PyMuPDF/python-docx/TXT fallback.

The Runtime only consumes ``ParsedContract`` / ``ClauseNode`` from this module and
never imports Docling types directly.
"""

from __future__ import annotations

from .docling_adapter import (
    DOCLING_ADAPTER_VERSION,
    DoclingConversionError,
    DoclingUnavailable,
    docling_available,
    docling_version,
    parse_with_docling,
    parse_docling_document,
)
from .parser import (
    ClauseNode,
    DocumentRejected,
    ParsedContract,
    build_fallback_docling_artifact,
    extract_blocks,
    parse_contract_bytes,
    parse_contract_file,
    resolve_parser_engine,
)

__all__ = [
    "ClauseNode",
    "DOCLING_ADAPTER_VERSION",
    "DoclingConversionError",
    "DoclingUnavailable",
    "DocumentRejected",
    "ParsedContract",
    "build_fallback_docling_artifact",
    "docling_available",
    "docling_version",
    "extract_blocks",
    "parse_contract_bytes",
    "parse_contract_file",
    "parse_docling_document",
    "parse_with_docling",
    "resolve_parser_engine",
]
