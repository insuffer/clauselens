"""Thin Docling adapter: ``DoclingDocument`` -> canonical text + clause tree.

Docling does the layout / heading / table parsing; this module only performs
the domain mapping the runtime needs:

* canonical text normalisation + ``offsetMap`` (canonical offsets -> Docling refs,
  page, bbox);
* clause tree assembly (Chinese ``第X条`` / ``第X章`` and English ``Article N``
  headings are detected deterministically; Docling ``section_header`` levels are
  used as a fallback);
* page provenance without fabricating page numbers for DOCX.

The adapter works on the plain JSON dict produced by ``DoclingDocument``
(``export_to_dict``), so unit tests can feed hand-written fixtures without
importing the heavy Docling stack. Docling itself is imported lazily.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..schemas import ARTIFACT_SCHEMA_VERSION
from .parser import (
    _CHAPTER_HEADING_RE,
    _CLAUSE_HEADING_RE,
    ClauseNode,
    DocumentRejected,
    ParsedContract,
    TextBlock,
    _extract_title,
    _is_chapter_heading,
    _is_clause_heading,
    _text_density,
    normalize_clause_number,
    normalize_text,
)

DOCLING_ADAPTER_VERSION = "docling-adapter/1.0.0"
DOCLING_FURNITURE_LABELS = {"page_header", "page_footer"}

_EN_ARTICLE_RE = re.compile(
    r"^\s*(?:Article|Clause|Section)\s+(\d+(?:\.\d+)*)\b\s*[.:：、\-]?\s*(.*)$",
    re.IGNORECASE,
)
_CN_SECTION_LEVEL_RE = re.compile(r"^\s*第\s*[0-9０-９一二三四五六七八九十百千零〇\.．]+\s*节")


class DoclingUnavailable(RuntimeError):
    """Docling is not installed in the current environment."""


class DoclingConversionError(RuntimeError):
    """Docling failed to convert the supplied document."""


@dataclass
class _HeadingInfo:
    kind: str  # article | chapter | en_article | section
    number: str | None
    title: str
    level: int


# ---------------------------------------------------------------------------
# Conversion (lazy Docling import)
# ---------------------------------------------------------------------------


def docling_version() -> str | None:
    try:
        import docling  # type: ignore[import-not-found]
    except Exception:
        return None
    return str(getattr(docling, "__version__", "unknown"))


def docling_available() -> bool:
    return docling_version() is not None


_CONVERTER: Any | None = None
_CONVERTER_LOCK = threading.Lock()


def _get_converter() -> Any:
    """Cache the Converter (and its loaded models) for the process lifetime."""
    global _CONVERTER
    if _CONVERTER is None:
        _CONVERTER = _build_converter()
    return _CONVERTER


def _build_converter() -> Any:
    from docling.datamodel.base_models import InputFormat  # type: ignore[import-not-found]
    from docling.datamodel.pipeline_options import (  # type: ignore[import-not-found]
        HeadingHierarchyOptions,
        PdfPipelineOptions,
    )
    from docling.document_converter import (  # type: ignore[import-not-found]
        DocumentConverter,
        PdfFormatOption,
    )

    pdf_options = PdfPipelineOptions()
    pdf_options.do_ocr = False  # v1: no OCR, scanned pages are rejected by the guard
    pdf_options.do_table_structure = True
    pdf_options.heading_hierarchy_options = HeadingHierarchyOptions(
        enabled=True,
        use_bookmarks=True,
        use_numbering=True,
        use_style=True,
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_options)}
    )


def convert_to_docling_dict(data: bytes, filename: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run Docling on raw PDF/DOCX bytes and return (document dict, meta)."""
    # Keep CLI output clean (Docling/torch/transformers progress bars go to stderr).
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    try:
        from docling_core.types.io import DocumentStream  # type: ignore[import-not-found]
    except Exception as exc:  # pragma: no cover - depends on optional extra
        raise DoclingUnavailable(
            "未安装 Docling。安装可选依赖：uv pip install \"clauselens[docling]\"（或 pip install docling）。"
        ) from exc

    version = docling_version()
    if version is None:  # pragma: no cover - guarded by caller / explicit engine
        raise DoclingUnavailable(
            "未安装 Docling。安装可选依赖：uv pip install \"clauselens[docling]\"（或 pip install docling）。"
        )
    try:
        stream = DocumentStream(name=Path(filename).name, stream=io.BytesIO(data))
        with _CONVERTER_LOCK:
            converter = _get_converter()
            result = converter.convert(stream, raises_on_error=True)
        doc_dict = result.document.export_to_dict()
    except Exception as exc:
        detail = str(exc).strip().replace("\n", " ")[:240]
        raise DoclingConversionError(f"{type(exc).__name__}: {detail}") from exc
    meta = {
        "doclingVersion": version,
        "adapterVersion": DOCLING_ADAPTER_VERSION,
        "doOcr": False,
        "doTableStructure": True,
        "headingHierarchy": True,
    }
    return doc_dict, meta


