# report/report_manager.py
import os
import math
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
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate,
                                    Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.flowables import HRFlowable
    _HAS_REPORTLAB = True
except Exception:  # 打包环境缺依赖时不阻塞 HTML/JSON 报告
    _HAS_REPORTLAB = False


from report import report_paths


# 报告目录统一由 report_paths 提供（文档\BPA700测试报告\<功能>\<日期>）；
# 这三个变量仅为测试/特殊场景提供目录覆盖，默认 None 表示按功能+日期取目录。
AUTO_DIR = None
SEMI_DIR = None
MULTI_DIR = None


def _folder(kind):
    """取某功能的报告目录；测试可通过覆盖 AUTO_DIR/SEMI_DIR/MULTI_DIR 重定向。"""
    override = {"auto": AUTO_DIR, "semi": SEMI_DIR,
                "multi": MULTI_DIR or AUTO_DIR}.get(kind)
    if override:
        os.makedirs(override, exist_ok=True)
        return override
    return report_paths.dir_for(kind)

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

INK = "#1D1D1F"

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


def _decimate(trace, buckets=400):
    """按桶保留 min/max，压缩到 <= 2*buckets 个点，波形峰值不丢。"""
    n = len(trace)
    if n <= buckets:
        return list(trace)
    step = max(1, int(math.ceil(n / float(buckets))))
    out = []
    for i in range(0, n, step):
        chunk = trace[i:i + step]
        if not chunk:
            continue
        lo = min(chunk, key=lambda x: x[1])
        hi = max(chunk, key=lambda x: x[1])
        out.extend([lo, hi] if lo[0] <= hi[0] else [hi, lo])
    return out


def _waveform_bounds(pts):
    """时间跨度 + 按 1/2/2.5/5 取整的纵轴范围与网格数。"""
    t0 = pts[0][0]
    dur = max(0.1, pts[-1][0] - t0)
    lo = min(p[1] for p in pts)
    hi = max(p[1] for p in pts)
    if hi - lo < 10:
        mid = (hi + lo) / 2.0
        lo, hi = mid - 5.0, mid + 5.0
    raw = (hi - lo) / 4.0
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        if raw / mag <= m:
            step = m * mag
            break
    lo = math.floor(lo / step) * step
    hi = math.ceil(hi / step) * step
    divs = max(2, int(round((hi - lo) / step)))
    return t0, dur, lo, hi, divs


