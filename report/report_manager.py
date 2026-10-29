# report/report_manager.py
import os
import json
import datetime
from html import escape

try:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate,
                                    Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.flowables import HRFlowable
    _HAS_REPORTLAB = True
except Exception:  # 打包环境缺依赖时不阻塞 HTML/JSON 报告
    _HAS_REPORTLAB = False


def _report_root():
    """报告写到用户数据目录，避免安装到 Program Files 后无写权限。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "BPA_AutoCalibration", "reports")


REPORT_ROOT = _report_root()
AUTO_DIR = os.path.join(REPORT_ROOT, "auto")
SEMI_DIR = os.path.join(REPORT_ROOT, "semi")

# ---------- 配色（产线简洁：白底 + 深灰文字 + 绿/红强调色） ----------
INK = "#1D1D1F"
MUTED = "#6E6E73"
LINE = "#E5E5EA"
GRID = "#D1D1D6"
HEAD_BG = "#3A3A3C"
ZEBRA = "#FAFAFB"
LABEL_BG = "#F5F5F7"
PASS_FG, PASS_BG = "#166534", "#E7F6EC"
FAIL_FG, FAIL_BG = "#991B1B", "#FDECEC"
WARN_FG, WARN_BG = "#92400E", "#FEF3C7"

MARGIN_X = 18 * mm
MARGIN_TOP = 18 * mm
MARGIN_BOTTOM = 20 * mm

_FONT_REG = "Helvetica"
_FONT_BOLD = "Helvetica"
_fonts_ready = False


def _ensure_fonts():
    """优先注册微软雅黑（Windows 自带），失败退回内置 STSong-Light。"""
    global _FONT_REG, _FONT_BOLD, _fonts_ready
    if _fonts_ready:
        return
    _fonts_ready = True
    win = os.environ.get("WINDIR", r"C:\Windows")
    reg_path = os.path.join(win, "Fonts", "msyh.ttc")
    bold_path = os.path.join(win, "Fonts", "msyhbd.ttc")
    try:
        pdfmetrics.registerFont(TTFont("BPAFont", reg_path, subfontIndex=0))
        _FONT_REG = "BPAFont"
    except Exception:
        try:
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
            _FONT_REG = "STSong-Light"
        except Exception:
            _FONT_REG = "Helvetica"
    if _FONT_REG == "BPAFont":
        try:
            pdfmetrics.registerFont(TTFont("BPAFontBd", bold_path, subfontIndex=0))
            _FONT_BOLD = "BPAFontBd"
        except Exception:
            _FONT_BOLD = _FONT_REG
    else:
        _FONT_BOLD = _FONT_REG


if _HAS_REPORTLAB:
    class _NumberedCanvas(canvas.Canvas):
        """先缓存每页状态，最后统一补页脚（带总页数）。"""

        def __init__(self, *args, **kwargs):
            canvas.Canvas.__init__(self, *args, **kwargs)
            self._states = []

        def showPage(self):
            self._states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._states)
            for state in self._states:
                self.__dict__.update(state)
                self._draw_footer(total)
                canvas.Canvas.showPage(self)
            canvas.Canvas.save(self)

        def _draw_footer(self, total):
            w = A4[0]
            self.setStrokeColor(colors.HexColor(GRID))
            self.setLineWidth(0.5)
            self.line(MARGIN_X, 15 * mm, w - MARGIN_X, 15 * mm)
            self.setFont(_FONT_REG, 8)
            self.setFillColor(colors.HexColor(MUTED))
            self.drawString(MARGIN_X, 11 * mm,
                            "血压计压力传感器自动化校准 · 仅供产线追溯")
            self.drawRightString(w - MARGIN_X, 11 * mm,
                                 "第 %d 页 / 共 %d 页" % (self._pageNumber, total))


def _px(text, size=8.8, color=INK, bold=False, align=TA_CENTER):
    """单元格/文本统一入口，自动转义 XML 特殊字符。"""
    style = ParagraphStyle(
        name="cell",
        fontName=_FONT_BOLD if bold else _FONT_REG,
        fontSize=size,
        leading=size * 1.35,
        alignment=align,
        textColor=colors.HexColor(color),
        wordWrap="CJK",
    )
    return Paragraph(escape("" if text is None else str(text)), style)


def _badge_style(flag):
    if flag is True:
        return ("PASS", PASS_FG, PASS_BG)
    if flag is False:
        return ("FAIL", FAIL_FG, FAIL_BG)
    return ("ERR", WARN_FG, WARN_BG)


def _section(title):
    return [
        Spacer(1, 6 * mm),
        _px(title, 11, INK, True, TA_LEFT),
        HRFlowable(width="100%", thickness=0.6, color=colors.HexColor(LINE),
                   spaceBefore=1.5 * mm, spaceAfter=3 * mm),
    ]


def _verdict_band(text, stats, kind, frame_w):
    bg, fg = {"PASS": (PASS_BG, PASS_FG),
              "FAIL": (FAIL_BG, FAIL_FG)}.get(kind, (WARN_BG, WARN_FG))
    band = Table(
        [[_px(text, 14, fg, True, TA_LEFT), _px(stats, 8.5, MUTED, False, TA_RIGHT)]],
        colWidths=[frame_w * 0.55, frame_w * 0.45],
        rowHeights=[15 * mm],
    )
    band.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 12),
        ("RIGHTPADDING", (1, 0), (1, 0), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return band


def _meta_table(pairs, frame_w):
    rows = []
    for i in range(0, len(pairs), 2):
        chunk = pairs[i:i + 2]
        cells = []
        for k, v in chunk:
            cells.append(_px(k, 8.5, INK, True))
            cells.append(_px(v, 8.5, INK))
        while len(cells) < 4:
            cells.append(_px("", 8.5))
        rows.append(cells)

    t = Table(rows, colWidths=[frame_w * 0.17, frame_w * 0.33,
                               frame_w * 0.17, frame_w * 0.33])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor(LABEL_BG)),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor(LABEL_BG)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(GRID)),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(GRID)),
    ]))
    return t


def _data_table(headers, rows, fractions, frame_w):
    data = [[_px(h, 8.8, "#FFFFFF", True) for h in headers]]
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(HEAD_BG)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(GRID)),
    ]

    if not rows:
        data.append([_px("无", 8.8, MUTED)])
        cmds.append(("SPAN", (0, 1), (-1, 1)))
        cmds.append(("LINEBELOW", (0, 1), (-1, 1), 0.4, colors.HexColor(LINE)))
    else:
        last = len(headers) - 1
        for i, r in enumerate(rows, 1):
            badge, fg, bg = r["badge"]
            data.append([_px(c, 8.8, INK) for c in r["cells"]]
                        + [_px(badge, 8.8, fg, True)])
            if i % 2 == 0:
                cmds.append(("BACKGROUND", (0, i), (last - 1, i), colors.HexColor(ZEBRA)))
            cmds.append(("BACKGROUND", (last, i), (-1, i), colors.HexColor(bg)))
            cmds.append(("LINEBELOW", (0, i), (-1, i), 0.4, colors.HexColor(LINE)))

    t = Table(data, colWidths=[frame_w * f for f in fractions], repeatRows=1)
    t.setStyle(TableStyle(cmds))
    return t


def _render_pdf(path_pdf, spec):
    if not _HAS_REPORTLAB:
        return False
    _ensure_fonts()
    try:
        w, h = A4
        frame_w = w - 2 * MARGIN_X

        doc = BaseDocTemplate(
            path_pdf, pagesize=A4,
            leftMargin=MARGIN_X, rightMargin=MARGIN_X,
            topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
            title=spec["title"], author="BPA Auto Calibration",
        )

        def _on_page(cv, _doc):
            if cv.getPageNumber() > 1:
                cv.setFont(_FONT_REG, 8)
                cv.setFillColor(colors.HexColor(MUTED))
                cv.drawString(MARGIN_X, h - 12 * mm, spec["subtitle"])
                cv.setStrokeColor(colors.HexColor(GRID))
                cv.setLineWidth(0.5)
                cv.line(MARGIN_X, h - 14 * mm, w - MARGIN_X, h - 14 * mm)

        frame = Frame(MARGIN_X, MARGIN_BOTTOM, frame_w,
                      h - MARGIN_TOP - MARGIN_BOTTOM, id="body",
                      leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        doc.addPageTemplates([PageTemplate(id="report", frames=[frame],
                                           onPage=_on_page)])

        story = [
            _px(spec["title"], 17, INK, True, TA_LEFT),
            Spacer(1, 2 * mm),
            _px(spec["subtitle"], 8.5, MUTED, False, TA_LEFT),
            HRFlowable(width="100%", thickness=0.8, color=colors.HexColor(GRID),
                       spaceBefore=3, spaceAfter=5 * mm),
            _verdict_band(spec["verdict_text"], spec["stats"],
                          spec["verdict_kind"], frame_w),
        ]

        story += _section("一、设备信息")
        story.append(_meta_table(spec["meta_pairs"], frame_w))

        story += _section("二、校准结果")
        story.append(_data_table(spec["headers"], spec["rows"],
                                 spec["col_fractions"], frame_w))

        if spec.get("verify_headers"):
            story += _section("三、边界压力验证（80 / 270 mmHg）")
            story.append(_data_table(spec["verify_headers"], spec["verify_rows"],
                                     spec["verify_col_fractions"], frame_w))

        story += _section(spec.get("note_title", "四、备注"))
        story.append(_px(spec["note"], 8, MUTED, False, TA_LEFT))

        doc.build(story, canvasmaker=_NumberedCanvas)
        return True
    except Exception:
        return False


def _ensure_dir(path):
    os.makedirs(path, exist_ok=True)

def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _file_stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

def _write_json(path_json, data):
    try:
        with open(path_json, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False

def _write_html(path_html, html):
    try:
        with open(path_html, "w", encoding="utf-8") as f:
            f.write(html)
        return True
    except Exception:
        return False

_CSS = """
<style>
  body { font-family: 'Microsoft YaHei', Arial, sans-serif; margin: 24px; color: #1D1D1F; background: #FFF; }
  h1 { font-size: 22px; margin: 0 0 4px 0; }
  .sub { color: #6E6E73; font-size: 12px; margin-bottom: 18px; }
  table { border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 13px; }
  th, td { border: 1px solid #E5E5EA; padding: 8px 10px; text-align: center; vertical-align: middle; }
  th { background: #F5F5F7; font-weight: bold; }
  .ok   { color: #166534; background: #DCFCE7; font-weight: bold; text-align: center; }
  .fail { color: #991B1B; background: #FEE2E2; font-weight: bold; text-align: center; }
  .warn { color: #92400E; background: #FEF3C7; font-weight: bold; text-align: center; }
  .verdict-ok   { color: #166534; font-size: 18px; font-weight: bold; }
  .verdict-fail { color: #991B1B; font-size: 18px; font-weight: bold; }
  .kv { width: 100%; font-size: 13px; }
  .kv td { border: none; padding: 3px 10px 3px 0; text-align: center; vertical-align: middle; }
  .kv td.k { color: #6E6E73; width: 140px; }
  hr { border: none; border-top: 1px solid #E5E5EA; margin: 18px 0; }
</style>
"""


def _badge(pass_flag):
    if pass_flag is True:
        return '<span class="ok">PASS</span>'
    if pass_flag is False:
        return '<span class="fail">FAIL</span>'
    return '<span class="warn">ERR</span>'


def _diff_text(bpa, dut):
    if bpa is None or dut is None:
        return ""
    try:
        return f"{abs(float(bpa) - float(dut)):.2f}"
    except Exception:
        return "-"


def _num_text(value):
    return f"{value:.2f}" if isinstance(value, (int, float)) else "ERR"


def save_auto_report(meta, results, verify_results, abort_flag=False):
    _ensure_dir(AUTO_DIR)
    ts = _file_stamp()
    report_id = f"AUTO-{ts}"
    path_html = os.path.join(AUTO_DIR, f"auto_report_{ts}.html")
    path_json = os.path.join(AUTO_DIR, f"auto_report_{ts}.json")
    path_pdf = os.path.join(AUTO_DIR, f"auto_report_{ts}.pdf")

    all_points = list(results) + list(verify_results or [])
    if abort_flag:
        final = "ABORTED"
        kind = "WARN"
        verdict_html = '<span class="verdict-fail">已中止</span>'
        verdict_text = "已中止"
    elif not all_points:
        final = "EMPTY"
        kind = "WARN"
        verdict_html = '<span class="verdict-fail">无数据</span>'
        verdict_text = "无数据"
    else:
        all_pass = all(bool(r.get("pass")) for r in all_points)
        final = "PASS" if all_pass else "FAIL"
        kind = "PASS" if all_pass else "FAIL"
        verdict_html = ('<span class="verdict-ok">PASS · 全部通过</span>'
                        if all_pass else
                        '<span class="verdict-fail">FAIL · 存在超差</span>')
        verdict_text = "PASS · 全部通过" if all_pass else "FAIL · 存在超差"

    json_data = {
        "type": "auto",
        "report_id": report_id,
        "meta": meta,
        "results": results,
        "verify_results": verify_results or [],
        "final": final,
    }
    _write_json(path_json, json_data)

    def _rows(items, label_prefix=""):
        if not items:
            return ('<tr><td colspan="6" align="center" valign="middle" '
                    'style="color:#AEAEB2;">无</td></tr>')
        out = []
        for i, r in enumerate(items, 1):
            out.append(
                f'<tr><td align="center" valign="middle">{label_prefix}{i}</td>'
                f'<td align="center" valign="middle">{escape(str(r.get("target", "")))}</td>'
                f'<td align="center" valign="middle">{_num_text(r.get("bpa"))}</td>'
                f'<td align="center" valign="middle">{_num_text(r.get("dut"))}</td>'
                f'<td align="center" valign="middle">{_diff_text(r.get("bpa"), r.get("dut"))}</td>'
                f'<td align="center" valign="middle">{_badge(r.get("pass"))}</td></tr>'
            )
        return "".join(out)

    def _pdf_rows(items):
        rows = []
        for i, r in enumerate(items, 1):
            rows.append({
                "cells": [i, r.get("target", ""), _num_text(r.get("bpa")),
                          _num_text(r.get("dut")),
                          _diff_text(r.get("bpa"), r.get("dut"))],
                "badge": _badge_style(r.get("pass")),
            })
        return rows

    dut_extra = meta.get("dut_extra", "")
    dut_ver_display = f"{meta.get('dut_ver', '未知')}"
    if dut_extra:
        dut_ver_display += f"（{dut_extra}）"

    meta_pairs = [
        ("设备 MAC", meta.get("mac", "未知")),
        ("DUT 固件版本", dut_ver_display),
        ("DUT 端口", meta.get("dut_port", "")),
        ("判定容差", f"{meta.get('tol_mmhg', '-')} mmHg"),
        ("开始时间", meta.get("start_time", "")),
        ("结束时间", meta.get("end_time", "")),
        ("是否含边界验证", "是" if meta.get("do_verify") else "否"),
        ("报告编号", report_id),
    ]
    meta_rows = "".join(
        f"<tr><td class='k' align='center' valign='middle'>{escape(k)}</td>"
        f"<td align='center' valign='middle'>{escape(str(v))}</td></tr>"
        for k, v in meta_pairs
    )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>自动化校准报告 {ts}</title>{_CSS}</head><body>
<h1>血压计压力传感器 · 自动化校准报告</h1>
<div class="sub">报告编号：{report_id} · 生成时间：{_now_str()} · 文件：{os.path.basename(path_html)}</div>

<h3>一、设备详情</h3>
<table class="kv">{meta_rows}</table>

<h3>二、校准结果</h3>
<table>
  <thead><tr><th>#</th><th>目标压力 (mmHg)</th><th>BPA 实际 (mmHg)</th><th>DUT 回读 (mmHg)</th><th>|BPA-DUT|</th><th>判定</th></tr></thead>
  <tbody>{_rows(results)}</tbody>
</table>

<h3>三、边界压力验证（80 / 270 mmHg）</h3>
<table>
  <thead><tr><th>#</th><th>目标压力 (mmHg)</th><th>BPA 实际 (mmHg)</th><th>DUT 回读 (mmHg)</th><th>|BPA-DUT|</th><th>判定</th></tr></thead>
  <tbody>{_rows(verify_results or [], "V")}</tbody>
</table>

<hr>
<h3>四、最终结论</h3>
<p>{verdict_html}</p>
<p style="color:#92400E;font-size:12px;">注：标"未知"表示设备不支持对应读取命令，不影响校准结果判定。</p>
<p style="color:#6E6E73;font-size:12px;">本报告由「血压计压力传感器自动化校准」自动生成，仅供产线追溯使用。</p>
</body></html>
"""
    _write_html(path_html, html)

    passed = sum(1 for r in all_points if r.get("pass") is True)
    failed = sum(1 for r in all_points if r.get("pass") is False)
    stats = f"点位 {len(all_points)} · 通过 {passed} · 超差 {failed}"

    spec = {
        "title": "血压计压力传感器 · 自动化校准报告",
        "subtitle": f"报告编号 {report_id} · 生成时间 {_now_str()}",
        "verdict_text": verdict_text,
        "verdict_kind": kind,
        "stats": stats,
        "meta_pairs": meta_pairs,
        "headers": ["#", "目标压力 (mmHg)", "BPA 实际 (mmHg)",
                    "DUT 回读 (mmHg)", "|BPA-DUT|", "判定"],
        "col_fractions": [0.08, 0.17, 0.19, 0.19, 0.19, 0.18],
        "rows": _pdf_rows(results),
        "verify_headers": ["#", "目标压力 (mmHg)", "BPA 实际 (mmHg)",
                           "DUT 回读 (mmHg)", "|BPA-DUT|", "判定"],
        "verify_col_fractions": [0.08, 0.17, 0.19, 0.19, 0.19, 0.18],
        "verify_rows": _pdf_rows(verify_results or []),
        "note_title": ("四、备注" if verify_results else "三、备注"),
        "note": ("注：标\"未知\"表示设备不支持对应读取命令，不影响校准结果判定。"
                 "本报告由「血压计压力传感器自动化校准」自动生成，仅供产线追溯使用。"),
    }
    has_pdf = _render_pdf(path_pdf, spec)

    return {"html": path_html, "json": path_json,
            "pdf": path_pdf if has_pdf else "", "final": final}


def save_semi_report(meta, results):
    """results 是一个列表：[{"target":100, "dut":100.1, "diff":0.1, "pass":True}, ...]"""
    _ensure_dir(SEMI_DIR)
    ts = _file_stamp()
    report_id = f"SEMI-{ts}"
    path_html = os.path.join(SEMI_DIR, f"semi_report_{ts}.html")
    path_json = os.path.join(SEMI_DIR, f"semi_report_{ts}.json")
    path_pdf = os.path.join(SEMI_DIR, f"semi_report_{ts}.pdf")

    all_pass = all(bool(r.get("pass")) for r in results) if results else False
    final = "PASS" if all_pass else "FAIL"
    kind = "PASS" if all_pass else "FAIL"
    verdict_html = ('<span class="verdict-ok">PASS · 全部通过</span>'
                    if all_pass else
                    '<span class="verdict-fail">FAIL · 存在超差或异常</span>')
    verdict_text = "PASS · 全部通过" if all_pass else "FAIL · 存在超差或异常"

    json_data = {
        "type": "semi",
        "report_id": report_id,
        "meta": meta,
        "results": results,
        "final": final,
    }
    _write_json(path_json, json_data)

    dut_extra = meta.get("dut_extra", "")
    dut_ver_display = f"{meta.get('dut_ver', '未知')}"
    if dut_extra:
        dut_ver_display += f"（{dut_extra}）"

    meta_pairs = [
        ("设备 MAC", meta.get("mac", "未知")),
        ("DUT 固件版本", dut_ver_display),
        ("DUT 端口", meta.get("dut_port", "")),
        ("操作时间", meta.get("start_time", "")),
        ("判定容差", f"{meta.get('tol', '-')} mmHg"),
        ("报告编号", report_id),
    ]
    meta_rows = "".join(
        f"<tr><td class='k' align='center' valign='middle'>{escape(k)}</td>"
        f"<td align='center' valign='middle'>{escape(str(v))}</td></tr>"
        for k, v in meta_pairs
    )

    # 生成多点表格
    def _semi_rows(items):
        out = []
        for i, r in enumerate(items, 1):
            dut = r.get("dut")
            diff = r.get("diff")
            dut_s = f"{dut:.2f}" if isinstance(dut, (int, float)) else "ERR"
            diff_s = f"{diff:.2f}" if isinstance(diff, (int, float)) else "-"
            out.append(
                f'<tr><td align="center" valign="middle">第 {i} 次</td>'
                f'<td align="center" valign="middle">{escape(str(r.get("target", "")))}</td>'
                f'<td align="center" valign="middle">{dut_s}</td>'
                f'<td align="center" valign="middle">{diff_s}</td>'
                f'<td align="center" valign="middle">{_badge(r.get("pass"))}</td></tr>'
            )
        if not out:
            return ('<tr><td colspan="5" align="center" valign="middle" '
                    'style="color:#AEAEB2;">无</td></tr>')
        return "".join(out)

    def _semi_pdf_rows(items):
        rows = []
        for i, r in enumerate(items, 1):
            dut = r.get("dut")
            diff = r.get("diff")
            dut_s = f"{dut:.2f}" if isinstance(dut, (int, float)) else "ERR"
            diff_s = f"{diff:.2f}" if isinstance(diff, (int, float)) else "-"
            rows.append({
                "cells": [f"第 {i} 次", r.get("target", ""), dut_s, diff_s],
                "badge": _badge_style(r.get("pass")),
            })
        return rows

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>半自动化校准报告 {ts}</title>{_CSS}</head><body>
<h1>血压计压力传感器 · 半自动化校准报告</h1>
<div class="sub">报告编号：{report_id} · 生成时间：{_now_str()} · 文件：{os.path.basename(path_html)}</div>

<h3>一、设备详情</h3>
<table class="kv">{meta_rows}</table>

<h3>二、校准结果</h3>
<table>
  <thead><tr><th>校准次数</th><th>目标压力 (mmHg)</th><th>DUT 回读 (mmHg)</th><th>偏差</th><th>判定</th></tr></thead>
  <tbody>{_semi_rows(results)}</tbody>
</table>

<hr>
<h3>三、最终结论</h3>
<p>{verdict_html}</p>
<p style="color:#92400E;font-size:12px;">注：标"未知"表示设备不支持对应读取命令，不影响校准结果判定。</p>
<p style="color:#6E6E73;font-size:12px;">本报告由「血压计压力传感器半自动化校准」自动生成，仅供产线追溯使用。</p>
</body></html>
"""
    _write_html(path_html, html)

    passed = sum(1 for r in results if r.get("pass") is True)
    failed = sum(1 for r in results if r.get("pass") is False)
    stats = f"共 {len(results)} 次 · 通过 {passed} · 超差 {failed}"

    spec = {
        "title": "血压计压力传感器 · 半自动化校准报告",
        "subtitle": f"报告编号 {report_id} · 生成时间 {_now_str()}",
        "verdict_text": verdict_text,
        "verdict_kind": kind,
        "stats": stats,
        "meta_pairs": meta_pairs,
        "headers": ["校准次数", "目标压力 (mmHg)", "DUT 回读 (mmHg)", "偏差", "判定"],
        "col_fractions": [0.16, 0.24, 0.24, 0.18, 0.18],
        "rows": _semi_pdf_rows(results),
        "note_title": "三、备注",
        "note": ("注：标\"未知\"表示设备不支持对应读取命令，不影响校准结果判定。"
                 "本报告由「血压计压力传感器半自动化校准」自动生成，仅供产线追溯使用。"),
    }
    has_pdf = _render_pdf(path_pdf, spec)

    return {"html": path_html, "json": path_json,
            "pdf": path_pdf if has_pdf else "", "final": final}


def open_report_dir(kind="auto"):
    d = AUTO_DIR if kind == "auto" else SEMI_DIR
    _ensure_dir(d)
    try:
        os.startfile(d)
    except Exception:
        pass
    return d
