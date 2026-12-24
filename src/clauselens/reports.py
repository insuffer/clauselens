"""Deterministic report/contract exporters (HTML, PDF, DOCX).

Report rendering never calls a model: it consumes the persisted contract detail
(findings, evidence handles, coverage) and produces an offline, self-contained file.
"""

from __future__ import annotations

import html
import io
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DISCLAIMER = (
    "免责声明：本报告由 AI 辅助生成，仅用于企业内部合同风险提示与审阅参考，不构成正式法律意见。"
    "报告中的风险结论均绑定可回链的证据句柄；“未发现”类结论仅承诺在所列检索覆盖范围内未发现支持性约定，"
    "不构成对合同全文的绝对保证。请在签署前由具备资质的法务人员复核。"
)

LEVEL_LABEL = {"high": "高风险", "medium": "中风险", "low": "低风险"}
LEVEL_COLOR = {"high": "#a61e30", "medium": "#7a4e06", "low": "#0d604a"}
LEVEL_BG = {"high": "#fdecee", "medium": "#fff4df", "low": "#e8f7f2"}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _evidence_loc_html(evidence: dict[str, Any]) -> tuple[str, str]:
    """(data attributes, visible label) for evidence page/bbox provenance.

    Only real parser provenance is emitted. Without a rendered page image
    there is no visual highlight to draw, so bbox is exposed as data
    attributes (normalised 0-1 coordinates) for a future page viewer,
    never as a fake on-page marker.
    """
    loc = evidence.get("loc") or {}
    page = loc.get("page")
    bbox = loc.get("bbox")
    attrs = ""
    label = ""
    if isinstance(page, int) and page > 0:
        attrs += f' data-page="{page}"'
        label = f'<span class="loc">第 {page} 页</span>'
    if (
        isinstance(bbox, (list, tuple))
        and len(bbox) == 4
        and all(isinstance(v, (int, float)) for v in bbox)
    ):
        attrs += ' data-bbox="' + ",".join(f"{float(v):.4f}" for v in bbox) + '"'
    return attrs, label


# ---------------------------------------------------------------------------
# Contract files
# ---------------------------------------------------------------------------


def render_contract_docx(title: str, text: str) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    section.left_margin = Cm(2.4)
    section.right_margin = Cm(2.4)

    def set_font(run, size: float = 10.5, bold: bool = False, color: RGBColor | None = None) -> None:
        run.font.name = "Microsoft YaHei"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        run.font.size = Pt(size)
        run.bold = bold
        if color is not None:
            run.font.color.rgb = color

    heading = doc.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(heading.add_run(title), size=18, bold=True, color=RGBColor(0x10, 0x2A, 0x43))

    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(meta.add_run("衡契 HENGQI AI · 合同原文（仅供审阅演示）"), size=9, color=RGBColor(0x6B, 0x82, 0x9B))

    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.45
        is_heading = (
            line.startswith("第") and ("条" in line[:12] or "章" in line[:12]) or line == title
        )
        set_font(p.add_run(line), size=11.5 if is_heading else 10.5, bold=is_heading, color=RGBColor(0x12, 0x2B, 0x45) if is_heading else None)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def render_contract_text(title: str, text: str, code: str = "") -> bytes:
    header = f"{title}\n合同编号：{code}\n\n" if code else f"{title}\n\n"
    return (header + (text or "")).encode("utf-8")


# ---------------------------------------------------------------------------
# HTML report
# ---------------------------------------------------------------------------


