"""Report export tests: PDF typography/contrast and escaped content."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from clauselens import reports
from clauselens.store import Store


def _relative_luminance(rgb: int) -> float:
    r, g, b = ((rgb >> 16) & 0xFF) / 255, ((rgb >> 8) & 0xFF) / 255, (rgb & 0xFF) / 255
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_pdf_report_uses_dark_contrast_colors_and_escaped_clause_breaks(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    detail = store.get_contract("ct_ccl_01")
    assert detail is not None
    pdf = reports.render_report_pdf(detail)
    assert pdf.startswith(b"%PDF")

    doc = pymupdf.open(stream=pdf, filetype="pdf")
    text = "\n".join(page.get_text() for page in doc)
    assert detail["title"] in text
    assert "原条款定位" in text
    # Clause line breaks are rendered as line breaks, not literal escaped tags.
    assert "<br/>" not in text
    assert "<br>" not in text

    colors: set[int] = set()
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if span.get("text", "").strip():
                        colors.add(int(span["color"]))
    assert colors
    # Every text color is a strong dark ink on white (no pale #60758d / #8a9bb0).
    assert max(_relative_luminance(color) for color in colors) < 0.35
    assert 0x60758D not in colors and 0x8A9BB0 not in colors


def test_pdf_report_marks_needs_human_findings(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    detail = store.get_contract("ct_ccl_01")
    assert detail is not None
    detail["risks"][0]["verdict"] = "needs_human"
    pdf = reports.render_report_pdf(detail)
    text = "\n".join(page.get_text() for page in pymupdf.open(stream=pdf, filetype="pdf"))
    assert "needs_human" in text