# ---------------------------------------------------------------------------
# Pure mapping from Docling JSON dict to ParsedContract
# ---------------------------------------------------------------------------


def _ref(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("$ref") or value.get("self_ref")
    return str(value) if isinstance(value, str) and value else None


def _children(node: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for child in node.get("children") or []:
        ref = _ref(child)
        if ref:
            out.append(ref)
        elif isinstance(child, dict) and child.get("self_ref"):
            out.append(str(child["self_ref"]))
    return out


def _normalise_bbox(prov: dict[str, Any], pages: dict[str, Any]) -> tuple[int | None, list[float] | None]:
    page_no = prov.get("page_no")
    if not isinstance(page_no, int):
        return None, None
    page = pages.get(str(page_no)) or pages.get(page_no)
    size = (page or {}).get("size") if isinstance(page, dict) else None
    bbox = prov.get("bbox")
    if not isinstance(size, dict) or not isinstance(bbox, dict):
        return page_no, None
    width = float(size.get("width") or 0)
    height = float(size.get("height") or 0)
    if width <= 0 or height <= 0:
        return page_no, None
    left = float(bbox.get("l", 0.0))
    right = float(bbox.get("r", 0.0))
    top = float(bbox.get("t", 0.0))
    bottom = float(bbox.get("b", 0.0))
    origin = str(bbox.get("coord_origin", "BOTTOMLEFT")).upper()
    if "TOP" in origin:
        y0, y1 = top / height, bottom / height
    else:  # Docling default: PDF bottom-left origin
        y0, y1 = 1.0 - top / height, 1.0 - bottom / height
    x0, x1 = left / width, right / width
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return page_no, [
        round(max(0.0, min(1.0, x0)), 4),
        round(max(0.0, min(1.0, y0)), 4),
        round(max(0.0, min(1.0, x1)), 4),
        round(max(0.0, min(1.0, y1)), 4),
    ]


def _first_provenance(item: dict[str, Any], pages: dict[str, Any]) -> tuple[int | None, list[float] | None]:
    for prov in item.get("prov") or []:
        if isinstance(prov, dict):
            page, bbox = _normalise_bbox(prov, pages)
            if page is not None:
                return page, bbox
    return None, None


def _table_row_texts(table: dict[str, Any]) -> list[str]:
    """Flatten a Docling table into deterministic row strings."""
    data = table.get("data") or {}
    cells = data.get("table_cells") or []
    if not cells:
        # Very old/minimal fixtures may only carry a markdown/text field.
        raw = str(table.get("text") or table.get("markdown") or "")
        rows = [normalize_text(line) for line in raw.splitlines()]
        return [row for row in rows if row]
    by_row: dict[int, list[tuple[int, str]]] = {}
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        row = int(cell.get("start_row_offset_idx", 0) or 0)
        col = int(cell.get("start_col_offset_idx", 0) or 0)
        text = normalize_text(str(cell.get("text") or "").replace("\n", " "))
        if text:
            by_row.setdefault(row, []).append((col, text))
    rows: list[str] = []
    for row_idx in sorted(by_row):
        ordered = [text for _, text in sorted(by_row[row_idx], key=lambda item: item[0])]
        deduped: list[str] = []
        for text in ordered:
            if not deduped or deduped[-1] != text:
                deduped.append(text)
        row_text = normalize_text(" | ".join(deduped))
        if row_text:
            rows.append(row_text)
    return rows


def _collect_blocks(doc: dict[str, Any]) -> tuple[list[TextBlock], list[str], int | None]:
    """Walk the Docling body tree in reading order, excluding furniture."""
    texts = {str(item.get("self_ref")): item for item in doc.get("texts") or [] if isinstance(item, dict)}
    tables = {str(item.get("self_ref")): item for item in doc.get("tables") or [] if isinstance(item, dict)}
    groups = {str(item.get("self_ref")): item for item in doc.get("groups") or [] if isinstance(item, dict)}
    pictures = {str(item.get("self_ref")): item for item in doc.get("pictures") or [] if isinstance(item, dict)}
    pages = doc.get("pages") or {}
    if isinstance(pages, list):
        pages = {str(p.get("page_no", i + 1)): p for i, p in enumerate(pages) if isinstance(p, dict)}
    elif not isinstance(pages, dict):
        pages = {}

    nodes: dict[str, dict[str, Any]] = {}
    nodes.update(groups)
    nodes.update(texts)
    nodes.update(tables)
    nodes.update(pictures)

    blocks: list[TextBlock] = []
    warnings: list[str] = []
    visited: set[str] = set()

    def _emit_text(ref: str, item: dict[str, Any]) -> None:
        raw = str(item.get("text") or "")
        normalized = normalize_text(raw)
        if not normalized:
            return
        page, bbox = _first_provenance(item, pages)
        blocks.append(
            TextBlock(
                text=normalized,
                page=page,
                bbox=bbox,
                block_id=ref,
                label=str(item.get("label") or "text"),
                level=int(item.get("level")) if isinstance(item.get("level"), int) else None,
            )
        )

    def _emit_table(ref: str, item: dict[str, Any]) -> None:
        rows = _table_row_texts(item)
        if not rows:
            return
        page, bbox = _first_provenance(item, pages)
        for row_text in rows:
            blocks.append(
                TextBlock(
                    text=row_text,
                    page=page,
                    bbox=bbox,
                    block_id=ref,
                    label="table",
                    level=None,
                )
            )

    def _walk(ref: str) -> None:
        if not ref or ref in visited:
            return
        visited.add(ref)
        node = nodes.get(ref)
        if node is None:
            return
        layer = str(node.get("content_layer") or "body")
        label = str(node.get("label") or "")
        if layer == "furniture" or label in DOCLING_FURNITURE_LABELS:
            return
        if ref in texts:
            _emit_text(ref, node)
        elif ref in tables:
            _emit_table(ref, node)
        for child_ref in _children(node):
            _walk(child_ref)

    body = doc.get("body")
    body_refs = _children(body) if isinstance(body, dict) else []
    for ref in body_refs:
        _walk(ref)

    # Guard against orphan body-layer items missing from the body tree: never
    # silently drop text (a dropped paragraph could turn into a false `missing`).
    def _index_no(ref: str) -> int:
        match = re.search(r"(\d+)$", ref)
        return int(match.group(1)) if match else -1

    for ref in sorted(texts, key=_index_no):
        item = texts[ref]
        if ref in visited or str(item.get("content_layer") or "body") == "furniture":
            continue
        _emit_text(ref, item)
        visited.add(ref)
    for ref in sorted(tables, key=_index_no):
        item = tables[ref]
        if ref in visited or str(item.get("content_layer") or "body") == "furniture":
            continue
        _emit_table(ref, item)
        visited.add(ref)

    page_numbers = [int(key) for key in pages if str(key).isdigit()]
    page_count = max(page_numbers) if page_numbers else None
    return blocks, warnings, page_count


# ---------------------------------------------------------------------------
# Heading detection and clause tree assembly
# ---------------------------------------------------------------------------


def _classify_heading(block: TextBlock) -> _HeadingInfo | None:
    text = block.text.strip()
    if not text:
        return None
    first_line = text.split("\n", 1)[0]
    if first_line != text:
        # Headings are standalone lines; multi-line blocks are body paragraphs.
        return None
    clause_match = _CLAUSE_HEADING_RE.match(text)
    if clause_match:
        number = normalize_clause_number(clause_match.group(1))
        return _HeadingInfo(
            kind="article",
            number=number,
            title=_extract_title(clause_match.group(2), []),
            level=len(number.split(".")) if "." in number else 1,
        )
    chapter_match = _CHAPTER_HEADING_RE.match(text)
    if chapter_match:
        number = normalize_clause_number(chapter_match.group(1))
        return _HeadingInfo(
            kind="chapter",
            number=number,
            title=(chapter_match.group(2) or "").strip(),
            level=1,
        )
    english_match = _EN_ARTICLE_RE.match(text)
    if english_match and len(text) <= 120:
        number = english_match.group(1)
        return _HeadingInfo(
            kind="en_article",
            number=number,
            title=(english_match.group(2) or "").strip(" .:：-"),
            level=len(number.split(".")) if "." in number else 1,
        )
    if block.label == "section_header":
        level = max(1, int(block.level or 1))
        title = re.sub(r"^[第]?\s*[0-9０-９一二三四五六七八九十百千零〇\.．]+\s*[章节条编部分]?\s*[、.．:：\-—]?\s*", "", text).strip()
        return _HeadingInfo(kind="section", number=None, title=title[:40] or text[:40], level=level)
    return None


@dataclass
class _Section:
    blocks: list[TextBlock]
    heading: _HeadingInfo | None


def _split_sections(blocks: list[TextBlock]) -> list[_Section]:
    sections: list[_Section] = []
    current: list[TextBlock] = []
    current_heading: _HeadingInfo | None = None
    for block in blocks:
        heading = _classify_heading(block)
        if heading is not None:
            if current or current_heading is not None:
                sections.append(_Section(blocks=current, heading=current_heading))
            current = [block]
            current_heading = heading
        else:
            current.append(block)
    if current or current_heading is not None:
        sections.append(_Section(blocks=current, heading=current_heading))
    return [section for section in sections if section.blocks]


def _assemble_clauses(blocks: list[TextBlock]) -> tuple[str, list[ClauseNode]]:
    sections = _split_sections(blocks)
    if not sections:
        raise DocumentRejected("未能从文档中提取到有效文本，请检查文件内容。", code="empty_document")

    canonical_parts: list[str] = []
    clauses: list[ClauseNode] = []
    cursor = 0
    seen_ids: dict[str, int] = {}
    auto_index = 0
    section_index = 0
    heading_stack: list[tuple[int, str]] = []

    def _unique(base: str) -> str:
        if base in seen_ids:
            seen_ids[base] += 1
            return f"{base}-{seen_ids[base]}"
        seen_ids[base] = 1
        return base

    for idx, section in enumerate(sections):
        is_last = idx == len(sections) - 1
        section_text = "\n".join(b.text for b in section.blocks)
        if not is_last:
            section_text += "\n"
        start = cursor
        end = start + len(section_text)
        cursor = end
        canonical_parts.append(section_text)

        first = section.blocks[0]
        heading_info = section.heading
        number: str | None = None
        parent_id: str | None = None
        own_text = first.text
        if heading_info is not None:
            level = max(1, heading_info.level)
            if heading_info.kind == "article":
                number = heading_info.number
                clause_id = _unique(f"s-{number}")
                title = heading_info.title or ""
                heading = f"第 {number} 条" + (f" {title}" if title else "")
                if "." in str(number):
                    parent_number = str(number).rsplit(".", 1)[0]
                    parent_id = f"s-{parent_number}" if f"s-{parent_number}" in seen_ids else None
            elif heading_info.kind == "en_article":
                number = heading_info.number
                raw_id = f"s-{number}"
                clause_id = _unique(raw_id)
                title = heading_info.title or ""
                heading = first.text[:80]
                if "." in str(number):
                    parent_number = str(number).rsplit(".", 1)[0]
                    parent_id = f"s-{parent_number}" if f"s-{parent_number}" in seen_ids else None
            elif heading_info.kind == "chapter":
                number = heading_info.number
                clause_id = _unique(f"s-chapter-{number}")
                number = None
                title = heading_info.title
                heading = first.text[:80]
                level = 1
            else:  # generic Docling section header
                section_index += 1
                clause_id = _unique(f"s-sec-{section_index}")
                title = heading_info.title
                heading = first.text[:80]
            # Flat-leaf tree with parent metadata from heading levels/numbers.
            if parent_id is None and level > 1:
                for stack_level, stack_id in reversed(heading_stack):
                    if stack_level < level and stack_id in seen_ids:
                        parent_id = stack_id
                        break
            own_start, own_end = start, start + len(own_text)
            kind = "section" if heading_info.kind == "section" else "clause"
            # Maintain a monotonic stack for section hierarchy metadata.
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, clause_id))
        else:
            if idx == 0 and not _is_clause_heading(first.text) and not _is_chapter_heading(first.text):
                clause_id = _unique("s-preamble")
                title = "合同首部"
                level = 1
                heading = first.text[:40]
                own_start, own_end = start, end
                kind = "clause"
            else:
                auto_index += 1
                clause_id = _unique(f"s-auto-{auto_index}")
                level = 1
                if len(first.text) <= 32 and "。" not in first.text and "；" not in first.text:
                    heading = first.text
                    title = re.sub(r"^[一二三四五六七八九十\d]+[、.．]\s*", "", first.text)[:20]
                else:
                    title = re.sub(r"^[一二三四五六七八九十\d]+[、.．]\s*", "", first.text)[:14]
                    heading = title or f"条款 {auto_index}"
                own_start, own_end = start, end
                kind = "clause"

        pages = [b.page for b in section.blocks if b.page is not None]
        first_bbox = next((b.bbox for b in section.blocks if b.bbox), None)
        block_ids: list[str] = []
        docling_refs: list[str] = []
        for block in section.blocks:
            if not block.block_id:
                continue
            if block.block_id not in block_ids:
                block_ids.append(block.block_id)
            ref = block.block_id if str(block.block_id).startswith("#/") else f"#/{block.block_id}"
            if ref not in docling_refs:
                docling_refs.append(ref)
        clauses.append(
            ClauseNode(
                id=clause_id,
                heading=heading[:120],
                title=title[:60],
                level=level,
                text=section_text,
                start=start,
                end=end,
                parent_id=parent_id,
                number=number,
                indexable=True,
                page_start=min(pages) if pages else None,
                page_end=max(pages) if pages else None,
                docling_refs=docling_refs,
                block_ids=block_ids,
                bbox_start=first_bbox,
                own_start=own_start,
                own_end=own_end,
                kind=kind,
            )
        )

    return "".join(canonical_parts), clauses


