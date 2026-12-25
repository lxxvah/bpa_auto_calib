"""
BPA700 慢气阀放气速率测试仪 - 主界面
PySide6 + pyqtgraph + 苹果 macOS 风格
"""
import sys
import os
import shutil
import threading
import time
import numpy as np
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QVBoxLayout, QHBoxLayout,
    QGroupBox, QPushButton, QLabel, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QStatusBar,
    QFrame, QSpinBox, QMessageBox, QGridLayout,
    QAbstractItemView, QSizePolicy, QAbstractButton,
    QScrollArea, QLineEdit,
)
from PySide6.QtCore import (
    Qt, QTimer, Signal, QPointF, QRectF,
)
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen

import pyqtgraph as pg
pg.setConfigOptions(antialias=True)
pg.setConfigOption("background", "w")
pg.setConfigOption("foreground", "#1D1D1F")

from device.bpa700_sdk import BPA700SDK, BPAPressureUnit
from engine.deflation_test_engine import (
    DeflationRateTestEngine, DEFAULT_GEARS,
    PressureGear, GearResult, TestReport, CursorReading,
)
from engine.timed_pressure_drop_test import TimedPressureDropTestModule
from ui_qt.deflation_style import MODERN_QSS, COLORS
from report import html_pdf, report_paths


class CopyableTableWidget(QTableWidget):
    """支持 Ctrl+C 复制选中行，制表符分隔，可直接粘贴到表格软件。"""

    def copy_selection_to_clipboard(self) -> bool:
        rows = sorted({index.row() for index in self.selectedIndexes()})
        if not rows and self.currentRow() >= 0:
            rows = [self.currentRow()]
        if not rows:
            return False
        lines = []
        for row in rows:
            lines.append("\t".join(
                self.item(row, col).text() if self.item(row, col) else ""
                for col in range(self.columnCount())
            ))
        QApplication.clipboard().setText("\n".join(lines))
        return True

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy) and self.copy_selection_to_clipboard():
            event.accept()
            return
        super().keyPressEvent(event)


# ============================================================
# 自定义标题栏（macOS 风格红黄绿按钮）
# ============================================================
class TrafficLightButton(QAbstractButton):
    """自绘窗口按钮：符号按几何中心绘制，不受字体基线影响。"""

    def __init__(self, symbol: str, color: str, parent=None):
        super().__init__(parent)
        self._symbol = symbol
        self._color = QColor(color)
        self.setObjectName("MacButton")
        self.setFixedSize(14, 14)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            color = self._color.darker(112) if self.isDown() else self._color
            painter.setPen(QPen(QColor(0, 0, 0, 36), 1))
            painter.setBrush(color)
            painter.drawEllipse(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))

            cx = self.width() / 2.0
            cy = self.height() / 2.0
            pen = QPen(QColor(0, 0, 0, 155), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)

            if self._symbol == "close":
                d = 3.2
                painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
                painter.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
            elif self._symbol == "min":
                d = 3.4
                painter.drawLine(QPointF(cx - d, cy), QPointF(cx + d, cy))
            else:
                d = 3.1
                painter.drawRect(QRectF(cx - d, cy - d, 2 * d, 2 * d))
        finally:
            painter.end()


class MacTitleBar(QFrame):
    min_requested = Signal()
    close_requested = Signal()
    max_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(32)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(0)

        # 红黄绿按钮
        btn_close = TrafficLightButton("close", "#FF5F57")
        btn_close.clicked.connect(self.close_requested.emit)

        btn_min = TrafficLightButton("min", "#FEBC2E")
        btn_min.clicked.connect(self.min_requested.emit)

        btn_max = TrafficLightButton("max", "#28C840")
        btn_max.clicked.connect(self.max_requested.emit)

        btns_layout = QHBoxLayout()
        btns_layout.setSpacing(6)
        btns_layout.addWidget(btn_close)
        btns_layout.addWidget(btn_min)
        btns_layout.addWidget(btn_max)

        # 标题
        self.title = QLabel("  BPA700 慢气阀放气速率测试仪")
        self.title.setObjectName("TitleBarTitle")
        
        layout.addLayout(btns_layout)
        layout.addSpacing(14)
        layout.addWidget(self.title)
        layout.addStretch()

        self._drag_pos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


