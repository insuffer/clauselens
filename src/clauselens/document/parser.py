"""Document parsing with deterministic layout-lite fallbacks.

Parsing order:
* PDF  -> PyMuPDF text blocks, page provenance (page number + normalised bbox)
* DOCX -> python-docx paragraphs and tables (no fabricated page numbers)
* TXT / MD -> paragraph blocks

The parser guards against scanned/encrypted PDFs and produces a clause tree whose
leaf spans tile ``canonical_text`` without gaps or overlaps.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .tables import merge_cross_page_tables

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".markdown"}
MAX_FILE_BYTES = 50 * 1024 * 1024
# Decompression/structure amplification caps: a small compressed file must
# not expand into unbounded CPU/memory (PDF flate bombs, DOCX gridSpan).
MAX_EXTRACTED_CHARS = 2_000_000
MAX_CLAUSES = 5_000
MAX_PDF_PAGES = 1_000
MAX_DOCX_PART_BYTES = 32 * 1024 * 1024
MAX_TABLE_ROWS = 2_000
MAX_TABLE_COLS = 64

_CLAUSE_HEADING_RE = re.compile(
    r"^\s*第\s*([0-9０-９一二三四五六七八九十百千零〇\.．]+)\s*条(?:\s*[、.．:：\-—·]?\s*(.*))?$"
)
_CHAPTER_HEADING_RE = re.compile(
    r"^\s*第\s*([0-9０-９一二三四五六七八九十百千零〇]+)\s*[章节编部分]\s*(.*)$"
)
_CN_NUMERAL_RE = re.compile(r"[一二三四五六七八九十百千零〇]+")
# Fallback for official Chinese contract templates that use "一、二、三、" as
# top-level section headings instead of "第一条". Only applied when the document
# has no "第X条" headings at all and at least two such headings exist.
_CN_SECTION_HEADING_RE = re.compile(r"^\s*([一二三四五六七八九十百]+)\s*、\s*(\S.*\S|\S)\s*$")

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


class DocumentRejected(ValueError):
    """Raised when a document cannot be safely parsed (encrypted, scanned, empty)."""

    def __init__(self, message: str, *, code: str = "document_rejected", pages: list[int] | None = None):
        super().__init__(message)
        self.code = code
        self.pages = pages or []


@dataclass
class TextBlock:
    text: str
    page: int | None = None
    bbox: list[float] | None = None
    block_id: str | None = None
    label: str = "text"
    level: int | None = None


@dataclass
class ClauseNode:
    id: str
    heading: str
    title: str
    level: int
    text: str
    start: int
    end: int
    parent_id: str | None = None
    number: str | None = None
    indexable: bool = True
    page_start: int | None = None
    page_end: int | None = None
    docling_refs: list[str] = field(default_factory=list)
    block_ids: list[str] = field(default_factory=list)
    bbox_start: list[float] | None = None
    own_start: int | None = None
    own_end: int | None = None
    kind: str = "clause"

    @property
    def clause_label(self) -> str:
        if self.number:
            return f"第 {self.number} 条"
        return self.heading[:18] or self.id

    @property
    def body_text(self) -> str:
        """Clause text without a heading-only first line (if the heading is on its own line).

        If the first line already carries body content (e.g. DOCX ``第四十五条 当事人可以…。``)
        it must be kept together with the remaining lines: stripping it would silently drop
        the entire substantive sentence.
        """
        text = self.text.strip()
        if "\n" in text:
            first, rest = text.split("\n", 1)
            first_stripped = first.strip()
            if (
                rest.strip()
                and len(first_stripped) <= 60
                and not re.search(r"[。；;！？]", first_stripped)
            ):
                return rest.strip()
        return text

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParsedContract:
    filename: str
    source_format: str
    sha256: str
    canonical_text: str
    clauses: list[ClauseNode]
    page_count: int | None = None
    scanned_pages: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    char_count: int = 0
    cue_terms: list[str] = field(default_factory=list)
    parser_engine: str = "builtin"
    parser_version: str = "0.4.1"
    docling_artifact: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    # True only when --allow-partial let scanned/image pages through unreviewed.
    partial: bool = False

    def leaf_clauses(self) -> list[ClauseNode]:
        return [c for c in self.clauses if c.indexable]

    def clause(self, clause_id: str) -> ClauseNode | None:
        for c in self.clauses:
            if c.id == clause_id:
                return c
        return None

    def outline(self) -> list[dict[str, Any]]:
        return [
            {
                "id": c.id,
                "heading": c.heading,
                "level": c.level,
                "chars": c.end - c.start,
                "pageStart": c.page_start,
                "pageEnd": c.page_end,
            }
            for c in self.leaf_clauses()
        ]

    def check_coverage(self) -> tuple[bool, list[str]]:
        """Hard invariant: leaf spans tile canonical_text with no gap or overlap."""
        leaves = sorted(self.leaf_clauses(), key=lambda c: c.start)
        errors: list[str] = []
        if not leaves:
            return False, ["no leaf clauses"]
        if leaves[0].start != 0:
            errors.append(f"first leaf starts at {leaves[0].start}, expected 0")
        cursor = 0
        for leaf in leaves:
            if leaf.start != cursor:
                kind = "gap" if leaf.start > cursor else "overlap"
                errors.append(f"{kind} before {leaf.id}: cursor={cursor}, start={leaf.start}")
            if leaf.end <= leaf.start:
                errors.append(f"empty span at {leaf.id}")
            cursor = max(cursor, leaf.end)
            if self.canonical_text[leaf.start : leaf.end] != leaf.text:
                errors.append(f"text slice mismatch at {leaf.id}")
        if cursor != len(self.canonical_text):
            errors.append(f"last leaf ends at {cursor}, canonical length is {len(self.canonical_text)}")
        return (not errors), errors

    def to_tree_json(self) -> dict[str, Any]:
        return {
            "schemaVersion": "1.0.0",
            "canonicalLength": len(self.canonical_text),
            "sourceFormat": self.source_format,
            "pageCount": self.page_count,
            "parserEngine": self.parser_engine,
            "parserVersion": self.parser_version,
            "coverageValid": self.check_coverage()[0],
            "clauses": [c.to_dict() for c in self.clauses],
        }


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def normalize_text(text: str) -> str:
    """NFKC, unify punctuation, normalise whitespace and de-hyphenate line endings."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    # Strip XML-1.0-illegal control chars: they poison DOCX export later.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "").replace("\ufeff", "").replace("\u00ad", "")
    text = re.sub(r"[\u2018\u2019\u201a\u201b\u2032]", "'", text)
    text = re.sub(r"[\u201c\u201d\u201e\u201f\u2033]", '"', text)
    text = re.sub(r"[\u2013\u2014\u2015]", "-", text)
    text = text.replace("……", "...")
    text = re.sub(r"-\n(?=\w)", "", text)  # line-end hyphenation
    lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    return _restore_cjk_punctuation("\n".join(lines))


