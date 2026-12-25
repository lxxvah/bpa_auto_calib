# ui_qt/about_dialog.py
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFrame,
                               QLabel, QPushButton, QTabWidget, QTextBrowser)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

from version import APP_VERSION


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

{_callout("<b>定位</b>　面向血压计产线的综合测试系统：以 BPA700 为标准压力源完成压力传感器校准与验证，"
          "并集成多产品批量校准、慢气阀测试、固件升级、串口烧录和产测调试，输出可追溯报告。")}

{_kpis([("0.9", "DUT 偏差上限 mmHg"),
        ("2.0", "稳压极差上限 mmHg"),
        ("1.5", "参考偏离上限 mmHg")])}

{_section("主要功能")}
{_lead("自动校准　", "按档位加压 → 稳压采样 → 参考值校验 → 写入 DUT → 泄压回 0。")}
{_lead("压力验证　", "可选 80 / 270 mmHg 两点，核对 DUT 与 BPA700 的偏差。")}
{_lead("BPA 归零　", "先物理泄压，再打开零点偏置，避免残压被软件零点掩盖。")}
{_lead("半自动校准　", "人工控压、单点手动标定，适合样机或特殊量程。")}
{_lead("多产品校准　", "最多 4 台血压计在同一稳压窗口内并发校准，各设备结果独立，"
                       "生成独立 PDF 报告与批量合并报告。")}
{_lead("慢气阀测试　", "使用 BPA700 完成放气速率与定时压降测试，支持挡位配置、"
                       "实时压力波形、结果表与报告导出。")}
{_lead("静态压测试　", "BPA700 按压力档逐点加压，稳压后由产测模式连续读取样机压力传感器值；"
                       "支持升压法/降压法、稳压时间与循环次数配置，并按旧标准（JJG 692-2010）"
                       "与新标准（YY 9706.230-2023）计算重复性并输出 PDF 报告。")}
{_lead("固件包升级　", "通过 USB 串口识别 APP / Boot / UI 资源包并升级，"
                       "支持镜像自动识别、升级进度与升级后版本核对。")}
{_lead("串口烧录台　", "支持 FR801XH / FR801XT / FR800X / FR508X / FR509X / FR201X / "
                       "FR303X / EX-FLASH / FR803X 频率芯片烧录，支持 Flash 容量、整片擦除、"
                       "CRC 校验、自动复位；同时提供串口助手收发、十六进制、时间戳、"
                       "保存/清空和快捷指令。")}
{_lead("产测调试台　", "手动收发报文、查看解析、读 MAC/版本、进出产测，用于定位通信问题。")}
{_lead("报告输出　", "自动校准、半自动校准、多产品校准自动生成 PDF 报告，"
                     "含 MAC、版本与逐点数据。")}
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
{_callout("<b>④ 串口与 BPA700 资源交接</b><br>进入慢气阀测试页会释放主程序 BPA700 连接并交给页面 SDK；"
          "进入固件升级或串口烧录页会暂停 DUT 侦测并释放 DUT 串口；离开页面后自动恢复。"
          "串口烧录前会自动关闭串口助手，烧录结束后自动恢复打开。")}

{_section("模块职责")}
{_table(["模块", "职责"], [
    ("主界面", "功能导航、页面切换、页面内设备操作、统一资源收尾"),
    ("BPA 服务", "SDK 采样、静态加压、快速泄压、零点归零、断线检测"),
    ("DUT 服务", "串口扫描、进出产测、读 MAC/版本、标定与回读"),
    ("校准引擎", "稳压均值、三重校验、标定重试、档位间泄压"),
    ("多产品校准", "多设备并发校准、通道隔离、独立报告与合并报告"),
    ("慢气阀测试", "放气速率与定时压降测试、波形显示、结果表与报告"),
    ("静态压测试", "逐点加压读取样机传感器值，按旧/新标准计算重复性并输出报告"),
    ("固件升级", "USB 串口识别并升级 APP / Boot / UI 资源包，核对版本"),
    ("串口烧录", "频率芯片烧录、擦除/写入/CRC/复位、串口助手收发"),
    ("报告模块", "自动 / 半自动 / 多产品校准 PDF 报告输出"),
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
    ("2", "点【连接设备】，自动扫描并进入产测，界面显示 MAC 与版本；找不到设备时可点【全量重扫】"),
    ("3", "在档位区勾选需要校准的压力点（默认 100 / 200 mmHg）"),
    ("4", "需要边界复核时勾选【验证】，追加 80 / 270 mmHg 两点"),
    ("5", "点【开始校准】：预归零 → 逐档加压 → 稳压均值 → 三重校验 → DUT 标定 → 泄压回 0"),
    ("6", "观察日志：档位通过或重测、DUT 偏差、每档泄压耗时"),
    ("7", "结束后自动生成报告；勾选验证时先完成 80/270 验证再出报告，可点执行结果右上角【打开报告目录】"),
    ("8", "需要中断时点【中止】，软件自动泄压、发 0x67 停传感器并退出产测"),
], [8, 92], num_col=True)}