def _scanned_pages(blocks: list[TextBlock], page_count: int | None) -> list[int]:
    if not page_count:
        return []
    density: dict[int, int] = {p: 0 for p in range(1, page_count + 1)}
    for block in blocks:
        if block.page is None:
            continue
        density[block.page] = density.get(block.page, 0) + _text_density(block.text)
    return [page for page, count in sorted(density.items()) if count < 50]


def _offset_map(blocks: list[TextBlock]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = 0
    for block in blocks:
        start = cursor
        end = start + len(block.text)
        out.append(
            {
                "start": start,
                "end": end,
                "doclingRef": block.block_id,
                "label": block.label,
                "page": block.page,
                "bbox": block.bbox,
            }
        )
        cursor = end + 1  # canonical blocks are joined with "\n"
    return out


def parse_docling_document(
    doc_dict: dict[str, Any],
    *,
    filename: str,
    sha256: str,
    source_format: str,
    meta: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> ParsedContract:
    """Map an exported ``DoclingDocument`` dict into ``ParsedContract``."""
    meta = dict(meta or {})
    if not doc_dict or doc_dict.get("schema_name") != "DoclingDocument":
        raise DocumentRejected("Docling 输出不是合法的 DoclingDocument。", code="docling_invalid")
    blocks, collect_warnings, page_count = _collect_blocks(doc_dict)
    warnings_out = list(collect_warnings) + list(warnings or [])
    scanned = _scanned_pages(blocks, page_count)
    if scanned:
        listed = "、".join(str(p) for p in scanned[:12])
        suffix = " 等" if len(scanned) > 12 else ""
        raise DocumentRejected(
            f"检测到疑似扫描页或图片页（第 {listed}{suffix} 页，文本密度低于阈值）。"
            "为避免错误输出“缺失”结论，已拒绝本次审查；请上传文本型 PDF 或 DOCX。",
            code="scanned_pdf",
            pages=scanned,
        )
    if not blocks:
        raise DocumentRejected(
            "未从文档中提取到有效文本，可能是扫描件或空文档。本版本不启用 OCR，请上传文本型文件。",
            code="empty_document",
            pages=[],
        )

    canonical_text, clauses = _assemble_clauses(blocks)
    if page_count is None:
        # Never fabricate page numbers for DOCX/word processors.
        page_count = None
    parsed = ParsedContract(
        filename=Path(filename).name,
        source_format=source_format,
        sha256=sha256,
        canonical_text=canonical_text,
        clauses=clauses,
        page_count=page_count,
        scanned_pages=[],
        warnings=warnings_out,
        char_count=len(canonical_text),
        parser_engine="docling",
        parser_version=str(meta.get("doclingVersion") or "unknown"),
    )
    ok, errors = parsed.check_coverage()
    if not ok:
        raise DocumentRejected("条款树覆盖不变量校验失败：" + "；".join(errors[:3]), code="coverage_invariant_failed")

    artifact = {
        "schemaVersion": ARTIFACT_SCHEMA_VERSION,
        "provider": "docling",
        "adapterVersion": meta.get("adapterVersion") or DOCLING_ADAPTER_VERSION,
        "doclingVersion": meta.get("doclingVersion"),
        "sourceFormat": source_format,
        "sourceSha256": sha256,
        "pageCount": page_count,
        "canonicalText": canonical_text,
        "offsetMap": _offset_map(blocks),
        "doclingDocument": doc_dict,
        "scannedPages": [],
        "warnings": warnings_out,
        "config": {
            "doOcr": meta.get("doOcr", False),
            "doTableStructure": meta.get("doTableStructure", True),
            "headingHierarchy": meta.get("headingHierarchy", True),
            "adapterVersion": meta.get("adapterVersion") or DOCLING_ADAPTER_VERSION,
        },
        "note": "DoclingDocument -> 薄适配器：canonicalText / 条款树 / offsetMap / bbox；OCR 关闭，furniture 不进入正文。",
    }
    parsed.docling_artifact = artifact
    return parsed


def parse_with_docling(data: bytes, filename: str, *, sha256: str | None = None) -> ParsedContract:
    """Convert raw bytes with Docling and adapt the result."""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".pdf", ".docx"}:
        raise DocumentRejected("Docling 适配器仅用于 PDF / DOCX 文档。", code="unsupported_format")
    doc_dict, meta = convert_to_docling_dict(data, filename)
    digest = sha256 or hashlib.sha256(data).hexdigest()
    return parse_docling_document(
        doc_dict,
        filename=filename,
        sha256=digest,
        source_format=suffix.lstrip("."),
        meta=meta,
    )