def _restore_cjk_punctuation(text: str) -> str:
    """NFKC folds Chinese punctuation to ASCII; restore readable Chinese punctuation."""
    # Keep decimal points, thousands separators and ratios intact.
    text = re.sub(r"(?<!\d),(?!\d)|(?<=\d),(?!\d)|(?<!\d),(?=\d)", "，", text)
    text = text.replace(";", "；")
    text = re.sub(r"(?<!\d):(?!\d)|(?<=\d):(?!\d)|(?<!\d):(?=\d)", "：", text)
    text = re.sub(r"\(([^()]*[\u4e00-\u9fff][^()]*)\)", r"（\1）", text)
    # Parentheses wrapping numbers in a Chinese sentence, e.g. "三十(30)日".
    text = re.sub(r"(?<=[\u4e00-\u9fff])\(([^()]{1,30})\)", r"（\1）", text)
    text = re.sub(r"\(([^()]{1,30})\)(?=[\u4e00-\u9fff])", r"（\1）", text)
    return text


def _cn_to_int(raw: str) -> int | None:
    """Convert Chinese numerals (up to thousands) to integers."""
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if not _CN_NUMERAL_RE.fullmatch(raw):
        return None
    total = 0
    section = 0
    number = 0
    for char in raw:
        if char in _CN_DIGITS:
            number = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            unit = _CN_UNITS[char]
            if number == 0 and unit == 10:
                number = 1
            section += number * unit
            number = 0
    total += section + number
    return total


