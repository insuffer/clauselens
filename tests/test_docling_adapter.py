"""Docling thin adapter: mapping, provenance, coverage invariants and fallback."""

from __future__ import annotations

import io
import os
import time
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from clauselens.document import (
    DocumentRejected,
    parse_contract_bytes,
    parse_docling_document,
    resolve_parser_engine,
)


def _text(
    ref: str,
    text: str,
    *,
    label: str = "text",
    level: int | None = None,
    page: int | None = 1,
    bbox: tuple[float, float, float, float] | None = None,
    origin: str = "BOTTOMLEFT",
    children: list[str] | None = None,
    content_layer: str = "body",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "self_ref": ref,
        "parent": {"$ref": "#/body"},
        "children": [{"$ref": child} for child in (children or [])],
        "content_layer": content_layer,
        "label": label,
        "prov": [],
        "orig": text,
        "text": text,
    }
    if level is not None:
        item["level"] = level
    if page is not None:
        prov: dict[str, Any] = {"page_no": page, "charspan": [0, len(text)]}
        if bbox is not None:
            left, top, right, bottom = bbox
            prov["bbox"] = {
                "l": left,
                "t": top,
                "r": right,
                "b": bottom,
                "coord_origin": origin,
            }
        item["prov"] = [prov]
    return item


def _doc(texts: list[dict[str, Any]], *, body: list[str], furniture: list[str] | None = None, pages: dict[str, Any] | None = None, tables: list[dict[str, Any]] | None = None, groups: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "schema_name": "DoclingDocument",
        "version": "1.13.0",
        "name": "fixture",
        "origin": {"mimetype": "application/pdf", "binary_hash": 1, "filename": "fixture.pdf"},
        "furniture": {
            "self_ref": "#/furniture",
            "children": [{"$ref": ref} for ref in (furniture or [])],
            "content_layer": "furniture",
            "name": "_root_",
            "label": "unspecified",
        },
        "body": {
            "self_ref": "#/body",
            "children": [{"$ref": ref} for ref in body],
            "content_layer": "body",
            "name": "_root_",
            "label": "unspecified",
        },
        "groups": groups or [],
        "texts": texts,
        "pictures": [],
        "tables": tables or [],
        "key_value_items": [],
        "form_items": [],
        "pages": pages or {},
    }


def _chinese_pdf_fixture() -> dict[str, Any]:
    pages = {"1": {"page_no": 1, "size": {"width": 600.0, "height": 800.0}}}
    texts = [
        _text(
            "#/texts/0",
            "技术服务合同\n合同编号：HT-001",
            bbox=(60.0, 760.0, 300.0, 740.0),
        ),
        _text(
            "#/texts/1",
            "第一条 付款方式",
            bbox=(60.0, 720.0, 200.0, 700.0),
        ),
        _text(
            "#/texts/2",
            "甲方应在收到乙方开具的发票后三十（30）日内支付当期服务费。",
            bbox=(60.0, 690.0, 360.0, 670.0),
        ),
        _text(
            "#/texts/3",
            "第二条 保密义务",
            label="section_header",
            level=2,  # Chinese numbering must win over Docling's inferred level
            bbox=(60.0, 650.0, 200.0, 630.0),
        ),
        _text(
            "#/texts/4",
            "双方应承担保密义务。",
            bbox=(60.0, 100.0, 300.0, 120.0),
            origin="TOPLEFT",
        ),
        _text("#/texts/99", "机密页眉：仅供内部使用", page=1, content_layer="furniture"),
    ]
    return _doc(
        texts,
        body=["#/texts/0", "#/texts/1", "#/texts/2", "#/texts/3", "#/texts/4"],
        furniture=["#/texts/99"],
        pages=pages,
    )


