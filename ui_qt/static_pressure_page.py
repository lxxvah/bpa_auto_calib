# ui_qt/static_pressure_page.py
"""静态压测试页面。

BPA700 按压力档逐点加压并稳压，产测模式下连续读取血压计压力传感器值；
统计按循环次数计算旧标准（JJG 692-2010）与新标准（YY 9706.230-2023）的重复性。
"""

import os
import queue
import statistics
import subprocess
import threading
import time
from datetime import datetime
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDoubleSpinBox, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QStatusBar, QStyledItemDelegate, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from device.bpa_service import BPAService
from device.dut_service import DutService
from engine.static_pressure_engine import (
    StaticPressureEngine, OLD_LIMIT, NEW_LIMIT, READS_PER_POINT, d2_value,
)
from report import html_pdf, report_paths
from ui_qt.deflation_style import MODERN_QSS, COLORS

DEFAULT_POINTS = [30, 70, 110, 150, 190, 230, 270]
MIN_PRESSURE = 20
MAX_PRESSURE = 400

HEADER_BG = "#EAF2FE"     # 表头底色（淡蓝，沿用原表头的浅色风格）
HEADER_FG = COLORS['text_primary']   # 表头文字色


class StatusProgressBar(QWidget):
    """整条底栏进度条：圆角底槽 + 绿色渐变填充 + 居中文字（带描边）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._maximum = 1
        self._text = ""
        self.setFixedHeight(24)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_progress(self, value, maximum, text=""):
        self._maximum = max(1, int(maximum))
        self._value = max(0, min(int(value), self._maximum))
        self._text = text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.0, 2.0, 0.0, -2.0)
        radius = rect.height() / 2.0

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#EEF2F6"))
        painter.drawRoundedRect(rect, radius, radius)

        if self._value > 0:
            width = max(rect.width() * self._value / self._maximum, rect.height())
            fill = QRectF(rect.left(), rect.top(), width, rect.height())
            gradient = QLinearGradient(fill.topLeft(), fill.topRight())
            gradient.setColorAt(0.0, QColor("#34C759"))
            gradient.setColorAt(1.0, QColor("#30D158"))
            painter.setBrush(gradient)
            painter.drawRoundedRect(fill, radius, radius)

        if self._text:
            font = QFont(self.font())
            font.setPixelSize(11)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            # 先画一层半透明白色描边，浅色底槽与绿色填充上都能看清
            painter.setPen(QColor(255, 255, 255, 170))
            painter.drawText(rect.translated(0.0, 1.0), Qt.AlignCenter, self._text)
            painter.setPen(QColor("#1F2D3D"))
            painter.drawText(rect, Qt.AlignCenter, self._text)


class _FlatEditDelegate(QStyledItemDelegate):
    """单元格内直接编辑：编辑器去掉输入框边框与背景，点击后就像直接在表格里打字。"""

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if isinstance(editor, QLineEdit):
            editor.setFrame(False)
            editor.setStyleSheet(
                "QLineEdit { border: none; background: transparent;"
                " padding: 0px; margin: 0px; }")
            editor.setAlignment(Qt.AlignCenter)
        return editor

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class _TableHeaderDelegate(QStyledItemDelegate):
    """两层表头的绘制：自己填底色。

    页面上级样式表的 QTableWidget::item 带 border-bottom，Qt 会改由样式表绘制
    单元格背景，QTableWidgetItem.setBackground() 会被忽略，所以表头在这里直接画。
    """

    HEADER_ROWS = 2

    def paint(self, painter, option, index):
        if index.row() >= self.HEADER_ROWS:
            super().paint(painter, option, index)
            return
        painter.save()
        painter.fillRect(option.rect, QColor(HEADER_BG))
        font = QFont(option.font)
        font.setBold(True)
        font.setPointSize(9)
        painter.setFont(font)
        painter.setPen(QColor(HEADER_FG))
        painter.drawText(option.rect, Qt.AlignCenter, index.data() or "")
        # 表头底部沿用原表头的 2px 主题蓝描边
        if index.row() == self.HEADER_ROWS - 1:
            painter.setPen(QPen(QColor(COLORS['accent_blue']), 2))
            rect = option.rect
            painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        painter.restore()


class StaticPressurePage(QWidget):
    """静态压测试页：参数配置 + 逐点测试 + 结果统计 + PDF 报告。"""

    sig_log = Signal(str)
    sig_stage = Signal(str)
    sig_point = Signal(object)
    sig_summary = Signal(object)
    sig_finished = Signal(bool)
    sig_dut_state = Signal(bool, str)
    sig_identity = Signal(object)
    sig_report_done = Signal(object)

    def __init__(self, dut_service=None, dut_cfg=None, timing_cfg=None, parent=None):
        super().__init__(parent)
        self.dut_cfg = dict(dut_cfg or {})
        self._owns_dut = dut_service is None
        self.dut = dut_service or DutService(
            self.dut_cfg.get("baud", 115200),
            self.dut_cfg.get("exit_factory", ""),
            self.dut_cfg.get("enter_factory", ""),
            self.dut_cfg.get("read_mac", ""),
            self.dut_cfg.get("read_mac_ver", ""),
        )

        self.bpa_q = queue.Queue()
        self.bpa = BPAService(self.bpa_q)
        self.bpa.configure_timing(timing_cfg or {})
        self.engine = StaticPressureEngine(self.bpa, self.dut, self.dut_cfg)

        self._page_active = False
        self._closing = False
        self._connecting = False
        self._connect_t0 = 0.0
        self._running_ui = False
        self._bpa_info = {}
        self._identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        self._identity_reading = False
        self._generating = False
        self._progress_total = 0

        # 参数配置（由参数配置弹窗维护）
        self._points = list(DEFAULT_POINTS)
        self._hold = 5
        self._cycles = 5
        self._zero_threshold = float((timing_cfg or {}).get("bpa_zero_mmhg", 1.0))
        self._auto_reconnect = True

        self._rows = []
        self._summary_targets = []
        self._cycle_spans = {}
        self._run_meta = {}
        self._last_run = None

        self._build_ui()
        self.setStyleSheet(MODERN_QSS)
        self._connect_signals()

        self._bpa_timer = QTimer(self)
        self._bpa_timer.setInterval(100)
        self._bpa_timer.timeout.connect(self._poll_bpa)

        self._dut_timeout = QTimer(self)
        self._dut_timeout.setSingleShot(True)
        self._dut_timeout.timeout.connect(self._on_dut_scan_timeout)

        self._update_bpa_ui()
        self._update_dut_ui()
        self._refresh_config_label()

    # ==================== UI ====================
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        main = QWidget()
        main_layout = QHBoxLayout(main)
        main_layout.setContentsMargins(25, 20, 25, 16)
        main_layout.setSpacing(14)

        left = self._build_left_panel()
        left.setMinimumHeight(620)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(410)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(left)
        scroll.setStyleSheet("""
            QScrollArea { border: none; background: transparent; }
            QScrollBar:vertical { background: transparent; width: 10px; }
            QScrollBar::handle:vertical { background: #CBD5E1; border-radius: 5px; min-height: 30px; }
            QScrollBar::handle:vertical:hover { background: #94A3B8; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
        """)
        main_layout.addWidget(scroll)
        main_layout.addWidget(self._build_right_panel(), 1)
        root.addWidget(main, 1)

        self.status_bar = QStatusBar()
        self.status_bar.setFixedHeight(28)
        self.status_bar.showMessage("就绪")

        # 测试进度（仅测试运行时显示）：整条底栏即进度条，文字压在进度条上
        self.progress_bar = StatusProgressBar()
        self.progress_bar.setVisible(False)
        self.status_bar.addWidget(self.progress_bar, 1)
        root.addWidget(self.status_bar)

    def _build_left_panel(self):
        panel = QWidget()
        panel.setObjectName("LeftCard")
        panel.setStyleSheet(f"""
            QWidget#LeftCard {{
                background-color: {COLORS['bg_card']};
                border: 1px solid {COLORS['border_light']};
                border-radius: 12px;
            }}
        """)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        # ---- 设备连接 ----
        row_bpa = QHBoxLayout()
        row_bpa.setSpacing(8)
        self.lbl_bpa_dot = QLabel("●")
        self.lbl_bpa_dot.setFixedWidth(14)
        self.lbl_bpa = QLabel("未连接")
        self.lbl_bpa.setStyleSheet("font-weight: 600;")
        self.lbl_bpa_name = QLabel("—")
        self.lbl_bpa_name.setStyleSheet(f"color: {COLORS['text_tertiary']}; font-size: 12px;")
        self.btn_connect = QPushButton("连接 BPA700")
        self.btn_connect.setFixedHeight(32)
        self.btn_connect.setMinimumWidth(112)
        row_bpa.addWidget(self.lbl_bpa_dot)
        row_bpa.addWidget(self.lbl_bpa)
        row_bpa.addWidget(self.lbl_bpa_name)
        row_bpa.addStretch()
        row_bpa.addWidget(self.btn_connect)
        outer.addLayout(row_bpa)

        row_dut = QHBoxLayout()
        row_dut.setSpacing(8)
        self.lbl_dut_dot = QLabel("●")
        self.lbl_dut_dot.setFixedWidth(14)
        self.lbl_dut = QLabel("样机未连接")
        self.lbl_dut.setStyleSheet("font-weight: 600;")
        self.btn_scan = QPushButton("扫描并进入产测")
        self.btn_scan.setFixedHeight(30)
        self.btn_exit_dut = QPushButton("退出产测")
        self.btn_exit_dut.setFixedHeight(30)
        row_dut.addWidget(self.lbl_dut_dot)
        row_dut.addWidget(self.lbl_dut)
        row_dut.addStretch()
        row_dut.addWidget(self.btn_scan)
        row_dut.addWidget(self.btn_exit_dut)
        outer.addLayout(row_dut)

        # ---- 样机信息表：2 行 2 列
        #      产品编号 | MAC  <值>
        #      <编号值> | 固件 <值>
        head_font = QFont()
        head_font.setBold(True)
        head_font.setPointSize(9)
        # 按标题实际字体（加粗 9pt）测量，并留出单元格内边距（左右各 8px）与网格线余量
        label_w = QFontMetrics(head_font).horizontalAdvance("产品编号") + 26
        self.tbl_info = QTableWidget(2, 2)
        self.tbl_info.setObjectName("infoTable")
        self.tbl_info.horizontalHeader().setVisible(False)
        self.tbl_info.verticalHeader().setVisible(False)
        self.tbl_info.setShowGrid(True)
        self.tbl_info.setWordWrap(True)
        self.tbl_info.setAlternatingRowColors(False)
        self.tbl_info.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_info.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tbl_info.setStyleSheet(
            "QTableWidget#infoTable { background: #FFFFFF; border: 1px solid #E2E8F0;"
            " border-radius: 8px; gridline-color: #E2E8F0; }"
            "QTableWidget#infoTable::item { padding: 4px 8px; }"
            "QTableWidget#infoTable::item:selected { background: #EAF2FF; color: #1D1D1F; }"
        )

        # 左上：产品编号标题
        head = QTableWidgetItem("产品编号")
        head.setTextAlignment(Qt.AlignCenter)
        head.setFlags(Qt.ItemIsEnabled)
        head.setBackground(QColor("#F8FAFC"))
        head.setFont(head_font)
        head.setForeground(QColor(COLORS["text_primary"]))
        self.tbl_info.setItem(0, 0, head)

        # 左下：产品编号值（双击编辑）
        product = QTableWidgetItem("")
        product.setTextAlignment(Qt.AlignCenter)
        product.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
        product.setToolTip("双击可直接编辑产品编号")
        self.tbl_info.setItem(1, 0, product)
        # 编辑产品编号时不弹出输入框，直接在单元格内写字
        self.tbl_info.setItemDelegateForColumn(0, _FlatEditDelegate(self.tbl_info))

        # 右侧两行：MAC / 固件（名称 + 值同一格）
        info_font = QFont()
        info_font.setPointSize(8)
        self.lbl_info_mac = QTableWidgetItem("MAC")
        self.lbl_info_fw = QTableWidgetItem("固件")
        for item in (self.lbl_info_mac, self.lbl_info_fw):
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setFont(info_font)
        self.tbl_info.setItem(0, 1, self.lbl_info_mac)
        self.tbl_info.setItem(1, 1, self.lbl_info_fw)

        self.tbl_info.setRowHeight(0, 30)
        self.tbl_info.setRowHeight(1, 38)
        self.tbl_info.setColumnWidth(0, label_w)
        self.tbl_info.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl_info.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_info.setFixedHeight(30 + 38 + 2)
        outer.addWidget(self.tbl_info)

        outer.addWidget(self._separator())

        # ---- 参数配置（弹窗编辑） ----
        row_cfg = QHBoxLayout()
        row_cfg.setSpacing(8)
        row_cfg.addWidget(self._section_label("参数配置"))
        row_cfg.addStretch()
        self.btn_config = QPushButton("参数配置")
        self.btn_config.setFixedHeight(30)
        row_cfg.addWidget(self.btn_config)
        outer.addLayout(row_cfg)

        self.lbl_config = QLabel()
        self.lbl_config.setWordWrap(True)
        self.lbl_config.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
        outer.addWidget(self.lbl_config)

        outer.addWidget(self._separator())

        # ---- 操作按钮 ----
        row_btn = QHBoxLayout()
        row_btn.setSpacing(8)
        self.btn_start = QPushButton("▶  开始测试")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.setMinimumHeight(40)
        self.btn_stop = QPushButton("■  停止测试")
        self.btn_stop.setObjectName("DangerButton")
        self.btn_stop.setMinimumHeight(40)
        self.btn_stop.setEnabled(False)
        row_btn.addWidget(self.btn_start, 1)
        row_btn.addWidget(self.btn_stop, 1)
        outer.addLayout(row_btn)

        row_btn2 = QHBoxLayout()
        row_btn2.setSpacing(8)
        self.btn_report = QPushButton("生成报告")
        self.btn_report.setMinimumHeight(32)
        self.btn_report.setEnabled(False)
        self.btn_open_report = QPushButton("打开报告目录")
        self.btn_open_report.setMinimumHeight(32)
        self.btn_clear = QPushButton("清空数据")
        self.btn_clear.setMinimumHeight(32)
        row_btn2.addWidget(self.btn_report, 1)
        row_btn2.addWidget(self.btn_open_report, 1)
        row_btn2.addWidget(self.btn_clear, 1)
        outer.addLayout(row_btn2)

        # ---- 实时压力卡片：两行显示 ----
        self.card_pressure = self._metric_card("BPA700 实时压力", "0.0", "mmHg")
        self.card_dut = self._metric_card("样机传感器均值", "—", "mmHg")
        outer.addWidget(self.card_pressure)
        outer.addWidget(self.card_dut)

        # ---- 运行状态（第几循环 / 充气档位）：放在日志上方 ----
        self.lbl_stage = QLabel("就绪")
        self.lbl_stage.setWordWrap(True)
        self.lbl_stage.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {COLORS['accent_blue']};")
        outer.addWidget(self.lbl_stage)

        # ---- 日志：占据下方剩余全部空间 ----
        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        self.log_txt.setMinimumHeight(60)
        # 日志只保留最近 500 行：长时间连续测试时避免文本无限增长
        self.log_txt.document().setMaximumBlockCount(500)
        # 纵向策略设为 Ignored：不按自身 sizeHint 撑高左侧面板，让日志吃掉下方全部剩余空间
        self.log_txt.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.log_txt.setStyleSheet(f"""
            QTextEdit {{
                background: #F8FAFC; border: 1px solid {COLORS['border_light']};
                border-radius: 8px; font-size: 12px; color: {COLORS['text_secondary']};
                padding: 6px;
            }}
        """)
        outer.addWidget(self.log_txt, 1)
        return panel

    def _build_right_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        lbl_detail = QLabel("明细数据（每个循环 × 每个压力档）")
        lbl_detail.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {COLORS['text_primary']};")
        layout.addWidget(lbl_detail)
        self.tbl_results = self._table(
            ["循环", "设定压力", "BPA实际压力", "读数1", "读数2", "读数3",
             "3次均值", "均值偏差"],
        )
        self.tbl_results.setItemDelegate(_TableHeaderDelegate(self.tbl_results))
        self._reset_result_table()
        layout.addWidget(self.tbl_results, 3)

        lbl_summary = QLabel("静态压重复")
        lbl_summary.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {COLORS['text_primary']};")
        layout.addWidget(lbl_summary)
        self.tbl_summary = self._table([""] * 8)
        self.tbl_summary.setItemDelegate(_TableHeaderDelegate(self.tbl_summary))
        self._reset_summary_table()
        layout.addWidget(self.tbl_summary, 2)
        return panel

    @staticmethod
    def _separator():
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: #E2E8F0; max-height: 1px;")
        return line

    def _product_no(self):
        """当前产品编号（双击表格单元格录入，可留空）。"""
        item = self.tbl_info.item(1, 0)
        return item.text().strip() if item else ""

    @staticmethod
    def _section_label(text):
        lbl = QLabel(text)
        lbl.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {COLORS['text_primary']};")
        return lbl

    def _metric_card(self, title, value, unit):
        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background: {COLORS['bg_card']};
                border: 1px solid {COLORS['border_light']};
                border-radius: 12px;
            }}
        """)
        # 单行布局：标题在左，示值（数值 + 单位）靠右
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 6, 14, 6)
        row.setSpacing(6)
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
        lbl_value = QLabel(value)
        lbl_value.setStyleSheet(
            "font-size: 22px; font-weight: 800; font-family: Consolas; border: none;")
        lbl_unit = QLabel(unit)
        lbl_unit.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
        row.addWidget(lbl_title)
        row.addStretch()
        row.addWidget(lbl_value)
        row.addWidget(lbl_unit)
        card.value_label = lbl_value
        return card

    def _table(self, headers):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        table.verticalHeader().setDefaultSectionSize(32)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setStyleSheet(f"""
            QTableWidget {{
                background-color: white; border: 1px solid {COLORS['border_light']};
                border-radius: 12px; gridline-color: #F1F5F9; font-size: 13px; outline: none;
            }}
            QTableWidget::item {{ padding: 4px; }}
            QTableWidget::item:selected {{ background-color: #EFF6FF; color: {COLORS['text_primary']}; }}
            QHeaderView::section {{
                background: #F8FAFC; border: none;
                border-bottom: 2px solid {COLORS['accent_blue']};
                padding: 8px 4px; font-weight: 700; font-size: 12px;
            }}
        """)
        return table

    # ==================== 明细结果表头 ====================
    def _reset_result_table(self):
        """重置明细表：保留两行自定义表头，清空数据行与合并状态。"""
        table = self.tbl_results
        table.clearContents()
        table.clearSpans()
        table.horizontalHeader().setVisible(False)
        table.setAlternatingRowColors(False)
        table.setRowCount(2)
        table.setRowHeight(0, 26)
        table.setRowHeight(1, 26)
        self._cycle_spans = {}
        self._build_result_header()

    def _build_result_header(self):
        """两层表头：循环/设定压力/BPA实际压力/压力传感器(读数1~3)/3次均值/均值偏差。"""
        table = self.tbl_results
        for col, text in ((0, "循环"), (1, "设定压力"), (2, "BPA实际压力"),
                          (6, "3次均值"), (7, "均值偏差")):
            table.setSpan(0, col, 2, 1)
            self._set_table_header_item(table, 0, col, text)
        table.setSpan(0, 3, 1, 3)
        self._set_table_header_item(table, 0, 3, "压力传感器")
        for col, text in ((3, "读数1"), (4, "读数2"), (5, "读数3")):
            self._set_table_header_item(table, 1, col, text)

    def _set_table_header_item(self, table, row, col, text):
        # 颜色与字体由 _TableHeaderDelegate 统一绘制
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignCenter)
        item.setFlags(Qt.ItemIsEnabled)
        table.setItem(row, col, item)

    # ==================== 静态压重复表 ====================
    def _reset_summary_table(self):
        """重置统计表：保留两层表头，清空数据行。"""
        table = self.tbl_summary
        table.clearContents()
        table.clearSpans()
        table.horizontalHeader().setVisible(False)
        table.setAlternatingRowColors(False)
        table.setRowCount(2)
        table.setRowHeight(0, 26)
        table.setRowHeight(1, 26)
        self._build_summary_header()

    def _build_summary_header(self):
        """两层表头：设定压力 / BPA实际压力 / 压力传感旧标准S(读数1~3S) / 压力传感新标准S(读数1~3S)。"""
        table = self.tbl_summary
        for col, text in ((0, "设定压力"), (1, "BPA实际压力")):
            table.setSpan(0, col, 2, 1)
            self._set_table_header_item(table, 0, col, text)
        table.setSpan(0, 2, 1, 3)
        self._set_table_header_item(table, 0, 2, "压力传感旧标准S")
        table.setSpan(0, 5, 1, 3)
        self._set_table_header_item(table, 0, 5, "压力传感新标准S")
        for offset, text in enumerate(("读数1S", "读数2S", "读数3S")):
            self._set_table_header_item(table, 1, 2 + offset, text)
            self._set_table_header_item(table, 1, 5 + offset, text)

    def _point_stats(self, target, rows=None):
        """按压力档跨循环统计（按读数位）。

        返回 dict：
            n        有效次数（该档有有效读数的循环数）
            actual   各循环 BPA 实际压力均值
            reads    [读数1/2/3 各自] {n, max_dev, range, s_old, s_new}
        最大偏差以本循环的 BPA 实际压力为基准，极差/旧S/新s 按该读数位的跨循环序列计算。
        """
        rows = self._rows if rows is None else rows
        actuals = []
        values_by_read = [[] for _ in range(READS_PER_POINT)]
        devs_by_read = [[] for _ in range(READS_PER_POINT)]
        for row in rows:
            if abs(row.target - target) >= 0.01:
                continue
            reads = list(row.reads)[:READS_PER_POINT]
            # 失败档或未采到 BPA 气压的行没有基准，不参与统计
            if row.actual is None or not any(v is not None for v in reads):
                continue
            actuals.append(row.actual)
            for i, value in enumerate(reads):
                if value is None:
                    continue
                values_by_read[i].append(float(value))
                devs_by_read[i].append(float(value) - row.actual)

        reads_stats = []
        for i in range(READS_PER_POINT):
            values = values_by_read[i]
            n = len(values)
            item = {
                "n": n,
                "max_dev": max((abs(d) for d in devs_by_read[i]), default=None),
                "range": (max(values) - min(values)) if n >= 2 else None,
                "s_old": None,
                "s_new": None,
            }
            if item["range"] is not None:
                d2 = d2_value(n)
                item["s_old"] = item["range"] / d2 if d2 else None
            if n >= 2:
                item["s_new"] = statistics.stdev(values)
            reads_stats.append(item)

        return {
            "n": len(actuals),
            "actual": sum(actuals) / len(actuals) if actuals else None,
            "reads": reads_stats,
        }

    def _repeat_stats(self, target):
        """界面「静态压重复」表所需的 (BPA实际压力均值, [(旧S, 新s) × 3])。"""
        stats = self._point_stats(target)
        return stats["actual"], [(s["s_old"], s["s_new"]) for s in stats["reads"]]

    # ==================== 信号连接 ====================
    def _connect_signals(self):
        self.btn_connect.clicked.connect(self._on_connect_clicked)
        self.btn_scan.clicked.connect(self._on_scan_dut)
        self.btn_exit_dut.clicked.connect(self._on_exit_dut)
        self.btn_config.clicked.connect(self._open_config)
        self.btn_start.clicked.connect(self._on_start_test)
        self.btn_stop.clicked.connect(self._on_stop_test)
        self.btn_report.clicked.connect(self._on_generate_report)
        self.btn_open_report.clicked.connect(self._on_open_report_dir)
        self.btn_clear.clicked.connect(self._clear_results)

        self.sig_log.connect(self._log)
        self.sig_stage.connect(self.lbl_stage.setText)
        self.sig_point.connect(self._on_point)
        self.sig_summary.connect(self._on_summary)
        self.sig_finished.connect(self._on_finished)
        self.sig_dut_state.connect(self._handle_dut_state)
        self.sig_identity.connect(self._apply_identity)
        self.sig_report_done.connect(self._on_report_done)

        self.engine.on_log = self.sig_log.emit
        self.engine.on_stage = self.sig_stage.emit
        self.engine.on_point = self.sig_point.emit
        self.engine.on_summary = self.sig_summary.emit
        self.engine.on_finished = self.sig_finished.emit

        self.dut.add_state_listener(self._on_dut_state_notify)

    # ==================== 页面生命周期 ====================
    def _is_running(self):
        return self._running_ui or self.engine.is_busy

    def is_busy(self):
        return self._is_running()

    def refresh_on_show(self):
        self._page_active = True
        if not self._bpa_timer.isActive():
            self._bpa_timer.start()
        self._update_dut_ui()
        if not self.bpa.is_connected and not self._connecting:
            self._start_connect(silent=True)

    def deactivate(self):
        self._page_active = False
        self._bpa_timer.stop()
        self._dut_timeout.stop()
        self._release_bpa()

    def shutdown(self):
        self._closing = True
        self._page_active = False
        self._bpa_timer.stop()
        self._dut_timeout.stop()
        self._release_bpa()
        try:
            self.dut.remove_state_listener(self._on_dut_state_notify)
        except Exception:
            pass
        if self._owns_dut:
            try:
                self.dut.close()
            except Exception:
                pass

    def _release_bpa(self):
        if self.engine.is_busy:
            self.engine.stop()
            # 等后台线程真的退出再关设备，避免线程还在调用 SDK 时设备被释放
            if not self.engine.wait_stopped(6.0):
                self._log("⚠ 后台测试线程未在超时内退出")
        self._connecting = False
        try:
            self.bpa.close()
        except Exception:
            pass
        self._update_bpa_ui()

    # ==================== BPA700 ====================
    def _start_connect(self, silent):
        if self._closing or self._connecting or self.bpa.is_connected:
            return
        self._connecting = True
        self._connect_t0 = time.time()
        self.btn_connect.setEnabled(False)
        self.lbl_bpa.setText("连接中...")
        self.lbl_bpa.setStyleSheet(
            f"font-weight: 600; color: {COLORS['accent_orange']};")
        self._log("正在连接 BPA700 ..." if not silent else "自动扫描 BPA700 ...")
        try:
            self.bpa.connect()
        except Exception as e:
            self._connecting = False
            self._log(f"连接异常: {e}")
            self._update_bpa_ui()

    def _on_connect_clicked(self):
        if self.bpa.is_connected:
            if self._is_running():
                QMessageBox.information(self, "测试进行中", "测试尚未结束，无法断开设备")
                return
            self._log("已断开 BPA700")
            self._release_bpa()
            return
        if self._connecting:
            return
        self._start_connect(silent=False)

    def _poll_bpa(self):
        self._drain_bpa_queue()

        if self._connecting and not self.bpa.is_connected:
            if time.time() - self._connect_t0 > 10.0:
                self._connecting = False
                self._log("⚠ 未检测到 BPA700，请检查设备后点击 [连接 BPA700]")
                self._update_bpa_ui()

        if self.bpa.is_connected:
            text = f"{self.bpa.current_pressure:.3f}"
            if text != self.card_pressure.value_label.text():
                self.card_pressure.value_label.setText(text)

    def _drain_bpa_queue(self):
        """把 BPA 队列里的消息立即处理完（保证与测试日志的先后顺序）。"""
        while True:
            try:
                msg = self.bpa_q.get_nowait()
            except queue.Empty:
                return
            try:
                self._handle_bpa_msg(msg)
            except Exception as e:
                self._log(f"⚠ BPA 消息处理异常: {e}")

    def _handle_bpa_msg(self, msg):
        kind = msg[0] if msg else ""
        if kind == "bpa_status":
            status = msg[1] if len(msg) > 1 else ""
            if status == "connected":
                if self._connecting:
                    self._connecting = False
                    self._log("✓ BPA700 连接成功")
                    try:
                        self._bpa_info = self.bpa.get_device_summary()
                    except Exception:
                        self._bpa_info = {}
                self._update_bpa_ui()
            elif status in ("disconnected", "connecting"):
                if status == "disconnected":
                    self._connecting = False
                self._update_bpa_ui()
        elif kind == "progress" and len(msg) > 1:
            self._log(str(msg[1]))

    def _update_bpa_ui(self):
        connected = self.bpa.is_connected
        if connected:
            self.lbl_bpa_dot.setStyleSheet(
                f"color: {COLORS['online_green']}; font-size: 15px; font-weight: bold;")
            self.lbl_bpa.setText("已连接")
            self.lbl_bpa.setStyleSheet(
                f"font-weight: 600; color: {COLORS['online_green']};")
            self.btn_connect.setText("断开 BPA700")
            sn = (self._bpa_info or {}).get("sn") or ""
            self.lbl_bpa_name.setText(f"SN {sn}" if sn else "BPA700")
        else:
            self.lbl_bpa_dot.setStyleSheet(
                f"color: {COLORS['offline_red']}; font-size: 15px; font-weight: bold;")
            self.lbl_bpa.setText("连接中..." if self._connecting else "未连接")
            self.lbl_bpa.setStyleSheet(
                f"font-weight: 600; color: {COLORS['accent_orange'] if self._connecting else COLORS['offline_red']};")
            self.btn_connect.setText("连接 BPA700")
            self.lbl_bpa_name.setText("—")
            self.card_pressure.value_label.setText("0.0")
        self.btn_connect.setEnabled(not self._is_running() and not self._connecting)
        self._check_ready()

    # ==================== 样机 DUT ====================
    def _on_dut_state_notify(self, connected, port):
        self.sig_dut_state.emit(bool(connected), port or "")

    def _handle_dut_state(self, connected, port):
        self._update_dut_ui()
        if connected:
            self._log(f"样机已连接：{port}，正在读取 MAC/固件...")
            self._refresh_identity_async()
        else:
            self._identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
            self._apply_identity(dict(self._identity))

    def _update_dut_ui(self):
        connected = self.dut.ser is not None
        if connected:
            self.lbl_dut_dot.setStyleSheet(
                f"color: {COLORS['online_green']}; font-size: 15px; font-weight: bold;")
            self.lbl_dut.setText(f"样机已连接 {self.dut.port}")
            self.lbl_dut.setStyleSheet(
                f"font-weight: 600; color: {COLORS['online_green']};")
        else:
            self.lbl_dut_dot.setStyleSheet(
                f"color: {COLORS['offline_red']}; font-size: 15px; font-weight: bold;")
            self.lbl_dut.setText("样机未连接")
            self.lbl_dut.setStyleSheet(
                f"font-weight: 600; color: {COLORS['offline_red']};")
        busy = self._is_running()
        self.btn_scan.setEnabled(not busy)
        self.btn_exit_dut.setEnabled(
            not busy and (connected or self.dut.is_watching))
        self._check_ready()

    def _on_scan_dut(self):
        if self._is_running():
            return
        if self.dut.is_watching:
            self._log("扫描已在进行中，请稍候...")
            return
        enter_cmd_hex = self.dut_cfg.get("enter_factory", "")
        try:
            enter_cmd = bytes.fromhex(enter_cmd_hex)
        except (ValueError, TypeError):
            QMessageBox.warning(self, "无法扫描", "config.json 中的 enter_factory 无效")
            return

        if self.dut.ser is not None:
            self._log(f"已连接 {self.dut.port}，重新扫描并进入产测...")
        else:
            self._log("正在扫描并进入产测...")

        def on_success(port):
            self._dut_timeout.stop()
            self.sig_dut_state.emit(True, port)
            self._log(f"✓ 已进入产测，端口 {port}")

        def on_log(msg):
            self.sig_log.emit(msg)

        if not self.dut.start_watcher(enter_cmd, on_success, on_log):
            self._log("扫描已由其他界面启动")
            return
        self._dut_timeout.start(20000)
        self._update_dut_ui()

    def _on_dut_scan_timeout(self):
        if self.dut.ser is None:
            self._log("扫描未完成（20 秒），可再次点击 [扫描并进入产测]")
            self._update_dut_ui()

    def _on_exit_dut(self):
        if self._is_running():
            QMessageBox.information(self, "测试进行中", "请先停止测试再退出产测")
            return
        self._dut_timeout.stop()
        self._log("正在退出产测并关闭串口...")

        def task():
            try:
                self.dut.exit_factory(close_port=True)
            except Exception as e:
                self.sig_log.emit(f"退出产测异常: {e}")
            finally:
                self.sig_dut_state.emit(False, "")
        threading.Thread(target=task, daemon=True).start()

    def _refresh_identity_async(self):
        if self._identity_reading or self.dut.ser is None:
            return
        self._identity_reading = True

        def task():
            try:
                ident, logs = self.dut.read_identity(
                    self.dut_cfg.get("read_mac", ""), 0x07, 0x90,
                    self.dut_cfg.get("read_mac_ver", ""), 0x05, 0x72)
                self._identity = dict(ident)
                for line in logs:
                    if line:
                        self.sig_log.emit(line)
            except Exception as e:
                self.sig_log.emit(f"读取身份异常: {e}")
            finally:
                self._identity_reading = False
                self.sig_identity.emit(dict(self._identity))
        threading.Thread(target=task, daemon=True).start()

    def _apply_identity(self, ident):
        mac = str(ident.get("mac") or "未知")
        firmware = self._firmware_text(ident)
        self.lbl_info_mac.setText(f"MAC    {mac}")
        self.lbl_info_fw.setText(f"固件   {firmware}")
        self.lbl_info_fw.setToolTip(firmware)

    @staticmethod
    def _firmware_text(ident):
        """拼接完整固件信息：扩展版本串 + 版本号。"""
        ver = str(ident.get("dut_ver") or "").strip()
        extra = str(ident.get("dut_extra") or "").strip()
        if extra:
            if ver and ver not in ("未知", extra):
                return f"{extra} ({ver})"
            return extra
        return ver or "未知"

    # ==================== 参数配置 ====================
    def _refresh_config_label(self):
        points = "/".join(str(int(p)) for p in self._points) or "未配置"
        self.lbl_config.setText(
            f"压力档：{points} mmHg\n"
            f"稳压 {self._hold} s · 循环 {self._cycles} 次"
            f" · 每点 {READS_PER_POINT} 次读数\n"
            f"泄气阈值 {self._zero_threshold:.1f} mmHg"
            f" · 停摆自动重连：{'开' if self._auto_reconnect else '关'}")

    def _open_config(self):
        if self._is_running():
            return
        dialog = StaticPressureParamDialog(
            self._points, self._hold, self._cycles,
            self._zero_threshold, self._auto_reconnect, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._points = dialog.result_points
        self._hold = dialog.result_hold
        self._cycles = dialog.result_cycles
        self._zero_threshold = dialog.result_zero_threshold
        self._auto_reconnect = dialog.result_auto_reconnect
        self._refresh_config_label()

    # ==================== 测试流程 ====================
    def _check_ready(self):
        ready = (self.bpa.is_connected and self.dut.ser is not None
                 and not self._is_running())
        self.btn_start.setEnabled(ready)

    def _on_start_test(self):
        if self._is_running():
            return
        if not self.bpa.is_connected:
            QMessageBox.warning(self, "设备未就绪", "请先连接 BPA700。")
            return
        if self.dut.ser is None:
            QMessageBox.warning(self, "设备未就绪", "请先扫描样机并进入产测。")
            return
        if self._identity_reading:
            QMessageBox.information(
                self, "正在读取样机信息",
                "正在读取 MAC/固件，请稍候再开始测试，避免与读数抢串口回帧。")
            return
        points = [p for p in self._points if MIN_PRESSURE <= p <= MAX_PRESSURE]
        if not points:
            QMessageBox.warning(
                self, "参数未配置",
                "当前没有有效的压力档，请先点击 [参数配置] 设置压力档。")
            return

        hold = int(self._hold)
        cycles = int(self._cycles)
        if hold < 3:
            QMessageBox.information(
                self, "稳压时间过短",
                "稳压时间小于 3 秒时，可能来不及完成 3 次读数，建议设置为 5 秒以上。")
        if cycles < 2:
            self._log("⚠ 循环次数为 1，无法计算极差重复性与标准差，报告将显示为 —")

        self._clear_results()
        self._run_meta = {
            "mode": "升压法",
            "hold": hold,
            "cycles": cycles,
            "reads": READS_PER_POINT,
            "points": list(points),
            "product": self._product_no(),
            "identity": dict(self._identity),
            "bpa": dict(self._bpa_info or {}),
            "started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._last_run = None

        self._set_running(True)
        self.lbl_stage.setText("准备开始...")
        # 不再用 showMessage：QStatusBar 显示消息时会隐藏 addWidget 加入的普通控件，
        # 底栏进度条就会被消息顶掉（进度文字已画在进度条上）
        self.engine.zero_threshold = float(self._zero_threshold)
        self.engine.auto_reconnect = bool(self._auto_reconnect)
        self.engine.start(points, hold, cycles, READS_PER_POINT)

    def _on_stop_test(self):
        if not self._is_running():
            return
        self._log("正在停止测试并泄压...")
        self.engine.stop()

    def _set_running(self, running):
        self._running_ui = running
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        self.btn_config.setEnabled(not running)
        self.tbl_info.setEditTriggers(
            QAbstractItemView.NoEditTriggers if running
            else (QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed))
        self.btn_connect.setEnabled(not running and not self._connecting)
        self.btn_report.setEnabled(not running and bool(self._rows))
        self._update_dut_ui()
        # 进度条只在测试运行时铺满底栏
        if running:
            cycles = int(self._run_meta.get("cycles", 1) or 1)
            count = len(self._run_meta.get("points") or [])
            self._progress_total = max(1, count * cycles)
            self.status_bar.clearMessage()
            self.progress_bar.set_progress(
                0, self._progress_total,
                f"第 1/{cycles} 循环 · 档位 1/{count} · 0/{self._progress_total}")
            self.progress_bar.setVisible(True)
        else:
            self.progress_bar.setVisible(False)

    def _on_point(self, row):
        index = self.tbl_results.rowCount()
        self.tbl_results.insertRow(index)
        self.tbl_results.setRowHeight(index, 30)

        def put(col, text, color=None):
            item = QTableWidgetItem(str(text))
            item.setTextAlignment(Qt.AlignCenter)
            if color:
                item.setForeground(QColor(color))
            self.tbl_results.setItem(index, col, item)

        # 同一循环的压力档合并「循环」单元格
        if row.cycle in self._cycle_spans:
            start, count = self._cycle_spans[row.cycle]
            count += 1
            self._cycle_spans[row.cycle] = (start, count)
            self.tbl_results.setSpan(start, 0, count, 1)
        else:
            self._cycle_spans[row.cycle] = (index, 1)
            put(0, row.cycle)

        reads = list(row.reads) + [None] * (READS_PER_POINT - len(row.reads))
        put(1, f"{row.target:.0f}")
        put(2, "—" if row.actual is None else f"{row.actual:.3f}")
        for i, value in enumerate(reads[:READS_PER_POINT]):
            put(3 + i, "—" if value is None else f"{value:.1f}")
        put(6, "—" if row.mean is None else f"{row.mean:.2f}")
        if row.note:
            put(7, row.note, COLORS["accent_red"])
        elif row.mean is None or row.actual is None:
            put(7, "—")
        else:
            put(7, f"{row.mean - row.actual:+.2f}")

        self._rows.append(row)
        if row.mean is not None:
            self.card_dut.value_label.setText(f"{row.mean:.1f}")

        total = len(self._run_meta.get("points", [])) * int(self._run_meta.get("cycles", 1) or 1)
        if total > 0:
            done = len(self._rows)
            points = list(self._run_meta.get("points") or [])
            cycles = int(self._run_meta.get("cycles", 1) or 1)
            slot = points.index(row.target) + 1 if row.target in points else 0
            self.progress_bar.set_progress(
                done, total,
                f"第 {row.cycle}/{cycles} 循环 · 档位 {slot}/{len(points)}"
                f" · {row.target:.0f} mmHg · {done}/{total}")

    def _on_summary(self, targets):
        """按压力档刷新界面统计表（数据统一由 _point_stats 从明细行计算）。"""
        self._summary_targets = [float(t) for t in (targets or [])]
        self._reset_summary_table()
        for target in self._summary_targets:
            actual, stats = self._repeat_stats(target)
            index = self.tbl_summary.rowCount()
            self.tbl_summary.insertRow(index)
            self.tbl_summary.setRowHeight(index, 28)

            def put(col, text, color=None):
                item = QTableWidgetItem(str(text))
                item.setTextAlignment(Qt.AlignCenter)
                if color:
                    item.setForeground(QColor(color))
                self.tbl_summary.setItem(index, col, item)

            put(0, f"{target:.0f}")
            put(1, "—" if actual is None else f"{actual:.3f}")
            for i, (s_old, s_new) in enumerate(stats):
                put(2 + i, "—" if s_old is None else f"{s_old:.2f}",
                    None if s_old is None else
                    (COLORS["accent_green"] if s_old <= OLD_LIMIT else COLORS["accent_red"]))
                put(5 + i, "—" if s_new is None else f"{s_new:.2f}",
                    None if s_new is None else
                    (COLORS["accent_green"] if s_new <= NEW_LIMIT else COLORS["accent_red"]))

    def _on_finished(self, ok):
        self._drain_bpa_queue()      # 先把 BPA 侧的归零/告警消息打印完，避免时序错乱
        self._run_meta["finished"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._last_run = {
            "meta": dict(self._run_meta),
            "rows": list(self._rows),
            "curves": list(getattr(self.engine, "curves", None) or []),
            "passed": bool(ok),
        }
        self._set_running(False)
        self.btn_report.setEnabled(bool(self._rows))
        if ok:
            self.lbl_stage.setText("测试完成")
            self._log("✓ 测试完成")
            self._show_finished_progress()
        else:
            self.lbl_stage.setText("测试结束（存在异常或已停止）")
            self.status_bar.showMessage("测试结束，请查看日志")
            self._log("测试结束：存在异常或已手动停止")

    def _show_finished_progress(self):
        """正常结束时进度条停在 100%，停留 1.2s 再恢复状态栏文字。"""
        if self._progress_total <= 1:
            self.status_bar.showMessage("测试完成，可点击 [生成报告]")
            return
        self.status_bar.clearMessage()
        self.progress_bar.set_progress(
            self._progress_total, self._progress_total,
            f"测试完成 · {self._progress_total}/{self._progress_total}")
        self.progress_bar.setVisible(True)
        QTimer.singleShot(1200, self._hide_finished_progress)

    def _hide_finished_progress(self):
        self.progress_bar.setVisible(False)
        self.status_bar.showMessage("测试完成，可点击 [生成报告]")

    # ==================== 结果与报告 ====================
    def _clear_results(self):
        if self._is_running():
            return
        self._rows = []
        self._summary_targets = []
        self._reset_result_table()
        self._reset_summary_table()
        self.card_dut.value_label.setText("—")
        self.btn_report.setEnabled(False)

    def _on_open_report_dir(self):
        folder = self._report_dir()
        try:
            os.startfile(folder)
        except Exception as e:
            QMessageBox.warning(self, "无法打开报告目录", f"{folder}\n{e}")

    @staticmethod
    def _report_dir():
        """报告目录：文档/BPA700测试报告/静态压测试/<日期>（自动创建）。"""
        return report_paths.dir_for("static")

    @staticmethod
    def _reveal_in_explorer(path):
        try:
            subprocess.run(["explorer", f"/select,{os.path.normpath(path)}"])
        except Exception:
            try:
                os.startfile(os.path.dirname(os.path.abspath(path)))
            except Exception:
                pass

    def _on_generate_report(self):
        if self._generating:
            return
        if self._is_running():
            QMessageBox.information(self, "测试进行中", "请等待测试结束后再生成报告")
            return
        if not self._last_run or not self._last_run["rows"]:
            QMessageBox.information(self, "无数据", "请先完成一次测试")
            return

        run = self._last_run
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        product = self._safe_name(str(run["meta"].get("product") or "").strip() or "无编号")
        mac = self._safe_name((run["meta"].get("identity") or {}).get("mac") or "未知MAC")
        base = f"静态压测试报告_{product}_{mac}_{ts}"
        folder = self._report_dir()
        pdf_path = os.path.join(folder, base + ".pdf")
        xlsx_path = os.path.join(folder, base + ".xlsx")

        self._generating = True
        self.btn_report.setEnabled(False)
        self.status_bar.showMessage("正在生成 PDF / Excel 报告...")
        self._log("正在生成报告（PDF / Excel）...")

        def task():
            result = {"pdf": pdf_path, "xlsx": xlsx_path, "errors": []}
            try:
                html_pdf.html_to_pdf(self._build_report_html(run), pdf_path)
            except Exception as e:
                result["pdf"] = ""
                result["errors"].append(f"PDF：{e}")
            try:
                self._build_report_excel(run, xlsx_path)
            except Exception as e:
                result["xlsx"] = ""
                result["errors"].append(f"Excel：{e}")
            self.sig_report_done.emit(result)

        threading.Thread(target=task, daemon=True).start()

    def _on_report_done(self, result):
        self._generating = False
        self.btn_report.setEnabled(bool(self._rows))
        pdf_path = result.get("pdf") or ""
        xlsx_path = result.get("xlsx") or ""
        errors = result.get("errors") or []
        for path in (pdf_path, xlsx_path):
            if path:
                self._log(f"✓ 报告已保存: {path}")
        if not errors:
            self.status_bar.showMessage(f"✓ 报告已保存：{pdf_path} / {xlsx_path}")
            self._reveal_in_explorer(pdf_path)
            return
        for err in errors:
            self._log(f"✗ 报告生成失败：{err}")
        done = [name for name, path in (("PDF", pdf_path), ("Excel", xlsx_path)) if path]
        tip = "\n".join(errors)
        if done:
            tip = f"{'、'.join(done)} 已生成，以下失败：\n" + tip
        QMessageBox.critical(self, "生成报告失败", tip)
        self.status_bar.showMessage("报告生成存在失败项，请查看日志")
        if pdf_path:
            self._reveal_in_explorer(pdf_path)

    @staticmethod
    def _safe_name(text):
        """文件名非法字符替换为 -，避免命名含 MAC 冒号时保存失败。"""
        result = "".join("-" if ch in '\\/:*?"<>|' else ch for ch in str(text or ""))
        return result.strip() or "未知"

    def _conclusion(self, run):
        meta = run.get("meta") or {}
        rows = run.get("rows") or []
        failed_rows = [r for r in rows if r.note]
        if failed_rows:
            return False, f"{len(failed_rows)} 个压力点加压或读数失败"
        if not rows:
            return False, "无有效统计数据"
        # 先判是否完整执行：中止时未测档的有效次数为 0，不能误报成「循环次数不足」
        if not run.get("passed", False):
            return False, "测试未完整执行（已中止或存在异常）"
        points = list(meta.get("points") or [])
        insufficient = []
        out_of_d2 = []
        bad = []
        for target in points:
            stats = self._point_stats(target, rows)
            if stats["n"] < 2:
                insufficient.append(target)
                continue
            for item in stats["reads"]:
                if item["range"] is not None and item["s_old"] is None:
                    out_of_d2.append(target)      # n 超出 d2 表范围，旧标准无法计算
                if (item["s_old"] is not None and item["s_old"] > OLD_LIMIT) or \
                        (item["s_new"] is not None and item["s_new"] > NEW_LIMIT):
                    bad.append(target)
                    break
        if insufficient:
            return False, ("循环次数不足（需 ≥ 2 次）的压力档："
                           + "、".join(f"{t:.0f}" for t in insufficient))
        if out_of_d2:
            return False, ("循环次数超出旧标准 d2 表范围（2~20），旧标准无法判定："
                           + "、".join(f"{t:.0f}" for t in sorted(set(out_of_d2))))
        if bad:
            return False, ("超出标准限值的压力档："
                           + "、".join(f"{t:.0f}" for t in bad))
        return True, "全部压力档满足旧标准与新标准限值"

    def _report_info_items(self, meta):
        """报告「设备与样机信息」（PDF 与 Excel 共用，避免两处字段不一致）。"""
        identity = meta.get("identity") or {}
        bpa = meta.get("bpa") or {}
        return [
            ("测试仪器", "BPA700"),
            ("仪器序列号", str(bpa.get("sn") or "—")),
            ("仪器固件", str(bpa.get("firmware") or "—")),
            ("采样率", f"{bpa.get('sample_rate') or '—'} Hz"),
            ("样机 MAC", str(identity.get("mac") or "—")),
            ("样机固件", self._firmware_text(identity)),
            ("产品编号", str(meta.get("product") or "—")),
            ("测试模式", str(meta.get("mode") or "—")),
            ("稳压时间", f"{meta.get('hold', '—')} s"),
            ("循环次数", f"{meta.get('cycles', '—')} 次"),
            ("每点读数", f"{meta.get('reads', READS_PER_POINT)} 次"),
        ]

    def _build_report_html(self, run):
        meta = run.get("meta") or {}
        rows = run.get("rows") or []
        passed, reason = self._conclusion(run)

        verdict_color = "#34C759" if passed else "#FF3B30"
        verdict_text = "通过" if passed else "不通过"

        info_html = "".join(
            f'<div><span class="k">{k}</span><span class="v">{escape(v)}</span></div>'
            for k, v in self._report_info_items(meta))

        # 统计表：按读数位（读数1/2/3）跨循环统计最大偏差、极差、旧标准S、新标准s
        def num(value, bad=False, digits=2):
            if value is None:
                return '<span class="muted">—</span>'
            text = f"{value:.{digits}f}"
            return f'<span class="bad">{text}</span>' if bad else text

        stats_html = ""
        for target in (meta.get("points") or []):
            stats = self._point_stats(target, rows)
            read_cells = "".join(
                f"<td>{num(item['max_dev'])}</td>" for item in stats["reads"])
            range_cells = "".join(
                f"<td>{num(item['range'])}</td>" for item in stats["reads"])
            s_old_cells = "".join(
                f"<td>{num(item['s_old'], item['s_old'] is not None and item['s_old'] > OLD_LIMIT)}</td>"
                for item in stats["reads"])
            s_new_cells = "".join(
                f"<td>{num(item['s_new'], item['s_new'] is not None and item['s_new'] > NEW_LIMIT)}</td>"
                for item in stats["reads"])
            stats_html += f"""
            <tr>
                <td>{stats["n"]}</td>
                <td class="strong">{target:.0f}</td>
                <td>{num(stats["actual"], digits=3)}</td>
                {read_cells}
                {range_cells}
                {s_old_cells}
                {s_new_cells}
            </tr>"""

        # 明细表按模板排版：循环合并单元格，传感器 3 次读数 + 3次均值 + 均值偏差
        detail_html = ""
        cycle_groups = []
        for row in rows:
            if not cycle_groups or cycle_groups[-1][0] != row.cycle:
                cycle_groups.append((row.cycle, []))
            cycle_groups[-1][1].append(row)

        for cycle, items in cycle_groups:
            for index, row in enumerate(items):
                reads = list(row.reads) + [None] * (READS_PER_POINT - len(row.reads))
                cells = "".join(
                    f"<td>{'—' if v is None else f'{v:.1f}'}</td>"
                    for v in reads[:READS_PER_POINT])
                if row.mean is None:
                    deviation_cell = '<span class="bad">读数失败</span>'
                elif row.actual is None:
                    deviation_cell = '<span class="muted">—</span>'
                else:
                    deviation = row.mean - row.actual
                    deviation_cell = f"{deviation:+.2f}"
                cycle_cell = (f'<td rowspan="{len(items)}" class="strong">{cycle}</td>'
                              if index == 0 else "")
                row_cls = ' class="fail-row"' if row.note else ""
                detail_html += f"""
            <tr{row_cls}>
                {cycle_cell}
                <td class="strong">{row.target:.0f}</td>
                <td>{'—' if row.actual is None else f'{row.actual:.3f}'}</td>
                {cells}
                <td>{"—" if row.mean is None else f"{row.mean:.2f}"}</td>
                <td>{deviation_cell}</td>
            </tr>"""

        # 压力曲线：每个循环一张（时间-压力 + 传感器读数标记点）
        curves_html = ""
        for curve in (run.get("curves") or []):
            curves_html += f"""
        <div class="chart">
            <div class="chart-title">第 {curve.get("cycle")} 循环 · 时间-压力曲线</div>
            {self._cycle_curve_svg(curve)}
        </div>"""

        verdict_bg = "#EAF9EF" if passed else "#FFF0EF"
        cycles = int(meta.get("cycles") or 0)
        d2_used = d2_value(cycles) if cycles else None
        d2_text = f"{d2_used:.3f}" if d2_used else "超出 2~20 范围，旧标准无法计算"

        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>BPA700 静态压测试报告</title>
<style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    @page {{ size: A4; margin: 10mm; }}
    body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
            background: #F5F5F7; color: #1D1D1F; padding: 32px 16px;
            -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
    @media print {{ body {{ padding: 0; background: #fff; }} .container {{ box-shadow: none; }} }}
    .container {{ max-width: 980px; margin: 0 auto; background: #fff;
                  border-radius: 14px; box-shadow: 0 4px 24px rgba(0,0,0,.08); overflow: hidden; }}
    .header {{ background: linear-gradient(135deg, #007AFF, #5AC8FA); color: #fff; padding: 30px 34px; }}
    .header h1 {{ font-size: 24px; font-weight: 600; }}
    .header p {{ margin-top: 8px; font-size: 13px; opacity: .92; }}
    .content {{ padding: 26px 34px 34px; }}
    h2 {{ font-size: 15px; margin: 22px 0 10px; padding-left: 10px;
          border-left: 4px solid #007AFF; page-break-after: avoid; break-after: avoid; }}
    thead {{ display: table-header-group; }}
    tr {{ page-break-inside: avoid; break-inside: avoid; }}
    .cards {{ display: flex; gap: 10px; margin: 4px 0 6px; }}
    .card {{ flex: 1; background: #F7F9FC; border-radius: 10px; padding: 12px 10px; text-align: center; }}
    .card .num {{ font-size: 20px; font-weight: 700; color: #007AFF; }}
    .card .label {{ font-size: 12px; color: #6E6E73; margin-top: 2px; }}
    .verdict {{ margin: 14px 0 4px; padding: 12px 14px; border-radius: 10px;
                background: {verdict_bg};
                color: {verdict_color}; font-weight: 700; font-size: 14px; }}
    .info-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px 22px;
                  margin-top: 8px; }}
    .info-grid div {{ display: flex; justify-content: space-between; font-size: 13px;
                      border-bottom: 1px dashed #E5E5EA; padding: 5px 0; }}
    .info-grid .k {{ color: #6E6E73; }}
    .info-grid .v {{ font-weight: 600; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 12px; }}
    th {{ background: #F2F2F7; color: #1D1D1F; font-weight: 700; padding: 8px 6px;
          text-align: center; border-bottom: 2px solid #0071E3; }}
    td {{ padding: 7px 6px; text-align: center; border-bottom: 1px solid #F1F5F9; }}
    tr:nth-child(even) td {{ background: #FAFAFC; }}
    .strong {{ font-weight: 700; }}
    .ok {{ color: #34C759; font-weight: 700; }}
    .bad {{ color: #FF3B30; font-weight: 700; }}
    .muted {{ color: #8E8E93; }}
    .fail-row td {{ background: #FFF6F5; }}
    .note {{ margin-top: 18px; padding: 12px 14px; background: #F7F9FC; border-radius: 10px;
             color: #6E6E73; font-size: 11.5px; line-height: 1.7; }}
    .note b {{ color: #1D1D1F; }}
    .stats th, .stats td {{ padding: 5px 2px; font-size: 10px; }}
    .stats th {{ white-space: nowrap; }}
    .chart {{ margin-top: 12px; page-break-inside: avoid; break-inside: avoid;
              border: 1px solid #EEF2F7; border-radius: 10px; padding: 10px 12px 4px; }}
    .chart-title {{ font-size: 12px; font-weight: 700; color: #1D1D1F; margin-bottom: 4px; }}
    .chart svg {{ width: 100%; height: auto; display: block; }}
    .legend {{ margin: 2px 0 6px; font-size: 11px; color: #6E6E73; }}
    .legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 5px;
                 margin: 0 4px 0 10px; vertical-align: -1px; }}
    .legend i.line {{ width: 14px; height: 3px; border-radius: 2px; }}
    .legend i.blue {{ background: #0071E3; }}
    .legend i.red {{ background: #FF3B30; }}
    .note ol {{ margin: 4px 0 0 18px; }}
    .note li {{ margin-bottom: 3px; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <h1>BPA700 静态压测试报告</h1>
    </div>
    <div class="content">
        <div class="cards">
            <div class="card"><div class="num">{len(meta.get("points") or [])}</div><div class="label">压力档位数</div></div>
            <div class="card"><div class="num">{meta.get("cycles", "—")}</div><div class="label">循环次数</div></div>
            <div class="card"><div class="num">{len(rows)}</div><div class="label">明细记录数</div></div>
            <div class="card"><div class="num">{meta.get("hold", "—")} s</div><div class="label">稳压时间</div></div>
        </div>
        <div class="verdict">结论：{verdict_text}　—　{escape(reason)}</div>

        <h2>一、设备与样机信息</h2>
        <div class="info-grid">{info_html}</div>

        <h2>二、数据统计（按压力档 · 按读数位跨循环统计）</h2>
        <table class="stats">
            <thead>
            <tr>
                <th rowspan="2">有效<br>次数</th>
                <th rowspan="2">设定压力<br>(mmHg)</th>
                <th rowspan="2">BPA实际压力<br>(mmHg)</th>
                <th colspan="3">压力传感器值最大偏差<br>(mmHg)</th>
                <th colspan="3">压力传感器值极差<br>(mmHg)</th>
                <th colspan="3">压力传感旧标准S<br>(mmHg)</th>
                <th colspan="3">压力传感新标准S<br>(mmHg)</th>
            </tr>
            <tr>
                <th>读数1<br>最大偏差</th><th>读数2<br>最大偏差</th><th>读数3<br>最大偏差</th>
                <th>读数1<br>极差</th><th>读数2<br>极差</th><th>读数3<br>极差</th>
                <th>读数1<br>S</th><th>读数2<br>S</th><th>读数3<br>S</th>
                <th>读数1<br>S</th><th>读数2<br>S</th><th>读数3<br>S</th>
            </tr>
            </thead>
            <tbody>
            {stats_html or '<tr><td colspan="15" class="muted">无统计数据</td></tr>'}
            </tbody>
        </table>

        <h2>三、明细数据</h2>
        <table>
            <thead>
            <tr>
                <th rowspan="2">循环</th>
                <th rowspan="2">设定压力<br>(mmHg)</th>
                <th rowspan="2">BPA实际压力<br>(mmHg)</th>
                <th colspan="3">压力传感器</th>
                <th rowspan="2">3次均值<br>(mmHg)</th>
                <th rowspan="2">均值偏差<br>(mmHg)</th>
            </tr>
            <tr>
                <th>读数1</th><th>读数2</th><th>读数3</th>
            </tr>
            </thead>
            <tbody>
            {detail_html or '<tr><td colspan="8" class="muted">无明细数据</td></tr>'}
            </tbody>
        </table>

        <h2>四、压力曲线（每个循环）</h2>
        <div class="legend">
            <i class="line blue"></i>BPA700 实时气压
            <i class="red"></i>样机传感器读数点
            <span style="margin-left:10px">横轴：本循环开始为 0 s；纵轴：压力 (mmHg)</span>
        </div>
        {curves_html or '<div class="note">无波形数据</div>'}

        <h2>五、报告解读</h2>
        <div class="note">
            <b>1. 测试流程</b>
            每个循环对每个压力档依次执行：BPA700 充气至设定压力 → 稳压 {meta.get("hold", "—")} s →
            产测模式连续读取样机传感器 {meta.get("reads", READS_PER_POINT)} 次 → 泄压回 0 mmHg →
            下一档；全部压力档完成后进入下一个循环，共 {meta.get("cycles", "—")} 个循环。<br><br>

            <b>2. 明细数据表</b><br>
            · BPA实际压力：该次读数期间 BPA700 气压的平均值，作为本次测量的压力基准；<br>
            · 3次均值 x̄ = (x₁ + x₂ + x₃) / 3；<br>
            · 均值偏差 = 3次均值 − BPA实际压力，正值表示样机读数高于气压基准。<br><br>

            <b>3. 数据统计表（按读数位跨循环统计）</b><br>
            · 有效次数 n：该压力档参与统计的循环数，读数失败或加压失败的循环不计入；<br>
            · BPA实际压力：该档所有有效循环 BPA 实际压力的平均值；<br>
            · 压力传感器值最大偏差（读数i）= max |x<sub>ij</sub> − p<sub>j</sub>|，
              x<sub>ij</sub> 为第 j 循环第 i 次读数，p<sub>j</sub> 为第 j 循环的 BPA 实际压力；<br>
            · 压力传感器值极差（读数i）R = max(x<sub>ij</sub>) − min(x<sub>ij</sub>)，跨循环统计；<br>
            · 压力传感旧标准S（读数i）= R / d₂(n)，依据 JJG 692-2010，限值 S ≤ {OLD_LIMIT:.1f} mmHg；<br>
            · 压力传感新标准S（读数i）= √[ Σ(x<sub>ij</sub> − x̄<sub>i</sub>)² / (n − 1) ]，
              依据 YY 9706.230-2023，限值 s ≤ {NEW_LIMIT:.1f} mmHg；<br>
            · d₂ 为极差法系数，随测量次数 n 变化（n=3→1.693，n=5→2.326，n=10→3.078，n=20→3.735），
              本次 n = {meta.get("cycles", "—")}，对应 d₂ = {d2_text}。<br><br>

            <b>4. 压力曲线</b><br>
            蓝色曲线为 BPA700 实时气压随时间的变化，包含充气上升段、稳压段与泄压段；
            红色圆点标记每一次样机传感器读数所处的时刻与读数数值，
            读数点偏离蓝线的高度即该次读数相对气压基准的偏差。<br><br>

            <b>5. 判定规则</b><br>
            任一读数位的旧标准 S &gt; {OLD_LIMIT:.1f} mmHg 或新标准 s &gt; {NEW_LIMIT:.1f} mmHg，
            该压力档即判为超差；所有压力档均满足限值且测试完整执行，报告结论才为「通过」。
        </div>
    </div>
</div>
</body>
</html>"""

    @staticmethod
    def _cycle_curve_svg(curve, width=820, height=230):
        """把单个循环的压力波形画成内联 SVG：气压曲线 + 传感器读数标记点。"""
        samples = list(curve.get("samples") or [])
        points = list(curve.get("points") or [])
        if len(samples) < 2:
            return '<p class="muted">无波形数据</p>'

        # 抽稀到约 900 点，保证 PDF 体积与渲染速度
        n = len(samples)
        step = max(1, n // 900)
        pts = samples[::step]
        if (n - 1) % step:
            pts = list(pts) + [samples[-1]]

        t_max = max(float(pts[-1][0]), 0.1)
        peaks = [float(p) for _, p in pts]
        for item in points:
            peaks.extend(v for _, v in item["reads"] if v is not None)
            peaks.append(float(item["target"]))
        y_max = max(10.0, max(peaks) * 1.10)

        pad_l, pad_r, pad_t, pad_b = 52, 16, 14, 28
        plot_w = width - pad_l - pad_r
        plot_h = height - pad_t - pad_b
        base_y = pad_t + plot_h

        def sx(t):
            return pad_l + (float(t) / t_max) * plot_w

        def sy(p):
            return pad_t + (1.0 - float(p) / y_max) * plot_h

        parts = [
            f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">',
            f'<rect x="{pad_l}" y="{pad_t}" width="{plot_w}" height="{plot_h}" '
            f'fill="none" stroke="#E2E8F0" stroke-width="1"/>',
        ]

        # 纵向网格与刻度（每 25% 一条）
        for frac in (0.25, 0.5, 0.75):
            y = pad_t + plot_h * (1 - frac)
            value = y_max * frac
            parts.append(
                f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
                f'stroke="#EEF2F7" stroke-width="1"/>')
            parts.append(
                f'<text x="{pad_l - 6}" y="{y + 3:.1f}" font-size="9" fill="#8E8E93" '
                f'text-anchor="end">{value:.0f}</text>')

        # 各档设定压力参考线
        for item in points:
            y = sy(item["target"])
            if pad_t < y < base_y:
                parts.append(
                    f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
                    f'stroke="#0071E3" stroke-width="0.8" stroke-dasharray="4 4" '
                    f'opacity="0.35"/>')

        # 气压曲线
        poly = " ".join(f"{sx(t):.1f},{sy(p):.1f}" for t, p in pts)
        parts.append(
            f'<polyline points="{poly}" fill="none" stroke="#0071E3" '
            f'stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>')

        # 传感器读数标记点
        for item in points:
            for t, value in item["reads"]:
                if value is None or t > t_max:
                    continue
                x, y = sx(t), sy(value)
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="#FF3B30" '
                    f'fill-opacity="0.9" stroke="#fff" stroke-width="0.8"/>')

        # 坐标标签
        parts.append(
            f'<text x="{pad_l - 6}" y="{pad_t + 4}" font-size="9" fill="#8E8E93" '
            f'text-anchor="end">{y_max:.0f}</text>')
        parts.append(
            f'<text x="{pad_l - 6}" y="{base_y + 3}" font-size="9" fill="#8E8E93" '
            f'text-anchor="end">0</text>')
        for frac in (0, 0.5, 1):
            x = pad_l + plot_w * frac
            parts.append(
                f'<text x="{x:.1f}" y="{height - 8}" font-size="9" fill="#8E8E93" '
                f'text-anchor="middle">{t_max * frac:.0f} s</text>')
        parts.append(
            f'<text x="{width - pad_r}" y="{pad_t - 3}" font-size="9" fill="#8E8E93" '
            f'text-anchor="end">mmHg</text>')
        parts.append("</svg>")
        return "".join(parts)

    def _build_report_excel(self, run, path):
        """生成与 PDF 结构一致的 Excel 报告：全部居中、不含压力曲线。"""
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.pagebreak import Break
        from openpyxl.worksheet.properties import PageSetupProperties

        meta = run.get("meta") or {}
        rows = run.get("rows") or []
        passed, reason = self._conclusion(run)

        thin = Side(style="thin", color="D9D9D9")
        grid = Border(left=thin, right=thin, top=thin, bottom=thin)
        head_border = Border(
            left=thin, right=thin, top=thin,
            bottom=Side(style="medium", color="0071E3"))
        head_fill = PatternFill("solid", fgColor="F2F2F7")
        alt_fill = PatternFill("solid", fgColor="FAFAFC")
        verdict_fill = PatternFill(
            "solid", fgColor="EAF9EF" if passed else "FFF0EF")
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)

        wb = Workbook()
        ws = wb.active
        ws.title = "静态压测试"
        ws.sheet_view.showGridLines = False
        widths = {"A": 14, "B": 12, "C": 16}
        for index in range(4, 16):
            widths[get_column_letter(index)] = 13
        for key, value in widths.items():
            ws.column_dimensions[key].width = value

        breaks = []     # 各章节前的分页位置，保证每个表格从新一页开始

        def write(rng, value, bold=False, size=10, color="1D1D1F",
                  fill=None, border=grid, fmt=None, height=None):
            start, _, end = rng.partition(":")
            if end and start != end:
                ws.merge_cells(rng)
            part = ws[rng]
            if hasattr(part, "coordinate"):
                cells = [part]
            else:
                cells = []
                for line in part:
                    if isinstance(line, tuple):
                        cells.extend(line)
                    else:
                        cells.append(line)
            for cell in cells:
                cell.alignment = center
                cell.border = border
                cell.font = Font(name="微软雅黑", size=size, bold=bold, color=color)
                if fill is not None:
                    cell.fill = fill
            anchor = ws[start]
            anchor.value = value
            if fmt:
                anchor.number_format = fmt
            if height:
                ws.row_dimensions[anchor.row].height = height
            return anchor

        def val(number, digits=2):
            return None if number is None else round(float(number), digits)

        r = 1
        write(f"A{r}:O{r}", "BPA700 静态压测试报告", bold=True, size=16, height=34)
        r += 1
        write(f"A{r}:O{r}",
              f"结论：{'通过' if passed else '不通过'} — {reason}",
              bold=True, size=11, color="34C759" if passed else "FF3B30",
              fill=verdict_fill, height=24)
        r += 2

        write(f"A{r}:O{r}", "一、设备与样机信息", bold=True, size=12, height=24)
        r += 1
        info_items = self._report_info_items(meta)
        for index in range(0, len(info_items), 2):
            pair = info_items[index:index + 2]
            write(f"A{r}", pair[0][0], bold=True, height=20)
            write(f"B{r}:H{r}", pair[0][1])
            if len(pair) > 1:
                write(f"I{r}", pair[1][0], bold=True)
                write(f"J{r}:O{r}", pair[1][1])
            r += 1

        # ---- 二、数据统计 ----
        r += 1
        write(f"A{r}:O{r}", "二、数据统计（按压力档 · 按读数位跨循环统计）",
              bold=True, size=12, height=24)
        r += 1
        head1, head2 = r, r + 1
        write(f"A{head1}:A{head2}", "有效\n次数", bold=True, fill=head_fill,
              border=head_border, height=30)
        write(f"B{head1}:B{head2}", "设定压力\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        write(f"C{head1}:C{head2}", "BPA实际压力\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        for offset, text in ((4, "压力传感器值最大偏差 (mmHg)"),
                             (7, "压力传感器值极差 (mmHg)"),
                             (10, "压力传感旧标准S (mmHg)"),
                             (13, "压力传感新标准S (mmHg)")):
            write(f"{get_column_letter(offset)}{head1}:"
                  f"{get_column_letter(offset + 2)}{head1}",
                  text, bold=True, fill=head_fill, border=head_border)
        ws.row_dimensions[head1].height = 30
        ws.row_dimensions[head2].height = 30
        for index in range(3):
            label = f"读数{index + 1}"
            write(f"{get_column_letter(4 + index)}{head2}", f"{label}最大偏差",
                  bold=True, fill=head_fill, border=head_border)
            write(f"{get_column_letter(7 + index)}{head2}", f"{label}极差",
                  bold=True, fill=head_fill, border=head_border)
            write(f"{get_column_letter(10 + index)}{head2}", f"{label}S",
                  bold=True, fill=head_fill, border=head_border)
            write(f"{get_column_letter(13 + index)}{head2}", f"{label}S",
                  bold=True, fill=head_fill, border=head_border)
        r = head2 + 1
        for index, target in enumerate(meta.get("points") or []):
            stats = self._point_stats(target, rows)
            fill = alt_fill if index % 2 else None
            write(f"A{r}", stats["n"], fill=fill, height=18)
            write(f"B{r}", float(target), fill=fill, fmt="0")
            write(f"C{r}", val(stats["actual"], 3), fill=fill, fmt="0.000")
            for pos, item in enumerate(stats["reads"]):
                write(f"{get_column_letter(4 + pos)}{r}", val(item["max_dev"]),
                      fill=fill, fmt="0.00")
                write(f"{get_column_letter(7 + pos)}{r}", val(item["range"]),
                      fill=fill, fmt="0.00")
                write(f"{get_column_letter(10 + pos)}{r}", val(item["s_old"]),
                      fill=fill, fmt="0.00")
                write(f"{get_column_letter(13 + pos)}{r}", val(item["s_new"]),
                      fill=fill, fmt="0.00")
            r += 1

        # ---- 三、明细数据 ----
        r += 1
        breaks.append(r - 1)
        write(f"A{r}:H{r}", "三、明细数据", bold=True, size=12, height=24)
        r += 1
        head1, head2 = r, r + 1
        write(f"A{head1}:A{head2}", "循环", bold=True, fill=head_fill,
              border=head_border, height=30)
        write(f"B{head1}:B{head2}", "设定压力\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        write(f"C{head1}:C{head2}", "BPA实际压力\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        write(f"D{head1}:F{head1}", "压力传感器", bold=True, fill=head_fill,
              border=head_border)
        write(f"G{head1}:G{head2}", "3次均值\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        write(f"H{head1}:H{head2}", "均值偏差\n(mmHg)", bold=True, fill=head_fill,
              border=head_border)
        ws.row_dimensions[head1].height = 30
        ws.row_dimensions[head2].height = 30
        for index in range(3):
            write(f"{get_column_letter(4 + index)}{head2}", f"读数{index + 1}",
                  bold=True, fill=head_fill, border=head_border)
        r = head2 + 1
        cycle_groups = []
        for row in rows:
            if not cycle_groups or cycle_groups[-1][0] != row.cycle:
                cycle_groups.append((row.cycle, []))
            cycle_groups[-1][1].append(row)
        for group_index, (cycle, items) in enumerate(cycle_groups):
            start_row = r
            for row in items:
                fill = alt_fill if group_index % 2 else None
                write(f"B{r}", float(row.target), fill=fill, fmt="0")
                write(f"C{r}", val(row.actual, 3), fill=fill, fmt="0.000")
                reads = list(row.reads) + [None] * (READS_PER_POINT - len(row.reads))
                for pos, value in enumerate(reads[:READS_PER_POINT]):
                    write(f"{get_column_letter(4 + pos)}{r}", val(value, 1),
                          fill=fill, fmt="0.0")
                write(f"G{r}", val(row.mean), fill=fill, fmt="0.00")
                deviation = (None if row.mean is None or row.actual is None
                             else row.mean - row.actual)
                write(f"H{r}", val(deviation), fill=fill, fmt="+0.00;-0.00")
                r += 1
            write(f"A{start_row}:A{r - 1}", cycle, bold=True)

        # ---- 四、报告解读 ----
        r += 1
        breaks.append(r - 1)
        write(f"A{r}:O{r}", "四、报告解读", bold=True, size=12, height=24)
        r += 1
        notes = [
            f"1. 测试流程：每个循环对每个压力档依次执行：BPA700 充气至设定压力 → "
            f"稳压 {meta.get('hold', '—')} s → 产测模式连续读取样机传感器 "
            f"{meta.get('reads', READS_PER_POINT)} 次 → 泄压回 0 mmHg → 下一档；"
            f"全部压力档完成后进入下一个循环，共 {meta.get('cycles', '—')} 个循环。",
            "2. 明细数据：BPA实际压力为该次读数期间 BPA700 气压的平均值，作为本次测量的压力基准；"
            "3次均值 x̄ = (x₁ + x₂ + x₃) / 3；均值偏差 = 3次均值 − BPA实际压力，"
            "正值表示样机读数高于气压基准。",
            "3. 数据统计：有效次数 n 为该压力档参与统计的循环数（读数失败或加压失败的循环不计入）；"
            "BPA实际压力为该档所有有效循环 BPA 实际压力的平均值；"
            "最大偏差（读数i）= max |xij − pj|，pj 为第 j 循环的 BPA 实际压力；"
            "极差（读数i）R = max − min；旧标准 S = R / d₂(n)（JJG 692-2010，限值 ≤ "
            f"{OLD_LIMIT:.1f} mmHg）；新标准 s = √[Σ(xij − x̄i)² / (n − 1)]"
            f"（YY 9706.230-2023，限值 ≤ {NEW_LIMIT:.1f} mmHg）。",
            f"4. d₂ 为极差法系数，随测量次数变化（n=3→1.693，n=5→2.326，n=10→3.078，"
            f"n=20→3.735），本次 n = {meta.get('cycles', '—')}。",
            f"5. 判定规则：任一读数位的旧标准 S > {OLD_LIMIT:.1f} mmHg 或新标准 s > "
            f"{NEW_LIMIT:.1f} mmHg，该压力档即判为超差；所有压力档均满足限值且测试完整执行，"
            f"报告结论才为「通过」。",
        ]
        for text in notes:
            write(f"A{r}:O{r}", text, size=10, color="3A3A3C", height=32)
            r += 1

        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        for row_index in breaks:
            ws.row_breaks.append(Break(id=row_index))
        wb.save(path)

    # ==================== 日志 ====================
    def _log(self, msg):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_txt.append(f"[{stamp}] {msg}")
        bar = self.log_txt.verticalScrollBar()
        bar.setValue(bar.maximum())


class StaticPressureParamDialog(QDialog):
    """静态压测试参数配置弹窗：压力档、稳压时间、循环次数、泄气阈值与停摆重连。"""

    def __init__(self, points, hold, cycles, zero_threshold=1.0,
                 auto_reconnect=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("参数配置")
        self.setMinimumWidth(640)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setStyleSheet(MODERN_QSS)

        self.result_points = list(points) or list(DEFAULT_POINTS)
        self.result_hold = int(hold)
        self.result_cycles = int(cycles)
        self.result_zero_threshold = float(zero_threshold)
        self.result_auto_reconnect = bool(auto_reconnect)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel("静态压测试参数")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(title)

        # 两列：左列压力档表格，右列测试参数
        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.setAlignment(Qt.AlignTop)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(QLabel("压力档（mmHg，量程 20~400，勾选参与测试）"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["启用", "压力", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
            | QAbstractItemView.EditKeyPressed)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(2, 56)
        self.table.setMinimumWidth(320)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setStyleSheet(f"""
            QTableWidget {{
                background-color: white; border: 1px solid {COLORS['border_light']};
                border-radius: 10px; gridline-color: #F1F5F9; font-size: 13px; outline: none;
            }}
            QTableWidget::item {{ padding: 4px; }}
            QTableWidget::item:selected {{ background-color: #EFF6FF; color: {COLORS['text_primary']}; }}
            QHeaderView::section {{
                background: #F8FAFC; border: none;
                border-bottom: 2px solid {COLORS['accent_blue']};
                padding: 8px 4px; font-weight: 700; font-size: 12px;
            }}
        """)
        self.table.cellClicked.connect(self._on_cell_clicked)
        for value in self.result_points:
            self._insert_row(value)
        self._fit_table_height()
        left.addWidget(self.table)

        btn_add = QPushButton("+  增加压力档")
        btn_add.setFixedHeight(32)
        btn_add.clicked.connect(self._add_row)
        left.addWidget(btn_add)
        left.addStretch(1)

        right = QVBoxLayout()
        right.setSpacing(10)
        right.setAlignment(Qt.AlignTop)
        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(10)

        form.addWidget(QLabel("稳压时间"), 0, 0)
        self.spin_hold = QSpinBox()
        self.spin_hold.setRange(1, 120)
        self.spin_hold.setValue(self.result_hold)
        self.spin_hold.setSuffix(" s")
        self.spin_hold.setFixedSize(150, 32)
        form.addWidget(self.spin_hold, 0, 1)

        form.addWidget(QLabel("循环次数"), 1, 0)
        self.spin_cycles = QSpinBox()
        self.spin_cycles.setRange(1, 99)
        self.spin_cycles.setValue(self.result_cycles)
        self.spin_cycles.setSuffix(" 次")
        self.spin_cycles.setFixedSize(150, 32)
        form.addWidget(self.spin_cycles, 1, 1)

        form.addWidget(QLabel("每点读数"), 2, 0)
        lbl_reads = QLabel(f"{READS_PER_POINT} 次（固定）")
        lbl_reads.setStyleSheet(f"color: {COLORS['text_secondary']};")
        form.addWidget(lbl_reads, 2, 1)

        form.addWidget(QLabel("泄气阈值"), 3, 0)
        self.spin_zero = QDoubleSpinBox()
        self.spin_zero.setRange(0.1, 5.0)
        self.spin_zero.setSingleStep(0.1)
        self.spin_zero.setDecimals(1)
        self.spin_zero.setValue(self.result_zero_threshold)
        self.spin_zero.setSuffix(" mmHg")
        self.spin_zero.setFixedSize(150, 32)
        form.addWidget(self.spin_zero, 3, 1)

        form.addWidget(QLabel("停摆自动重连"), 4, 0)
        self.chk_reconnect = QCheckBox("自动重连 BPA700")
        self.chk_reconnect.setChecked(self.result_auto_reconnect)
        self.chk_reconnect.setToolTip(
            "采样停摆（压力读数冻结）时自动断开并重新连接 BPA700，重启实时采样")
        form.addWidget(self.chk_reconnect, 4, 1)

        form.setColumnStretch(1, 1)
        right.addLayout(form)

        hint = QLabel(
            "循环次数即标准测量次数：\n"
            "· 5 次法对应旧标准\n"
            "· 20 次法对应新标准\n"
            "旧标准按 S = R / d2(n) 计算重复性，\n"
            "新标准按样本标准差 s 计算。")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px; line-height: 18px;")
        right.addWidget(hint)
        right.addStretch(1)

        columns.addLayout(left, 3)
        columns.addLayout(right, 2)
        layout.addLayout(columns)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        btn_default = QPushButton("恢复默认")
        btn_default.setFixedHeight(34)
        btn_default.clicked.connect(self._reset_default)
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(34)
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("保存")
        btn_save.setObjectName("PrimaryButton")
        btn_save.setFixedHeight(34)
        btn_save.setMinimumWidth(96)
        btn_save.clicked.connect(self._on_save)
        buttons.addWidget(btn_default)
        buttons.addStretch()
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_save)
        layout.addLayout(buttons)
        self.adjustSize()

    def _fit_table_height(self):
        """表格高度按实际行数收缩，不留空白、不出现滚动条。"""
        row_h = self.table.verticalHeader().defaultSectionSize()
        header_h = max(self.table.horizontalHeader().sizeHint().height(), 36)
        self.table.setFixedHeight(header_h + self.table.rowCount() * row_h + 6)

    # ---- 压力档表格 ----
    def _insert_row(self, value):
        row = self.table.rowCount()
        self.table.insertRow(row)

        check_item = QTableWidgetItem()
        check_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
        check_item.setCheckState(Qt.Checked)
        check_item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(row, 0, check_item)

        value_item = QTableWidgetItem(str(int(value)))
        value_item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(row, 1, value_item)

        del_item = QTableWidgetItem("删除")
        del_item.setTextAlignment(Qt.AlignCenter)
        del_item.setForeground(QColor(COLORS["accent_red"]))
        del_item.setFlags(Qt.ItemIsEnabled)
        del_item.setToolTip("点击删除该压力档")
        self.table.setItem(row, 2, del_item)
        self._fit_table_height()

    def _on_cell_clicked(self, row, column):
        if column != 2 or row < 0 or row >= self.table.rowCount():
            return
        self.table.removeRow(row)
        self._fit_table_height()

    def _add_row(self):
        if self.table.rowCount() >= 12:
            QMessageBox.information(self, "提示", "压力档最多 12 个")
            return
        last = DEFAULT_POINTS[0]
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)
            try:
                last = int(float(item.text())) if item else last
            except (ValueError, AttributeError):
                continue
        self._insert_row(min(MAX_PRESSURE, last + 40))

    def _collect_points(self):
        points = []
        invalid = []
        for row in range(self.table.rowCount()):
            check = self.table.item(row, 0)
            if check is not None and check.checkState() != Qt.Checked:
                continue
            item = self.table.item(row, 1)
            try:
                value = int(float((item.text() if item else "").strip()))
            except (ValueError, AttributeError):
                invalid.append(f"第 {row + 1} 行")
                continue
            if not (MIN_PRESSURE <= value <= MAX_PRESSURE):
                invalid.append(f"{value} mmHg")
                continue
            if value not in points:
                points.append(value)
        return points, invalid

    def _reset_default(self):
        self.table.setRowCount(0)
        for value in DEFAULT_POINTS:
            self._insert_row(value)
        self.spin_hold.setValue(5)
        self.spin_cycles.setValue(5)
        self.spin_zero.setValue(1.0)
        self.chk_reconnect.setChecked(True)

    def _on_save(self):
        points, invalid = self._collect_points()
        if invalid:
            QMessageBox.warning(
                self, "参数无效",
                "以下压力值不在 20~400 mmHg 范围内或格式有误：\n"
                + "、".join(invalid)
                + "\n\n请修改后再保存。")
            return
        if not points:
            QMessageBox.warning(self, "无压力档", "请至少勾选一个压力档。")
            return
        self.result_points = points
        self.result_hold = int(self.spin_hold.value())
        self.result_cycles = int(self.spin_cycles.value())
        self.result_zero_threshold = float(self.spin_zero.value())
        self.result_auto_reconnect = bool(self.chk_reconnect.isChecked())
        self.accept()

