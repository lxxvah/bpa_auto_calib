# ui_qt/about_dialog.py
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFrame,
                               QLabel, QPushButton, QTabWidget, QTextBrowser)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont


TEXT = "#1D1D1F"
MUTED = "#6E6E73"
BRAND = "#0071E3"
LINE = "#E5E5EA"


def _section(title):
    return (f"<h2 style='font-size:15px; color:{BRAND}; font-weight:bold;"
            f" margin:20px 0 8px 0;'>{title}</h2>")


def _divider():
    return ("<table width='100%' border='0' cellspacing='0' cellpadding='0'>"
            "<tr><td bgcolor='#E5E5EA' height='1'></td></tr></table>")


def _callout(text, bg="#F2F8FF", color="#0B5CAD", bar=BRAND):
    return ("<table width='100%' border='0' cellspacing='0' cellpadding='0'>"
            f"<tr><td width='3' bgcolor='{bar}'></td>"
            f"<td bgcolor='{bg}' style='padding:10px 12px; color:{color};"
            f" font-size:13px;'>{text}</td></tr></table><br>")


def _kpis(items):
    cells = "".join(
        "<td width='33%' bgcolor='#F7F9FC' style='padding:12px 8px;"
        " text-align:center;'>"
        f"<span style='font-size:20px; font-weight:bold; color:{BRAND};'>{v}</span>"
        "<br>"
        f"<span style='font-size:12px; color:{MUTED};'>{label}</span></td>"
        for v, label in items)
    return ("<table width='100%' border='0' cellspacing='6' cellpadding='0'>"
            f"<tr>{cells}</tr></table><br>")


def _table(headers, rows, widths=None, num_col=False):
    widths = widths or [0] * len(headers)
    head = "".join(
        "<td bgcolor='#F2F2F7' style='padding:7px 10px; color:#6E6E73;"
        f" font-weight:bold; font-size:12px;'"
        + (f" width='{w}%'" if w else "") + f">{h}</td>"
        for h, w in zip(headers, widths))
    body = ""
    for i, row in enumerate(rows):
        bg = "#FFFFFF" if i % 2 == 0 else "#FAFAFC"
        cells = "".join(
            f"<td bgcolor='{bg}' style='padding:7px 10px; color:{TEXT};"
            " font-size:13px;"
            + (" text-align:center; color:#0071E3; font-weight:bold;'"
               " align='center'" if (num_col and j == 0) else "'")
            + (f" width='{w}%'" if w else "") + f">{c}</td>"
            for j, (c, w) in enumerate(zip(row, widths)))
        body += f"<tr>{cells}</tr>"
    return ("<table width='100%' border='0' cellspacing='0' cellpadding='0'>"
            f"<tr>{head}</tr>{body}</table>")


def _lead(label, text):
    return (f"<p style='margin:0 0 7px 0; font-size:13px; color:{TEXT};'>"
            f"<b style='color:{BRAND};'>{label}</b>{text}</p>")