def test_docling_adapter_maps_canonical_text_clauses_and_provenance() -> None:
    parsed = parse_docling_document(
        _chinese_pdf_fixture(),
        filename="合同.pdf",
        sha256="a" * 64,
        source_format="pdf",
        meta={"doclingVersion": "2.159.1", "adapterVersion": "docling-adapter/1.0.0"},
    )
    assert parsed.parser_engine == "docling"
    assert parsed.parser_version == "2.159.1"
    assert parsed.page_count == 1
    expected = (
        "技术服务合同\n合同编号：HT-001\n"
        "第一条 付款方式\n"
        "甲方应在收到乙方开具的发票后三十（30）日内支付当期服务费。\n"
        "第二条 保密义务\n"
        "双方应承担保密义务。"
    )
    assert parsed.canonical_text == expected
    # furniture (page header) never enters canonical text / offsets
    assert "机密页眉" not in parsed.canonical_text
    ok, errors = parsed.check_coverage()
    assert ok, errors
    assert [c.id for c in parsed.clauses] == ["s-preamble", "s-1", "s-2"]
    assert parsed.clause("s-preamble").title == "合同首部"
    s1 = parsed.clause("s-1")
    assert s1 is not None and s1.title == "付款方式" and s1.level == 1 and s1.kind == "clause"
    assert s1.page_start == 1 and s1.page_end == 1
    # BOTTOMLEFT bbox -> normalised top-left origin coordinates
    assert s1.bbox_start == pytest.approx([0.1, 0.1, 0.3333, 0.125], abs=1e-4)
    assert s1.docling_refs == ["#/texts/1", "#/texts/2"]
    s2 = parsed.clause("s-2")
    assert s2 is not None and s2.level == 1  # Chinese article regex overrides Docling level=2
    assert s2.bbox_start == pytest.approx([0.1, 0.1875, 0.3333, 0.2125], abs=1e-4)
    assert s2.text == "第二条 保密义务\n双方应承担保密义务。"
    assert parsed.canonical_text[s2.start : s2.end] == s2.text
    # ownSpan only covers the heading block
    assert parsed.canonical_text[s2.own_start : s2.own_end] == "第二条 保密义务"

    artifact = parsed.docling_artifact
    assert artifact is not None
    assert artifact["provider"] == "docling"
    assert artifact["doclingVersion"] == "2.159.1"
    assert artifact["doclingDocument"]["schema_name"] == "DoclingDocument"
    refs = [entry["doclingRef"] for entry in artifact["offsetMap"]]
    assert refs == ["#/texts/0", "#/texts/1", "#/texts/2", "#/texts/3", "#/texts/4"]
    assert artifact["offsetMap"][2]["start"] == parsed.canonical_text.index("甲方应在")
    assert artifact["offsetMap"][2]["bbox"] == pytest.approx([0.1, 0.1375, 0.6, 0.1625], abs=1e-4)
    # TOPLEFT origin is preserved (not flipped)
    assert artifact["offsetMap"][4]["bbox"] == pytest.approx([0.1, 0.125, 0.5, 0.15], abs=1e-4)


def _docx_tree_fixture() -> dict[str, Any]:
    texts = [
        _text(
            "#/texts/0",
            "Article 1 Payment Terms",
            page=None,
            children=["#/groups/1", "#/tables/0"],
        ),
        _text("#/texts/5", "Prepay within 10 days after signing.", label="list_item", page=None),
        _text("#/texts/6", "Article 2 Confidentiality", page=None, children=["#/texts/7"]),
        _text("#/texts/7", "Keep it confidential.", page=None),
    ]
    groups = [
        {
            "self_ref": "#/groups/0",
            "parent": {"$ref": "#/body"},
            "children": [{"$ref": "#/texts/0"}, {"$ref": "#/texts/6"}],
            "content_layer": "body",
            "name": "header-0",
            "label": "section",
        },
        {
            "self_ref": "#/groups/1",
            "parent": {"$ref": "#/texts/0"},
            "children": [{"$ref": "#/texts/5"}],
            "content_layer": "body",
            "name": "list",
            "label": "list",
        },
    ]
    cells = []
    for row, values in enumerate([("Stage", "Ratio"), ("Prepay", "50%")]):
        for col, value in enumerate(values):
            cells.append(
                {
                    "row_span": 1,
                    "col_span": 1,
                    "start_row_offset_idx": row,
                    "end_row_offset_idx": row + 1,
                    "start_col_offset_idx": col,
                    "end_col_offset_idx": col + 1,
                    "text": value,
                    "column_header": row == 0,
                    "row_header": False,
                }
            )
    tables = [
        {
            "self_ref": "#/tables/0",
            "parent": {"$ref": "#/texts/0"},
            "children": [],
            "content_layer": "body",
            "label": "table",
            "prov": [],
            "data": {"table_cells": cells},
        }
    ]
    return _doc(texts, body=["#/groups/0"], tables=tables, groups=groups)


