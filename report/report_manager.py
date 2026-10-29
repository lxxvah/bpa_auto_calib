# report/report_manager.py
import os
import json
import datetime
from html import escape

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT_ROOT = os.path.join(BASE_DIR, "reports")
AUTO_DIR = os.path.join(REPORT_ROOT, "auto")
SEMI_DIR = os.path.join(REPORT_ROOT, "semi")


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
  th, td { border: 1px solid #E5E5EA; padding: 8px 10px; text-align: left; }
  th { background: #F5F5F7; font-weight: bold; }
  .ok   { color: #166534; background: #DCFCE7; font-weight: bold; text-align: center; }
  .fail { color: #991B1B; background: #FEE2E2; font-weight: bold; text-align: center; }
  .warn { color: #92400E; background: #FEF3C7; font-weight: bold; text-align: center; }
  .verdict-ok   { color: #166534; font-size: 18px; font-weight: bold; }
  .verdict-fail { color: #991B1B; font-size: 18px; font-weight: bold; }
  .kv { width: 100%; font-size: 13px; }
  .kv td { border: none; padding: 3px 10px 3px 0; }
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

def save_auto_report(meta, results, verify_results, abort_flag=False):
    # 自动化报告逻辑不变
    _ensure_dir(AUTO_DIR)
    ts = _file_stamp()
    path_html = os.path.join(AUTO_DIR, f"auto_report_{ts}.html")
    path_json = os.path.join(AUTO_DIR, f"auto_report_{ts}.json")

    all_points = list(results) + list(verify_results or [])
    if abort_flag:
        final = "ABORTED"
        verdict_html = '<span class="verdict-fail">已中止</span>'
    elif not all_points:
        final = "EMPTY"
        verdict_html = '<span class="verdict-fail">无数据</span>'
    else:
        all_pass = all(bool(r.get("pass")) for r in all_points)
        final = "PASS" if all_pass else "FAIL"
        verdict_html = ('<span class="verdict-ok">PASS · 全部通过</span>'
                        if all_pass else
                        '<span class="verdict-fail">FAIL · 存在超差</span>')

    json_data = {
        "type": "auto",
        "meta": meta,
        "results": results,
        "verify_results": verify_results or [],
        "final": final,
    }
    _write_json(path_json, json_data)

    def _rows(items, label_prefix=""):
        if not items:
            return '<tr><td colspan="6" style="text-align:center;color:#AEAEB2;">无</td></tr>'
        out = []
        for i, r in enumerate(items, 1):
            target = r.get("target", "")
            bpa = r.get("bpa")
            dut = r.get("dut")
            diff = ""
            if bpa is not None and dut is not None:
                try:
                    diff = f"{abs(float(bpa) - float(dut)):.2f}"
                except Exception:
                    diff = "-"
            bpa_s = f"{bpa:.2f}" if isinstance(bpa, (int, float)) else "ERR"
            dut_s = f"{dut:.2f}" if isinstance(dut, (int, float)) else "ERR"
            out.append(
                f"<tr><td>{label_prefix}{i}</td><td>{escape(str(target))}</td>"
                f"<td>{bpa_s}</td><td>{dut_s}</td><td>{diff}</td>"
                f"<td>{_badge(r.get('pass'))}</td></tr>"
            )
        return "".join(out)

    dut_extra = meta.get("dut_extra", "")
    dut_ver_display = f"{meta.get('dut_ver', '未知')}"
    if dut_extra:
        dut_ver_display += f"（{dut_extra}）"

    meta_rows = "".join(
        f"<tr><td class='k'>{escape(k)}</td><td>{escape(str(v))}</td></tr>"
        for k, v in [
            ("设备 MAC", meta.get("mac", "未知")),
            ("DUT 固件版本", dut_ver_display),
            ("DUT 端口", meta.get("dut_port", "")),
            ("判定容差", f"{meta.get('tol_mmhg', '-')} mmHg"),
            ("开始时间", meta.get("start_time", "")),
            ("结束时间", meta.get("end_time", "")),
            ("是否含边界验证", "是" if meta.get("do_verify") else "否"),
        ]
    )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>自动化校准报告 {ts}</title>{_CSS}</head><body>
<h1>血压计压力传感器 · 自动化校准报告</h1>
<div class="sub">生成时间：{_now_str()} · 文件：{os.path.basename(path_html)}</div>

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
    return {"html": path_html, "json": path_json, "final": final}


def save_semi_report(meta, results):
    """results 是一个列表：[{"target":100, "dut":100.1, "diff":0.1, "pass":True}, ...]"""
    _ensure_dir(SEMI_DIR)
    ts = _file_stamp()
    path_html = os.path.join(SEMI_DIR, f"semi_report_{ts}.html")
    path_json = os.path.join(SEMI_DIR, f"semi_report_{ts}.json")

    all_pass = all(bool(r.get("pass")) for r in results) if results else False
    final = "PASS" if all_pass else "FAIL"
    verdict_html = ('<span class="verdict-ok">PASS · 全部通过</span>'
                    if all_pass else
                    '<span class="verdict-fail">FAIL · 存在超差或异常</span>')

    json_data = {
        "type": "semi",
        "meta": meta,
        "results": results,
        "final": final,
    }
    _write_json(path_json, json_data)

    dut_extra = meta.get("dut_extra", "")
    dut_ver_display = f"{meta.get('dut_ver', '未知')}"
    if dut_extra:
        dut_ver_display += f"（{dut_extra}）"

    meta_rows = "".join(
        f"<tr><td class='k'>{escape(k)}</td><td>{escape(str(v))}</td></tr>"
        for k, v in [
            ("设备 MAC", meta.get("mac", "未知")),
            ("DUT 固件版本", dut_ver_display),
            ("DUT 端口", meta.get("dut_port", "")),
            ("操作时间", meta.get("start_time", "")),
            ("判定容差", f"{meta.get('tol', '-')} mmHg"),
        ]
    )

    # 生成多点表格
    def _semi_rows(items):
        out = []
        for i, r in enumerate(items, 1):
            target = r.get("target", "")
            dut = r.get("dut")
            diff = r.get("diff")
            passed = r.get("pass")
            dut_s = f"{dut:.2f}" if isinstance(dut, (int, float)) else "ERR"
            diff_s = f"{diff:.2f}" if isinstance(diff, (int, float)) else "-"
            out.append(
                f"<tr><td>第 {i} 次</td><td>{escape(str(target))}</td>"
                f"<td>{dut_s}</td><td>{diff_s}</td>"
                f"<td>{_badge(passed)}</td></tr>"
            )
        if not out:
            return '<tr><td colspan="5" style="text-align:center;color:#AEAEB2;">无</td></tr>'
        return "".join(out)

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>半自动化校准报告 {ts}</title>{_CSS}</head><body>
<h1>血压计压力传感器 · 半自动化校准报告</h1>
<div class="sub">生成时间：{_now_str()} · 文件：{os.path.basename(path_html)}</div>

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
    return {"html": path_html, "json": path_json, "final": final}


def open_report_dir(kind="auto"):
    d = AUTO_DIR if kind == "auto" else SEMI_DIR
    _ensure_dir(d)
    try:
        os.startfile(d)
    except Exception:
        pass
    return d