FEATURES_HTML = f"""
<div style="font-family:'Microsoft YaHei'; font-size:13px; color:{TEXT}; line-height:1.7;">

{_callout("<b>定位</b>　以 BPA700 作为标准压力源，为血压计（DUT）提供稳定静态压力，"
          "自动完成压力传感器校准与验证，并输出可追溯报告。")}

{_kpis([("0.9", "DUT 偏差上限 mmHg"),
        ("2.0", "稳压极差上限 mmHg"),
        ("1.5", "参考偏离上限 mmHg")])}

{_section("主要功能")}
{_lead("自动校准　", "按档位加压 → 稳压采样 → 参考值校验 → 写入 DUT → 泄压回 0。")}
{_lead("压力验证　", "可选 80 / 270 mmHg 两点，核对 DUT 与 BPA700 的偏差。")}
{_lead("BPA 归零　", "先物理泄压，再打开零点偏置，避免残压被软件零点掩盖。")}
{_lead("半自动校准　", "人工控压、单点手动标定，适合样机或特殊量程。")}
{_lead("串口深度调试　", "手动收发报文、查看解析、读 MAC/版本、进出产测。")}
{_lead("报告输出　", "每次校准自动生成 PDF 报告，含 MAC、版本与逐点数据。")}
{_lead("异常保护　", "中止或异常时自动泄压、停传感器、退出产测，崩溃写入 crash_*.log。")}

{_section("判定规则")}
{_table(["检查项", "阈值 / 含义"], [
    ("参考采样数量", "必须大于 0，否则视为无效参考"),
    ("稳压极差", "≤ 2.0 mmHg（bpa_spike_range）"),
    ("稳压均值偏离目标", "≤ 1.5 mmHg（bpa_offset_limit）"),
    ("DUT 与 BPA 偏差", "≤ 0.9 mmHg（tol_mmhg）"),
], [34, 66])}

{_section("关键机制")}
{_callout("<b>① 压力必须真正回到 0</b><br>判定为 ≤1.0 mmHg 且稳定 0.3s。未满足时执行最多 3 轮"
          "「泄压 → 关使能 → 开使能 → 判断」，仍不为 0 则中止，并提示手动按 BPA700 面板 "
          "<b>Null</b> 键归零、检查气路。", bg="#FFF8E6", color="#8A5A00", bar="#FF9500")}
{_callout("<b>② 参考值必须可信</b><br>样本不足、极差超限、偏离目标超限都判为参考无效，"
          "不会用错误基准评价 DUT。")}
{_callout("<b>③ 验证偏离保护</b><br>验证时 BPA 稳压均值偏离目标超过 1.5 mmHg，该点记为异常，"
          "不参与 DUT 合格判定，避免“尺子不准却怪产品”。")}

{_section("模块职责")}
{_table(["模块", "职责"], [
    ("主界面", "连接、档位选择、启动/中止、日志与报告入口"),
    ("BPA 服务", "SDK 采样、静态加压、快速泄压、零点归零、断线检测"),
    ("DUT 服务", "串口扫描、进出产测、读 MAC/版本、标定与回读"),
    ("校准引擎", "稳压均值、三重校验、标定重试、档位间泄压"),
    ("报告模块", "自动/半自动报告的 PDF、HTML、JSON 输出"),
    ("配置", "config.json 中的档位、报文、阈值与时序"),
], [22, 78])}
</div>
"""

USAGE_HTML = f"""
<div style="font-family:'Microsoft YaHei'; font-size:13px; color:{TEXT}; line-height:1.7;">

{_callout("<b>首次使用</b>　按下面「准备工作 → 连接 BPA → 连接设备 → 选档位 → 开始校准」"
          "的顺序操作，全程看日志提示即可。")}

{_section("一、准备工作")}
{_table(["步骤", "内容"], [
    ("1", "气路：BPA700 出气口 → 管路 → 血压计压力接口，确认无漏气"),
    ("2", "串口：DUT 经 USB 转串口接入电脑，驱动正常"),
    ("3", "设备：BPA700 上电自检通过，血压计处于可通信状态"),
    ("4", "启动：运行 main.py 或打包后的可执行程序"),
], [8, 92], num_col=True)}

{_section("二、自动校准步骤")}
{_table(["步骤", "操作"], [
    ("1", "点【连接 BPA】，日志出现“BPA700 连接成功 / 实时采样已启动”"),
    ("2", "点【连接设备】，自动扫描并进入产测，界面显示 MAC 与版本"),
    ("3", "在档位区勾选需要校准的压力点（默认 100 / 200 mmHg）"),
    ("4", "需要边界复核时勾选【验证】，追加 80 / 270 mmHg 两点"),
    ("5", "点【开始校准】：预归零 → 逐档加压 → 稳压均值 → 三重校验 → DUT 标定 → 泄压回 0"),
    ("6", "观察日志：档位通过或重测、DUT 偏差、每档泄压耗时"),
    ("7", "结束后自动生成报告；勾选验证时先完成 80/270 验证再出报告"),
    ("8", "需要中断时点【中止】，软件自动泄压、发 0x67 停传感器并退出产测"),
], [8, 92], num_col=True)}

{_callout("<b>注意</b>　校准过程中不要手动断开气路或串口，否则本轮该点会判为异常。",
          bg="#FFF8E6", color="#8A5A00", bar="#FF9500")}

{_section("三、其他入口")}
{_lead("半自动校准　", "菜单【工具 → 半自动化校准（手动控压）】，人工控压、单点标定，"
                       "适合样机确认或特殊量程。")}
{_lead("深度调试　", "菜单【工具 → DUT 串口深度调试】，手动发十六进制报文、查看解析、"
                     "读版本、进出产测，用于定位通信问题。")}

{_section("四、菜单说明")}
{_table(["菜单", "功能"], [
    ("设备", "重新连接 BPA700 / 重新扫描血压计 / 强制退出 DUT 产测"),
    ("工具", "DUT 串口深度调试 / 半自动化校准（手动控压）"),
    ("报告", "打开自动化报告目录 / 打开半自动化报告目录"),
    ("帮助", "关于本工具（软件说明书）"),
], [14, 86])}

{_section("五、报告位置")}
<table width='100%' border='0' cellspacing='0' cellpadding='0'>
<tr><td bgcolor='#F7F9FC' style='padding:10px 12px; font-family:Consolas; font-size:12px; color:{TEXT};'>
自动校准：%LOCALAPPDATA%\\BPA_AutoCalibration\\reports\\auto<br>
半自动　：%LOCALAPPDATA%\\BPA_AutoCalibration\\reports\\semi<br>
<span style='color:{MUTED};'>文件名：血压计_MAC_时间.pdf</span>
</td></tr></table>
</div>
"""