def normalize_clause_number(raw: str) -> str:
    cleaned = raw.replace("．", ".").replace("。", ".").strip()
    if "." in cleaned:
        parts = [p for p in cleaned.split(".") if p]
        normalized_parts = []
        for part in parts:
            if part.isdigit():
                normalized_parts.append(str(int(part)))
            else:
                val = _cn_to_int(part)
                normalized_parts.append(str(val) if val is not None else part)
        return ".".join(normalized_parts)
    if cleaned.isdigit():
        return str(int(cleaned))
    val = _cn_to_int(cleaned)
    return str(val) if val is not None else cleaned


def _extract_title(rest: str | None, body_lines: list[str]) -> str:
    candidate = (rest or "").strip()
    candidate = re.sub(r"^[【\[（(]\s*", "", candidate)
    candidate = re.sub(r"\s*[】\]）)]$", "", candidate)
    candidate = candidate.strip(" ：:、.．-")
    if candidate and len(candidate) <= 24 and "。" not in candidate and "；" not in candidate:
        return candidate
    # DOCX/PDF sometimes put "【知识产权归属】" on its own line after the article marker.
    if body_lines:
        first = body_lines[0].strip()
        bracket = re.match(r"^[【\[]\s*([^】\]]{2,20})\s*[】\]]", first)
        if bracket:
            return bracket.group(1).strip()
    return ""


# ---------------------------------------------------------------------------
# Format extractors
# ---------------------------------------------------------------------------


def _extract_pdf(data: bytes) -> tuple[list[TextBlock], int, list[int], list[str]]:
    try:
        import pymupdf
    except Exception as exc:  # pragma: no cover - dependency guard
        raise DocumentRejected("当前环境缺少 PDF 解析组件，无法读取该文件。", code="parser_unavailable") from exc

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise DocumentRejected("PDF 文件已损坏或格式不受支持，无法解析。", code="invalid_pdf") from exc

    if doc.needs_pass:
        doc.close()
        raise DocumentRejected("PDF 已加密，无法读取正文。请上传未加密的合同文件。", code="encrypted")

    blocks: list[TextBlock] = []
    scanned_pages: list[int] = []
    warnings: list[str] = []
    page_count = doc.page_count
    if page_count > MAX_PDF_PAGES:
        doc.close()
        raise DocumentRejected(f"PDF 页数超过 {MAX_PDF_PAGES} 页上限，请拆分后重新上传。", code="too_large")
    extracted_chars = 0
    try:
        for page_index in range(page_count):
            page = doc.load_page(page_index)
            page_no = page_index + 1
            rect = page.rect
            width = float(rect.width) or 1.0
            height = float(rect.height) or 1.0
            raw_blocks = page.get_text("blocks")
            page_blocks: list[TextBlock] = []
            page_text = ""
            for b in raw_blocks:
                if len(b) < 7 or b[6] != 0:
                    continue
                x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4]
                # PDF text blocks may contain hard line breaks; collapse into a paragraph.
                lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
                if not lines:
                    continue
                joined = "".join(lines) if _mostly_cjk(lines) else " ".join(lines)
                normalized = normalize_text(joined)
                if not normalized:
                    continue
                page_text += normalized
                page_blocks.append(
                    TextBlock(
                        text=normalized,
                        page=page_no,
                        bbox=[
                            round(max(0.0, min(1.0, float(x0) / width)), 4),
                            round(max(0.0, min(1.0, float(y0) / height)), 4),
                            round(max(0.0, min(1.0, float(x1) / width)), 4),
                            round(max(0.0, min(1.0, float(y1) / height)), 4),
                        ],
                        block_id=f"pdf-p{page_no}-b{len(page_blocks)}",
                    )
                )
            density = _text_density(page_text)
            if density < 50:
                scanned_pages.append(page_no)
            page_blocks.sort(key=lambda blk: (round(blk.bbox[1] * 200) if blk.bbox else 0, blk.bbox[0] if blk.bbox else 0))
            extracted_chars += len(page_text)
            if extracted_chars > MAX_EXTRACTED_CHARS:
                raise DocumentRejected("文档提取文本超过上限，请拆分后重新上传。", code="too_large")
            blocks.extend(page_blocks)
    finally:
        doc.close()

    if scanned_pages:
        listed = "、".join(str(p) for p in scanned_pages[:12])
        suffix = " 等" if len(scanned_pages) > 12 else ""
        warnings.append(f"检测到疑似扫描页或图片页：第 {listed}{suffix} 页")
    return blocks, page_count, scanned_pages, warnings