# ============================================================
# 慢气阀测试页面
# ============================================================
class DeflationPage(QWidget):
    
    # 线程安全信号
    sig_pressure_update = Signal(float, float)  # time_s, pressure（保留兼容）
    sig_pressure_batch = Signal(object)         # [(time_s, pressure), ...] 批量
    sig_gear_start = Signal(float)              # 新挡位开始时刻（全局时间）
    sig_gear_complete = Signal(object)         # GearResult
    sig_test_complete = Signal(object)         # TestReport
    sig_status = Signal(str)
    sig_device_connected = Signal(object)      # 设备信息 dict（连接后台线程 -> GUI 线程）
    sig_connect_finished = Signal()            # 连接流程结束（成功或失败）

    def __init__(self, parent=None):
        super().__init__(parent)

        # SDK & Engine
        self.sdk = BPA700SDK()
        self.engine = DeflationRateTestEngine(self.sdk)
        self.timed_test = TimedPressureDropTestModule(self.sdk)
        
        # 参数配置（存在变量里，弹框修改）
        # 压力单位固定 mmHg：引擎阈值/采样均按 mmHg，连接时强制下发到设备
        self.param_inflate_margin = 10     # mmHg（充气目标 = 起始压力 + 余量，最小 10）
        self.param_tolerance = 1           # 归零误差容忍 mmHg
        self.param_timed_enabled = False   # 参数配置中启用单点定时压降测试
        self.param_timed_start = 200       # 定时测试计时起始压力 mmHg
        self.param_timed_duration = 120    # 定时测试计时时长 s
        
        # 当前选择的挡位
        self._selected_gears: list = []
        
        # 结果行与挡位结果一一对应（选中行可回看该挡波形）
        self._result_rows: list = []
        self._active_result: GearResult = None
        self._cursor_wave_t = None
        self._cursor_wave_p = None
        self._setting_cursors = False
        self._cursor_enabled = False

        # 上一个测试报告（供导出）
        self._last_report: TestReport = None

        # 连接状态（防止自动连接与手动连接并发）
        self._connecting = False
        self._connect_thread: threading.Thread = None
        self._closing = False
        self._shutdown_complete = False
        self._shutdown_timer: QTimer = None
        
        # 实时数据缓存（numpy 预分配，绘制时按帧抽样）
        # 单挡最长 = 放气超时 600s × 200Hz = 12 万点；float32 下约 1.2MB
        self._buf_capacity = 150_000
        self._buf_t = np.empty(self._buf_capacity, dtype=np.float32)
        self._buf_p = np.empty(self._buf_capacity, dtype=np.float32)
        self._buf_n = 0
        self._buf_peak = 0.0
        self._gear_t0 = 0.0                  # 当前挡位起始的全局时间
        self._last_rendered_n = -1
        self._last_curve_draw = 0.0           # 上次曲线重绘时刻（30Hz 限频）
        self._x_cur = 10.0                    # 横轴当前显示范围（连续缓动）
        self._y_cur = 320.0                   # 纵轴当前显示范围
        self._applied_x = -1.0
        self._applied_y = -1.0

        self._build_ui()
        self._connect_signals()
        self._init_charts()
        self._apply_style()
        
        # 初始状态
        self._update_device_status(False)
        self._refresh_gear_list()
        
        # 波形绘制定时器（约 60 FPS，坐标连续缓动，视觉更顺滑）
        # 由主窗口切到本页时启动，离开页面时停止
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(16)
        self._render_timer.timeout.connect(self._render_plot)

    # ----------------------------------------------------------
    # UI 构建
    # ----------------------------------------------------------
    def _build_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 主内容区（左右布局）
        main_area = QWidget()
        main_layout = QHBoxLayout(main_area)
        main_layout.setContentsMargins(25, 20, 25, 16)
        main_layout.setSpacing(14)
        
        # 左侧 - 配置区（包进QScrollArea，空间不够时可滚动）
        left_panel = self._build_left_panel()
        left_panel.setMinimumHeight(600)
        
        scroll_left = QScrollArea()
        scroll_left.setWidgetResizable(True)
        scroll_left.setFixedWidth(400)
        scroll_left.setFrameShape(QFrame.NoFrame)
        scroll_left.setWidget(left_panel)
        scroll_left.setStyleSheet(f"""
            QScrollArea {{ border: none; background: transparent; }}
            QScrollBar:vertical {{ background: transparent; width: 10px; }}
            QScrollBar::handle:vertical {{ background: #CBD5E1; border-radius: 5px; min-height: 30px; }}
            QScrollBar::handle:vertical:hover {{ background: #94A3B8; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
        """)
        main_layout.addWidget(scroll_left)
        
        # 右侧 - 图表区（占满剩余）
        right_panel = self._build_right_panel()
        main_layout.addWidget(right_panel, 1)
        
        root_layout.addWidget(main_area, 1)   # stretch=1
        
        # 底部状态栏（测试进度等）
        self.test_status_bar = QStatusBar()
        self.test_status_bar.setFixedHeight(28)
        self.test_status_bar.showMessage("就绪")
        root_layout.addWidget(self.test_status_bar)

    def _build_left_panel(self):
        """左侧统一卡片"""
        panel = QWidget()
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        panel.setStyleSheet(f"""
            QWidget#LeftCard {{
                background-color: {COLORS['bg_card']};
                border: 1px solid {COLORS['border_light']};
                border-radius: 12px;
            }}
        """)
        panel.setObjectName("LeftCard")
        
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(12)
        
        # === 行1: 连接状态 + 连接设备 + 参数设置 ===
        row1 = QHBoxLayout(); row1.setSpacing(8)
        self.lbl_status_dot = QLabel("●"); self.lbl_status_dot.setFixedWidth(14)
        self.lbl_status_dot.setStyleSheet(f"color: {COLORS['offline_red']}; font-size: 15px; font-weight: bold;")
        self.lbl_conn_status = QLabel("未连接"); self.lbl_conn_status.setStyleSheet("font-weight: 600; color: #EF4444;")
        self.lbl_device_name = QLabel("—"); self.lbl_device_name.setStyleSheet("color: #94A3B8; font-size: 12px;")
        row1.addWidget(self.lbl_status_dot); row1.addWidget(self.lbl_conn_status)
        row1.addWidget(self.lbl_device_name); row1.addStretch()
        self.btn_connect = QPushButton("连接设备"); self.btn_connect.setFixedHeight(32); self.btn_connect.setMinimumWidth(100)
        row1.addWidget(self.btn_connect)
        self.btn_open_settings = QPushButton("参数设置")
        self.btn_open_settings.setFixedHeight(32); self.btn_open_settings.setMinimumWidth(100)
        self.btn_open_settings.clicked.connect(self._open_settings_dialog)
        row1.addWidget(self.btn_open_settings)
        outer.addLayout(row1)
        
        sep1 = QFrame(); sep1.setFrameShape(QFrame.HLine); sep1.setStyleSheet("color: #E2E8F0; max-height: 1px;")
        outer.addWidget(sep1)
        
        # === 行2: 开始测试 + 停止测试 ===
        self.btn_start = QPushButton("▶  开始测试"); self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.setMinimumHeight(42)
        self.btn_start.setStyleSheet(f"""
            QPushButton#PrimaryButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['accent_blue']}, stop:1 {COLORS['accent_indigo']});
                color: white; border: none; border-radius: 8px;
                font-weight: 700; font-size: 14px; min-height: 42px;
            }}
            QPushButton#PrimaryButton:hover {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['accent_blue_dark']}, stop:1 #4F46E5);
            }}
            QPushButton#PrimaryButton:disabled {{ background-color: #C7C7CC; color: white; }}
        """)
        self.btn_stop = QPushButton("■  停止测试"); self.btn_stop.setObjectName("DangerButton")
        self.btn_stop.setMinimumHeight(42); self.btn_stop.setEnabled(False)
        self.btn_stop.setStyleSheet(f"""
            QPushButton#DangerButton {{
                background-color: #FEF2F2; color: {COLORS['accent_red']};
                border: 1px solid #FECACA; border-radius: 8px; font-weight: 600; min-height: 42px;
            }}
            QPushButton#DangerButton:hover {{ background-color: #FEE2E2; }}
            QPushButton#DangerButton:disabled {{ background-color: #F5F5F5; color: #C7C7CC; border-color: #E5E5E5; }}
        """)
        row2 = QHBoxLayout(); row2.setSpacing(10); row2.addWidget(self.btn_start, 1); row2.addWidget(self.btn_stop, 1)
        outer.addLayout(row2)
        
        # === 行3: 生成报告 + 清空数据 ===
        self.btn_report = QPushButton("📄  生成报告")
        self.btn_report.setMinimumHeight(34)
        self.btn_report.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['accent_blue']}; color: white; border: none; border-radius: 8px; font-weight: 600; min-height: 34px; }}
            QPushButton:hover {{ background: {COLORS['accent_blue_dark']}; }}
        """)
        self.btn_clear_results = QPushButton("🗑  清空数据")
        self.btn_clear_results.setMinimumHeight(34)
        self.btn_clear_results.setStyleSheet(f"""
            QPushButton {{ background-color: #F1F5F9; color: {COLORS['text_primary']}; border: 1px solid {COLORS['border_light']}; border-radius: 8px; font-weight: 500; min-height: 34px; }}
            QPushButton:hover {{ background-color: #E2E8F0; }}
        """)
        self.btn_open_report = QPushButton("打开报告目录")
        self.btn_open_report.setMinimumHeight(34)
        self.btn_open_report.setStyleSheet(f"""
            QPushButton {{ background-color: #F1F5F9; color: {COLORS['text_primary']}; border: 1px solid {COLORS['border_light']}; border-radius: 8px; font-weight: 500; min-height: 34px; }}
            QPushButton:hover {{ background-color: #E2E8F0; }}
        """)
        row3 = QHBoxLayout(); row3.setSpacing(8); row3.addWidget(self.btn_report, 1); row3.addWidget(self.btn_open_report, 1); row3.addWidget(self.btn_clear_results, 1)
        outer.addLayout(row3)
        
        sep2 = QFrame(); sep2.setFrameShape(QFrame.HLine); sep2.setStyleSheet("color: #E2E8F0; max-height: 1px;")
        outer.addWidget(sep2)
        
        # === 测试压力挡位表格 ===
        self.gear_table = QTableWidget(0, 5)
        self.gear_table.setHorizontalHeaderLabels(["启用", "序号", "起始压力", "结束压力", "操作"])
        self.gear_table.verticalHeader().setVisible(False)
        self.gear_table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.gear_table.verticalHeader().setDefaultSectionSize(42)
        self.gear_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked | QAbstractItemView.EditKeyPressed)
        self.gear_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.gear_table.setAlternatingRowColors(True)
        self.gear_table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.gear_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.gear_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.gear_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.gear_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.gear_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        self.gear_table.setColumnWidth(0, 60); self.gear_table.setColumnWidth(1, 60); self.gear_table.setColumnWidth(4, 80)
        self.gear_table.setMinimumHeight(240)
        self.gear_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: white; border: 1px solid {COLORS['border_light']};
                border-radius: 10px; gridline-color: #F1F5F9; font-size: 13px; outline: none;
            }}
            QTableWidget::item {{ padding: 6px 4px; text-align: center; }}
            QTableWidget::item:selected {{ background-color: #EFF6FF; color: {COLORS['text_primary']}; }}
            QHeaderView::section {{
                background: #F8FAFC; border: none; border-bottom: 2px solid {COLORS['accent_blue']};
                padding: 10px 4px; font-weight: 700; font-size: 12px; color: {COLORS['text_primary']};
            }}
            QHeaderView::section:first {{ border-top-left-radius: 10px; }}
            QHeaderView::section:last {{ border-top-right-radius: 10px; }}
        """)
        self._refresh_gear_table()
        outer.addWidget(self.gear_table, 1)
        
        # === 底部：产品编号 + 增加按钮 ===
        row_add = QHBoxLayout(); row_add.setSpacing(8)
        lbl_product = QLabel("产品编号：")
        lbl_product.setStyleSheet(f"color: {COLORS['text_primary']}; font-weight: 600; font-size: 13px;")
        self.edit_product_no = QLineEdit()
        self.edit_product_no.setPlaceholderText("请输入产品编号")
        self.edit_product_no.setAlignment(Qt.AlignCenter)
        self.edit_product_no.setFixedHeight(34)
        self.edit_product_no.setStyleSheet(f"""
            QLineEdit {{ background: white; border: 1px solid {COLORS['border_light']};
                        border-radius: 8px; padding: 0 10px; font-size: 13px; }}
            QLineEdit:focus {{ border: 1px solid {COLORS['accent_blue']}; }}
        """)
        row_add.addWidget(lbl_product)
        row_add.addWidget(self.edit_product_no, 1)
        self.btn_add_gear_row = QPushButton("+  增加"); self.btn_add_gear_row.setFixedSize(90, 34)
        self.btn_add_gear_row.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['accent_blue']}; color: white; border: none; border-radius: 8px; font-weight: 600; font-size: 13px; }}
            QPushButton:hover {{ background: {COLORS['accent_blue_dark']}; }}
        """)
        self.btn_add_gear_row.clicked.connect(self._on_add_from_empty)
        row_add.addWidget(self.btn_add_gear_row)
        outer.addLayout(row_add)
        
        return panel

    # --- 挡位表格操作 ---
    def _refresh_gear_table(self):
        self.gear_table.setRowCount(0)
        for gear in DEFAULT_GEARS:
            # 复制一份：表格内编辑只改副本，不污染模块级 DEFAULT_GEARS
            self._insert_gear_row(
                PressureGear(gear.label, gear.p_start, gear.p_end), checked=True
            )
    
    def _insert_gear_row(self, gear, checked=True):
        row = self.gear_table.rowCount()
        # setItem 会触发 itemChanged 被当成用户编辑，插入期间屏蔽信号
        self.gear_table.blockSignals(True)
        try:
            self.gear_table.insertRow(row)
            chk = QCheckBox(); chk.setChecked(checked)
            chk.stateChanged.connect(self._on_gear_changed); chk.setProperty("gear", gear)
            chk.setStyleSheet(f"""
                QCheckBox::indicator {{ width: 20px; height: 20px; border: 1.5px solid #CBD5E1; border-radius: 5px; background: white; }}
                QCheckBox::indicator:checked {{ background: {COLORS['accent_blue']}; border-color: {COLORS['accent_blue']}; }}
            """)
            self.gear_table.setCellWidget(row, 0, self._center_widget(chk))
            item_idx = QTableWidgetItem(str(row + 1)); item_idx.setTextAlignment(Qt.AlignCenter)
            item_idx.setForeground(QColor("#94A3B8")); item_idx.setFlags(item_idx.flags() & ~Qt.ItemIsEditable)
            # UserRole 必须先于 setItem 挂上，否则期间触发的刷新会漏掉本行
            item_idx.setData(Qt.UserRole, gear)
            self.gear_table.setItem(row, 1, item_idx)
            item_s = QTableWidgetItem(str(int(gear.p_start))); item_s.setTextAlignment(Qt.AlignCenter)
            item_s.setData(Qt.UserRole, gear); item_s.setData(Qt.UserRole + 1, 'start')
            self.gear_table.setItem(row, 2, item_s)
            item_e = QTableWidgetItem(str(int(gear.p_end))); item_e.setTextAlignment(Qt.AlignCenter)
            item_e.setData(Qt.UserRole, gear); item_e.setData(Qt.UserRole + 1, 'end')
            self.gear_table.setItem(row, 3, item_e)
        finally:
            self.gear_table.blockSignals(False)
        btn_del = QPushButton("删除")
        btn_del.setFixedHeight(22)
        btn_del.setMinimumWidth(44)
        btn_del.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: #94A3B8; border: 1px solid transparent; border-radius: 5px; font-size: 12px; font-weight: 600; padding: 0px 8px; }}
            QPushButton:hover {{ background: #FEF2F2; color: {COLORS['accent_red']}; border: 1px solid #FECACA; }}
        """)
        # 不能捕获插入时的行号：删过一行后所有后续行号都会移位，
        # 必须在点击时按按钮所属 cellWidget 反查当前行
        btn_del.clicked.connect(lambda _, b=btn_del: self._remove_gear_row_of(b))
        self.gear_table.setCellWidget(row, 4, self._center_widget(btn_del))
    
    @staticmethod
    def _center_widget(widget):
        c = QWidget(); l = QHBoxLayout(c); l.setContentsMargins(0,0,0,0); l.setAlignment(Qt.AlignCenter); l.addWidget(widget); return c
    
    def _on_table_edit(self, item):
        col = item.column()
        if col not in (2, 3):
            return
        gear = item.data(Qt.UserRole); which = item.data(Qt.UserRole + 1)
        if not gear or not which:
            return

        # setText 会重入触发 itemChanged，统一在写回时屏蔽信号
        def _restore(text):
            self.gear_table.blockSignals(True)
            item.setText(text)
            self.gear_table.blockSignals(False)

        try:
            val = max(0, min(400, int(round(float(item.text().strip())))))
        except ValueError:
            _restore(str(int(gear.p_start if which == 'start' else gear.p_end)))
            return

        # 起始压力必须大于结束压力：否则充气后永远等不到「向下穿越」，
        # 引擎会空等到放气超时（每挡最长 600s）
        if (which == 'start' and val <= gear.p_end) or (which == 'end' and val >= gear.p_start):
            _restore(str(int(gear.p_start if which == 'start' else gear.p_end)))
            self.test_status_bar.showMessage("⚠ 挡位无效：起始压力必须大于结束压力")
            return

        if which == 'start': gear.p_start = val
        else: gear.p_end = val
        # 标签跟随数值，否则结果表/报告里显示的还是旧区间
        gear.label = f"{int(gear.p_start)}→{int(gear.p_end)}"
        _restore(str(int(val)))
        # 让 _selected_gears 与图表参考线立即跟随本次编辑
        self._refresh_gear_list()
    
    def _remove_gear_row_of(self, btn):
        """按删除按钮反查它当前所在的行（行号随删除动态变化）"""
        container = btn.parentWidget()
        for r in range(self.gear_table.rowCount()):
            if self.gear_table.cellWidget(r, 4) is container:
                self._remove_gear_row(r)
                return

    def _remove_gear_row(self, row):
        self.gear_table.removeRow(row)
        for r in range(self.gear_table.rowCount()):
            it = self.gear_table.item(r, 1)
            if it: it.setText(str(r + 1))
        self._refresh_gear_list()
    
    def _on_add_from_empty(self):
        self._insert_gear_row(PressureGear("150→80", 150, 80), checked=True)
        self._on_gear_changed()

    # ----------------------------------------------------------
    def _open_settings_dialog(self):
        """打开参数设置弹框"""
        dlg = SettingsDialog(
            self.sdk, self.param_inflate_margin, self.param_tolerance,
            timed_enabled=self.param_timed_enabled,
            timed_start=self.param_timed_start,
            timed_duration=self.param_timed_duration,
            parent=self,
        )
        if dlg.exec():
            self.param_inflate_margin = dlg.result_margin
            self.param_tolerance = dlg.result_tolerance
            self.param_timed_enabled = dlg.result_timed_enabled
            self.param_timed_start = dlg.result_timed_start
            self.param_timed_duration = dlg.result_timed_duration
            if self.param_timed_enabled:
                # 定时压降与放气速率为互斥模式：启用定时后清空速率挡位
                self._clear_gear_selection()
                self.test_status_bar.showMessage(
                    "已切换为定时压降测试，放气速率挡位已取消"
                )
            elif hasattr(self, "plot_pressure"):
                self._update_node_lines()

    def _build_right_panel(self):
        """右侧：上实时波形 + 下结果表格"""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        
        # ============ 实时压力波形 ============
        grp_pressure = QGroupBox("实时压力波形")
        grp_pressure.setStyleSheet("""
            QGroupBox {
                border: none; background: transparent;
                font-size: 14px; font-weight: 700; color: #0F172A;
                margin-top: 16px; padding-top: 4px;
            }
            QGroupBox::title { background: transparent; border: none; subcontrol-origin: margin; left: 2px; top: 0px; padding: 0px 4px; }
        """)
        pressure_layout = QVBoxLayout(grp_pressure)
        pressure_layout.setContentsMargins(2, 10, 2, 2)
        self.plot_pressure = pg.PlotWidget(title=None)
        self.plot_pressure.setMinimumHeight(280)
        self.plot_pressure.setClipToView(True)
        pressure_layout.addWidget(self.plot_pressure)
        layout.addWidget(grp_pressure, 3)
        
        # ============ 测试结果表格 ============
        grp_result = QGroupBox("测试结果")
        grp_result.setStyleSheet("""
            QGroupBox {
                border: none; background: transparent;
                font-size: 14px; font-weight: 700; color: #0F172A;
                margin-top: 16px; padding-top: 4px;
            }
            QGroupBox::title { background: transparent; border: none; subcontrol-origin: margin; left: 2px; top: 0px; padding: 0px 4px; }
        """)
        result_layout = QVBoxLayout(grp_result)
        result_layout.setContentsMargins(2, 10, 2, 2)
        result_layout.setSpacing(6)
        
        # 表格
        self.tbl_results = CopyableTableWidget()
        self.tbl_results.setToolTip(
            "选中结果行可回看波形；启用 T/P 游标后，拖动任一 T 或 P 线，"
            "配对线会沿曲线自动跟随；按 Ctrl+C 或右键可复制选中行"
        )
        self.tbl_results.setColumnCount(6)
        self.tbl_results.setHorizontalHeaderLabels([
            "序号", "压力挡位", "放气速率 (mmHg/s)", "耗时 (s)", "实际压力区间", "状态"
        ])
        self.tbl_results.verticalHeader().setVisible(False)
        self.tbl_results.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.tbl_results.verticalHeader().setDefaultSectionSize(36)
        self.tbl_results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_results.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_results.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl_results.setContextMenuPolicy(Qt.ActionsContextMenu)
        copy_result_action = QAction("复制选中行", self.tbl_results)
        copy_result_action.triggered.connect(self.tbl_results.copy_selection_to_clipboard)
        self.tbl_results.addAction(copy_result_action)
        self.tbl_results.setAlternatingRowColors(True)
        self.tbl_results.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.tbl_results.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl_results.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_results.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.tbl_results.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.tbl_results.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.tbl_results.horizontalHeader().setSectionResizeMode(5, QHeaderView.Fixed)
        self.tbl_results.setColumnWidth(0, 60)
        self.tbl_results.setColumnWidth(2, 170)
        self.tbl_results.setColumnWidth(3, 100)
        self.tbl_results.setColumnWidth(5, 90)
        self.tbl_results.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLORS['bg_card']};
                border: 1px solid {COLORS['border_light']};
                border-radius: 10px;
                gridline-color: #EEF2F7;
                font-size: 13px;
                outline: none;
            }}
            QTableWidget::item {{
                padding: 10px 8px;
                text-align: center;
            }}
            QHeaderView::section {{
                background: #F8FAFC;
                border: none;
                border-bottom: 2px solid {COLORS['accent_blue']};
                padding: 10px 8px;
                font-weight: 700; font-size: 12px;
                color: {COLORS['text_primary']};
            }}
            QHeaderView::section:first {{ border-top-left-radius: 10px; }}
            QHeaderView::section:last {{ border-top-right-radius: 10px; }}
        """)
        result_layout.addWidget(self.tbl_results, 1)
        
        layout.addWidget(grp_result, 2)
        return panel

    # ----------------------------------------------------------
    # 图表初始化
    # ----------------------------------------------------------
    def _init_charts(self):
        """初始化 pyqtgraph 图表 - 现代科技风"""
        # 现代蓝紫渐变发光线
        pen_pressure = pg.mkPen(color=COLORS["accent_blue"], width=2.5, antialias=True)
        
        # 压力图 - 现代淡蓝网格 + 白背景
        self.plot_pressure.showGrid(x=True, y=True, alpha=0.25)
        self.plot_pressure.setLabel("left", "压力", units="mmHg", color=COLORS["text_secondary"], **{"font-size": "11pt"})
        self.plot_pressure.setLabel("bottom", "时间", units="s", color=COLORS["text_secondary"], **{"font-size": "11pt"})
        self.plot_pressure.setXRange(0, 10, padding=0)
        self.plot_pressure.setYRange(0, 320, padding=0)
        self.plot_pressure.setBackground("#FBFCFE")
        self.plot_pressure.getPlotItem().setMenuEnabled(False)
        self.plot_pressure.getAxis("left").setPen(color=COLORS["border_medium"])
        self.plot_pressure.getAxis("bottom").setPen(color=COLORS["border_medium"])

        # 压力曲线 + 半透明填充（单条曲线用 fillLevel，避免每帧重建填充对象）
        self.curve_pressure = pg.PlotDataItem(
            pen=pen_pressure,
            fillLevel=0,
            brush=pg.mkBrush(QColor(59, 130, 246, 55)),
        )
        self.curve_pressure.setClipToView(True)
        self.plot_pressure.addItem(self.curve_pressure)

        # 示波器游标：T1/T2 竖线可拖动，P1/P2 横线跟随曲线交点压力。
        # 未使用时四条线统一归位到 t=0 / p=0 并隐藏。
        self.cursor_t1 = pg.InfiniteLine(
            angle=90, movable=True,
            markers=[("o", 0.02, 14)],
            pen=pg.mkPen("#F59E0B", width=1.5),
            hoverPen=pg.mkPen("#D97706", width=3.0),
        )
        self.cursor_t2 = pg.InfiniteLine(
            angle=90, movable=True,
            markers=[("o", 0.02, 14)],
            pen=pg.mkPen("#10B981", width=1.5),
            hoverPen=pg.mkPen("#059669", width=3.0),
        )
        self.cursor_p1 = pg.InfiniteLine(
            angle=0, movable=True,
            markers=[("o", 0.02, 14)],
            pen=pg.mkPen("#F59E0B", width=1.2, style=Qt.DashLine),
            hoverPen=pg.mkPen("#D97706", width=2.5),
        )
        self.cursor_p2 = pg.InfiniteLine(
            angle=0, movable=True,
            markers=[("o", 0.02, 14)],
            pen=pg.mkPen("#10B981", width=1.2, style=Qt.DashLine),
            hoverPen=pg.mkPen("#059669", width=2.5),
        )
        for cursor in (
            self.cursor_t1, self.cursor_t2, self.cursor_p1, self.cursor_p2
        ):
            cursor.setZValue(20)
            cursor.setValue(0.0)
            cursor.hide()
            self.plot_pressure.addItem(cursor)

        self.cursor_readout = QLabel(self.plot_pressure)
        self.cursor_readout.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.cursor_readout.setTextFormat(Qt.PlainText)
        self.cursor_readout.setStyleSheet("""
            QLabel {
                background: rgba(255, 255, 255, 235);
                border: 1px solid #CBD5E1;
                border-radius: 7px;
                padding: 6px 9px;
                color: #0F172A;
                font-family: Consolas, "Courier New", monospace;
                font-size: 11px;
            }
        """)
        self.cursor_readout.hide()

        self.cursor_toggle = QCheckBox("T/P 游标", self.plot_pressure)
        self.cursor_toggle.setToolTip("启用后可拖动 T1/T2 或 P1/P2；成对游标自动跟随曲线")
        self.cursor_toggle.setStyleSheet("""
            QCheckBox {
                background: transparent;
                border: none;
                padding: 0;
                color: #334155;
                font-size: 11px;
            }
        """)
        self.cursor_toggle.setChecked(False)
        self.cursor_toggle.toggled.connect(self._on_cursor_toggle)
        self.cursor_toggle.adjustSize()
        self.cursor_toggle.move(62, 8)

        for time_line, pressure_line in (
            (self.cursor_t1, self.cursor_p1),
            (self.cursor_t2, self.cursor_p2),
        ):
            time_line.sigPositionChanged.connect(
                lambda *_args, t=time_line, p=pressure_line:
                    self._on_cursor_pair_moved(t, p, t)
            )
            pressure_line.sigPositionChanged.connect(
                lambda *_args, t=time_line, p=pressure_line:
                    self._on_cursor_pair_moved(t, p, p)
            )
            time_line.sigPositionChangeFinished.connect(
                lambda *_args, t=time_line, p=pressure_line:
                    self._on_cursor_pair_finished(t, p)
            )
            pressure_line.sigPositionChangeFinished.connect(
                lambda *_args, t=time_line, p=pressure_line:
                    self._on_cursor_pair_finished(t, p)
            )

        # 关键节点标线（淡色现代感）——按当前挡位表动态生成
        self.node_lines = []

    def _update_node_lines(self):
        """参考线跟随挡位表：新增/编辑/删除挡位后立即重画"""
        for line in self.node_lines:
            self.plot_pressure.removeItem(line)
        self.node_lines = []
        if self.param_timed_enabled:
            levels = [float(self.param_timed_start)]
        else:
            levels = sorted(
                {p for g in self._selected_gears for p in (g.p_start, g.p_end)},
                reverse=True,
            )
        for p in levels:
            line = pg.InfiniteLine(pos=p, angle=0,
                                  pen=pg.mkPen(color="#CBD5E1", style=Qt.DotLine, width=1))
            self.plot_pressure.addItem(line)
            self.node_lines.append(line)

    # ----------------------------------------------------------
    # 样式应用
    # ----------------------------------------------------------
    def _apply_style(self):
        self.setStyleSheet(MODERN_QSS)

    # ----------------------------------------------------------
    # 信号连接
    # ----------------------------------------------------------
    def _connect_signals(self):
        # 按钮
        self.btn_connect.clicked.connect(self._on_connect)
        self.btn_start.clicked.connect(self._on_start_test)
        self.btn_stop.clicked.connect(self._on_stop_test)
        self.btn_report.clicked.connect(self._on_generate_report)
        self.btn_open_report.clicked.connect(self._on_open_report_dir)
        self.btn_clear_results.clicked.connect(self._clear_results)
        
        # 挡位表格编辑
        self.gear_table.itemChanged.connect(self._on_table_edit)
        # 结果表选中行 -> 回看该挡位波形
        self.tbl_results.itemSelectionChanged.connect(self._on_result_selection)
        
        # 线程安全信号
        self.sig_pressure_batch.connect(self._handle_pressure_batch)
        self.sig_gear_start.connect(self._handle_gear_start)
        self.sig_gear_complete.connect(self._handle_gear_complete)
        self.sig_test_complete.connect(self._handle_test_complete)
        self.sig_status.connect(self._handle_status)
        self.sig_device_connected.connect(self._handle_device_connected)
        self.sig_connect_finished.connect(self._handle_connect_finished)
        
        # Engine 回调 -> 信号
        for controller in (self.engine, self.timed_test):
            controller.on_pressure_batch = lambda b: self.sig_pressure_batch.emit(b)
            controller.on_gear_start = lambda t: self.sig_gear_start.emit(t)
            controller.on_gear_complete = lambda r: self.sig_gear_complete.emit(r)
            controller.on_test_complete = lambda r: self.sig_test_complete.emit(r)
            controller.on_status = lambda s: self.sig_status.emit(s)

    # ----------------------------------------------------------
    # 定时器刷新
    # ----------------------------------------------------------
    def _toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # ----------------------------------------------------------
    # 设备连接
    # ----------------------------------------------------------
    def _is_test_busy(self) -> bool:
        return self.engine.is_busy or self.timed_test.is_busy

    def _on_connect(self):
        if self.sdk.is_connected():
            if self._is_test_busy():
                QMessageBox.information(self, "测试进行中", "测试尚未结束，无法断开设备")
                return
            self.sdk.disconnect()
            self._update_device_status(False)
            return

        if self._connecting:
            self.test_status_bar.showMessage("正在连接 BPA700，请稍候...")
            return
        self._start_connect(silent=False)

    def _auto_connect(self):
        """启动时自动扫描并连接 BPA700（静默，失败不打扰用户）"""
        if self._closing or self.sdk.is_connected() or self._connecting:
            return
        self._start_connect(silent=True)

    def _start_connect(self, silent: bool):
        """连接流程唯一入口，避免自动连接与手动连接同时 BPAInit。"""
        if self._closing:
            return
        self._connecting = True
        self.btn_connect.setEnabled(False)
        if silent:
            self.test_status_bar.showMessage("🔍 自动扫描 BPA700 ...")
        else:
            self.test_status_bar.showMessage("正在连接 BPA700 ...")
            self.repaint()

        def do_connect():
            try:
                ok = self.sdk.connect(port=-1, timeout_ms=8000)
                if self._closing:
                    self.sdk.disconnect(wait=True, timeout=0.5)
                    return
                if not ok:
                    self.sig_status.emit(
                        "⚠ 未检测到 BPA700，请检查设备后点击 [连接设备]"
                        if silent else "连接超时"
                    )
                    return

                # 压力单位固定 mmHg：设备会记住上次的单位设置，必须每次强制
                self.sdk.set_pressure_unit(BPAPressureUnit.MmHg)
                unit = self.sdk.get_pressure_unit()
                if unit != BPAPressureUnit.MmHg:
                    self.sdk.disconnect()
                    self.sig_status.emit(
                        f"⚠ 压力单位切换失败（当前 {unit.name}），已断开"
                    )
                    return
                if self._closing:
                    self.sdk.disconnect(wait=True, timeout=0.5)
                    return

                # 读取设备信息（Qt 控件只能由 GUI 线程碰，统一走信号）
                info = {
                    "model": self.sdk.get_device_info(),
                    "hw": self.sdk.get_hw_info(),
                    "sn": self.sdk.get_serial_number(),
                    "sample_rate": self.sdk.get_sample_rate(),
                    "unit": unit,
                    "mode_500ml": self.sdk.get_500ml_mode(),
                }
                self.sig_device_connected.emit(info)
                self.sig_status.emit(f"✓ BPA700 连接成功 | SN: {info['sn']}")
            except Exception as e:
                if not self._closing:
                    self.sig_status.emit(f"⚠ 连接失败: {e}")
            finally:
                if not self._closing:
                    self.sig_connect_finished.emit()

        self._connect_thread = threading.Thread(target=do_connect, daemon=True)
        self._connect_thread.start()

    def _handle_connect_finished(self):
        self._connecting = False
        if not self.sdk.is_connected():
            self._update_device_status(False)
        self.btn_connect.setEnabled(not self._is_test_busy())

    def _handle_device_connected(self, info: dict):
        """GUI 线程接收连接结果（后台线程不允许直接操作 Qt 控件）"""
        # 离开页面/连接已取消时，丢弃迟到的连接成功通知，避免隐藏页面误显示已连接
        if self._closing or not self.sdk.is_connected():
            return
        self._device_info = info
        self._update_device_status(True)

    def _update_device_status(self, connected: bool):
        if connected:
            self.lbl_conn_status.setText("已连接")
            self.lbl_conn_status.setStyleSheet("font-weight: 600; color: #10B981;")
            self.lbl_status_dot.setStyleSheet(f"color: {COLORS['online_green']}; font-size: 15px; font-weight: bold;")
            self.btn_connect.setText("断开设备")
            
            info = getattr(self, "_device_info", None)
            if info:
                m = info["model"]
                if m:
                    pn = m.ProductName.decode(errors="ignore") if m.ProductName else "??"
                    self.lbl_device_name.setText(f"设备: W{pn}{m.GenerationNumber}{m.ModelNumber:02X}")
        else:
            self.lbl_conn_status.setText("未连接")
            self.lbl_conn_status.setStyleSheet("font-weight: 600; color: #EF4444;")
            self.lbl_status_dot.setStyleSheet(f"color: {COLORS['offline_red']}; font-size: 15px; font-weight: bold;")
            self.btn_connect.setText("连接设备")
            self.lbl_device_name.setText("设备: —")

    # ----------------------------------------------------------
    # 挡位管理（从表格读数据）
    # ----------------------------------------------------------
    def _on_gear_changed(self):
        self._refresh_gear_list()
        # 勾选任一挡位即代表放气速率测试，自动退出定时压降模式
        if self._selected_gears and self.param_timed_enabled:
            self.param_timed_enabled = False
            self._update_node_lines()
            self.test_status_bar.showMessage(
                "已切换为放气速率测试，定时压降测试已取消"
            )

    def _set_gear_checks(self, checked: bool):
        for row in range(self.gear_table.rowCount()):
            container = self.gear_table.cellWidget(row, 0)
            chk = container.findChild(QCheckBox) if container else None
            if chk:
                chk.blockSignals(True)
                chk.setChecked(checked)
                chk.blockSignals(False)
        self._refresh_gear_list()

    def _clear_gear_selection(self):
        self._set_gear_checks(False)

    def _refresh_gear_list(self):
        """从 gear_table 读取启用的挡位"""
        result = []
        for row in range(self.gear_table.rowCount()):
            chk_container = self.gear_table.cellWidget(row, 0)
            # cellWidget 返回的是 QWidget(container)，里面有一个 QCheckBox
            container = chk_container
            chk = container.findChild(QCheckBox) if container else None
            if chk and chk.isChecked():
                item = self.gear_table.item(row, 1)
                gear = item.data(Qt.UserRole) if item else None
                if gear:
                    result.append(gear)
        self._selected_gears = result
        # 图表上的压力参考线跟随当前挡位集合
        if hasattr(self, "plot_pressure"):
            self._update_node_lines()

    def _set_result_headers(self, timed: bool):
        """结果卡片两种模式复用同一套列，仅替换语义不同的表头。"""
        self.tbl_results.setHorizontalHeaderLabels([
            "序号",
            "测试项" if timed else "压力挡位",
            "放气速率 (mmHg/s)",
            "耗时 (s)",
            "计时结束实际压力" if timed else "实际压力区间",
            "状态",
        ])

    @staticmethod
    def _timed_rate_value(result: GearResult) -> float:
        hold = result.hold_time if result.hold_time > 0 else result.duration
        if hold <= 0:
            return 0.0
        return abs(result.p_start_actual - result.p_end_actual) / hold

    # ----------------------------------------------------------
    # 测试控制
    # ----------------------------------------------------------
    def _on_start_test(self):
        if self._connecting:
            QMessageBox.information(self, "正在连接", "设备正在连接，请稍候")
            return

        if not self.sdk.is_connected():
            QMessageBox.warning(self, "未连接", "请先连接 BPA700 设备")
            return
        
        timed_mode = bool(self.param_timed_enabled)
        if not timed_mode and not self._selected_gears:
            QMessageBox.warning(self, "无挡位", "请至少选择一个测试挡位")
            return
        
        if self._is_test_busy():
            self.test_status_bar.showMessage("上一轮测试仍在收尾，请稍候...")
            return
        
        # 清空上一轮界面和报告，避免测试期间导出旧数据
        self._gear_t0 = 0.0
        self._clear_chart()
        self._set_result_headers(timed_mode)
        self.tbl_results.setRowCount(0)
        self._result_rows.clear()
        self._last_report = None
        
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_connect.setEnabled(False)
        self.btn_open_settings.setEnabled(False)
        self.btn_report.setEnabled(False)
        self.btn_clear_results.setEnabled(False)

        if timed_mode:
            ok = self.timed_test.start_test(
                start_pressure=float(self.param_timed_start),
                duration=float(self.param_timed_duration),
                inflate_margin=float(self.param_inflate_margin),
                tolerance=float(self.param_tolerance),
            )
        else:
            # 传副本：测试运行期间用户再编辑挡位表，不会影响正在执行的引擎
            gears_snapshot = [
                PressureGear(g.label, g.p_start, g.p_end) for g in self._selected_gears
            ]
            ok = self.engine.start_test(
                gears=gears_snapshot,
                tolerance=float(self.param_tolerance),
                inflate_margin=float(self.param_inflate_margin),
            )
        if not ok:
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.btn_connect.setEnabled(True)
            self.btn_open_settings.setEnabled(True)
            self.btn_report.setEnabled(True)
            self.btn_clear_results.setEnabled(True)
            QMessageBox.critical(self, "启动失败", "测试引擎启动失败")

    def _on_stop_test(self):
        if self.timed_test.is_busy:
            self.timed_test.stop_test()
        else:
            self.engine.stop_test()
        # 开始/连接按钮不在这里恢复：引擎线程还要收尾（放气/停采样），
        # 统一由 _handle_test_complete 在线程真正结束后恢复，避免并发启动
        self.btn_stop.setEnabled(False)
        self.test_status_bar.showMessage("正在停止...")

    # ----------------------------------------------------------
    # 线程安全槽函数
    # ----------------------------------------------------------
    def _handle_gear_start(self, t0: float):
        """新挡位开始：横轴从 0 重新计时，清空上一挡波形"""
        self._gear_t0 = t0
        self._clear_chart()

    def _handle_pressure_batch(self, batch):
        """实时压力数据（约 30Hz 批量到达）——只入缓存，不直接绘制"""
        if not batch:
            return
        m = len(batch)
        if self._buf_n + m > self._buf_capacity:
            self._compact_buffer()
        room = self._buf_capacity - self._buf_n
        m = min(m, room)
        if m <= 0:
            return
        arr = np.asarray(batch[:m], dtype=np.float32)
        # 换算成「当前挡位」的相对时间
        arr[:, 0] -= self._gear_t0
        if arr[0, 0] < 0 or arr[-1, 0] < 0:
            arr = arr[arr[:, 0] >= 0]
        m = len(arr)
        if m <= 0:
            return
        self._buf_t[self._buf_n:self._buf_n + m] = arr[:, 0]
        self._buf_p[self._buf_n:self._buf_n + m] = arr[:, 1]
        self._buf_n += m
        peak = float(arr[:, 1].max())
        if peak > self._buf_peak:
            self._buf_peak = peak

    def _compact_buffer(self):
        """缓存写满时隔点抽稀，保留历史趋势（横轴随时间压缩）"""
        n = self._buf_n
        if n < 2:
            return
        half = n // 2
        self._buf_t[:half] = self._buf_t[:n:2][:half].copy()
        self._buf_p[:half] = self._buf_p[:n:2][:half].copy()
        self._buf_n = half

    def _render_plot(self):
        """按帧刷新波形：数据变化才重绘曲线，坐标每帧连续缓动，避免跳变卡顿"""
        n = self._buf_n
        if n < 2:
            return
        # 窗口最小化/隐藏时不绘制，恢复显示后自动补画（挂机时省 CPU）
        if self.isMinimized() or not self.isVisible():
            return

        # 曲线重绘限频 ~30Hz：setData（抽稀+填充+抗锯齿）是帧内最大开销，
        # 压力曲线变化慢，30Hz 与 60Hz 肉眼无差；坐标缓动仍每帧跑，保持顺滑
        now = time.perf_counter()
        data_changed = n != self._last_rendered_n
        if data_changed and now - self._last_curve_draw >= 0.033:
            self._last_rendered_n = n
            self._last_curve_draw = now
            # 按控件像素宽度决定绘制点数：每像素 2 点已超肉眼可分辩极限，
            # 比固定 3000 点省栅格化开销；步长取 2 的幂避免抽稀比例频繁跳变
            max_pts = self.plot_pressure.width() * 2
            if max_pts < 600:
                max_pts = 600
            elif max_pts > 3000:
                max_pts = 3000
            step = 1
            while n // step > max_pts:
                step *= 2
            if step > 1:
                t = self._buf_t[:n:step]
                p = self._buf_p[:n:step]
                if (n - 1) % step:
                    t = np.append(t, self._buf_t[n - 1])
                    p = np.append(p, self._buf_p[n - 1])
            else:
                t = self._buf_t[:n]
                p = self._buf_p[:n]
            self.curve_pressure.setData(t, p, skipFiniteCheck=True)

        # 横坐标：随时间压缩展示全历史；每帧向目标值缓动，视觉上连续平滑
        x_target = max(10.0, float(self._buf_t[n - 1]) * 1.05)
        if x_target > self._x_cur:
            self._x_cur += (x_target - self._x_cur) * 0.15
            if x_target - self._x_cur < 0.005:
                self._x_cur = x_target
            if abs(self._x_cur - self._applied_x) > 1e-6:
                self.plot_pressure.setXRange(0, self._x_cur, padding=0)
                self._applied_x = self._x_cur

        # 纵坐标：按峰值自适应，只放大不缩小，同样缓动
        y_target = max(320.0, self._buf_peak + 20.0)
        if y_target > self._y_cur:
            self._y_cur += (y_target - self._y_cur) * 0.2
            if y_target - self._y_cur < 0.5:
                self._y_cur = y_target
            if abs(self._y_cur - self._applied_y) > 1e-6:
                self.plot_pressure.setYRange(0, self._y_cur, padding=0)
                self._applied_y = self._y_cur

    def _handle_gear_complete(self, result: GearResult):
        """单个挡位完成"""
        row = self.tbl_results.rowCount()
        self.tbl_results.insertRow(row)
        self._result_rows.append(result)
        self._set_result_row(row, result)
        self.tbl_results.scrollToBottom()
        # 实时显示刚完成挡位的存档波形和游标；下一挡开始时会自动清空
        self._show_result_waveform(row)

    def _set_result_row(self, row: int, result: GearResult):
        """把单个挡位结果写入结果表（数值单元格不带单位）。"""
        if result.mode == "timed":
            status_text = "✓ 完成" if result.passed else f"✗ {result.note or '失败'}"
            hold = result.hold_time if result.hold_time > 0 else result.duration
            rate = self._timed_rate_value(result)
            actual_text = f"{result.p_end_actual:.2f}"
        else:
            status_text = "✓ 通过" if result.passed else f"✗ {result.note or '失败'}"
            hold = result.duration
            rate = result.rate
            actual_text = (
                f"{result.p_start_actual:.2f} → {result.p_end_actual:.2f}"
            )

        items = [
            QTableWidgetItem(str(row + 1)),
            QTableWidgetItem(result.gear.label),
            QTableWidgetItem(f"{rate:.2f}" if result.passed else "—"),
            QTableWidgetItem(f"{hold:.2f}" if hold > 0 else "—"),
            QTableWidgetItem(actual_text if result.passed else "—"),
            QTableWidgetItem(status_text),
        ]
        for i, item in enumerate(items):
            item.setTextAlignment(Qt.AlignCenter)
            if i == 5:
                item.setForeground(
                    QColor(COLORS["accent_green"]) if result.passed
                    else QColor(COLORS["accent_red"])
                )
            self.tbl_results.setItem(row, i, item)

    def _refresh_result_row(self, result: GearResult):
        for i, r in enumerate(self._result_rows):
            if r is result:
                self._set_result_row(i, result)
                return

    @staticmethod
    def _interpolate_in(t_arr, p_arr, target_t: float):
        """线性插值得到波形在目标时刻的交点 (t, p)。"""
        if len(t_arr) == 0:
            return None
        sample_t = min(max(float(target_t), float(t_arr[0])), float(t_arr[-1]))
        sample_p = float(np.interp(sample_t, t_arr, p_arr))
        return sample_t, sample_p

    def _set_cursor_wave(self, t_arr, p_arr):
        self._cursor_wave_t = t_arr
        self._cursor_wave_p = p_arr
        if len(t_arr):
            bounds = (float(t_arr[0]), float(t_arr[-1]))
            self.cursor_t1.setBounds(bounds)
            self.cursor_t2.setBounds(bounds)

    def _cursor_sample_at(self, target_t: float):
        if self._cursor_wave_t is None or self._cursor_wave_p is None:
            return None
        return self._interpolate_in(
            self._cursor_wave_t, self._cursor_wave_p, target_t
        )

    def _set_cursors_movable(self, movable: bool):
        self.cursor_t1.setMovable(movable)
        self.cursor_t2.setMovable(movable)
        self.cursor_p1.setMovable(movable)
        self.cursor_p2.setMovable(movable)

    def _park_cursors(self):
        """未使用游标时，四条线全部停在 t=0 / p=0。"""
        self._setting_cursors = True
        try:
            for cursor in (
                self.cursor_t1, self.cursor_t2,
                self.cursor_p1, self.cursor_p2,
            ):
                cursor.setValue(0.0)
        finally:
            self._setting_cursors = False

    def _hide_cursor_lines(self):
        self._park_cursors()
        for cursor in (
            self.cursor_t1, self.cursor_t2,
            self.cursor_p1, self.cursor_p2,
        ):
            cursor.hide()
        self.cursor_readout.hide()

    def _hide_cursors(self):
        self._cursor_enabled = False
        if hasattr(self, "cursor_toggle"):
            self.cursor_toggle.blockSignals(True)
            self.cursor_toggle.setChecked(False)
            self.cursor_toggle.blockSignals(False)
        self._hide_cursor_lines()
        self._cursor_wave_t = None
        self._cursor_wave_p = None
        self._active_result = None

    def _on_cursor_toggle(self, enabled: bool):
        self._cursor_enabled = bool(enabled)
        if not self._cursor_enabled:
            self._set_cursors_movable(False)
            self._hide_cursor_lines()
            return
        if self._cursor_wave_t is None or self._active_result is None:
            self._set_cursors_movable(False)
            return
        self._set_cursors_movable(not self._is_test_busy())
        self._show_cursor_defaults(self._active_result)

    def _place_cursors(self, t1: float, t2: float, p1: float, p2: float):
        self._setting_cursors = True
        try:
            self.cursor_t1.setValue(t1)
            self.cursor_t2.setValue(t2)
            self.cursor_p1.setValue(p1)
            self.cursor_p2.setValue(p2)
        finally:
            self._setting_cursors = False

    def _update_cursor_readout(self, s1, s2):
        if not s1 or not s2:
            self.cursor_readout.hide()
            return
        t1, p1 = s1
        t2, p2 = s2
        dt = abs(t2 - t1)
        dp = p1 - p2
        self.cursor_readout.setText(
            f"T1 {t1:7.2f} s    P1 {p1:7.2f} mmHg\n"
            f"T2 {t2:7.2f} s    P2 {p2:7.2f} mmHg\n"
            f"Δt {dt:7.2f} s    ΔP {dp:7.2f} mmHg"
        )
        self.cursor_readout.adjustSize()
        self._position_cursor_readout()
        self.cursor_readout.show()
        self.cursor_readout.raise_()

    def _position_cursor_readout(self):
        if hasattr(self, "cursor_toggle"):
            self.cursor_toggle.adjustSize()
            self.cursor_toggle.move(62, 8)
        if hasattr(self, "cursor_readout"):
            self.cursor_readout.adjustSize()
            x = max(10, self.plot_pressure.width() - self.cursor_readout.width() - 18)
            self.cursor_readout.move(x, 8)

    def _show_cursor_defaults(self, result: GearResult):
        """启用后显示已保存游标，或在波形两侧放置初始游标。"""
        if result.cursor is not None:
            t1, t2 = result.cursor.t1, result.cursor.t2
        else:
            if self._cursor_wave_t is None or len(self._cursor_wave_t) < 2:
                self._hide_cursor_lines()
                return
            wave_start = float(self._cursor_wave_t[0])
            wave_end = float(self._cursor_wave_t[-1])
            if wave_end <= wave_start:
                self._hide_cursor_lines()
                return
            inset = (wave_end - wave_start) * 0.02
            t1 = wave_start + inset
            t2 = wave_end - inset
        s1 = self._cursor_sample_at(t1)
        s2 = self._cursor_sample_at(t2)
        if not s1 or not s2:
            return
        self._place_cursors(s1[0], s2[0], s1[1], s2[1])
        for cursor in (
            self.cursor_t1, self.cursor_t2,
            self.cursor_p1, self.cursor_p2,
        ):
            cursor.show()
        self._update_cursor_readout(s1, s2)

    def _show_result_waveform(self, row: int):
        """从结果表选中行回看该挡位存档波形。"""
        if not (0 <= row < len(self._result_rows)):
            return
        result = self._result_rows[row]
        wf = result.waveform
        if wf is None or len(wf) < 2:
            self._hide_cursors()
            return

        t_arr = wf[:, 0]
        p_arr = wf[:, 1]
        # 回看时停掉实时缓存绘制，避免渲染定时器覆盖存档曲线
        self._buf_n = 0
        self._last_rendered_n = -1
        self._last_curve_draw = 0.0
        self.curve_pressure.setData(t_arr, p_arr, skipFiniteCheck=True)

        t_max = max(float(t_arr[-1]), 0.1)
        p_peak = max(float(p_arr.max()), float(result.gear.p_start))
        y_max = max(10.0, p_peak * 1.12, float(result.gear.p_start) + 10.0)
        self._x_cur = t_max
        self._y_cur = y_max
        self._applied_x = t_max
        self._applied_y = y_max
        self.plot_pressure.setXRange(0, t_max, padding=0)
        self.plot_pressure.setYRange(0, y_max, padding=0)

        self._active_result = result
        self._set_cursor_wave(t_arr, p_arr)
        self._set_cursors_movable(self._cursor_enabled and not self._is_test_busy())
        if self._cursor_enabled:
            self._show_cursor_defaults(result)
        else:
            self._hide_cursor_lines()

    def _on_result_selection(self):
        if self._is_test_busy():
            return
        rows = sorted({index.row() for index in self.tbl_results.selectedIndexes()})
        if not rows:
            return
        row = self.tbl_results.currentRow()
        if row not in rows:
            row = rows[0]
        self._show_result_waveform(row)

    def _cursor_time_at_pressure(self, target_p: float, near_t: float):
        t_arr = self._cursor_wave_t
        p_arr = self._cursor_wave_p
        if t_arr is None or p_arr is None or len(t_arr) == 0:
            return None

        target_p = float(target_p)
        near_t = float(near_t)
        candidates = []
        for index in range(len(t_arr) - 1):
            t0, t1 = float(t_arr[index]), float(t_arr[index + 1])
            p0, p1 = float(p_arr[index]), float(p_arr[index + 1])
            if p0 == p1:
                if target_p == p0:
                    crossing_t = min(max(near_t, t0), t1)
                    candidates.append((abs(crossing_t - near_t), crossing_t, p0))
                continue
            if min(p0, p1) <= target_p <= max(p0, p1):
                fraction = (target_p - p0) / (p1 - p0)
                crossing_t = t0 + (t1 - t0) * fraction
                candidates.append((abs(crossing_t - near_t), crossing_t, target_p))

        if candidates:
            _, crossing_t, crossing_p = min(candidates, key=lambda item: item[0])
            return crossing_t, crossing_p

        nearest_index = int(np.argmin(np.abs(p_arr - target_p)))
        return float(t_arr[nearest_index]), float(p_arr[nearest_index])

    def _on_cursor_pair_moved(self, time_line, pressure_line, moved_line):
        if self._setting_cursors or self._cursor_wave_t is None:
            return

        if moved_line is time_line:
            sample = self._cursor_sample_at(time_line.value())
        else:
            sample = self._cursor_time_at_pressure(
                pressure_line.value(), time_line.value()
            )
        if not sample:
            return

        self._setting_cursors = True
        try:
            time_line.setValue(sample[0])
            pressure_line.setValue(sample[1])
        finally:
            self._setting_cursors = False

        self._update_cursor_readout(
            (self.cursor_t1.value(), self.cursor_p1.value()),
            (self.cursor_t2.value(), self.cursor_p2.value()),
        )

    def _on_cursor_pair_finished(self, *_):
        if (
            self._setting_cursors or not self._cursor_enabled
            or self._cursor_wave_t is None
            or self._active_result is None or self._is_test_busy()
        ):
            return

        s1 = (float(self.cursor_t1.value()), float(self.cursor_p1.value()))
        s2 = (float(self.cursor_t2.value()), float(self.cursor_p2.value()))
        result = self._active_result
        result.cursor = CursorReading(t1=s1[0], p1=s1[1], t2=s2[0], p2=s2[1])

        if result.mode == "rate":
            start_sample, end_sample = sorted((s1, s2), key=lambda sample: sample[0])
            dt = end_sample[0] - start_sample[0]
            if dt > 0:
                result.t_start = result.waveform_t0 + start_sample[0]
                result.t_end = result.waveform_t0 + end_sample[0]
                result.p_start_actual = start_sample[1]
                result.p_end_actual = end_sample[1]
                result.duration = dt
                result.rate = abs(start_sample[1] - end_sample[1]) / dt
                self._refresh_result_row(result)

    def _handle_test_complete(self, report: TestReport):
        """测试全部完成"""
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_connect.setEnabled(True)
        self.btn_open_settings.setEnabled(True)
        self.btn_report.setEnabled(True)
        self.btn_clear_results.setEnabled(True)
        
        self._last_report = report

        if self._active_result is not None:
            for i, r in enumerate(self._result_rows):
                if r is self._active_result:
                    self._show_result_waveform(i)
                    break
        self._set_cursors_movable(self._cursor_enabled)
        
        if report.success:
            if report.mode == "timed":
                if report.gears:
                    g0 = report.gears[0]
                    msg = (
                        f"✓ 定时测试完成！{g0.hold_time:.0f}s 后压力 "
                        f"{g0.p_end_actual:.2f} mmHg，速率 "
                        f"{self._timed_rate_value(g0):.2f} mmHg/s"
                    )
                else:
                    msg = "✓ 定时测试完成"
            else:
                msg = f"✓ 测试完成！共 {len(report.gears)} 个挡位"
            self.test_status_bar.showMessage(f"{msg}  |  总耗时 {report.total_duration:.1f}s")
        else:
            self.test_status_bar.showMessage(
                f"✗ {report.error_msg or '测试失败'}"
            )

    def _handle_status(self, msg: str):
        self.test_status_bar.showMessage(msg)

    # ----------------------------------------------------------
    # 图表/数据管理
    # ----------------------------------------------------------
    def _clear_chart(self):
        self._buf_n = 0
        self._buf_peak = 0.0
        self._last_rendered_n = -1
        self._last_curve_draw = 0.0
        self._x_cur = 10.0
        self._y_cur = 320.0
        self._applied_x = 10.0
        self._applied_y = 320.0
        self.curve_pressure.setData([], [], skipFiniteCheck=True)
        self.plot_pressure.setXRange(0, 10, padding=0)
        self.plot_pressure.setYRange(0, 320, padding=0)
        self._hide_cursors()

    def _clear_results(self):
        if self._is_test_busy():
            self.test_status_bar.showMessage("测试进行中，暂不能清空数据")
            return
        self.tbl_results.setRowCount(0)
        self._result_rows.clear()
        self._last_report = None
        self._set_result_headers(bool(self.param_timed_enabled))
        self._clear_chart()

    # ----------------------------------------------------------
    # 导出
    # ----------------------------------------------------------
    def _get_product_no(self) -> str:
        edit = getattr(self, "edit_product_no", None)
        return edit.text().strip() if edit is not None else ""

    @staticmethod
    def _report_dir() -> str:
        """报告目录：文档/BPA700测试报告/慢气阀测试/<日期>（自动创建）。"""
        return report_paths.dir_for("deflation")

    def _on_open_report_dir(self):
        folder = self._report_dir()
        try:
            os.startfile(folder)
        except Exception as e:
            QMessageBox.warning(self, "无法打开报告目录", f"{folder}\n{e}")

    @staticmethod
    def _reveal_in_explorer(path: str):
        """打开文件所在目录并选中该文件"""
        import subprocess
        try:
            subprocess.run(["explorer", f"/select,{os.path.normpath(path)}"])
        except Exception:
            try:
                os.startfile(os.path.dirname(os.path.abspath(path)))
            except Exception:
                pass

    def _on_generate_report(self):
        if self._is_test_busy():
            QMessageBox.information(self, "测试进行中", "请等待本轮测试结束后再生成报告")
            return
        if not self._last_report:
            QMessageBox.information(self, "无数据", "请先完成一次测试")
            return
        if not self._last_report.gears:
            QMessageBox.information(self, "无数据", "本轮没有执行任何挡位")
            return

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        mode_name = (
            "慢气阀定时压降测试" if self._last_report.mode == "timed"
            else "慢气阀放气速率测试"
        )
        product_no = self._get_product_no()
        file_name = (
            f"{product_no}_{mode_name}_{ts}.pdf" if product_no
            else f"{mode_name}_{ts}.pdf"
        )
        path = os.path.join(self._report_dir(), file_name)

        try:
            self._generate_pdf_report(path)
        except Exception as e:
            QMessageBox.critical(self, "生成报告失败", str(e))
            return

        self.test_status_bar.showMessage(f"✓ PDF 报告已保存: {path}")
        self._reveal_in_explorer(path)

    def _build_report_html(self) -> str:
        """拼装测试报告 HTML（HTML / PDF 共用）"""
        r = self._last_report
        is_timed = r.mode == "timed"
        report_title = (
            "BPA700 慢气阀定时压降测试报告" if is_timed
            else "BPA700 慢气阀放气速率测试报告"
        )
        test_time = datetime.fromtimestamp(r.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 表格行
        rows_html = ""
        for i, g in enumerate(r.gears):
            status_color = "#34C759" if g.passed else "#FF3B30"
            if is_timed:
                status_text = "完成" if g.passed else f"未完成: {escape(g.note or '未知原因')}"
                rate_text = f"{self._timed_rate_value(g):.2f}" if g.passed else "—"
                hold_text = f"{g.hold_time:.0f}" if g.passed else "—"
                end_text = f"{g.p_end_actual:.2f}" if g.passed else "—"
                rows_html += f"""
            <tr>
                <td>{i+1}</td>
                <td>{escape(g.gear.label)}</td>
                <td class="rate">{rate_text}</td>
                <td>{hold_text}</td>
                <td>{end_text}</td>
                <td style="color:{status_color}">{status_text}</td>
            </tr>"""
            else:
                status_text = "通过" if g.passed else f"失败: {escape(g.note or '未知原因')}"
                rate_text = f"{g.rate:.2f}" if g.passed else "—"
                dur_text = f"{g.duration:.2f}" if g.passed else "—"
                actual_text = (
                    f"{g.p_start_actual:.2f} → {g.p_end_actual:.2f}"
                    if g.passed else "—"
                )
                rows_html += f"""
            <tr>
                <td>{i+1}</td>
                <td>{g.gear.p_start:.0f} → {g.gear.p_end:.0f}</td>
                <td class="rate">{rate_text}</td>
                <td>{dur_text}</td>
                <td>{actual_text}</td>
                <td style="color:{status_color}">{status_text}</td>
            </tr>"""

        # 每个挡位单独一张波形图（记录在报告里）
        wf_html = ""
        for i, g in enumerate(r.gears):
            if not g.passed:
                meta = "未完成"
            elif is_timed:
                meta = (
                    f"计时 {g.hold_time:.0f} s · 结束压力 "
                    f"{g.p_end_actual:.2f} mmHg · 速率 "
                    f"{self._timed_rate_value(g):.2f} mmHg/s"
                )
            else:
                meta = f"速率 {g.rate:.2f} mmHg/s · Δt {g.duration:.2f} s"
            cursor_html = ""
            if g.cursor is not None:
                c = g.cursor
                cursor_items = (
                    ("T1 / P1", f"{c.t1:.2f} s / {c.p1:.2f} mmHg"),
                    ("T2 / P2", f"{c.t2:.2f} s / {c.p2:.2f} mmHg"),
                    ("Δt", f"{abs(c.t2 - c.t1):.2f} s"),
                    ("ΔP", f"{c.p1 - c.p2:.2f} mmHg"),
                )
                cursor_values = "".join(
                    f'<div><span class="cursor-label">{label}</span>'
                    f'<span class="cursor-value">{value}</span></div>'
                    for label, value in cursor_items
                )
                cursor_html = (
                    f'<div class="wf-cursor">{cursor_values}</div>'
                )
            wf_html += f"""
            <div class="wf-block">
                <div class="wf-title">挡位 {i+1} · {escape(g.gear.label)}
                    <span class="wf-meta">{meta}</span>
                </div>
                {cursor_html}
                {self._gear_waveform_svg(g)}
            </div>"""

        # 统计（仅统计完成挡位；定时模式不做合格判定）
        if is_timed:
            done = [g for g in r.gears if g.passed]
            if done:
                rate_val = f"{self._timed_rate_value(done[0]):.2f}"
                end_val = f"{done[0].p_end_actual:.2f}"
                hold_val = f"{done[0].hold_time:.0f}"
                drop_val = (
                    f"{done[0].p_start_actual - done[0].p_end_actual:.2f}"
                )
            else:
                rate_val = end_val = hold_val = drop_val = "—"
            summary_html = f"""
            <div class="card"><div class="value">{rate_val}</div><div class="label">放气速率 (mmHg/s)</div></div>
            <div class="card"><div class="value">{hold_val}</div><div class="label">耗时 (s)</div></div>
            <div class="card"><div class="value">{end_val}</div><div class="label">计时结束实际压力 (mmHg)</div></div>
            <div class="card"><div class="value">{drop_val}</div><div class="label">压降 (mmHg)</div></div>"""
            table_head = (
                "<th>#</th><th>测试项</th><th>放气速率 (mmHg/s)</th>"
                "<th>耗时 (s)</th><th>计时结束实际压力 (mmHg)</th><th>状态</th>"
            )
        else:
            rates = [g.rate for g in r.gears if g.passed]
            if rates:
                avg_rate = f"{sum(rates) / len(rates):.2f}"
                max_rate = f"{max(rates):.2f}"
                min_rate = f"{min(rates):.2f}"
            else:
                avg_rate = max_rate = min_rate = "—"
            summary_html = f"""
            <div class="card"><div class="value">{avg_rate}</div><div class="label">平均速率 (mmHg/s)</div></div>
            <div class="card"><div class="value">{max_rate}</div><div class="label">最大速率 (mmHg/s)</div></div>
            <div class="card"><div class="value">{min_rate}</div><div class="label">最小速率 (mmHg/s)</div></div>
            <div class="card"><div class="value">{len(r.gears)}</div><div class="label">测试挡位数</div></div>"""
            table_head = (
                "<th>#</th><th>压力区间 (mmHg)</th>"
                "<th>放气速率 (mmHg/s)</th><th>耗时 (s)</th>"
                "<th>实际压力</th><th>状态</th>"
            )

        info_items = []
        product_no = self._get_product_no()
        if product_no:
            info_items.append(("产品编号", escape(product_no)))
        info = getattr(self, "_device_info", None)
        if info:
            hw = info.get("hw")
            fw_text = (
                f"v{hw.FWMajorVersion}.{hw.FWMinorVersion}.{hw.FWBuildVersion}"
                if hw else "—"
            )
            mode_val = info.get("mode_500ml")
            mode_text = (
                ("500 mL" if mode_val else "100 mL")
                if mode_val is not None else "—"
            )
            unit = info.get("unit")
            unit_name = getattr(unit, "name", None) or str(unit or "—")
            unit_text = {"MmHg": "mmHg", "KPa": "kPa"}.get(unit_name, unit_name)
            info_items += [
                ("设备型号", "BPA700"),
                ("序列号", escape(str(info.get('sn', '—')))),
                ("固件版本", escape(fw_text)),
                ("采样率", f"{info.get('sample_rate', '—')} Hz"),
                ("储气罐", mode_text),
                ("压力单位", escape(unit_text)),
            ]
        info_html = ""
        if info_items:
            info_html = '<div class="info-grid">' + "".join(
                f'<div><span class="label">{k}</span>'
                f'<span class="value">{v}</span></div>'
                for k, v in info_items
            ) + "</div>"

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>{report_title}</title>
<style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    @page {{ size: A4; margin: 10mm; }}
    body {{
        font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "微软雅黑",
                     "PingFang SC", sans-serif;
        background: #F5F5F7;
        color: #1D1D1F;
        padding: 40px 20px;
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
    }}
    @media print {{
        body {{ padding: 0; background: white; }}
        .container {{ box-shadow: none; border-radius: 0; }}
        .wf-block {{ break-inside: avoid; page-break-inside: avoid; }}
    }}
    .container {{
        max-width: 900px;
        margin: 0 auto;
        background: white;
        border-radius: 14px;
        box-shadow: 0 4px 24px rgba(0,0,0,0.08);
        overflow: hidden;
    }}
    .header {{
        background: linear-gradient(135deg, #007AFF, #5AC8FA);
        color: white;
        padding: 36px 40px;
    }}
    .header h1 {{ font-size: 26px; font-weight: 600; }}
    .header p {{ opacity: 0.9; margin-top: 8px; font-size: 14px; }}
    .content {{ padding: 32px 40px; }}
    h2 {{
        font-size: 16px;
        font-weight: 600;
        margin: 24px 0 14px;
        padding-bottom: 8px;
        border-bottom: 1px solid #E8E8ED;
    }}
    .summary-cards {{
        display: grid;
        grid-template-columns: repeat(4, 1fr);
        gap: 14px;
        margin-bottom: 8px;
    }}
    .card {{
        background: #F5F5F7;
        border-radius: 10px;
        padding: 18px 16px;
        text-align: center;
    }}
    .card .value {{ font-size: 22px; font-weight: 600; color: #007AFF; }}
    .card .label {{ font-size: 12px; color: #6E6E73; margin-top: 6px; }}
    table {{
        width: 100%;
        border-collapse: separate;
        border-spacing: 0;
        border: 1px solid #D2D2D7;
        border-radius: 8px;
        overflow: hidden;
        font-size: 13px;
    }}
    th {{
        background: #F5F5F7;
        padding: 12px 10px;
        text-align: center;
        font-weight: 600;
        color: #1D1D1F;
        border-bottom: 1px solid #D2D2D7;
    }}
    td {{
        padding: 10px;
        text-align: center;
        border-bottom: 1px solid #E8E8ED;
    }}
    tr:nth-child(even) td {{ background: #FAFAFC; }}
    tr:last-child td {{ border-bottom: none; }}
    td.rate {{ font-weight: 600; color: #007AFF; font-size: 15px; }}
    .wf-block {{
        margin: 14px 0 24px;
    }}
    .wf-title {{
        font-size: 13px;
        font-weight: 600;
        color: #1D1D1F;
        margin-bottom: 6px;
    }}
    .wf-meta {{
        font-weight: 400;
        color: #6E6E73;
        font-size: 12px;
        margin-left: 8px;
    }}
    .wf-cursor {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
        gap: 8px;
        color: #475569;
        font-size: 11px;
        margin: -2px 0 6px;
        font-family: Consolas, "Courier New", monospace;
    }}
    .wf-cursor > div {{ display: flex; gap: 6px; }}
    .wf-cursor .cursor-label {{ color: #6E6E73; }}
    .wf-cursor .cursor-value {{ color: #1D1D1F; font-weight: 600; }}
    .wf-block svg {{
        width: 100%;
        height: auto;
        border: 1px solid #E8E8ED;
        border-radius: 10px;
        background: #FBFCFE;
    }}
    .info-grid {{
        display: grid;
        grid-template-columns: repeat(2, 1fr);
        gap: 12px;
    }}
    .info-grid > div {{
        background: #F5F5F7;
        padding: 10px 14px;
        border-radius: 8px;
        font-size: 13px;
    }}
    .info-grid .label {{ color: #6E6E73; margin-right: 8px; }}
    .info-grid .value {{ color: #1D1D1F; font-weight: 500; }}
    .footer {{
        text-align: center;
        padding: 20px;
        color: #8E8E93;
        font-size: 12px;
        border-top: 1px solid #E8E8ED;
    }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <h1>{report_title}</h1>
        <p>测试时间: {test_time} | 生成时间: {now} | 总耗时: {r.total_duration:.2f} s</p>
    </div>
    <div class="content">
        {info_html}
        
        <h2>测试概览</h2>
        <div class="summary-cards">
            {summary_html}
        </div>
        
        <h2>测试结果明细</h2>
        <table>
            <tr>
                {table_head}
            </tr>
            {rows_html}
        </table>
        
        <h2>压力波形</h2>
        {wf_html}
    </div>
    <div class="footer">
        BPA700 Slow Valve Deflation Rate Test System · Generated Automatically
    </div>
</div>
</body>
</html>"""
        return html

    @staticmethod
    def _find_chromium():
        """查找可用的 Chrome / Edge（用于无头打印 PDF）"""
        return html_pdf.find_chromium()

    def _generate_pdf_report(self, path: str):
        """用本机 Chrome/Edge 无头打印为 PDF（系统字体渲染，中文不会乱码）"""
        html_pdf.html_to_pdf(self._build_report_html(), path)

    @staticmethod
    def _gear_waveform_svg(g: GearResult, width: int = 820, height: int = 190) -> str:
        """把单个挡位的波形画成内联 SVG（报告用，无需外部依赖）"""
        wf = getattr(g, "waveform", None)
        if wf is None or len(wf) < 2:
            return '<p style="color:#8E8E93;font-size:12px">无波形数据</p>'

        # 抽稀到约 600 点
        n = len(wf)
        step = max(1, n // 600)
        pts = wf[::step]
        if (n - 1) % step:
            pts = list(pts) + [wf[-1]]

        t_max = max(float(pts[-1][0]), 0.1)
        p_peak = max(float(p) for _, p in pts)
        y_max = max(10.0, p_peak * 1.12, float(g.gear.p_start) + 10.0)

        pad_l, pad_r, pad_t, pad_b = 48, 14, 14, 26
        plot_w = width - pad_l - pad_r
        plot_h = height - pad_t - pad_b
        base_y = pad_t + plot_h

        def sx(t):
            return pad_l + (float(t) / t_max) * plot_w

        def sy(p):
            return pad_t + (1.0 - float(p) / y_max) * plot_h

        poly = " ".join(f"{sx(t):.1f},{sy(p):.1f}" for t, p in pts)
        area = f"{pad_l},{base_y:.1f} {poly} {sx(pts[-1][0]):.1f},{base_y:.1f}"

        parts = [
            f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">',
            f'<rect x="{pad_l}" y="{pad_t}" width="{plot_w}" height="{plot_h}" '
            f'fill="none" stroke="#E2E8F0" stroke-width="1"/>',
        ]

        # 起始/结束压力参考线（定时模式没有结束压力）
        refs = [(g.gear.p_start, "#F59E0B", f"起始 {g.gear.p_start:.0f}")]
        if g.gear.p_end > 0:
            refs.append((g.gear.p_end, "#10B981", f"结束 {g.gear.p_end:.0f}"))
        for p, color, label in refs:
            y = sy(p)
            if pad_t <= y <= base_y:
                parts.append(
                    f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
                    f'stroke="{color}" stroke-width="1" stroke-dasharray="4 4" opacity="0.85"/>'
                )
                parts.append(
                    f'<text x="{pad_l + 4}" y="{y - 4:.1f}" font-size="10" '
                    f'fill="{color}">{label}</text>'
                )

        # 测量段竖向标记：优先使用游标实际卡点 T1/T2
        if g.cursor is not None:
            marker_t1, marker_t2 = g.cursor.t1, g.cursor.t2
            marker_colors = ("#D97706", "#059669")
        elif g.duration > 0:
            marker_t1 = g.t_start - g.waveform_t0
            marker_t2 = g.t_end - g.waveform_t0
            marker_colors = ("#8E8E93", "#8E8E93")
        else:
            marker_t1 = marker_t2 = None
            marker_colors = None

        if marker_t1 is not None:
            for mt, color, tag in zip(
                (marker_t1, marker_t2), marker_colors, ("T1", "T2")
            ):
                x = sx(mt)
                if pad_l <= x <= width - pad_r:
                    parts.append(
                        f'<line x1="{x:.1f}" y1="{pad_t}" x2="{x:.1f}" y2="{base_y}" '
                        f'stroke="{color}" stroke-width="1.2" stroke-dasharray="2 3" '
                        f'opacity="0.9"/>'
                    )
                    if g.cursor is not None:
                        parts.append(
                            f'<text x="{x + 3:.1f}" y="{pad_t + 11}" font-size="10" '
                            f'font-weight="600" fill="{color}">{tag}</text>'
                        )

        # 填充 + 曲线
        parts.append(f'<polygon points="{area}" fill="#3B82F6" opacity="0.12"/>')
        parts.append(
            f'<polyline points="{poly}" fill="none" stroke="#3B82F6" '
            f'stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
        )

        # 坐标标签
        parts.append(
            f'<text x="{pad_l}" y="{height - 8}" font-size="10" fill="#6E6E73">0 s</text>'
        )
        parts.append(
            f'<text x="{width - pad_r}" y="{height - 8}" font-size="10" '
            f'fill="#6E6E73" text-anchor="end">{t_max:.1f} s</text>'
        )
        parts.append(
            f'<text x="{pad_l - 6}" y="{pad_t + 8}" font-size="10" '
            f'fill="#6E6E73" text-anchor="end">{y_max:.0f}</text>'
        )
        parts.append(
            f'<text x="{pad_l - 6}" y="{base_y}" font-size="10" '
            f'fill="#6E6E73" text-anchor="end">0</text>'
        )
        parts.append("</svg>")
        return "".join(parts)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "cursor_toggle"):
            QTimer.singleShot(0, self._position_cursor_readout)

    # ----------------------------------------------------------
    # 关闭窗口
    # ----------------------------------------------------------
    # ==================== 页面生命周期 ====================
    def is_busy(self):
        """仅测试进行中时禁止切换页面；自动/手动连接可在离开页面时安全取消。"""
        return bool(self._is_test_busy())

    def refresh_on_show(self):
        """切到本页时启动波形刷新并自动连接 BPA700。"""
        if not self._render_timer.isActive():
            self._render_timer.start()
        if not self._closing and not self.sdk.is_connected() and not self._connecting:
            self._auto_connect()

    def deactivate(self):
        """离开页面：停止渲染并释放 BPA700，交还主窗口 BPAService。"""
        try:
            self._render_timer.stop()
        except Exception:
            pass
        self._shutdown_bpa()

    def _shutdown_bpa(self):
        self._closing = True
        try:
            self.sdk.cancel_connect()
        except Exception:
            pass
        try:
            self.engine.stop_test()
        except Exception:
            pass
        try:
            self.timed_test.stop_test()
        except Exception:
            pass
        # 等待后台测试/连接线程退出，避免 SDK 释放后线程仍访问设备
        deadline = time.time() + 3.0
        while time.time() < deadline:
            et = getattr(self.engine, "_thread", None)
            tt = getattr(self.timed_test, "_thread", None)
            ct = self._connect_thread
            if not any(t is not None and t.is_alive() for t in (et, tt, ct)):
                break
            time.sleep(0.05)
        try:
            self.sdk.disconnect(wait=True, timeout=2.0)
        except Exception:
            pass
        self._connecting = False
        try:
            self._update_device_status(False)
        except Exception:
            pass
        self._closing = False

    def shutdown(self):
        """主窗口关闭时彻底释放 BPA700 资源。"""
        try:
            self._render_timer.stop()
        except Exception:
            pass
        self._shutdown_bpa()


# ============================================================
# 设置弹框
# ============================================================
class SettingsDialog(QDialog):
    """参数设置弹框"""

    def __init__(self, sdk, margin, tolerance,
                 timed_enabled=False, timed_start=200, timed_duration=120,
                 parent=None):
        super().__init__(parent)
        self.sdk = sdk
        self.setWindowTitle("参数设置")
        self.setMinimumWidth(560)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        self.result_margin = margin
        self.result_tolerance = tolerance
        self.result_timed_enabled = bool(timed_enabled)
        self.result_timed_start = timed_start
        self.result_timed_duration = timed_duration

        self._build_ui(
            margin, tolerance, timed_enabled, timed_start, timed_duration
        )

    def _build_ui(self, margin, tolerance,
                  timed_enabled, timed_start, timed_duration):
        self.setStyleSheet("""
            QSpinBox {
                background: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 8px;
                padding: 6px 10px;
                min-height: 22px;
                font-size: 13px;
                color: #0F172A;
            }
            QSpinBox:hover { border-color: #94A3B8; }
            QSpinBox:focus { border-color: #3B82F6; }
            QSpinBox::up-button, QSpinBox::down-button {
                width: 16px; border: none; background: transparent;
            }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 20)
        root.setSpacing(12)

        # 标题
        title = QLabel("测试参数配置")
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #0F172A;")
        root.addWidget(title)

        desc = QLabel("这些参数将在下次开始测试时生效")
        desc.setStyleSheet("color: #64748B; font-size: 12px;")
        root.addWidget(desc)

        # 表单：两列（标签 + 控件）× 多行
        form = QGridLayout()
        form.setContentsMargins(0, 10, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(14)
        form.setColumnMinimumWidth(0, 92)
        form.setColumnMinimumWidth(2, 92)

        lbl_style = "color: #1E293B; font-size: 13px;"
        # 按最长内容（如 “50  mmHg”）确定输入框宽度，避免文字被截断
        field_w = 172

        def add_label(text, row, col):
            lbl = QLabel(text)
            lbl.setStyleSheet(lbl_style)
            lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            form.addWidget(lbl, row, col)

        # 第 1 行：充压余量 / 归零误差容忍
        add_label("充压余量", 0, 0)
        self.spin_margin = QSpinBox()
        self.spin_margin.setRange(10, 50)
        self.spin_margin.setValue(max(10, margin))
        self.spin_margin.setSuffix(" mmHg")
        self.spin_margin.setFixedWidth(field_w)
        self.spin_margin.setToolTip(
            "充气目标 = 起始压力 + 余量。\n"
            "最小 10 mmHg，保证峰值稳定超过起始压力，计时才准确。"
        )
        form.addWidget(self.spin_margin, 0, 1)

        add_label("归零误差容忍", 0, 2)
        self.spin_tolerance = QSpinBox()
        self.spin_tolerance.setRange(1, 10)
        self.spin_tolerance.setValue(tolerance)
        self.spin_tolerance.setSuffix(" mmHg")
        self.spin_tolerance.setFixedWidth(field_w)
        self.spin_tolerance.setToolTip("放气结束后压力降到这个值以内即视为已归零，只影响挡位切换，不影响测量")
        form.addWidget(self.spin_tolerance, 0, 3)

        # 第 2 行：设备信息（整行）
        add_label("设备固件", 1, 0)
        if self.sdk.is_connected():
            try:
                hw = self.sdk.get_hw_info()
                sn = self.sdk.get_serial_number()
                if hw:
                    info = f"v{hw.FWMajorVersion}.{hw.FWMinorVersion}.{hw.FWBuildVersion}   SN: {sn}"
                else:
                    info = f"SN: {sn}"
            except Exception as e:
                info = f"设备信息读取失败: {e}"
        else:
            info = "未连接设备"
        self.lbl_device = QLabel(info)
        self.lbl_device.setStyleSheet("color: #64748B; font-size: 12px;")
        self.lbl_device.setToolTip(info)
        self.lbl_device.setWordWrap(False)
        form.addWidget(self.lbl_device, 1, 1, 1, 3)

        # 第 3~5 行：单点定时压降测试（只在参数配置里出现，不改主界面布局）
        add_label("定时压降测试", 2, 0)
        self.chk_timed = QCheckBox("启用单点定时压降测试")
        self.chk_timed.setChecked(bool(timed_enabled))
        self.chk_timed.setToolTip(
            "启用后点击 [开始测试]：BPA700 超压充气至起始压力加充压余量，\n"
            "压力自然下降并向下穿越计时起始压力时开始计时；计时结束记录压力。\n"
            "启用后主界面已勾选的放气速率挡位会自动取消；\n"
            "在主界面勾选任一挡位会自动关闭本模式。"
        )
        form.addWidget(self.chk_timed, 2, 1, 1, 3)

        add_label("计时起始压力", 3, 0)
        self.spin_timed_start = QSpinBox()
        self.spin_timed_start.setRange(20, 390)
        self.spin_timed_start.setValue(max(20, min(390, int(timed_start))))
        self.spin_timed_start.setSuffix(" mmHg")
        self.spin_timed_start.setFixedWidth(field_w)
        self.spin_timed_start.setToolTip("压力向下穿越该值时开始计时")
        form.addWidget(self.spin_timed_start, 3, 1)

        add_label("计时时长", 3, 2)
        self.spin_timed_duration = QSpinBox()
        self.spin_timed_duration.setRange(1, 3600)
        self.spin_timed_duration.setValue(max(1, min(3600, int(timed_duration))))
        self.spin_timed_duration.setSuffix(" s")
        self.spin_timed_duration.setFixedWidth(field_w)
        self.spin_timed_duration.setToolTip("默认 120s（2 分钟）")
        form.addWidget(self.spin_timed_duration, 3, 3)

        self.lbl_timed_hint = QLabel(
            "超压充气目标 = 计时起始压力 + 充压余量；压力向下穿越起始压力后开始计时，"
            "到达时长后记录实际压力和压降。"
            "定时压降与放气速率互斥，启用本模式会取消已勾选的速率挡位。"
        )
        self.lbl_timed_hint.setStyleSheet("color: #64748B; font-size: 12px;")
        self.lbl_timed_hint.setWordWrap(True)
        form.addWidget(self.lbl_timed_hint, 4, 0, 1, 4)

        self.chk_timed.toggled.connect(self._sync_timed_enabled)
        self._sync_timed_enabled(self.chk_timed.isChecked())

        root.addLayout(form)
        root.addSpacing(6)

        # 按钮
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedSize(88, 34)
        btn_cancel.setStyleSheet("""
            QPushButton {
                background: #FFFFFF; color: #334155;
                border: 1px solid #CBD5E1; border-radius: 8px;
                font-size: 13px;
            }
            QPushButton:hover { background: #F1F5F9; }
        """)
        btn_cancel.clicked.connect(self.reject)

        btn_ok = QPushButton("应用")
        btn_ok.setFixedSize(104, 34)
        btn_ok.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['accent_blue']}, stop:1 {COLORS['accent_indigo']});
                color: white; border: none; border-radius: 8px;
                font-size: 13px; font-weight: 600;
            }}
            QPushButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {COLORS['accent_blue_dark']}, stop:1 #4F46E5); }}
        """)
        btn_ok.clicked.connect(self._on_ok)

        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        root.addLayout(btn_row)

        # 让窗口尺寸按控件实际需求撑开，避免标签/输入框被裁切
        root.activate()
        need = root.sizeHint()
        self.resize(max(600, need.width()), need.height())

    def _sync_timed_enabled(self, enabled: bool):
        self.spin_timed_start.setEnabled(enabled)
        self.spin_timed_duration.setEnabled(enabled)
        self.lbl_timed_hint.setEnabled(enabled)

    def _on_ok(self):
        margin = self.spin_margin.value()
        timed_enabled = self.chk_timed.isChecked()
        timed_start = self.spin_timed_start.value()
        if timed_enabled and timed_start + margin > 400:
            QMessageBox.warning(
                self, "参数无效",
                f"计时起始压力 {timed_start} + 充压余量 {margin} "
                f"= {timed_start + margin} mmHg，超过设备上限 400 mmHg。\n"
                "请降低起始压力或充压余量。",
            )
            return

        self.result_margin = margin
        self.result_tolerance = self.spin_tolerance.value()
        self.result_timed_enabled = timed_enabled
        self.result_timed_start = timed_start
        self.result_timed_duration = self.spin_timed_duration.value()
        self.accept()