def render_report_html(contract: dict[str, Any]) -> str:
    generated = contract.get("meta", {}).get("generatedAt") or datetime.now().strftime("%Y-%m-%d %H:%M")
    summary = contract["riskSummary"]
    level = contract["riskLevel"]
    risks = contract["risks"]
    suggestions = contract["suggestions"]
    basic_info = contract["basicInfo"]
    meta = contract["meta"]

    def risk_rows() -> str:
        if not risks:
            return '<div class="empty">本次审查未识别出需要提示的风险条款。</div>'
        rows = []
        for r in risks:
            evidence = "".join(
                f'<div class="quote"{attrs}><span class="handle">{_esc(e.get("handle", ""))}</span>{label}{_esc(e.get("normalizedQuote", ""))}</div>'
                for e in (r.get("evidence") or [])
                for attrs, label in [_evidence_loc_html(e)]
            )
            neg = r.get("negativeEvidence")
            neg_html = ""
            if neg:
                excluded = "".join(
                    f'<li><b>{_esc(c.get("heading") or c.get("clauseId"))}</b>：{_esc(c.get("reason"))}</li>'
                    for c in neg.get("excluded", [])
                )
                neg_html = (
                    f'<div class="neg"><b>负向证据（{_esc(neg.get("note", ""))}）</b><ul>{excluded or "<li>无命中候选条款</li>"}</ul></div>'
                )
            sug = r.get("suggestion")
            sug_html = f'<div class="suggestion"><b>AI 修改建议：</b>{_esc(sug["content"])}</div>' if sug else ""
            rows.append(
                f"""
                <section class="risk">
                  <div class="risk-head">
                    <span class="pill" style="color:{LEVEL_COLOR[r['riskLevel']]};background:{LEVEL_BG[r['riskLevel']]}">{LEVEL_LABEL[r['riskLevel']]}</span>
                    <h3>{_esc(r['clauseLabel'])} · {_esc(r['title'])}</h3>
                    <span class="category">{_esc(r['category'])}</span>
                  </div>
                  <p class="desc">{_esc(r['description'])}</p>
                  <div class="label">原条款定位</div>
                  <pre class="clause">{_esc(r['clauseText'])}</pre>
                  <div class="label">证据句柄（{_esc(r.get('ruleTitle', ''))}）</div>
                  {evidence or '<div class="muted">无支持性句柄（缺失型结论，见负向证据）</div>'}
                  {neg_html}
                  {sug_html}
                </section>
                """
            )
        return "".join(rows)

    sug_rows = "".join(
        f"""
        <tr>
          <td>{_esc(s['itemNo'])}</td>
          <td>{_esc(s['title'])}</td>
          <td>{_esc(s['content'])}</td>
          <td>{'已采纳' if s['adopted'] else '待处理'}</td>
        </tr>
        """
        for s in suggestions
    )
    info_cells = "".join(f"<div><span>{_esc(i['label'])}</span><b>{_esc(i['value'])}</b></div>" for i in basic_info)
    type_bars = "".join(
        f'<div class="bar-row"><span>{_esc(t["name"])}</span><div class="track"><i style="width:{max(8, int(t["count"] / max(1, summary["total"]) * 100))}%"></i></div><b>{t["count"]} 条</b></div>'
        for t in summary["types"]
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_esc(contract['title'])} · 审查报告</title>
<style>
  :root {{ --ink:#0f2238; --muted:#60758d; --line:#dbe5f0; --bg:#f4f7fb; --brand:#0f7fa6; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink); font-family:"Microsoft YaHei","PingFang SC","Noto Sans SC",sans-serif; line-height:1.7; }}
  .page {{ max-width:900px; margin:28px auto; background:#fff; border-radius:14px; box-shadow:0 12px 36px rgba(20,45,80,.08); overflow:hidden; }}
  header {{ padding:38px 44px 30px; background:linear-gradient(135deg,#08111f 0%,#0d2238 55%,#0f3b4c 100%); color:#eef7ff; position:relative; }}
  header .brand {{ font-size:13px; letter-spacing:1.5px; color:#7dd9ee; font-weight:700; }}
  header h1 {{ margin:18px 0 8px; font-size:28px; line-height:1.35; }}
  header .sub {{ color:#9db4cc; font-size:13px; }}
  header .chips {{ margin-top:16px; display:flex; gap:10px; flex-wrap:wrap; }}
  .chip {{ padding:5px 12px; border-radius:999px; font-size:12px; font-weight:700; }}
  .chip.high {{ background:rgba(255,107,122,.18); color:#ff9aa5; border:1px solid rgba(255,140,150,.35); }}
  .chip.medium {{ background:rgba(245,185,85,.16); color:#ffd18a; border:1px solid rgba(245,185,85,.35); }}
  .chip.low {{ background:rgba(66,217,165,.14); color:#77ecc5; border:1px solid rgba(66,217,165,.32); }}
  .chip.ghost {{ background:rgba(255,255,255,.06); color:#b9d0e8; border:1px solid rgba(255,255,255,.12); }}
  main {{ padding:32px 44px 40px; }}
  .summary {{ display:grid; grid-template-columns:180px 1fr; gap:26px; align-items:center; padding:22px; border:1px solid var(--line); border-radius:14px; }}
  .score {{ width:130px; height:130px; border-radius:50%; margin:auto; display:flex; flex-direction:column; align-items:center; justify-content:center; font-size:38px; font-weight:800; border:9px solid {LEVEL_COLOR[level]}; color:{LEVEL_COLOR[level]}; }}
  .score small {{ font-size:12px; color:var(--muted); font-weight:600; }}
  .summary h2 {{ margin:0 0 6px; font-size:19px; }}
  .summary p {{ margin:4px 0; color:var(--muted); font-size:13.5px; }}
  .stats {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin:16px 0 0; }}
  .stats div {{ background:#f6f9fc; border-radius:10px; padding:12px 14px; }}
  .stats span {{ display:block; font-size:12px; color:var(--muted); }}
  .stats b {{ font-size:19px; }}
  h2.section {{ font-size:18px; margin:34px 0 14px; padding-left:12px; border-left:4px solid var(--brand); }}
  .info-grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:12px; }}
  .info-grid div {{ border:1px solid var(--line); border-radius:10px; padding:12px 14px; }}
  .info-grid span {{ display:block; font-size:12px; color:var(--muted); margin-bottom:3px; }}
  .info-grid b {{ font-size:14px; }}
  .risk {{ border:1px solid var(--line); border-radius:12px; padding:18px 20px; margin-bottom:14px; page-break-inside:avoid; }}
  .risk-head {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; }}
  .risk-head h3 {{ margin:0; font-size:15.5px; flex:1; }}
  .pill {{ padding:3px 10px; border-radius:999px; font-size:12px; font-weight:700; white-space:nowrap; }}
  .category {{ font-size:12px; color:var(--muted); border:1px solid var(--line); border-radius:999px; padding:2px 9px; }}
  .desc {{ margin:10px 0 8px; font-size:14px; }}
  .label {{ margin-top:10px; font-size:12px; font-weight:700; color:var(--muted); letter-spacing:.5px; }}
  pre.clause {{ margin:6px 0 0; padding:12px 14px; background:#f6f9fc; border-radius:8px; white-space:pre-wrap; font-family:inherit; font-size:13px; color:#31475f; }}
  .quote {{ margin-top:6px; padding:9px 12px; background:#eef8fb; border-left:3px solid #27a8c7; border-radius:6px; font-size:13px; }}
  .handle {{ display:inline-block; margin-right:8px; font-family:Consolas,monospace; font-size:11px; color:#0c6f8d; background:#d8f1f7; border-radius:4px; padding:1px 6px; }}
  .loc {{ display:inline-block; margin-right:8px; font-size:11px; color:#486581; }}
  .neg {{ margin-top:10px; padding:10px 12px; background:#fff8e8; border-radius:8px; font-size:12.5px; color:#704d12; }}
  .neg ul {{ margin:6px 0 0; padding-left:18px; }}
  .suggestion {{ margin-top:10px; padding:10px 12px; background:#eef9f4; border-radius:8px; font-size:13px; color:#145c44; }}
  .muted {{ color:var(--muted); font-size:12.5px; }}
  .bar-row {{ display:grid; grid-template-columns:110px 1fr 48px; gap:12px; align-items:center; margin:8px 0; font-size:13px; }}
  .bar-row .track {{ height:7px; border-radius:99px; background:#e8eef6; overflow:hidden; }}
  .bar-row .track i {{ display:block; height:100%; border-radius:99px; background:linear-gradient(90deg,#29c4e8,#4a86ff); }}
  .bar-row b {{ text-align:right; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ border:1px solid var(--line); padding:9px 10px; text-align:left; vertical-align:top; }}
  th {{ background:#f4f8fc; font-size:12px; color:var(--muted); }}
  td:first-child {{ width:46px; text-align:center; font-weight:700; }}
  td:last-child {{ width:70px; white-space:nowrap; }}
  .empty {{ padding:24px; text-align:center; color:var(--muted); border:1px dashed var(--line); border-radius:12px; }}
  footer {{ padding:20px 44px 30px; border-top:1px solid var(--line); font-size:12px; color:var(--muted); background:#fbfdff; }}
  .print-btn {{ position:fixed; right:24px; bottom:24px; border:0; border-radius:999px; padding:12px 20px; background:#0d2a45; color:#fff; font-size:14px; cursor:pointer; box-shadow:0 8px 24px rgba(13,42,69,.25); }}
  @media print {{ body {{ background:#fff; }} .page {{ margin:0; box-shadow:none; border-radius:0; max-width:none; }} .print-btn {{ display:none; }} }}
  @media (max-width:720px) {{ .summary {{ grid-template-columns:1fr; }} .stats, .info-grid {{ grid-template-columns:1fr 1fr; }} main, header, footer {{ padding-left:22px; padding-right:22px; }} }}
</style>
</head>
<body>
<div class="page">
  <header>
    <div class="brand">衡契 HENGQI AI · 合同审查报告</div>
    <h1>{_esc(contract['title'])}</h1>
    <div class="sub">合同编号 {_esc(contract['code'])} · 报告生成时间 {_esc(generated)} · 标准条款库 {_esc(meta.get('standardVersion', 'v2.4'))}</div>
    <div class="chips">
      <span class="chip {_esc(level)}">{LEVEL_LABEL[level]}</span>
      <span class="chip ghost">综合风险评分 {contract['riskScore']} / 100</span>
      <span class="chip ghost">共 {summary['total']} 项风险条款</span>
    </div>
  </header>
  <main>
    <div class="summary">
      <div class="score">{contract['riskScore']}<small>风险指数</small></div>
      <div>
        <h2>{summary['levelText']} · {summary['suggestionText']}</h2>
        <p>{_esc(contract['summary'])}</p>
        <p>{_esc(summary['percentileText'])} · 风险密度 {_esc(summary['density'])} · {_esc(summary['industryComparison'])}</p>
        <div class="stats">
          <div><span>高风险条款</span><b style="color:#d94c5b">{summary['high']}</b></div>
          <div><span>中风险条款</span><b style="color:#c48524">{summary['medium']}</b></div>
          <div><span>低风险条款</span><b style="color:#19916f">{summary['low']}</b></div>
          <div><span>已采纳建议</span><b>{sum(1 for s in suggestions if s['adopted'])} / {len(suggestions)}</b></div>
        </div>
      </div>
    </div>

    <h2 class="section">一、合同基本信息</h2>
    <div class="info-grid">{info_cells}</div>

    <h2 class="section">二、风险类型分布</h2>
    {type_bars or '<div class="muted">无风险类型数据</div>'}

    <h2 class="section">三、风险条款与证据链（共 {summary['total']} 项）</h2>
    {risk_rows()}

    <h2 class="section">四、AI 修改建议（{len(suggestions)} 条，已采纳 {sum(1 for s in suggestions if s['adopted'])} 条）</h2>
    {('<table><thead><tr><th>#</th><th>建议标题</th><th>建议内容</th><th>状态</th></tr></thead><tbody>' + sug_rows + '</tbody></table>') if suggestions else '<div class="empty">本次审查未生成修改建议。</div>'}

    <h2 class="section">五、审查方法与覆盖声明</h2>
    <p class="muted">本报告由条款透镜（ClauseLens）审查引擎生成：每条规则独立执行，全部结论数量与规则数量一致；支持性引文均通过服务端签发的证据句柄核验，引用定位核验率为构造不变量。对于“缺失”或“未发现反例”类结论，引擎按查询族执行确定性检索，并保存候选条款排除理由作为负向证据。</p>
  </main>
  <footer>{_esc(DISCLAIMER)}</footer>
</div>
<button class="print-btn" onclick="window.print()">打印 / 另存为 PDF</button>
</body>
</html>"""


# ---------------------------------------------------------------------------
# PDF report (ReportLab, CID Chinese font, zero external font files)
# ---------------------------------------------------------------------------

_PDF_FALLBACK_FONT = "STSong-Light"
_PDF_FONT_CACHE: tuple[str, str] | None = None


def _register_pdf_fonts() -> tuple[str, str]:
    """Register a readable embedded CJK TrueType family when available.

    The built-in ``STSong-Light`` CID font is not embedded and often renders as
    very thin, pale strokes in PDF viewers. Prefer a local Microsoft YaHei /
    Noto / WenQuanYi font (embedded subset) for strong, consistent contrast;
    fall back to the CID font when no local font exists.
    """
    global _PDF_FONT_CACHE
    if _PDF_FONT_CACHE is not None:
        return _PDF_FONT_CACHE
    candidates: list[tuple[Path, Path, int]] = []
    env_normal = os.environ.get("CLAUSELENS_PDF_FONT", "").strip()
    if env_normal:
        env_bold = os.environ.get("CLAUSELENS_PDF_BOLD_FONT", "").strip()
        candidates.append((Path(env_normal), Path(env_bold) if env_bold else Path(env_normal), 0))
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates.extend(
        [
            (win_fonts / "msyh.ttc", win_fonts / "msyhbd.ttc", 0),
            (win_fonts / "Deng.ttf", win_fonts / "Dengb.ttf", 0),
            (win_fonts / "simhei.ttf", win_fonts / "simhei.ttf", 0),
            (
                Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
                2,
            ),
            (
                Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
                Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
                0,
            ),
            (
                Path("/System/Library/Fonts/PingFang.ttc"),
                Path("/System/Library/Fonts/PingFang.ttc"),
                0,
            ),
        ]
    )
    for normal_path, bold_path, subfont in candidates:
        if not normal_path.is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont("ClauseLensSans", str(normal_path), subfontIndex=subfont))
            if bold_path.is_file():
                pdfmetrics.registerFont(TTFont("ClauseLensSans-Bold", str(bold_path), subfontIndex=subfont))
                bold_name = "ClauseLensSans-Bold"
            else:
                bold_name = "ClauseLensSans"
            pdfmetrics.registerFontFamily(
                "ClauseLensSans",
                normal="ClauseLensSans",
                bold=bold_name,
                italic="ClauseLensSans",
                boldItalic=bold_name,
            )
            _PDF_FONT_CACHE = ("ClauseLensSans", bold_name)
            return _PDF_FONT_CACHE
        except Exception:
            continue
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(_PDF_FALLBACK_FONT))
    except Exception:
        pass
    pdfmetrics.registerFontFamily(
        _PDF_FALLBACK_FONT,
        normal=_PDF_FALLBACK_FONT,
        bold=_PDF_FALLBACK_FONT,
        italic=_PDF_FALLBACK_FONT,
        boldItalic=_PDF_FALLBACK_FONT,
    )
    _PDF_FONT_CACHE = (_PDF_FALLBACK_FONT, _PDF_FALLBACK_FONT)
    return _PDF_FONT_CACHE


def _pdf_styles() -> dict[str, ParagraphStyle]:
    normal_font, bold_font = _register_pdf_fonts()
    base = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle("CnTitle", parent=base["Title"], fontName=bold_font, fontSize=21, leading=29, textColor=colors.HexColor("#0b2239"), alignment=TA_LEFT, spaceAfter=4),
        "sub": ParagraphStyle("CnSub", parent=base["Normal"], fontName=normal_font, fontSize=9.2, leading=14.5, textColor=colors.HexColor("#334e68"), spaceAfter=10),
        "h2": ParagraphStyle("CnH2", parent=base["Heading2"], fontName=bold_font, fontSize=14.2, leading=21, textColor=colors.HexColor("#0a4b66"), spaceBefore=12, spaceAfter=6),
        "h3": ParagraphStyle("CnH3", parent=base["Heading3"], fontName=normal_font, fontSize=11.3, leading=17.5, textColor=colors.HexColor("#0b2239"), spaceBefore=8, spaceAfter=3),
        "body": ParagraphStyle("CnBody", parent=base["BodyText"], fontName=normal_font, fontSize=10.2, leading=16.5, textColor=colors.HexColor("#14293d"), spaceAfter=3),
        "small": ParagraphStyle("CnSmall", parent=base["BodyText"], fontName=normal_font, fontSize=8.8, leading=13.6, textColor=colors.HexColor("#3b536b"), spaceAfter=2),
        "quote": ParagraphStyle("CnQuote", parent=base["BodyText"], fontName=normal_font, fontSize=9.2, leading=14.5, textColor=colors.HexColor("#0c3a4c"), leftIndent=8, backColor=colors.HexColor("#eef8fb"), borderPadding=5, spaceBefore=3, spaceAfter=5),
        "suggestion": ParagraphStyle("CnSug", parent=base["BodyText"], fontName=normal_font, fontSize=9.4, leading=15, textColor=colors.HexColor("#0b4330"), leftIndent=8, backColor=colors.HexColor("#eaf7f1"), borderPadding=5, spaceBefore=3, spaceAfter=5),
        "disclaimer": ParagraphStyle("CnDisc", parent=base["BodyText"], fontName=normal_font, fontSize=8.1, leading=13, textColor=colors.HexColor("#3d5268"), spaceBefore=10),
    }
    return styles


def render_report_pdf(contract: dict[str, Any]) -> bytes:
    styles = _pdf_styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=17 * mm, bottomMargin=17 * mm,
        title=f"{contract['title']} · 审查报告", author="衡契 HENGQI AI",
    )
    summary = contract["riskSummary"]
    story: list[Any] = []
    story.append(Paragraph("衡契 HENGQI AI · 合同审查报告", styles["sub"]))
    story.append(Paragraph(_esc(contract["title"]), styles["title"]))
    story.append(Paragraph(
        f"合同编号 {_esc(contract['code'])}　|　生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M')}　|　"
        f"综合风险评分 {contract['riskScore']} / 100　|　{summary['levelText']} · {summary['suggestionText']}",
        styles["sub"],
    ))

    # Summary table
    lvl_color = {"high": "#fdecee", "medium": "#fff4df", "low": "#e8f7f2"}[contract["riskLevel"]]
    summary_data = [
        [Paragraph("<b>综合风险评分</b>", styles["small"]), Paragraph("<b>风险条款</b>", styles["small"]), Paragraph("<b>高风险</b>", styles["small"]), Paragraph("<b>中风险</b>", styles["small"]), Paragraph("<b>低风险</b>", styles["small"]), Paragraph("<b>已采纳建议</b>", styles["small"])],
        [Paragraph(f"<b>{contract['riskScore']}</b>", styles["h2"]), Paragraph(f"<b>{summary['total']}</b>", styles["h2"]), Paragraph(f"<b>{summary['high']}</b>", styles["h2"]), Paragraph(f"<b>{summary['medium']}</b>", styles["h2"]), Paragraph(f"<b>{summary['low']}</b>", styles["h2"]), Paragraph(f"<b>{contract['adoptedCount']} / {len(contract['suggestions'])}</b>", styles["h2"])],
    ]
    t = Table(summary_data, colWidths=[30 * mm, 28 * mm, 24 * mm, 24 * mm, 24 * mm, 36 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f7fafc")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eff6")),
        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#9fb6ca")),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, colors.HexColor("#c5d4e2")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("BACKGROUND", (0, 1), (0, 1), colors.HexColor(lvl_color)),
    ]))
    story.append(t)
    story.append(Spacer(1, 5))
    story.append(Paragraph(_esc(contract["summary"]), styles["body"]))
    story.append(Paragraph(
        f"{_esc(summary['percentileText'])}　·　风险密度 {_esc(summary['density'])}　·　{_esc(summary['industryComparison'])}　·　{_esc(summary['concentration'])}",
        styles["small"],
    ))

    # Basic info
    story.append(Paragraph("一、合同基本信息", styles["h2"]))
    info = contract["basicInfo"]
    rows = []
    for i in range(0, len(info), 2):
        pair = info[i : i + 2]
        row = []
        for cell in pair:
            row.append(Paragraph(f"<font color='#3b536b'>{_esc(cell['label'])}</font><br/><b><font color='#0b2239'>{_esc(cell['value'])}</font></b>", styles["body"]))
        if len(row) == 1:
            row.append(Paragraph("", styles["body"]))
        rows.append(row)
    info_table = Table(rows, colWidths=[87 * mm, 87 * mm])
    info_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#9fb6ca")),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, colors.HexColor("#c5d4e2")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(info_table)

    # Risks
    story.append(Paragraph(f"二、风险条款与证据链（共 {summary['total']} 项）", styles["h2"]))
    if not contract["risks"]:
        story.append(Paragraph("本次审查未识别出需要提示的风险条款。", styles["body"]))
    for idx, risk in enumerate(contract["risks"], 1):
        color = LEVEL_COLOR[risk["riskLevel"]]
        verdict_note = " · needs_human" if risk.get("verdict") == "needs_human" else ""
        story.append(Spacer(1, 3))
        story.append(Paragraph(
            f"<font color='{color}'><b>[{LEVEL_LABEL[risk['riskLevel']]}{verdict_note}]</b></font> "
            f"<b>{idx}. {_esc(risk['clauseLabel'])} · {_esc(risk['title'])}</b>　"
            f"<font color='#3b536b' size='8.5'>{_esc(risk['category'])} | {_esc(risk.get('ruleTitle', ''))}</font>",
            styles["h3"],
        ))
        story.append(Paragraph(_esc(risk["description"]), styles["body"]))
        clause_preview = "<br/>".join(_esc(line) for line in risk["clauseText"].splitlines())
        story.append(Paragraph(f"<font color='#3b536b' size='8.5'>原条款定位</font><br/>{clause_preview}", styles["small"]))
        for e in risk.get("evidence") or []:
            story.append(Paragraph(
                f"<b>{_esc(e.get('handle', ''))}</b>　{_esc(e.get('normalizedQuote', ''))}",
                styles["quote"],
            ))
        neg = risk.get("negativeEvidence")
        if neg:
            excluded = "；".join(f"{c.get('heading') or c.get('clauseId')}：{c.get('reason')}" for c in neg.get("excluded", []))
            story.append(Paragraph(
                f"<b>负向证据</b>　{_esc(neg.get('note', ''))}<br/>{_esc(excluded)}",
                styles["quote"],
            ))
        if risk.get("suggestion"):
            adopted = "（已采纳）" if risk["suggestion"].get("adopted") else ""
            story.append(Paragraph(f"<b>AI 修改建议{adopted}：</b>{_esc(risk['suggestion']['content'])}", styles["suggestion"]))

    # Suggestions
    story.append(Paragraph(f"三、AI 修改建议（{len(contract['suggestions'])} 条）", styles["h2"]))
    if not contract["suggestions"]:
        story.append(Paragraph("本次审查未生成修改建议。", styles["body"]))
    for s in contract["suggestions"]:
        story.append(Paragraph(
            f"<b>{_esc(s['itemNo'])}　{_esc(s['title'])}</b>　<font color='{'#0d604a' if s['adopted'] else '#7a4e06'}'>[{'已采纳' if s['adopted'] else '待处理'}]</font><br/>{_esc(s['content'])}",
            styles["body"],
        ))

    story.append(Paragraph("四、审查方法与覆盖声明", styles["h2"]))
    story.append(Paragraph(
        "本报告由条款透镜（ClauseLens）审查引擎生成：每条规则独立执行，结论数量与规则数量一致；支持性引文均通过服务端签发的证据句柄核验。"
        "对于“缺失”或“未发现反例”类结论，引擎按查询族执行确定性检索并保存候选条款排除理由作为负向证据。",
        styles["small"],
    ))
    story.append(Paragraph(_esc(DISCLAIMER), styles["disclaimer"]))

    def footer(canvas, doc_obj):
        normal_font, _ = _register_pdf_fonts()
        canvas.saveState()
        canvas.setFont(normal_font, 8)
        canvas.setFillColor(colors.HexColor("#3d5268"))
        canvas.drawString(18 * mm, 9 * mm, f"衡契 HENGQI AI · {contract['code']} · 仅供内部审阅参考")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"第 {doc_obj.page} 页")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# DOCX report
# ---------------------------------------------------------------------------


def render_report_docx(contract: dict[str, Any]) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    section.left_margin = Cm(2.3)
    section.right_margin = Cm(2.3)

    def style_run(run, size: float = 10.5, bold: bool = False, color: str | None = None) -> None:
        run.font.name = "Microsoft YaHei"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        run.font.size = Pt(size)
        run.bold = bold
        if color:
            run.font.color.rgb = RGBColor.from_string(color)

    def add_paragraph(text: str, size: float = 10.5, bold: bool = False, color: str | None = None, space_after: float = 4, align=None):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(space_after)
        p.paragraph_format.line_spacing = 1.35
        if align is not None:
            p.alignment = align
        style_run(p.add_run(text), size=size, bold=bold, color=color)
        return p

    add_paragraph("衡契 HENGQI AI · 合同审查报告", size=9, color="0F7FA6", bold=True, space_after=2)
    add_paragraph(contract["title"], size=20, bold=True, color="102A43", space_after=2)
    add_paragraph(
        f"合同编号 {contract['code']}　|　生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M')}　|　"
        f"综合风险评分 {contract['riskScore']} / 100　|　{contract['riskSummary']['levelText']} · {contract['riskSummary']['suggestionText']}",
        size=9, color="60758D", space_after=10,
    )
    summary = contract["riskSummary"]
    add_paragraph(contract["summary"], size=11, bold=True, color="102A43")
    add_paragraph(
        f"风险条款 {summary['total']} 项（高风险 {summary['high']} · 中风险 {summary['medium']} · 低风险 {summary['low']}）；"
        f"已采纳建议 {contract['adoptedCount']} / {len(contract['suggestions'])}；{summary['percentileText']}；风险密度 {summary['density']}。",
        size=9.5, color="4A6079",
    )

    add_paragraph("一、合同基本信息", size=13.5, bold=True, color="0F5F7D", space_after=6)
    info = contract["basicInfo"]
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for i in range(0, len(info), 2):
        row = table.add_row().cells
        for j in range(2):
            if i + j < len(info):
                cell = info[i + j]
                row[j].text = ""
                p = row[j].paragraphs[0]
                style_run(p.add_run(cell["label"] + "："), size=8.5, color="60758D")
                style_run(p.add_run(str(cell["value"])), size=9.5, bold=True)
    add_paragraph("", size=4)

    add_paragraph(f"二、风险条款与证据链（共 {summary['total']} 项）", size=13.5, bold=True, color="0F5F7D", space_after=6)
    if not contract["risks"]:
        add_paragraph("本次审查未识别出需要提示的风险条款。", size=10)
    for idx, risk in enumerate(contract["risks"], 1):
        level_label = LEVEL_LABEL[risk["riskLevel"]]
        add_paragraph(
            f"[{level_label}] {idx}. {risk['clauseLabel']} · {risk['title']}",
            size=11.5, bold=True, color=LEVEL_COLOR[risk["riskLevel"]].lstrip("#"), space_after=2,
        )
        add_paragraph(risk["description"], size=10.2, color="1F354D")
        add_paragraph("原条款定位：\n" + risk["clauseText"], size=9, color="546A82", space_after=4)
        for e in risk.get("evidence") or []:
            add_paragraph(f"证据 {e.get('handle', '')}：{e.get('normalizedQuote', '')}", size=9.2, color="1B5B70")
        neg = risk.get("negativeEvidence")
        if neg:
            add_paragraph(f"负向证据：{neg.get('note', '')}", size=9, color="7A5716")
            for c in neg.get("excluded", []):
                add_paragraph(f"· {c.get('heading') or c.get('clauseId')}：{c.get('reason')}", size=8.8, color="7A5716")
        if risk.get("suggestion"):
            adopted = "（已采纳）" if risk["suggestion"].get("adopted") else ""
            add_paragraph(f"AI 修改建议{adopted}：{risk['suggestion']['content']}", size=9.6, bold=True, color="145C44", space_after=8)
        else:
            add_paragraph("", size=4)

    add_paragraph(f"三、AI 修改建议（{len(contract['suggestions'])} 条）", size=13.5, bold=True, color="0F5F7D", space_after=6)
    if not contract["suggestions"]:
        add_paragraph("本次审查未生成修改建议。", size=10)
    for s in contract["suggestions"]:
        add_paragraph(f"{s['itemNo']}　{s['title']}　[{'已采纳' if s['adopted'] else '待处理'}]", size=10.4, bold=True, color="102A43", space_after=1)
        add_paragraph(s["content"], size=9.8, color="31475F", space_after=6)

    add_paragraph("四、审查方法与覆盖声明", size=13.5, bold=True, color="0F5F7D", space_after=6)
    add_paragraph(
        "本报告由条款透镜（ClauseLens）审查引擎生成：每条规则独立执行，结论数量与规则数量一致；支持性引文均通过服务端签发的证据句柄核验。"
        "对于“缺失”或“未发现反例”类结论，引擎按查询族执行确定性检索并保存候选条款排除理由作为负向证据。",
        size=9, color="4A6079",
    )
    add_paragraph(DISCLAIMER, size=8.5, color="74879C", space_after=0)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