def test_docling_adapter_flattens_tables_lists_and_never_fabricates_pages() -> None:
    parsed = parse_docling_document(
        _docx_tree_fixture(),
        filename="服务合同.docx",
        sha256="b" * 64,
        source_format="docx",
    )
    assert parsed.source_format == "docx"
    assert parsed.page_count is None
    assert parsed.check_coverage()[0]
    assert parsed.canonical_text == (
        "Article 1 Payment Terms\n"
        "Prepay within 10 days after signing.\n"
        "Stage | Ratio\n"
        "Prepay | 50%\n"
        "Article 2 Confidentiality\n"
        "Keep it confidential."
    )
    assert [c.id for c in parsed.clauses] == ["s-1", "s-2"]
    s1 = parsed.clause("s-1")
    assert s1 is not None and s1.heading == "Article 1 Payment Terms" and s1.title == "Payment Terms"
    assert s1.page_start is None and s1.bbox_start is None
    assert "#/tables/0" in s1.docling_refs and "#/groups/1" not in s1.block_ids
    assert s1.docling_refs == ["#/texts/0", "#/texts/5", "#/tables/0"]
    assert all(c.page_start is None and c.page_end is None for c in parsed.clauses)


def test_docling_adapter_keeps_orphan_body_text_to_preserve_coverage() -> None:
    texts = [
        _text("#/texts/0", "Article 1 Scope", page=None),
        _text("#/texts/1", "This paragraph is missing from the body tree.", page=None),
    ]
    doc = _doc(texts, body=["#/texts/0"])
    parsed = parse_docling_document(doc, filename="orphan.docx", sha256="c" * 64, source_format="docx")
    assert "This paragraph is missing from the body tree." in parsed.canonical_text
    assert parsed.check_coverage()[0]


def test_docling_adapter_rejects_scanned_and_empty_documents() -> None:
    pages = {
        "1": {"page_no": 1, "size": {"width": 600.0, "height": 800.0}},
        "2": {"page_no": 2, "size": {"width": 600.0, "height": 800.0}},
    }
    doc = _doc([], body=[], pages=pages)
    with pytest.raises(DocumentRejected) as info:
        parse_docling_document(doc, filename="scan.pdf", sha256="d" * 64, source_format="pdf")
    assert info.value.code == "scanned_pdf" and info.value.pages == [1, 2]

    empty_docx = _doc([], body=[])
    with pytest.raises(DocumentRejected) as info2:
        parse_docling_document(empty_docx, filename="empty.docx", sha256="e" * 64, source_format="docx")
    assert info2.value.code == "empty_document"

    invalid = {"schema_name": "NotDocling"}
    with pytest.raises(DocumentRejected) as info3:
        parse_docling_document(invalid, filename="x.pdf", sha256="f" * 64, source_format="pdf")
    assert info3.value.code == "docling_invalid"


# ---------------------------------------------------------------------------
# Engine selection and fallback
# ---------------------------------------------------------------------------


def test_resolve_parser_engine_reads_env_and_rejects_unknown(monkeypatch) -> None:
    monkeypatch.delenv("CLAUSELENS_PARSER", raising=False)
    assert resolve_parser_engine(None) == "auto"
    monkeypatch.setenv("CLAUSELENS_PARSER", "builtin")
    assert resolve_parser_engine(None) == "builtin"
    assert resolve_parser_engine("DOCLING") == "docling"
    with pytest.raises(ValueError):
        resolve_parser_engine("pdfminer")