def _extract_docx(data: bytes) -> tuple[list[TextBlock], None, list[int], list[str]]:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except Exception as exc:  # pragma: no cover
        raise DocumentRejected("当前环境缺少 DOCX 解析组件，无法读取该文件。", code="parser_unavailable") from exc

    # Pre-check uncompressed part sizes before python-docx materialises them.
    try:
        import zipfile

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                if info.file_size > MAX_DOCX_PART_BYTES:
                    raise DocumentRejected("DOCX 内部部件解压后超过上限，请拆分后重新上传。", code="too_large")
    except DocumentRejected:
        raise
    except Exception as exc:
        raise DocumentRejected("DOCX 文件已损坏或格式不受支持，无法解析。", code="invalid_docx") from exc
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentRejected("DOCX 文件已损坏或格式不受支持，无法解析。", code="invalid_docx") from exc

    blocks: list[TextBlock] = []
    body = doc.element.body
    counter = 0
    extracted_chars = 0
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            paragraph = Paragraph(child, doc)
            text = normalize_text(paragraph.text)
            extracted_chars += len(text)
            if extracted_chars > MAX_EXTRACTED_CHARS:
                raise DocumentRejected("文档提取文本超过上限，请拆分后重新上传。", code="too_large")
            if text:
                blocks.append(TextBlock(text=text, block_id=f"docx-p{counter}"))
                counter += 1
        elif tag == "tbl":
            table = Table(child, doc)
            # gridSpan materialisation: row.cells expands merged spans, so
            # cap rows/cols from the XML grid before touching row.cells.
            grid_cols = len(table._tbl.tblGrid) if table._tbl.tblGrid is not None else 0  # noqa: SLF001
            if grid_cols > MAX_TABLE_COLS:
                raise DocumentRejected("DOCX 表格列数超过上限，请拆分后重新上传。", code="too_large")
            for row_index, row in enumerate(table.rows):
                if row_index >= MAX_TABLE_ROWS:
                    raise DocumentRejected("DOCX 表格行数超过上限，请拆分后重新上传。", code="too_large")
                raw_cells = row.cells
                if len(raw_cells) > MAX_TABLE_COLS:
                    raise DocumentRejected("DOCX 表格列数超过上限，请拆分后重新上传。", code="too_large")
                cells = [normalize_text(cell.text).replace("\n", " ") for cell in raw_cells]
                deduped: list[str] = []
                for cell in cells:
                    if not deduped or deduped[-1] != cell:
                        deduped.append(cell)
                row_text = normalize_text(" | ".join(c for c in deduped if c))
                if row_text:
                    blocks.append(TextBlock(text=row_text, block_id=f"docx-t{counter}-r{row_index}"))
            counter += 1
    return blocks, None, [], []


def _extract_text(data: bytes) -> tuple[list[TextBlock], None, list[int], list[str]]:
    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            text = data.decode(encoding)
            if text.count("\ufffd") <= 2:
                break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise DocumentRejected("无法识别文本编码，请上传 UTF-8 或 GB18030 编码的文本文件。", code="encoding_error")

    blocks: list[TextBlock] = []
    # Markdown headings and plain lines both become paragraph blocks.
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", raw_line)
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        normalized = normalize_text(line)
        if normalized:
            blocks.append(TextBlock(text=normalized, block_id=f"txt-p{len(blocks)}"))
    return blocks, None, [], []


def extract_blocks(data: bytes, filename: str) -> tuple[list[TextBlock], int | None, list[int], list[str], str]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        blocks, pages, scanned, warnings = _extract_pdf(data)
        return blocks, pages, scanned, warnings, "pdf"
    if suffix == ".docx":
        blocks, pages, scanned, warnings = _extract_docx(data)
        return blocks, pages, scanned, warnings, "docx"
    if suffix in {".txt", ".md", ".markdown"}:
        blocks, pages, scanned, warnings = _extract_text(data)
        return blocks, pages, scanned, warnings, suffix.lstrip(".")
    raise DocumentRejected("仅支持 PDF、DOCX、TXT 与 Markdown 格式的合同文件。", code="unsupported_format")