def _waveform_flowable(trace, frame_w, height=50 * mm):
    """压力-时间波形图（reportlab 原生绘制，风格与报告一致）。"""
    pts = _decimate(trace)
    d = Drawing(frame_w, height)
    pad_l, pad_r, pad_b, pad_t = 13 * mm, 5 * mm, 9 * mm, 6 * mm
    x0, x1 = pad_l, frame_w - pad_r
    y0, y1 = pad_b, height - pad_t

    if not pts:
        d.add(String(frame_w / 2, height / 2 - 3, "无压力波形数据",
                     fontName=_FONT_REG, fontSize=9,
                     fillColor=colors.HexColor(MUTED), textAnchor="middle"))
        return d

    t0, dur, lo, hi, divs = _waveform_bounds(pts)

    for i in range(divs + 1):
        yy = y0 + (y1 - y0) * i / divs
        d.add(Line(x0, yy, x1, yy, strokeColor=colors.HexColor(LINE), strokeWidth=0.4))
        d.add(String(x0 - 2.5 * mm, yy - 2.3, "%d" % (lo + (hi - lo) * i / divs),
                     fontName=_FONT_REG, fontSize=7.5,
                     fillColor=colors.HexColor(MUTED), textAnchor="end"))

    d.add(Line(x0, y0, x0, y1, strokeColor=colors.HexColor(GRID), strokeWidth=0.6))
    d.add(Line(x0, y0, x1, y0, strokeColor=colors.HexColor(GRID), strokeWidth=0.6))
    d.add(String(x0, y1 + 2 * mm, "压力 (mmHg)", fontName=_FONT_REG, fontSize=8,
                 fillColor=colors.HexColor(MUTED), textAnchor="start"))

    for frac, anchor in ((0.0, "start"), (0.5, "middle"), (1.0, "end")):
        d.add(String(x0 + (x1 - x0) * frac, y0 - 5.5 * mm,
                     "%.0f s" % (dur * frac), fontName=_FONT_REG, fontSize=7.5,
                     fillColor=colors.HexColor(MUTED), textAnchor=anchor))

    flat = []
    for t, v in pts:
        flat.append(x0 + (t - t0) / dur * (x1 - x0))
        flat.append(y0 + (v - lo) / (hi - lo) * (y1 - y0))
    d.add(PolyLine(flat, strokeColor=colors.HexColor("#0071E3"), strokeWidth=0.8))
    return d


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

        _CN = ["", "一", "二", "三", "四", "五", "六", "七"]
        sec = [0]

        def _sec(title):
            sec[0] += 1
            return _section(f"{_CN[min(sec[0], len(_CN) - 1)]}、{title}")

        story += _sec("设备信息")
        story.append(_meta_table(spec["meta_pairs"], frame_w))

        story += _sec("校准结果")
        story.append(_data_table(spec["headers"], spec["rows"],
                                 spec["col_fractions"], frame_w))

        if spec.get("trace"):
            story += _sec("压力波形（BPA 实测）")
            story.append(_waveform_flowable(spec["trace"], frame_w))
            story.append(_px("曲线为 BPA700 实时采样的气压实测值，横轴为本次校准耗时。",
                             7.5, MUTED, False, TA_LEFT))
            story.append(Spacer(1, 2 * mm))

        if spec.get("verify_headers"):
            story += _sec("边界压力验证（80 / 270 mmHg）")
            story.append(_data_table(spec["verify_headers"], spec["verify_rows"],
                                     spec["verify_col_fractions"], frame_w))

        story += _sec("备注")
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

def _safe_mac(mac):
    s = str(mac or "未知").strip()
    for ch in '\\/:*?"<>|':
        s = s.replace(ch, "")
    return s.replace(" ", "") or "未知"

def _report_pdf_path(folder, mac, ts):
    return os.path.join(folder, f"血压计_{_safe_mac(mac)}_{ts}.pdf")

def _diff_text(bpa, dut):
    if bpa is None or dut is None:
        return ""
    try:
        return f"{abs(float(bpa) - float(dut)):.2f}"
    except Exception:
        return "-"


def _num_text(value):
    return f"{value:.2f}" if isinstance(value, (int, float)) else "ERR"


def save_auto_report(meta, results, verify_results, abort_flag=False, trace=None):
    folder = _folder("auto")
    ts = _file_stamp()
    report_id = f"AUTO-{ts}"
    path_pdf = _report_pdf_path(folder, meta.get("mac"), ts)

    all_points = list(results) + list(verify_results or [])
    if abort_flag:
        final = "ABORTED"
        kind = "WARN"
        verdict_text = "已中止"
    elif not all_points:
        final = "EMPTY"
        kind = "WARN"
        verdict_text = "无数据"
    else:
        all_pass = all(bool(r.get("pass")) for r in all_points)
        final = "PASS" if all_pass else "FAIL"
        kind = "PASS" if all_pass else "FAIL"
        verdict_text = "PASS · 全部通过" if all_pass else "FAIL · 存在超差"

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
        "trace": trace or [],
        "note": ("注：标\"未知\"表示设备不支持对应读取命令，不影响校准结果判定。"
                 "本报告由「血压计压力传感器自动化校准」自动生成，仅供产线追溯使用。"),
    }
    has_pdf = _render_pdf(path_pdf, spec)

    return {"pdf": path_pdf if has_pdf else "", "final": final}


