"""Conservative cross-page table handling for extracted text blocks.

Table rows arrive as ``cell | cell | cell`` blocks (DOCX tables, and PDF
rows that PyMuPDF kept on one line). A table that continues onto the next
page usually repeats its header row; that repeated header is noise in
clause text and evidence quotes, so it is dropped — but only under the
strict condition that the first table row of the new page is identical
to the header row where the table started and the column count matches.

Anything ambiguous (continuation without a repeated header, column-count
change) is left untouched and surfaced as a warning: a wrong merge is
worse than no merge. Original page provenance of kept rows is preserved.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .parser import TextBlock


def _cells(text: str) -> list[str] | None:
    if " | " not in text:
        return None
    cells = [cell.strip() for cell in text.split("|")]
    cells = [cell for cell in cells if cell]
    return cells if len(cells) >= 2 else None


def merge_cross_page_tables(blocks: list["TextBlock"]) -> tuple[list["TextBlock"], list[str]]:
    """Drop repeated cross-page table headers; warn on ambiguous continuations."""
    warnings: list[str] = []
    result: list["TextBlock"] = []
    header_cells: list[str] | None = None
    header_page: int | None = None
    last_table_page: int | None = None
    in_table = False

    for block in blocks:
        cells = _cells(block.text)
        if cells is None:
            in_table = False
            header_cells = None
            result.append(block)
            continue
        if not in_table:
            in_table = True
            header_cells = cells
            header_page = block.page
            last_table_page = block.page
            result.append(block)
            continue
        # Continuing a table.
        if block.page is not None and last_table_page is not None and block.page != last_table_page:
            if header_cells is not None and cells == header_cells and block.page != header_page:
                warnings.append(
                    f"跨页表格：第 {block.page} 页重复表头已去除，续表与第 {header_page} 页表头合并（保留行页码溯源）。"
                )
                last_table_page = block.page
                continue  # drop repeated header
            if header_cells is not None and len(cells) != len(header_cells):
                warnings.append(
                    f"跨页表格疑似续表：第 {block.page} 页行列数（{len(cells)}）与表头（{len(header_cells)}）不一致，未做合并，请人工核对。"
                )
            elif header_cells is not None:
                warnings.append(
                    f"跨页表格疑似续表：第 {block.page} 页无重复表头，未做自动合并（行序保持原样）。"
                )
        last_table_page = block.page if block.page is not None else last_table_page
        result.append(block)
    return result, warnings