def _mostly_cjk(lines: list[str]) -> bool:
    joined = "".join(lines)
    if not joined:
        return False
    cjk = sum(1 for ch in joined if "\u4e00" <= ch <= "\u9fff")
    return cjk >= len(joined) * 0.25


def _text_density(text: str) -> int:
    return sum(1 for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


# ---------------------------------------------------------------------------
# Clause tree assembly
# ---------------------------------------------------------------------------


def _is_clause_heading(text: str) -> re.Match[str] | None:
    return _CLAUSE_HEADING_RE.match(text)


def _is_chapter_heading(text: str) -> re.Match[str] | None:
    return _CHAPTER_HEADING_RE.match(text)


def _is_cn_section_heading(text: str) -> re.Match[str] | None:
    return _CN_SECTION_HEADING_RE.match(text)


def _blocks_to_clauses(
    blocks: list[TextBlock],
    has_clause_headings: bool,
    *,
    cn_section_headings: bool = False,
) -> tuple[str, list[ClauseNode]]:
    if not blocks:
        raise DocumentRejected("未能从文档中提取到有效文本，请检查文件内容。", code="empty_document")

    sections: list[list[TextBlock]] = []
    structured = has_clause_headings or cn_section_headings
    if structured:
        current: list[TextBlock] = []
        for block in blocks:
            clause_heading = _is_clause_heading(block.text) if has_clause_headings else None
            cn_section_heading = _is_cn_section_heading(block.text) if cn_section_headings else None
            chapter_heading = _is_chapter_heading(block.text) if has_clause_headings else None
            if clause_heading or cn_section_heading:
                if current and not all(_is_chapter_heading(b.text) for b in current):
                    sections.append(current)
                    current = [block]
                else:
                    current.append(block)
            elif chapter_heading:
                if current and not all(_is_chapter_heading(b.text) for b in current):
                    sections.append(current)
                    current = [block]
                else:
                    current.append(block)
            else:
                current.append(block)
        if current:
            sections.append(current)
    else:
        # No article headings: each paragraph becomes its own indexable leaf so that
        # retrieval and evidence quoting stay meaningful.
        sections = [[b] for b in blocks]

    canonical_parts: list[str] = []
    clauses: list[ClauseNode] = []
    cursor = 0
    seen_ids: dict[str, int] = {}
    auto_index = 0

    for section_index, section in enumerate(sections):
        is_last = section_index == len(sections) - 1
        section_text = "\n".join(b.text for b in section)
        if not is_last:
            section_text += "\n"
        start = cursor
        end = start + len(section_text)
        cursor = end
        canonical_parts.append(section_text)

        first = section[0].text
        clause_index = next(
            (
                i
                for i, b in enumerate(section)
                if _is_clause_heading(b.text) or (cn_section_headings and _is_cn_section_heading(b.text))
            ),
            None,
        )
        clause_match = _is_clause_heading(section[clause_index].text) if clause_index is not None else None
        cn_match = (
            _is_cn_section_heading(section[clause_index].text)
            if clause_index is not None and clause_match is None
            else None
        )
        chapter_match = _is_chapter_heading(first) if has_clause_headings and clause_match is None else None

        pages = [b.page for b in section if b.page is not None]
        first_bbox = next((b.bbox for b in section if b.bbox), None)
        block_ids = [b.block_id for b in section if b.block_id]
        docling_refs = [f"#/{bid}" if not str(bid).startswith("#/") else str(bid) for bid in block_ids]

        if clause_match:
            number = normalize_clause_number(clause_match.group(1))
            body_lines = [b.text for i, b in enumerate(section) if i != clause_index]
            title = _extract_title(clause_match.group(2), body_lines)
            clause_id = f"s-{number}"
            level = len(number.split(".")) if "." in number else 1
            parent_number = number.rsplit(".", 1)[0] if "." in number else None
            parent_id = f"s-{parent_number}" if parent_number else None
            heading = f"第 {number} 条" + (f" {title}" if title else "")
            if clause_id in seen_ids:
                seen_ids[clause_id] += 1
                clause_id = f"{clause_id}-{seen_ids[clause_id]}"
            else:
                seen_ids[clause_id] = 1
        elif cn_match:
            # "一、租赁期限" style top-level sections (no 第X条 headings in the document).
            id_number = normalize_clause_number(cn_match.group(1))
            title = re.sub(r"\s+", " ", cn_match.group(2)).strip()
            clause_id = f"s-{id_number}"
            number = None
            level = 1
            parent_id = None
            heading = f"{cn_match.group(1)}、{title}"
            title = title[:40]
            if clause_id in seen_ids:
                seen_ids[clause_id] += 1
                clause_id = f"{clause_id}-{seen_ids[clause_id]}"
            else:
                seen_ids[clause_id] = 1
        elif chapter_match and len(section) == 1:
            # Heading-only chapter / pending title section
            number = normalize_clause_number(chapter_match.group(1))
            auto_index += 1
            clause_id = f"s-chapter-{number}"
            if clause_id in seen_ids:
                seen_ids[clause_id] += 1
                clause_id = f"{clause_id}-{seen_ids[clause_id]}"
            else:
                seen_ids[clause_id] = 1
            number = None
            level = 1
            parent_id = None
            title = chapter_match.group(2).strip()
            heading = first
        elif chapter_match:
            number = normalize_clause_number(chapter_match.group(1))
            clause_id = f"s-chapter-{number}"
            number = None
            level = 1
            parent_id = None
            title = chapter_match.group(2).strip()
            heading = first
        elif structured and section_index == 0:
            clause_id = "s-preamble"
            number = None
            level = 1
            parent_id = None
            title = "合同首部"
            heading = first[:40]
        else:
            auto_index += 1
            clause_id = f"s-auto-{auto_index}"
            number = None
            level = 1
            parent_id = None
            # Use the first short line as heading, otherwise synthesize one.
            if len(first) <= 32 and "。" not in first and "；" not in first:
                heading = first
                title = re.sub(r"^[一二三四五六七八九十\d]+[、.．]\s*", "", first)[:20]
            else:
                title = re.sub(r"^[一二三四五六七八九十\d]+[、.．]\s*", "", first)[:14]
                heading = title or f"条款 {auto_index}"

        clause = ClauseNode(
            id=clause_id,
            heading=heading,
            title=title,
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
            block_ids=[str(b) for b in block_ids],
            bbox_start=first_bbox,
        )
        clauses.append(clause)

    return "".join(canonical_parts), clauses


PARSER_ENGINES = ("auto", "docling", "builtin")


def resolve_parser_engine(engine: str | None = None) -> str:
    """Resolve parser engine from explicit arg or ``CLAUSELENS_PARSER`` (default auto)."""
    raw = (engine if engine is not None else os.environ.get("CLAUSELENS_PARSER") or "auto").strip().lower()
    if raw not in PARSER_ENGINES:
        raise ValueError(f"不支持的解析引擎 {raw!r}，可选值：{', '.join(PARSER_ENGINES)}")
    return raw


def _parse_with_builtin(data: bytes, filename: str, digest: str, *, allow_partial: bool = False) -> ParsedContract:
    """PyMuPDF / python-docx / text decoder fallback parser."""
    blocks, page_count, scanned_pages, warnings, source_format = extract_blocks(data, filename)
    if sum(len(b.text) for b in blocks) > MAX_EXTRACTED_CHARS:
        raise DocumentRejected("文档提取文本超过上限，请拆分后重新上传。", code="too_large")
    if len(blocks) > MAX_CLAUSES * 4:
        raise DocumentRejected("文档段落数量超过上限，请拆分后重新上传。", code="too_large")
    blocks, table_warnings = merge_cross_page_tables(blocks)
    warnings.extend(table_warnings)

    needs_scanned_guard = bool(scanned_pages and page_count)

    if not blocks:
        if needs_scanned_guard:
            listed = "、".join(str(p) for p in scanned_pages[:12])
            suffix = " 等" if len(scanned_pages) > 12 else ""
            raise DocumentRejected(
                f"检测到疑似扫描页或图片页（第 {listed}{suffix} 页，文本密度低于阈值）。"
                "为避免错误输出“缺失”结论，已拒绝本次审查；请上传文本型 PDF 或 DOCX。",
                code="scanned_pdf",
                pages=scanned_pages,
            )
        raise DocumentRejected(
            "未从文档中提取到有效文本，可能是扫描件或空文档。本版本不启用 OCR，请上传文本型文件。",
            code="empty_document",
            pages=scanned_pages,
        )

    # Parse guard: PDF pages with almost no extractable text indicate scans/images.
    partial = False
    if needs_scanned_guard:
        listed = "、".join(str(p) for p in scanned_pages[:12])
        suffix = " 等" if len(scanned_pages) > 12 else ""
        if not allow_partial:
            raise DocumentRejected(
                f"检测到疑似扫描页或图片页（第 {listed}{suffix} 页，文本密度低于阈值）。"
                "为避免错误输出“缺失”结论，已拒绝本次审查；请上传文本型 PDF 或 DOCX。",
                code="scanned_pdf",
                pages=scanned_pages,
            )
        # --allow-partial: review the extractable pages only. The result is
        # explicitly partial: scanned pages were NOT reviewed, so "missing"
        # verdicts may be false. Callers must surface this and exit non-zero.
        partial = True
        warnings.append(
            f"部分审查（--allow-partial）：第 {listed}{suffix} 页为疑似扫描/图片页，未纳入审查；"
            "缺失类结论可能不成立，结果不可作为完整审查结论。"
        )

    has_clause_headings = any(_is_clause_heading(b.text) for b in blocks)
    cn_section_headings = (
        not has_clause_headings and sum(1 for b in blocks if _is_cn_section_heading(b.text)) >= 2
    )
    canonical_text, clauses = _blocks_to_clauses(
        blocks,
        has_clause_headings=has_clause_headings,
        cn_section_headings=cn_section_headings,
    )
    if len(clauses) > MAX_CLAUSES:
        raise DocumentRejected("文档条款数量超过上限，请拆分后重新上传。", code="too_large")

    parsed = ParsedContract(
        filename=Path(filename).name,
        source_format=source_format,
        sha256=digest,
        canonical_text=canonical_text,
        clauses=clauses,
        page_count=page_count,
        scanned_pages=scanned_pages,
        warnings=warnings,
        char_count=len(canonical_text),
        parser_engine="builtin",
        parser_version="0.4.1",
        partial=partial,
    )
    ok, errors = parsed.check_coverage()
    if not ok:
        raise DocumentRejected("条款树覆盖不变量校验失败：" + "；".join(errors[:3]), code="coverage_invariant_failed")
    return parsed


def build_fallback_docling_artifact(parsed: ParsedContract) -> dict[str, Any]:
    """Artifact payload when the builtin fallback parser produced the document."""
    offset_map: list[dict[str, Any]] = []
    for clause in parsed.clauses:
        offset_map.append(
            {
                "start": clause.start,
                "end": clause.end,
                "clauseId": clause.id,
                "doclingRef": (clause.docling_refs or [None])[0],
                "page": clause.page_start,
                "bbox": clause.bbox_start,
            }
        )
    return {
        "schemaVersion": "1.0.0",
        "provider": "pymupdf-text-fallback",
        "parserEngine": "builtin",
        "parserVersion": parsed.parser_version,
        "sourceFormat": parsed.source_format,
        "sourceSha256": parsed.sha256,
        "pageCount": parsed.page_count,
        "canonicalText": parsed.canonical_text,
        "offsetMap": offset_map,
        "scannedPages": parsed.scanned_pages,
        "warnings": parsed.warnings,
        "note": "当前适配器使用 PyMuPDF/python-docx 文本抽取回退；接口与 DoclingDocument 适配层兼容。",
    }


def _reject_if_scanned_pdf(data: bytes) -> None:
    """Cheaply detect scanned/image PDFs before invoking Docling in ``auto`` mode."""
    _blocks, page_count, scanned_pages, _warnings = _extract_pdf(data)
    if page_count and scanned_pages:
        listed = "、".join(str(p) for p in scanned_pages[:12])
        suffix = " 等" if len(scanned_pages) > 12 else ""
        raise DocumentRejected(
            f"检测到疑似扫描页或图片页（第 {listed}{suffix} 页，文本密度低于阈值）。"
            "为避免错误输出“缺失”结论，已拒绝本次审查；请上传文本型 PDF 或 DOCX。",
            code="scanned_pdf",
            pages=scanned_pages,
        )


def parse_contract_bytes(
    data: bytes,
    filename: str,
    *,
    engine: str | None = None,
    allow_partial: bool = False,
) -> ParsedContract:
    """Parse raw bytes into a ``ParsedContract`` with coverage invariant enforced.

    ``allow_partial`` (CLI ``--allow-partial``) lets a PDF with scanned/image
    pages through on its extractable text only, marking the result
    ``partial=True``. It never enables OCR and never applies when no text
    can be extracted at all.

    ``engine``: ``auto`` (default; Docling for PDF/DOCX when installed, falling back
    to the builtin PyMuPDF/python-docx parser), ``docling`` or ``builtin``.
    """
    if len(data) > MAX_FILE_BYTES:
        raise DocumentRejected("文件超过 50MB 上限，请压缩或拆分后重新上传。", code="too_large")
    if not data:
        raise DocumentRejected("上传的文件为空，无法解析。", code="empty_document")

    digest = hashlib.sha256(data).hexdigest()
    resolved_engine = resolve_parser_engine(engine)
    suffix = Path(filename).suffix.lower()

    if allow_partial and suffix == ".pdf":
        # Builtin parser reports scanned pages precisely; Docling path does not.
        return _parse_with_builtin(data, filename, digest, allow_partial=True)

    if resolved_engine == "auto" and suffix == ".pdf":
        # Fast scanned-PDF preflight with PyMuPDF (~0.02-0.2s) before Docling conversion.
        # The project rejects scanned pages (v1 has no OCR); doing this up front avoids
        # spending 15-165s in Docling only to fall back to the same rejection.
        _reject_if_scanned_pdf(data)

    if resolved_engine in {"auto", "docling"} and suffix in {".pdf", ".docx"}:
        from . import docling_adapter

        available = docling_adapter.docling_available()
        if resolved_engine == "docling" and not available:
            raise DocumentRejected(
                "未安装 Docling，无法使用 --parser docling。请执行 uv pip install \"clauselens[docling]\"。",
                code="docling_unavailable",
            )
        if available:
            try:
                parsed_docling = docling_adapter.parse_with_docling(data, filename, sha256=digest)
                if resolved_engine == "auto" and len(parsed_docling.leaf_clauses()) == 1:
                    # Some Chinese official templates are collapsed by Docling into a single
                    # block (no clause hierarchy). In auto mode prefer the builtin parser if
                    # it can recover a finer clause tree; explicit --parser docling keeps the
                    # Docling result untouched.
                    try:
                        builtin_parsed = _parse_with_builtin(data, filename, digest, allow_partial=allow_partial)
                    except Exception:  # noqa: BLE001 - keep Docling result when builtin fails too
                        builtin_parsed = None
                    if builtin_parsed is not None and len(builtin_parsed.leaf_clauses()) > 1:
                        builtin_parsed.warnings.append(
                            "Docling 仅解析出单个条款，已回退内置解析器"
                            f"（条款数 {len(builtin_parsed.leaf_clauses())}，避免粗粒度审查）"
                        )
                        return builtin_parsed
                return parsed_docling
            except DocumentRejected as exc:
                if resolved_engine == "docling":
                    raise
                # In auto mode fall through to the builtin parser: Docling can be
                # stricter on some documents, while the guard still protects us.
                fallback_reason = f"{exc.code}: {str(exc)[:160]}"
            except Exception as exc:  # conversion failure / missing model artifacts / ...
                if resolved_engine == "docling":
                    if isinstance(exc, docling_adapter.DoclingUnavailable):
                        raise DocumentRejected(str(exc), code="docling_unavailable") from exc
                    raise DocumentRejected(
                        f"Docling 解析失败：{type(exc).__name__}: {str(exc)[:200]}",
                        code="docling_failed",
                    ) from exc
                fallback_reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            parsed = _parse_with_builtin(data, filename, digest, allow_partial=allow_partial)
            parsed.warnings.append(f"Docling 解析未采用，已回退内置解析器：{fallback_reason}")
            return parsed

    return _parse_with_builtin(data, filename, digest, allow_partial=allow_partial)


def parse_contract_file(
    path: str | Path,
    *,
    engine: str | None = None,
    allow_partial: bool = False,
) -> ParsedContract:
    file_path = Path(path)
    if not file_path.exists():
        raise DocumentRejected(f"文件不存在：{file_path}", code="file_not_found")
    return parse_contract_bytes(file_path.read_bytes(), file_path.name, engine=engine, allow_partial=allow_partial)