def _simple_docx_bytes() -> bytes:
    doc = Document()
    doc.add_paragraph("技术服务合同")
    doc.add_paragraph("第一条 付款方式")
    doc.add_paragraph("甲方应在收到发票后三十（30）日内支付当期服务费。")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def test_auto_engine_uses_docling_when_available_and_falls_back_on_failure(monkeypatch) -> None:
    from clauselens.document import docling_adapter
    from clauselens.document.parser import ParsedContract

    calls = {"docling": 0}

    def fake_ok(data, filename, sha256=None):
        calls["docling"] += 1
        return ParsedContract(
            filename=filename,
            source_format="docx",
            sha256=sha256 or "",
            canonical_text="docling sentinel",
            clauses=[],
            parser_engine="docling",
            parser_version="test",
        )

    monkeypatch.setattr(docling_adapter, "docling_available", lambda: True)
    monkeypatch.setattr(docling_adapter, "parse_with_docling", fake_ok)
    sentinel = parse_contract_bytes(_simple_docx_bytes(), "x.docx", engine="auto")
    assert sentinel.parser_engine == "docling" and calls["docling"] == 1

    def fake_fail(data, filename, sha256=None):
        raise RuntimeError("model artifacts missing")

    monkeypatch.setattr(docling_adapter, "parse_with_docling", fake_fail)
    fallback = parse_contract_bytes(_simple_docx_bytes(), "x.docx", engine="auto")
    assert fallback.parser_engine == "builtin"
    assert fallback.check_coverage()[0]
    assert any("已回退内置解析器" in w and "model artifacts missing" in w for w in fallback.warnings)

    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(_simple_docx_bytes(), "x.docx", engine="docling")
    assert info.value.code == "docling_failed"


def test_explicit_docling_engine_reports_unavailable(monkeypatch) -> None:
    from clauselens.document import docling_adapter

    monkeypatch.setattr(docling_adapter, "docling_available", lambda: False)
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(_simple_docx_bytes(), "x.docx", engine="docling")
    assert info.value.code == "docling_unavailable"


def test_auto_pdf_preflight_rejects_scanned_pdf_without_calling_docling(monkeypatch) -> None:
    import pymupdf

    from clauselens.document import docling_adapter

    calls = {"docling": 0}

    def fail_if_called(data, filename, sha256=None):
        calls["docling"] += 1
        raise AssertionError("Docling should not be called for a scanned PDF in auto mode")

    monkeypatch.setattr(docling_adapter, "docling_available", lambda: True)
    monkeypatch.setattr(docling_adapter, "parse_with_docling", fail_if_called)

    blank = pymupdf.open()
    blank.new_page()
    blank_bytes = blank.tobytes()
    blank.close()
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(blank_bytes, "scan.pdf", engine="auto")
    assert info.value.code == "scanned_pdf" and info.value.pages == [1]
    assert calls["docling"] == 0

    # A text PDF passes the preflight and still goes through Docling in auto mode.
    text_doc = pymupdf.open()
    page = text_doc.new_page()
    page.insert_textbox(
        pymupdf.Rect(50, 50, 545, 790),
        "\n".join(f"Clause {i}: payment shall be made within thirty days after invoice." for i in range(1, 20)),
        fontsize=11,
    )
    text_bytes = text_doc.tobytes()
    text_doc.close()
    from clauselens.document.parser import ParsedContract

    monkeypatch.setattr(
        docling_adapter,
        "parse_with_docling",
        lambda data, filename, sha256=None: ParsedContract(
            filename=filename,
            source_format="pdf",
            sha256=sha256 or "",
            canonical_text="docling text pdf sentinel",
            clauses=[],
            parser_engine="docling",
        ),
    )
    parsed = parse_contract_bytes(text_bytes, "text.pdf", engine="auto")
    assert parsed.parser_engine == "docling"
    assert parsed.canonical_text == "docling text pdf sentinel"