{_callout("<b>注意</b>　校准过程中不要手动断开气路或串口，否则本轮该点会判为异常。",
          bg="#FFF8E6", color="#8A5A00", bar="#FF9500")}

{_section("三、静态压测试步骤")}
{_table(["步骤", "操作"], [
    ("1", "进入【静态压测试】：页面自动扫描并连接 BPA700，样机已连接时会自动读取 MAC 与固件"),
    ("2", "若样机未连接，点【扫描并进入产测】；需要重新扫描时退出产测后再扫描"),
    ("3", "点【参数配置】打开参数配置页，勾选压力档并修改数值（默认 30/70/110/150/190/230/270 mmHg，量程 20~400）"),
    ("4", "在参数配置页设置稳压时间与循环次数，选择升压法或降压法（默认升压法），保存后生效"),
    ("5", "点【开始测试】：逐档加压 → 稳压 → 连续读取 3 次样机传感器值 → 泄压，直到全部循环结束"),
    ("6", "测试结束后查看明细表与按压力档统计表，点【生成报告】输出 PDF"),
], [8, 92], num_col=True)}

{_callout("<b>升压法 / 降压法</b>　升压法由低压到高压逐点从 0 充气；降压法先充到最高压，"
          "再通过慢气阀逐级放气到各目标压力。每个压力档的 3 次读数取均值，"
          "循环次数即标准中的测量次数：旧标准用极差法 S=R/d2(n)（≤5 mmHg），"
          "新标准用样本标准差 s（≤2.0 mmHg）。", bg="#F2F8FF", color="#0B5CAD")}

{_section("四、功能导航说明")}
{_lead("半自动校准　", "人工控压、单点标定，适合样机确认或特殊量程；顶部提供【扫描并进入产测】、"
                       "【全量重扫】和【退出产测】，操作栏【打开报告目录】可查看半自动校准报告。")}
{_lead("多产品校准　", "最多 4 台血压计同时接入，自动进入多通道界面并并发校准；顶部提供【重新连接 BPA】，"
                       "槽位表内可逐台【退出产测】；全部设备结束后生成各自独立报告和合并报告，"
                       "操作栏【打开报告目录】可查看批量报告。")}
{_lead("慢气阀测试　", "进入后自动扫描连接 BPA700（最长约 8 秒，期间可随时切换页面，"
                       "软件会自动取消扫描并释放 BPA）。配置挡位后点击开始测试，"
                       "可查看实时压力波形与结果表；生成报告后可点【打开报告目录】查看报告。")}
{_lead("静态压测试　", "进入后自动扫描连接 BPA700；点【参数配置】设置压力档、稳压时间、循环次数与升压/降压模式；"
                       "产测模式下每个压力档连续读 3 次样机传感器值，测试结束后可生成 PDF 报告。")}
{_lead("固件包升级　", "选择串口、波特率、镜像类型和固件文件后开始升级；"
                       "升级期间占用串口，离开页面会自动释放。")}
{_lead("串口烧录台　", "芯片类型默认 FR803X，选择 Flash 容量并加载 .bin 固件后开始烧录。"
                       "左侧串口设置可随时打开/关闭串口作为串口助手：接收区支持十六进制、"
                       "时间戳、保存和清空；发送区支持十六进制、回车换行；"
                       "快捷指令单击发送，选中后可点【删除】移除。")}
{_lead("产测调试台　", "手动发十六进制报文、查看解析、读版本、进出产测，用于定位通信问题；"
                       "顶部提供【扫描并进入产测】、【全量重扫】和【退出产测】。")}
{_lead("关于本工具　", "位于左侧导航底部，可随时打开本说明书。")}

{_section("五、页面内设备操作")}
{_callout("顶部不再提供菜单栏，所有设备操作均在对应功能页内完成。")}
{_table(["页面", "设备操作入口"], [
    ("自动化校准", "连接/重连 BPA / 连接设备（扫描）/ 全量重扫 / 退出产测"),
    ("半自动校准", "扫描并进入产测 / 全量重扫 / 退出产测"),
    ("多产品校准", "重新连接 BPA / 槽位表内逐台退出产测"),
    ("产测调试台", "扫描并进入产测 / 全量重扫 / 退出产测"),
    ("慢气阀测试", "连接设备 / 断开设备（进入页面会自动扫描连接 BPA700）"),
    ("静态压测试", "连接/断开 BPA700 / 扫描并进入产测 / 退出产测"),
    ("功能导航", "自动化校准 / 半自动校准 / 多产品校准 / 慢气阀测试 / 静态压测试 / 固件包升级 / 串口烧录台 / 产测调试台 / 关于本工具"),
], [18, 82])}