PARAMS_HTML = f"""
<div style="font-family:'Microsoft YaHei'; font-size:13px; color:{TEXT}; line-height:1.7;">

{_callout("<b>提示</b>　修改 <b>config/config.json</b> 后需重启软件才生效；"
          "参数调大前先确认气路与 DUT 阀门状态。")}

{_section("常用参数")}
{_table(["参数", "默认", "说明"], [
    ("compare.tol_mmhg", "0.9", "DUT 与 BPA 允许偏差"),
    ("compare.retry", "2", "单档位额外重试次数（最多 3 遍）"),
    ("bpa_sample_secs", "5.0", "稳压采样窗口（秒）"),
    ("bpa_spike_range", "2.0", "采样窗口内允许极差（mmHg）"),
    ("bpa_offset_limit", "1.5", "稳压均值偏离目标上限（mmHg）"),
    ("pressurize_max_hold", "100", "单次加压最长保持（秒）"),
    ("dut_read_timeout", "1.5", "DUT 回读超时（秒）"),
    ("dut_cmd_delay", "0.2", "DUT 命令间隔（秒）"),
    ("bpa_zero_mmhg", "1.0", "判定回到 0 点的阈值（mmHg）"),
    ("bpa_deflate_timeout_secs", "5.0", "单次泄压最长等待（秒）"),
    ("bpa_zero_stable_secs", "0.3", "到 0 后需保持的时间（秒）"),
    ("bpa_zero_retries", "3", "归零重试次数"),
    ("bpa_zero_settle_secs", "0.3", "关/开使能后的等待（秒）"),
    ("bpa_rebase_zero", "true", "泄压到 0 后是否重新归零"),
    ("bpa_fast_valve", "true", "是否用快速泄气阀"),
    ("bpa_deflate_valve", "3", "泄气阀编号（3=FastValve，4=SlowValve）"),
], [30, 10, 60])}

{_section("常见问题")}
{_table(["现象", "处理"], [
    ("连接 BPA 失败", "USB 松动或被其他程序占用；换口后点【重新连接 BPA700】"),
    ("连接 DUT 失败", "串口占用、驱动异常或接线问题；用【重新扫描】或深度调试定位"),
    ("归零失败 / 残压高", "管路漏气或 DUT 阀门未开；按提示用面板 Null 键手动归零后再试"),
    ("某档位反复重测", "气路漏气或稳压超时，查看日志中的均值与极差"),
    ("验证点判为异常", "BPA 未稳压到目标（偏离保护触发），先排查加压与漏气"),
    ("DUT 一直 FAIL", "确认气路、DUT 阀门与校准命令，偏差阈值见 tol_mmhg"),
    ("回读超时", "适当增大 dut_read_timeout"),
    ("没有 PDF", "安装 reportlab 后重试（报告仅输出 PDF）"),
], [24, 76])}

{_section("注意事项")}
<ul style='margin:0 0 0 18px; padding:0;'>
  <li>不要把 bpa_zero_mmhg 调得过大，否则残压会带入后续加压。</li>
  <li>校准前确认 BPA700 未处于 Hold 或报警状态。</li>
  <li>同一串口不要被多个界面或第三方软件同时占用。</li>
  <li>长期不用时关闭软件，释放串口与 SDK 资源。</li>
</ul>
</div>
"""


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于本工具 / 软件说明书")
        self.setMinimumSize(880, 640)
        self.resize(920, 700)
        self.setStyleSheet(f"""
            QDialog {{ background-color: #F5F5F7; }}
            QLabel {{ font-family: 'Microsoft YaHei'; }}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)

        # ---- 头部卡片 ----
        header = QFrame()
        header.setStyleSheet(
            "QFrame { background: #FFFFFF; border: 1px solid #E5E5EA;"
            " border-radius: 12px; }")
        hl = QVBoxLayout(header)
        hl.setContentsMargins(22, 16, 22, 16)
        hl.setSpacing(6)

        row = QHBoxLayout()
        title = QLabel("血压计压力传感器自动化校准")
        title.setFont(QFont("Microsoft YaHei", 17, QFont.Bold))
        title.setStyleSheet("color: #1D1D1F; border: none;")
        row.addWidget(title)
        row.addStretch(1)

        pill = QLabel("v1.5.0")
        pill.setStyleSheet(
            "background: #EAF2FF; color: #0071E3; border: none;"
            " border-radius: 9px; padding: 3px 10px; font-size: 12px;"
            " font-weight: bold;")
        row.addWidget(pill)
        hl.addLayout(row)

        sub = QLabel("标准压力源 · 自动校准 · 压力验证 · 数据报告")
        sub.setStyleSheet("color: #6E6E73; font-size: 12px; border: none;")
        hl.addWidget(sub)

        author = QLabel("作者：刘欣　「莫道桑榆晚，为霞尚满天」")
        author.setStyleSheet("color: #0071E3; font-size: 12px; border: none;")
        hl.addWidget(author)
        lay.addWidget(header)

        # ---- 页签 ----
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet(f"""
            QTabWidget::pane {{ border: none; background: transparent; }}
            QTabBar::tab {{
                background: transparent; color: {MUTED};
                padding: 8px 18px; margin-right: 6px;
                border: none; border-bottom: 2px solid transparent;
                font-family: 'Microsoft YaHei'; font-size: 13px;
            }}
            QTabBar::tab:hover {{ color: {TEXT}; }}
            QTabBar::tab:selected {{
                color: {BRAND}; border-bottom: 2px solid {BRAND};
                font-weight: bold;
            }}
            QTextBrowser {{
                background: #FFFFFF; border: 1px solid {LINE};
                border-radius: 10px;
            }}
        """)
        self.tabs.addTab(self._make_page(FEATURES_HTML), "软件说明")
        self.tabs.addTab(self._make_page(USAGE_HTML), "使用方法")
        self.tabs.addTab(self._make_page(PARAMS_HTML), "参数与问题")
        lay.addWidget(self.tabs, 1)

        # ---- 底部 ----
        foot = QHBoxLayout()
        hint = QLabel("配置文件：config/config.json")
        hint.setStyleSheet("color: #A1A1A6; font-size: 11px;")
        foot.addWidget(hint)
        foot.addStretch(1)

        btn = QPushButton("确定")
        btn.setFixedSize(96, 34)
        btn.setStyleSheet("""
            QPushButton {
                background-color: #0071E3; color: white;
                border: none; border-radius: 7px;
                font-family: 'Microsoft YaHei'; font-weight: bold;
            }
            QPushButton:hover { background-color: #0062CC; }
            QPushButton:pressed { background-color: #0057B8; }
        """)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.accept)
        foot.addWidget(btn)
        lay.addLayout(foot)

    @staticmethod
    def _make_page(html):
        browser = QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setHtml(html)
        browser.setStyleSheet(
            "QTextBrowser { padding: 6px 16px; }"
            "QScrollBar:vertical { background: transparent; width: 10px; margin: 4px; }"
            "QScrollBar::handle:vertical { background: #D1D1D6;"
            " border-radius: 3px; min-height: 24px; }"
            "QScrollBar::handle:vertical:hover { background: #B0B0B8; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }")
        return browser