def test_auto_engine_falls_back_to_builtin_when_docling_collapses_to_single_clause(monkeypatch) -> None:
    from clauselens.document import docling_adapter
    from clauselens.document.parser import ClauseNode, ParsedContract

    doc = Document()
    doc.add_paragraph("京津冀地区租赁合同")
    doc.add_paragraph("一、租赁期限")
    doc.add_paragraph("自2026年1月1日至2026年12月31日。")
    doc.add_paragraph("二、租金及支付")
    doc.add_paragraph("月租金5000元，每月5日前支付。")
    buffer = io.BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()

    def fake_single_clause(raw, filename, sha256=None):
        text = "整份合同被 Docling 合并为一个文本块。"
        return ParsedContract(
            filename=filename,
            source_format="docx",
            sha256=sha256 or "",
            canonical_text=text,
            clauses=[ClauseNode(id="s-1", heading="合同", title="合同", level=1, text=text, start=0, end=len(text))],
            parser_engine="docling",
            parser_version="test",
        )

    monkeypatch.setattr(docling_adapter, "docling_available", lambda: True)
    monkeypatch.setattr(docling_adapter, "parse_with_docling", fake_single_clause)

    auto = parse_contract_bytes(data, "sections.docx", engine="auto")
    assert auto.parser_engine == "builtin"
    assert [c.id for c in auto.leaf_clauses()] == ["s-preamble", "s-1", "s-2"]
    assert any("Docling 仅解析出单个条款" in w and "回退内置解析器" in w for w in auto.warnings)

    # Explicit --parser docling keeps the Docling output untouched.
    explicit = parse_contract_bytes(data, "sections.docx", engine="docling")
    assert explicit.parser_engine == "docling" and len(explicit.leaf_clauses()) == 1


# ---------------------------------------------------------------------------
# Live Docling integration (DOCX needs no model weights; PDF is opt-in)
# ---------------------------------------------------------------------------


def test_live_docling_docx_roundtrip_when_installed() -> None:
    pytest.importorskip("docling")
    doc = Document()
    doc.add_heading("技术服务合同", level=1)
    doc.add_paragraph("甲方：星河科技有限公司")
    doc.add_heading("第一条 付款方式", level=1)
    doc.add_paragraph("甲方应在收到乙方开具的发票后三十（30）日内支付当期服务费。")
    doc.add_paragraph("合同生效后10日内支付50%", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "阶段"
    table.cell(0, 1).text = "付款比例"
    table.cell(1, 0).text = "预付"
    table.cell(1, 1).text = "50%"
    doc.add_heading("第二条 保密义务", level=1)
    doc.add_paragraph("双方应承担保密义务。")
    buffer = io.BytesIO()
    doc.save(buffer)

    parsed = parse_contract_bytes(buffer.getvalue(), "live-docling.docx", engine="auto")
    assert parsed.parser_engine == "docling"
    assert parsed.page_count is None
    assert parsed.check_coverage()[0]
    assert "预付 | 50%" in parsed.canonical_text
    assert "合同生效后10日内支付50%" in parsed.canonical_text
    assert "技术服务合同" in parsed.canonical_text
    assert parsed.docling_artifact is not None
    assert parsed.docling_artifact["provider"] == "docling"
    assert parsed.docling_artifact["doclingDocument"]["schema_name"] == "DoclingDocument"
    assert all(c.page_start is None for c in parsed.clauses)


@pytest.mark.skipif(os.environ.get("CLAUSELENS_TEST_DOCLING_PDF") != "1", reason="live Docling PDF needs cached layout/table models (set CLAUSELENS_TEST_DOCLING_PDF=1)")
def test_live_docling_pdf_roundtrip_with_models() -> None:
    pytest.importorskip("docling")
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(50, 800, "MASTER SERVICE AGREEMENT")
    pdf.setFont("Helvetica", 11)
    lines = [
        ("Party A: Xinghe Technology Co., Ltd.", 750),
        ("Party B: Yunshu Software Co., Ltd.", 710),
        ("Article 1 Payment Terms", 640),
        ("Party A shall pay the service fee within thirty (30) days after receiving a valid invoice.", 600),
        ("Article 2 Confidentiality", 530),
        ("Both parties shall keep confidential information strictly confidential.", 490),
    ]
    for line, y in lines:
        pdf.drawString(50, y, line)
    pdf.showPage()
    pdf.save()
    data = buffer.getvalue()
    started = time.perf_counter()
    parsed = parse_contract_bytes(data, "live-docling.pdf", engine="docling")
    assert parsed.parser_engine == "docling"
    assert parsed.page_count == 1
    assert parsed.check_coverage()[0]
    assert "Payment Terms" in parsed.canonical_text
    assert [c.id for c in parsed.clauses][1:] == ["s-1", "s-2"]
    assert all(c.page_start == 1 for c in parsed.clauses)
    assert all(c.bbox_start is not None and len(c.bbox_start) == 4 for c in parsed.clauses)
    assert parsed.docling_artifact is not None and parsed.docling_artifact["offsetMap"]
    assert time.perf_counter() - started > 0