# =====================================================================
# 多产品批量校准报告（与单设备报告解耦）
# 结构：批次总览 + 每台设备（槽位/MAC + 校准表 + 验证表）依次列出
# =====================================================================
def save_multi_report(batch_meta, channels, trace=None, abort_flag=False):
    """生成一份合并的多设备校准报告。

    batch_meta: {"tol_mmhg", "start_time", "end_time", "do_verify"}
    channels: [{"slot", "meta": {mac, dut_ver, dut_extra, dut_port},
                "results": [...], "verify": [...]}]
    """
    # 必须在构建 story（_px 创建 ParagraphStyle）之前注册中文字体，
    # 否则样式会固化成 Helvetica，中文渲染乱码。
    if _HAS_REPORTLAB:
        _ensure_fonts()
    folder = _folder("multi")
    ts = _file_stamp()
    report_id = f"MULTI-{ts}"
    path_pdf = os.path.join(folder, f"血压计批量校准_{ts}.pdf")

    # ---- 总判定：所有设备所有点位都 pass 才 PASS ----
    all_points = []
    for ch in channels:
        all_points.extend(ch.get("results") or [])
        all_points.extend(ch.get("verify") or [])

    if abort_flag:
        final = "ABORTED"
        kind = "WARN"
        verdict_text = "已中止"
    elif not all_points:
        final = "EMPTY"
        kind = "WARN"
        verdict_text = "无数据"
    else:
        all_pass = all(bool(r.get("pass")) for r in all_points)
        final = "PASS" if all_pass else "FAIL"
        kind = "PASS" if all_pass else "FAIL"
        verdict_text = "PASS · 全部通过" if all_pass else "FAIL · 存在超差"

    passed = sum(1 for r in all_points if r.get("pass") is True)
    failed = sum(1 for r in all_points if r.get("pass") is False)
    stats = (f"设备 {len(channels)} 台 · 点位 {len(all_points)} · "
             f"通过 {passed} · 超差 {failed}")

    # ---- 辅助：单设备点位转表格行 ----
    def _rows(items):
        rows = []
        for i, r in enumerate(items, 1):
            rows.append({
                "cells": [i, r.get("target", ""), _num_text(r.get("bpa")),
                          _num_text(r.get("dut")),
                          _diff_text(r.get("bpa"), r.get("dut"))],
                "badge": _badge_style(r.get("pass")),
            })
        return rows

    headers = ["#", "目标压力 (mmHg)", "BPA 实际 (mmHg)",
               "DUT 回读 (mmHg)", "|BPA-DUT|", "判定"]
    fractions = [0.08, 0.17, 0.19, 0.19, 0.19, 0.18]

    # ---- 组装 story ----
    story = []
    w, h = A4
    frame_w = w - 2 * MARGIN_X

    story += [
        _px("血压计压力传感器 · 多产品批量校准报告", 16, INK, True, TA_LEFT),
        Spacer(1, 2 * mm),
        _px(f"报告编号 {report_id} · 生成时间 {_now_str()}", 8.5, MUTED, False, TA_LEFT),
        HRFlowable(width="100%", thickness=0.8, color=colors.HexColor(GRID),
                   spaceBefore=3, spaceAfter=5 * mm),
        _verdict_band(verdict_text, stats, kind, frame_w),
    ]

    _CN = ["", "一", "二", "三", "四", "五", "六", "七"]
    sec = [0]

    def _sec(title):
        sec[0] += 1
        return _section(f"{_CN[min(sec[0], len(_CN) - 1)]}、{title}")

    # 一、批次信息
    batch_pairs = [
        ("设备台数", f"{len(channels)} 台"),
        ("判定容差", f"{batch_meta.get('tol_mmhg', '-')} mmHg"),
        ("开始时间", batch_meta.get("start_time", "")),
        ("结束时间", batch_meta.get("end_time", "")),
        ("是否含边界验证", "是" if batch_meta.get("do_verify") else "否"),
        ("报告编号", report_id),
    ]
    story += _sec("批次信息")
    story.append(_meta_table(batch_pairs, frame_w))

    # 二、各设备校准结果
    story += _sec("各设备校准结果")
    for idx, ch in enumerate(channels, 1):
        meta = ch.get("meta") or {}
        mac = meta.get("mac", "未知")
        ver = meta.get("dut_ver", "未知")
        extra = meta.get("dut_extra", "")
        ver_disp = f"{ver}（{extra}）" if extra else ver
        port = meta.get("dut_port", "")

        # 设备小标题：1、槽位1  MAC: ...  固件: ...
        title = f"{idx}、槽位{ch.get('slot', 0) + 1}    MAC: {mac}    固件: {ver_disp}"
        story.append(_px(title, 11, INK, True, TA_LEFT))
        story.append(Spacer(1, 2 * mm))

        # 设备附加信息（端口）
        mini_pairs = [("DUT 端口", port)]
        story.append(_meta_table(mini_pairs, frame_w))
        story.append(Spacer(1, 2 * mm))

        # 校准结果表
        story.append(_px("校准结果", 9.5, INK, True, TA_LEFT))
        story.append(Spacer(1, 1.5 * mm))
        story.append(_data_table(headers, _rows(ch.get("results") or []),
                                 fractions, frame_w))
        story.append(Spacer(1, 3 * mm))

        # 验证表
        if batch_meta.get("do_verify") and ch.get("verify"):
            story.append(_px("边界压力验证（80 / 270 mmHg）", 9.5, INK, True, TA_LEFT))
            story.append(Spacer(1, 1.5 * mm))
            story.append(_data_table(headers, _rows(ch.get("verify") or []),
                                     fractions, frame_w))
            story.append(Spacer(1, 3 * mm))

        story.append(Spacer(1, 3 * mm))

    # 三、压力波形（共享）
    if trace:
        story += _sec("压力波形（BPA 实测）")
        story.append(_waveform_flowable(trace, frame_w))
        story.append(_px("曲线为 BPA700 实时采样的气压实测值，横轴为本次校准耗时。",
                         7.5, MUTED, False, TA_LEFT))
        story.append(Spacer(1, 2 * mm))

    # 四、备注
    story += _sec("备注")
    story.append(_px(
        "注：标\"未知\"表示设备不支持对应读取命令，不影响校准结果判定。"
        "本报告由「血压计压力传感器多产品批量校准」自动生成，仅供产线追溯使用。",
        8, MUTED, False, TA_LEFT))

    spec = {
        "title": "血压计压力传感器 · 多产品批量校准报告",
        "subtitle": f"报告编号 {report_id} · 生成时间 {_now_str()}",
        "verdict_text": verdict_text,
        "verdict_kind": kind,
        "stats": stats,
        "meta_pairs": batch_pairs,
        "headers": headers,
        "col_fractions": fractions,
        "rows": [],
        "verify_headers": None,
        "trace": trace or [],
        "note": "",
    }

    # 复用单报告的渲染器（story 已在上面手动构建，这里走 build 流程）
    has_pdf = _render_multi_pdf(path_pdf, story, spec)
    return {"pdf": path_pdf if has_pdf else "", "final": final}


