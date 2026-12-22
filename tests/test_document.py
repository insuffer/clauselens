"""Document layer: clause tree, coverage invariants and parse guards."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
import pytest
from docx import Document

from clauselens.document import DocumentRejected, parse_contract_bytes, parse_contract_file

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "software-development-service.txt"


def test_sample_contract_tree_and_coverage() -> None:
    parsed = parse_contract_file(SAMPLE)
    ok, errors = parsed.check_coverage()
    assert ok, errors
    assert parsed.source_format == "txt"
    assert len(parsed.leaf_clauses()) == 15
    assert parsed.clauses[0].id == "s-preamble"
    by_id = {c.id: c for c in parsed.clauses}
    # Articles are top-level leaf clauses in this fixture; chapter/child paths are generated when numbered headings nest.
    assert by_id["s-8"].title == "知识产权"
    assert by_id["s-4"].title == "交付、测试与验收"
    assert by_id["s-8"].body_text.startswith("8.1")
    for clause in parsed.leaf_clauses():
        assert parsed.canonical_text[clause.start : clause.end] == clause.text
    # Adjacent leaf spans tile the canonical text without gaps or overlaps.
    cursor = 0
    for clause in sorted(parsed.leaf_clauses(), key=lambda c: c.start):
        assert clause.start == cursor
        cursor = clause.end
    assert cursor == len(parsed.canonical_text)


def test_clause_body_text_handles_single_line_heading_and_trailing_newline() -> None:
    from clauselens.document.parser import ClauseNode

    single_line = ClauseNode(
        id="s-12",
        heading="第12条 保密与宣传",
        title="保密与宣传",
        level=1,
        text="第12条 保密与宣传12.1 双方应承担保密义务，但未约定保密期限。\n",
        start=0,
        end=35,
        number="12",
    )
    assert "双方应承担保密义务" in single_line.body_text
    normal = ClauseNode(
        id="s-12",
        heading="第12条 保密与宣传",
        title="保密与宣传",
        level=1,
        text="第12条 保密与宣传\n12.1 双方应承担保密义务。",
        start=0,
        end=26,
        number="12",
    )
    assert normal.body_text == "12.1 双方应承担保密义务。"


def test_clause_body_text_keeps_first_line_when_heading_and_body_share_a_line() -> None:
    from clauselens.document.parser import ClauseNode

    # Real DOCX contract: article heading and body are in the same paragraph, followed by
    # the next chapter heading. Stripping the first line would drop the entire clause.
    clause = ClauseNode(
        id="s-45",
        heading="第 45 条",
        title="",
        level=1,
        text="第四十五条 当事人可以向人民法院起诉。\n其他\n",
        start=0,
        end=24,
        number="45",
    )
    assert "第四十五条 当事人可以向人民法院起诉。" in clause.body_text
    assert "其他" in clause.body_text

    heading_only = ClauseNode(
        id="s-2",
        heading="第 2 条 法律适用",
        title="法律适用",
        level=1,
        text="第二条 法律适用\n本合同适用中华人民共和国法律。",
        start=0,
        end=24,
        number="2",
    )
    assert heading_only.body_text == "本合同适用中华人民共和国法律。"


def test_outline_excludes_nothing_and_reports_lengths() -> None:
    parsed = parse_contract_file(SAMPLE)
    outline = parsed.outline()
    assert len(outline) == 15
    assert all(item["chars"] > 0 for item in outline)
    assert all("id" in item and "heading" in item for item in outline)


def test_docx_parse_has_no_fabricated_pages() -> None:
    doc = Document()
    doc.add_paragraph("技术服务合同")
    doc.add_paragraph("甲方：星河科技有限公司")
    doc.add_paragraph("乙方：云枢软件有限公司")
    doc.add_paragraph("第1条 付款方式")
    doc.add_paragraph("甲方应在收到乙方开具的发票后三十（30）日内支付当期服务费。")
    doc.add_paragraph("第2条 保密义务")
    doc.add_paragraph("双方应对合作中知悉的商业秘密承担保密义务。")
    buffer = io.BytesIO()
    doc.save(buffer)
    parsed = parse_contract_bytes(buffer.getvalue(), "技术服务合同.docx", engine="builtin")
    assert parsed.source_format == "docx"
    assert parsed.page_count is None
    assert all(c.page_start is None for c in parsed.clauses)
    assert parsed.check_coverage()[0]
    ids = [c.id for c in parsed.clauses]
    assert ids == ["s-preamble", "s-1", "s-2"]
    assert parsed.clause("s-1").title == "付款方式"
    assert "三十（30）日内" in parsed.clause("s-1").body_text


def test_text_pdf_parse_records_page_provenance() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    text = (
        "SOFTWARE DEVELOPMENT AND TECHNICAL SERVICE AGREEMENT\n"
        "Party A: Xinghe Technology Co., Ltd.\n"
        "Party B: Yunshu Software Co., Ltd.\n"
        "Article 1 Payment Terms\n"
        "Party A shall pay the service fee within thirty (30) days after receiving a valid invoice from Party B.\n"
        "Article 2 Confidentiality\n"
        "Both parties shall keep confidential information strictly confidential during and after the cooperation.\n"
    )
    page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    parsed = parse_contract_bytes(data, "agreement.pdf", engine="builtin")
    assert parsed.source_format == "pdf"
    assert parsed.parser_engine == "builtin"
    assert parsed.page_count == 1
    assert parsed.scanned_pages == []
    assert parsed.check_coverage()[0]
    assert parsed.clauses[0].page_start == 1
    assert parsed.clauses[0].bbox_start is not None
    assert len(parsed.clauses[0].bbox_start) == 4
    assert "Payment Terms" in parsed.canonical_text


def test_blank_pdf_is_rejected_as_scanned() -> None:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(data, "scan.pdf", engine="builtin")
    assert info.value.code == "scanned_pdf"
    assert info.value.pages == [1]


def test_encrypted_pdf_is_rejected() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), "Confidential agreement text. " * 20, fontsize=11)
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner-secret", user_pw="user-secret")
    doc.close()
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(data, "encrypted.pdf", engine="builtin")
    assert info.value.code == "encrypted"


def test_unsupported_and_empty_documents_are_rejected() -> None:
    with pytest.raises(DocumentRejected) as info:
        parse_contract_bytes(b"hello", "contract.doc")
    assert info.value.code == "unsupported_format"
    with pytest.raises(DocumentRejected) as info2:
        parse_contract_bytes(b"", "empty.txt")
    assert info2.value.code == "empty_document"
    with pytest.raises(DocumentRejected) as info3:
        parse_contract_bytes(b"   \n\n  ", "blank.txt")
    assert info3.value.code == "empty_document"


def test_gb18030_text_and_fallback_paragraph_clauses() -> None:
    raw = "设备采购合同\n第一条 设备清单\n乙方向甲方提供服务器十台。\n第二条 付款\n验收合格后三十日内支付。".encode("gb18030")
    parsed = parse_contract_bytes(raw, "采购.txt")
    assert parsed.check_coverage()[0]
    assert len(parsed.clauses) >= 3
    assert "服务器十台" in parsed.canonical_text


def test_canonical_text_normalization() -> None:
    raw = "第1条 付款\n甲方应在收到发票后３０日内支付。\r\n\r\n乙方应——按期交付。".encode("utf-8")
    parsed = parse_contract_bytes(raw, "norm.txt")
    assert "30日内" in parsed.canonical_text
    assert "按期交付" in parsed.canonical_text
    assert "——" not in parsed.canonical_text
    assert "\r" not in parsed.canonical_text


def test_builtin_parses_chinese_enumerated_section_headings_when_no_article_headings() -> None:
    raw = (
        "房屋租赁合同\n"
        "出租人：甲\n"
        "一、租赁期限\n"
        "自2026年1月1日至2026年12月31日。\n"
        "二、租金及支付\n"
        "月租金5000元，每月5日前支付。\n"
        "三、违约责任\n"
        "逾期支付按日万分之五支付违约金。\n"
    ).encode("utf-8")
    parsed = parse_contract_bytes(raw, "lease.txt", engine="builtin")
    assert parsed.check_coverage()[0]
    assert [c.id for c in parsed.clauses] == ["s-preamble", "s-1", "s-2", "s-3"]
    assert parsed.clauses[1].heading == "一、租赁期限"
    assert "每月5日前支付" in parsed.clauses[2].text
    assert parsed.clauses[3].number is None  # label comes from heading, not 第N条
    assert "逾期支付按日万分之五" in parsed.clauses[3].body_text

    # When 第X条 headings exist, body enumerations like "一、" must not split clauses.
    raw2 = "第一条 付款\n一、30日内支付。\n第二条 保密\n保密期限三年。".encode("utf-8")
    parsed2 = parse_contract_bytes(raw2, "articles.txt", engine="builtin")
    assert [c.id for c in parsed2.clauses] == ["s-1", "s-2"]
    assert "一、30日内支付" in parsed2.clauses[0].text