{_section("六、报告位置")}
<table width='100%' border='0' cellspacing='0' cellpadding='0'>
<tr><td bgcolor='#F7F9FC' style='padding:10px 12px; font-family:Consolas; font-size:12px; color:{TEXT};'>
自动校准 / 半自动 / 多产品校准：文档\\BPA700测试报告\\&lt;功能&gt;\\&lt;日期&gt;<br>
慢气阀测试　　　　　　：文档\\BPA700测试报告\\慢气阀测试\\&lt;日期&gt;<br>
静态压测试　　　　　　：文档\\BPA700测试报告\\静态压测试\\&lt;日期&gt;<br>
<span style='color:{MUTED};'>各功能页内均提供【打开报告目录】按钮，可直接打开对应报告文件夹。</span>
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

{_section("串口与设备资源占用")}
{_table(["资源", "占用规则"], [
    ("BPA700", "自动校准 / 多产品校准 / 慢气阀测试 / 静态压测试使用；进入慢气阀测试或静态压测试页会释放主程序 BPA 连接并交由页面使用，离开时自动恢复"),
    ("DUT 串口", "自动校准 / 半自动校准 / 多产品校准 / 静态压测试 / 产测调试台使用；进入固件升级或串口烧录台会暂停侦测并释放串口"),
    ("固件升级", "占用所选串口；升级进行中禁止切换页面，离开页面自动释放"),
    ("串口烧录台", "烧录时独占所选串口；若串口助手已打开会自动关闭，烧录结束后自动恢复打开"),
    ("串口助手", "位于串口烧录台内，与烧录共用串口设置，适合日常收发 AT 指令"),
], [20, 80])}

{_section("常见问题")}
{_table(["现象", "处理"], [
    ("连接 BPA 失败", "USB 松动或被其他程序占用；换口后点【连接/重连 BPA】或慢气阀页的【连接设备】"),
    ("血压计一直找不到", "确认串口和驱动后，点页面上的【全量重扫】，清除已记录的非产测端口并重新扫描全部串口"),
    ("连接 DUT 失败", "串口占用、驱动异常或接线问题；用【重新扫描】或产测调试台定位"),
    ("慢气阀页正在自动扫描", "自动扫描最长约 8 秒，可直接切换其他页面，软件会自动取消连接并释放 BPA700"),
    ("静态压测试无数据", "确认已连接 BPA700 并进入产测；每个压力档需完成 3 次读数，循环次数 < 2 时无法计算重复性"),
    ("归零失败 / 残压高", "管路漏气或 DUT 阀门未开；按提示用面板 Null 键手动归零后再试"),
    ("某档位反复重测", "气路漏气或稳压超时，查看日志中的均值与极差"),
    ("验证点判为异常", "BPA 未稳压到目标（偏离保护触发），先排查加压与漏气"),
    ("DUT 一直 FAIL", "确认气路、DUT 阀门与校准命令，偏差阈值见 tol_mmhg"),
    ("回读超时", "适当增大 dut_read_timeout"),
    ("没有 PDF", "安装 reportlab 后重试（报告仅输出 PDF）"),
    ("串口烧录失败", "检查串口选择、固件文件、芯片类型、接线与供电，确认芯片进入 Boot 握手"),
    ("串口助手无数据", "确认串口和波特率，确认当前没有烧录或固件升级占用同一串口"),
    ("快捷指令如何删除", "单击快捷指令会直接发送；选中后点发送框下方的【删除】即可移除"),
], [24, 76])}

{_section("注意事项")}
<ul style='margin:0 0 0 18px; padding:0;'>
  <li>不要把 bpa_zero_mmhg 调得过大，否则残压会带入后续加压。</li>
  <li>校准前确认 BPA700 未处于 Hold 或报警状态。</li>
  <li>同一串口不要被多个界面或第三方软件同时占用。</li>
  <li>固件升级和串口烧录过程中不要断电、拔线或切换页面。</li>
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
        title = QLabel("血压计综合测试系统")
        title.setFont(QFont("Microsoft YaHei", 17, QFont.Bold))
        title.setStyleSheet("color: #1D1D1F; border: none;")
        row.addWidget(title)
        row.addStretch(1)

        pill = QLabel(f"v{APP_VERSION}")
        pill.setStyleSheet(
            "background: #EAF2FF; color: #0071E3; border: none;"
            " border-radius: 9px; padding: 3px 10px; font-size: 12px;"
            " font-weight: bold;")
        row.addWidget(pill)
        hl.addLayout(row)

        sub = QLabel("压力校准 · 多产品校准 · 慢气阀测试 · 固件升级 · 串口烧录 · 产测调试")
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