def _render_multi_pdf(path_pdf, story, spec):
    """多设备报告的渲染入口（与单设备 _render_pdf 解耦，仅复用基础排版）。"""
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
        doc.addPageTemplates([PageTemplate(id="multi", frames=[frame],
                                           onPage=_on_page)])
        doc.build(story, canvasmaker=_NumberedCanvas)
        return True
    except Exception:
        return False


def save_semi_report(meta, results):
    """results 是一个列表：[{"target":100, "dut":100.1, "diff":0.1, "pass":True}, ...]"""
    folder = _folder("semi")
    ts = _file_stamp()
    report_id = f"SEMI-{ts}"
    path_pdf = _report_pdf_path(folder, meta.get("mac"), ts)

    all_pass = all(bool(r.get("pass")) for r in results) if results else False
    final = "PASS" if all_pass else "FAIL"
    kind = "PASS" if all_pass else "FAIL"
    verdict_text = "PASS · 全部通过" if all_pass else "FAIL · 存在超差或异常"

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

    return {"pdf": path_pdf if has_pdf else "", "final": final}


def open_report_dir(kind="auto"):
    """打开对应功能的报告目录（当天日期目录，有覆盖目录时优先覆盖）。"""
    override = {"auto": AUTO_DIR, "semi": SEMI_DIR,
                "multi": MULTI_DIR or AUTO_DIR}.get(kind)
    if override:
        d = _folder(kind)
        try:
            os.startfile(d)
        except Exception:
            pass
        return d
    return report_paths.open_dir(kind)
