# ui_qt/multi_window.py
"""多产品批量校准界面 —— 独立模块，与单通道 MainWindow 解耦。

- 打开时创建 MultiDutManager 自动扫描认领设备（热插拔实时增删槽位）
- BPA 由主窗口共享传入（全进程单例资源），多通道只读压力与连接状态
- 校准引擎用 MultiCalibrator：BPA 打一次压，所有通道并发交互
- 每台设备独立判定、独立生成报告（按各自 MAC）
"""
import queue
import threading
import time
import traceback

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QTextEdit, QLineEdit, QCheckBox,
                               QPushButton, QProgressBar,
                               QTableWidget, QTableWidgetItem, QHeaderView,
                               QAbstractItemView, QSizePolicy)
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QDoubleValidator

from ui_qt.widgets import GlassCard, MacButton, PointRow
from device.multi_dut import MultiDutManager
from engine.multi_calibrator import MultiCalibrator
from report import report_manager

SLOT_COLS = ["槽位", "端口", "MAC", "固件版本", "状态"]
RES_COLS = ["槽位", "#", "目标 (mmHg)", "BPA 实际", "DUT 回读", "|差值|", "判定"]
VER_COL = 3   # 固件版本所在列，自动缩字号适配


class MultiWindow(QWidget):
    sig_update_progress = Signal(int, int, str)
    sig_abort_progress = Signal()

    def __init__(self, cfg, bpa_srv, on_session_end, on_request_home=None,
                 on_reconnect_bpa=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.bpa_srv = bpa_srv
        self.on_session_end = on_session_end   # 回调(remaining_ports, ignored_ports)
        self.on_request_home = on_request_home  # 仅剩 1 台时请求切回自动化校准页
        self.on_reconnect_bpa = on_reconnect_bpa

        self.ui_q = queue.Queue()
        self.abort_evt = threading.Event()
        self.manager = None
        self._worker = None
        self._running = False
        self._session_active = False
        self._session_started_at = 0.0
        self._last_multi_ts = 0.0      # 最近一次处于“多台”状态的时间（用于回落判定）
        # 数字稳定回落到 1 台时，用它做一次短延迟复检后切回单台界面
        self._return_timer = QTimer(self)
        self._return_timer.setSingleShot(True)
        self._return_timer.timeout.connect(self._maybe_return_single)

        multi_cfg = self.cfg.get("multi", {})
        self.max_slots = int(multi_cfg.get("max_slots", 4))

        self.point_rows = []
        self._reports = {}          # slot -> {meta, results, verify}
        self._report_trace = []
        self._report_start_ts = None
        self._report_aborted = False
        self.res_rows = {}

        self._setup_ui()

        self.sig_update_progress.connect(self._update_progress)
        self.sig_abort_progress.connect(self._abort_progress)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_queue)
        self.timer.start(50)

        self.press_timer = QTimer(self)
        self.press_timer.timeout.connect(self._update_status_bar)
        self.press_timer.start(150)

    # ==================== UI ====================
    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(25, 20, 25, 20)
        lay.setSpacing(12)

        # ---- 顶部状态卡：BPA + 槽位概况 ----
        top = GlassCard(radius=14)
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(20, 12, 20, 12)
        self.bpa_dot = QLabel("●")
        self.bpa_dot.setStyleSheet("color: #C7C7CC; font-size: 16px;")
        self.bpa_lbl = QLabel("BPA 未连接")
        self.bpa_lbl.setStyleSheet("color: #6E6E73;")
        self.press_lbl = QLabel()
        self.press_lbl.setTextFormat(Qt.RichText)
        self.press_lbl.setStyleSheet("color: #0071E3; background: transparent; border: none;")
        self.slots_lbl = QLabel(f"已连接 0 / {self.max_slots} 台")
        self.slots_lbl.setStyleSheet("color: #0071E3; font-weight: bold; font-size: 14px;")
        top_lay.addWidget(self.bpa_dot)
        top_lay.addWidget(QLabel("<b>BPA700</b>"))
        top_lay.addWidget(self.bpa_lbl)
        top_lay.addSpacing(25)
        top_lay.addWidget(self.press_lbl)
        top_lay.addStretch()
        top_lay.addWidget(self.slots_lbl)
        self.btn_reconnect_bpa = QPushButton("重新连接 BPA")
        self.btn_reconnect_bpa.setFixedHeight(30)
        self.btn_reconnect_bpa.setCursor(Qt.PointingHandCursor)
        self.btn_reconnect_bpa.setToolTip("重新初始化并连接 BPA700")
        self.btn_reconnect_bpa.setStyleSheet(
            "QPushButton { background:#F2F2F7; color:#1D1D1F; border:none; border-radius:7px;"
            " padding:0 12px; font-family:'Microsoft YaHei'; font-size:12px; font-weight:bold; }"
            "QPushButton:hover { background:#E5E5EA; }"
        )
        self.btn_reconnect_bpa.clicked.connect(self._on_reconnect_bpa_clicked)
        top_lay.addSpacing(10)
        top_lay.addWidget(self.btn_reconnect_bpa)
        lay.addWidget(top)

        # ---- 槽位表 ----
        slot_card = GlassCard(radius=14)
        slot_lay = QVBoxLayout(slot_card)
        slot_lay.setContentsMargins(20, 12, 20, 12)
        slot_lay.addWidget(QLabel("<b>设备槽位（插入数据线自动认领）</b>"))
        self.slot_table = QTableWidget(0, len(SLOT_COLS) + 1)
        self.slot_table.setHorizontalHeaderLabels(SLOT_COLS + ["操作"])
        self.slot_table.verticalHeader().setVisible(False)
        self.slot_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.slot_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.slot_table.setFocusPolicy(Qt.NoFocus)
        self.slot_table.setStyleSheet(self._table_style())
        # 列宽按内容文本长度等比例分配，填满表格；在 _fit_slot_columns 中实现
        for col in range(len(SLOT_COLS) + 1):
            self.slot_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Interactive)
        self.slot_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.slot_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._slot_rows = {}
        # 初始不显示任何槽位行：连接几台就显示几行（最多 max_slots 行）
        self._rebuild_slot_rows()
        slot_lay.addWidget(self.slot_table)
        lay.addWidget(slot_card)

        # ---- 校准压力点 ----
        cfg_card = GlassCard(radius=14)
        cfg_lay = QHBoxLayout(cfg_card)
        cfg_lay.setContentsMargins(20, 12, 20, 12)
        cfg_lay.addWidget(QLabel("<b>校准压力点</b>"))
        self.points_layout = QHBoxLayout()
        self.points_layout.setSpacing(15)
        cfg_lay.addLayout(self.points_layout)
        cfg_lay.addStretch()
        self.btn_add = QPushButton("+ 添加")
        self.btn_add.setStyleSheet("QPushButton { background: transparent; color: #0071E3; font-weight: bold; border: none; font-size: 13px; } QPushButton:hover { text-decoration: underline; } QPushButton:disabled { color: #AEAEB2; }")
        self.btn_add.clicked.connect(self._add_point)
        cfg_lay.addWidget(self.btn_add)
        for p in self.cfg["points"]:
            self._add_point_row(p["mmhg"], p["enabled"])
        lay.addWidget(cfg_card)

        # ---- 操作行 ----
        act_lay = QHBoxLayout()
        self.btn_start = MacButton("开始批量校准", "primary")
        self.btn_start.setFixedSize(140, 36)
        self.btn_start.clicked.connect(self._start_cal)
        self.btn_start.setEnabled(False)
        self.btn_stop = MacButton("中止", "danger")
        self.btn_stop.setFixedSize(100, 36)
        self.btn_stop.clicked.connect(self._stop_cal)
        self.btn_stop.setEnabled(False)
        self.btn_open_report = QPushButton("打开报告目录")
        self.btn_open_report.setFixedHeight(36)
        self.btn_open_report.setCursor(Qt.PointingHandCursor)
        self.btn_open_report.setStyleSheet(
            "QPushButton { background:#F2F2F7; color:#1D1D1F; border:none; border-radius:8px;"
            " padding:0 14px; font-family:'Microsoft YaHei'; font-weight:bold; font-size:13px; }"
            "QPushButton:hover { background:#E5E5EA; }"
        )
        self.btn_open_report.clicked.connect(lambda: report_manager.open_report_dir("multi"))
        self.chk_verify = QCheckBox("校准完成后压力验证 (80/270)")
        self.chk_verify.setStyleSheet("font-weight: bold; color: #0071E3;")
        self.chk_verify.setChecked(True)
        lbl_tol = QLabel("容差:")
        lbl_tol.setStyleSheet("color: #6E6E73; font-weight: bold;")
        self.input_tol = QLineEdit(str(self.cfg["compare"]["tol_mmhg"]))
        self.input_tol.setFixedSize(60, 36)
        self.input_tol.setAlignment(Qt.AlignCenter)
        self.input_tol.setValidator(QDoubleValidator(0.0, 99.9, 2))
        self.input_tol.setStyleSheet("QLineEdit { border: 1px solid #E5E5EA; border-radius: 6px; background-color: #FFFFFF; font-weight: bold; font-size: 13px; color: #1D1D1F; }")

        self.chk_zero_cal = QCheckBox("压力为0时先标定零点")
        self.chk_zero_cal.setStyleSheet("font-weight: bold; color: #0071E3;")
        self.chk_zero_cal.setChecked(False)
        self.chk_zero_cal.setToolTip("勾选后：BPA泄压到0时，先向DUT发送0x66(0mmHg)零点参考标定，再充气到目标档位。")

        act_lay.addWidget(self.btn_start)
        act_lay.addWidget(self.btn_stop)
        act_lay.addWidget(self.btn_open_report)
        act_lay.addSpacing(15)
        act_lay.addWidget(self.chk_verify)
        act_lay.addSpacing(15)
        act_lay.addWidget(lbl_tol)
        act_lay.addWidget(self.input_tol)
        act_lay.addWidget(QLabel("mmHg"))
        act_lay.addSpacing(15)
        act_lay.addWidget(self.chk_zero_cal)
        act_lay.addStretch()
        lay.addLayout(act_lay)

        # ---- 进度 + 结果 ----
        res_card = GlassCard(radius=14)
        res_lay = QVBoxLayout(res_card)
        res_lay.setContentsMargins(20, 12, 20, 12)
        res_head = QHBoxLayout()
        res_head.addWidget(QLabel("<b>执行结果</b>"))
        res_head.addStretch()
        self.prog_status_lbl = QLabel("等待开始...")
        self.prog_status_lbl.setStyleSheet("color: #6E6E73; font-size: 12px; font-weight: bold;")
        self.prog_percent_lbl = QLabel("0%")
        self.prog_percent_lbl.setStyleSheet("color: #0071E3; font-size: 12px; font-weight: bold;")
        res_head.addWidget(self.prog_status_lbl)
        res_head.addWidget(self.prog_percent_lbl)
        res_lay.addLayout(res_head)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(self._prog_style("#0071E3"))
        res_lay.addWidget(self.progress_bar)
        self.res_table = QTableWidget(0, len(RES_COLS))
        self.res_table.setHorizontalHeaderLabels(RES_COLS)
        self.res_table.verticalHeader().setVisible(False)
        self.res_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.res_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.res_table.setFocusPolicy(Qt.NoFocus)
        self.res_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.res_table.setStyleSheet(self._table_style())
        for col in range(len(RES_COLS)):
            self.res_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        self.res_table.setFixedHeight(self.res_table.horizontalHeader().height() + 34)
        self._adjust_res_table_height()
        res_lay.addWidget(self.res_table)
        lay.addWidget(res_card)

        # ---- 日志 ----
        log_card = GlassCard(radius=14)
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(20, 12, 20, 12)
        log_head = QHBoxLayout()
        log_head.addWidget(QLabel("<b>执行日志</b>"))
        log_head.addStretch()
        btn_clear = QPushButton("清空日志")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setStyleSheet("QPushButton { background: transparent; color: #AEAEB2; font-size: 12px; font-weight: bold; border: none; padding: 4px 8px; } QPushButton:hover { color: #FF3B30; }")
        btn_clear.clicked.connect(lambda: self.log_txt.clear())
        log_head.addWidget(btn_clear)
        log_lay.addLayout(log_head)
        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        self.log_txt.setMinimumHeight(140)
        self.log_txt.setStyleSheet("background-color: #F8F9FB; border: 1px solid #F0F0F2; border-radius: 8px; padding: 10px; font-family: Consolas; QScrollBar:vertical { width: 0px; background: transparent; } QScrollBar:horizontal { height: 0px; background: transparent; }")
        log_lay.addWidget(self.log_txt)
        lay.addWidget(log_card, stretch=1)

    @staticmethod
    def _table_style():
        return """
            QTableWidget {
                background-color: #FAFAFA; border: 1px solid #E5E5EA;
                border-radius: 8px; gridline-color: #E5E5EA;
                font-family: 'Consolas', 'Microsoft YaHei'; font-size: 13px;
            }
            QHeaderView::section {
                background-color: #F5F5F7; border: none;
                border-bottom: 1px solid #E5E5EA; padding: 6px;
                font-weight: bold; color: #6E6E73; font-family: 'Microsoft YaHei';
            }
            QTableWidget::item { padding: 4px; }
        """

    @staticmethod
    def _prog_style(color):
        return (f"QProgressBar {{ border: none; border-radius: 4px; background-color: #E5E5EA; }}"
                f" QProgressBar::chunk {{ border-radius: 4px; background-color: {color}; }}")

    @staticmethod
    def _mk_item(text, bold=False, fg=None):
        item = QTableWidgetItem(str(text))
        item.setTextAlignment(Qt.AlignCenter)
        if bold:
            f = QFont(); f.setBold(True)
            item.setFont(f)
        if fg is not None:
            item.setForeground(fg)
        return item

    # ==================== 槽位表 ====================
    def _set_fit_item(self, row, col, text):
        """写入单元格并自动缩小字号，保证固件版本完整显示。"""
        item = QTableWidgetItem(str(text))
        item.setTextAlignment(Qt.AlignCenter)
        col_w = max(self.slot_table.columnWidth(col) - 10, 40)
        font = self.slot_table.font()
        size = font.pointSizeF()
        if size <= 0:
            size = 11.0
        fm = QFontMetrics(font)
        while fm.horizontalAdvance(str(text)) > col_w and size > 7.0:
            size -= 0.5
            font.setPointSizeF(size)
            fm = QFontMetrics(font)
        item.setFont(font)
        self.slot_table.setItem(row, col, item)

    def _fit_version_cells(self):
        """列宽变化（窗口缩放）后，重新适配所有固件版本单元格字号。"""
        for slot, row in self._slot_rows.items():
            item = self.slot_table.item(row, VER_COL)
            if item is not None:
                self._set_fit_item(row, VER_COL, item.text())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            self._fit_slot_columns()
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        try:
            self._fit_slot_columns()
        except Exception:
            pass
        try:
            # 表头高度在真正显示后才准确，这里按实际行数重新收紧结果表
            self._adjust_res_table_height()
        except Exception:
            pass

    def _fit_slot_table_height(self):
        """按实际行高收紧表格高度，消除底部空白。"""
        rows_h = sum(self.slot_table.rowHeight(i)
                     for i in range(self.slot_table.rowCount()))
        self.slot_table.setFixedHeight(
            self.slot_table.horizontalHeader().height()
            + rows_h + 2 * self.slot_table.frameWidth())

    def _fit_slot_columns(self):
        """各列按内容文本宽度等比例放大，填满整个表格视口。"""
        # 先把固件版本字号恢复为默认，避免已缩小的字号干扰列宽测量
        default_font = self.slot_table.font()
        for row in self._slot_rows.values():
            item = self.slot_table.item(row, VER_COL)
            if item is not None:
                item.setFont(default_font)
        self.slot_table.resizeColumnsToContents()
        n = self.slot_table.columnCount()
        total = sum(self.slot_table.columnWidth(c) for c in range(n))
        viewport_w = self.slot_table.viewport().width()
        if total <= 0 or viewport_w <= 0:
            return
        scale = viewport_w / total
        widths = [max(1, int(self.slot_table.columnWidth(c) * scale))
                  for c in range(n)]
        # 整数取整产生的余数补到最后一列，消除操作列右侧空隙
        widths[-1] += viewport_w - sum(widths)
        for c in range(n):
            self.slot_table.setColumnWidth(c, widths[c])
        # 列宽确定后再按最终宽度适配固件版本字号
        self._fit_version_cells()

    def _rebuild_slot_rows(self):
        """按当前已连接设备重建槽位表：连接几台显示几行，最多 max_slots 行。"""
        channels = []
        if self.manager is not None:
            channels = sorted(self.manager.active_channels(),
                              key=lambda c: c.slot)[:self.max_slots]
        self.slot_table.setRowCount(0)
        self._slot_rows = {}
        for row, ch in enumerate(channels):
            self._slot_rows[ch.slot] = row
            self.slot_table.insertRow(row)
            self.slot_table.setRowHeight(row, 32)
            self._fill_slot_row(row, ch)
        self._fit_slot_table_height()
        QTimer.singleShot(0, self._fit_slot_columns)

    def _fill_slot_row(self, row, channel):
        ident = channel.identity or {}
        ver = ident.get("dut_ver", "—")
        extra = ident.get("dut_extra", "")
        full_ver = f"{ver} ({extra})" if extra else ver
        vals = [f"槽位{channel.slot + 1}", channel.port,
                ident.get("mac", "读取中…"), full_ver, "已连接"]
        color = QColor("#34C759")
        for col, v in enumerate(vals):
            if col == VER_COL:
                self._set_fit_item(row, col, v)
            else:
                self.slot_table.setItem(row, col, self._mk_item(
                    v, bold=(col == 4), fg=color if col == 4 else None))
        # 操作按钮
        btn = QPushButton("退出产测")
        btn.setStyleSheet("QPushButton { background: transparent; color: #FF3B30; font-size: 12px; font-weight: bold; border: none; } QPushButton:hover { text-decoration: underline; } QPushButton:disabled { color: #AEAEB2; }")
        btn.setEnabled(not self._running)
        btn.clicked.connect(lambda _=False, s=channel.slot: self._release_slot(s))
        self.slot_table.setCellWidget(row, len(SLOT_COLS), btn)

    def _set_slot_row(self, slot, channel):
        """槽位内容变化：已连接则重建（连接几台显示几行），已释放则移除该行。"""
        row = self._slot_rows.get(slot)
        if channel is not None and channel.connected and row is not None:
            self._fill_slot_row(row, channel)
            QTimer.singleShot(0, self._fit_slot_columns)
            return
        self._rebuild_slot_rows()

    def _refresh_slots_summary(self):
        n = len(self.manager.active_channels()) if self.manager else 0
        if n >= 2:
            self._last_multi_ts = time.time()
        self.slots_lbl.setText(f"已连接 {n} / {self.max_slots} 台")
        self._check_ready()
        # 只剩 1 台时：短延迟复检后立刻切回单台自动化校准界面
        if n <= 1 and self._session_active and not self._running:
            self._return_timer.start(300)   # 从 700ms 压到 300ms

    def _release_slot(self, slot):
        if self._running or self.manager is None:
            return
        self._log(f"正在退出槽位{slot + 1} 产测...")
        threading.Thread(target=lambda: self.manager.release_slot(slot, send_exit=True),
                         daemon=True).start()

    def _on_reconnect_bpa_clicked(self):
        if callable(self.on_reconnect_bpa):
            self.on_reconnect_bpa()

    # ==================== 会话管理 ====================
    def begin_session(self):
        """窗口打开/复用时启动设备管理器。"""
        if self._session_active:
            return
        self._session_active = True
        self._session_started_at = time.time()
        self._last_multi_ts = 0.0
        d = self.cfg["dut"]
        self.manager = MultiDutManager(
            self.max_slots, d["baud"], d["enter_factory"], d["exit_factory"],
            on_event=lambda *a: self.ui_q.put(a),
            mac_cmd_hex=d.get("read_mac", ""),
            ver_cmd_hex=d.get("read_mac_ver", ""))
        self.manager.start()
        self._log("🔍 多通道模式：自动扫描认领设备，请插入数据线...")
        self._refresh_slots_summary()

    def end_session(self):
        if not self._session_active:
            return None, None
        self._session_active = False
        self.abort_evt.set()
        remaining, ignored = (None, None)
        if self.manager is not None:
            remaining, ignored = self.manager.stop(close_all=True)
            self.manager = None
        return remaining, ignored

    # ==================== 校准流程 ====================
    def _start_cal(self):
        if self.manager is None:
            return
        channels = self.manager.active_channels()
        if not channels:
            self._log("没有已连接的设备")
            return

        for row in self.point_rows:
            row.cfg_ref = {"mmhg": row.get_val(), "enabled": row.is_checked()}
        self.cfg["points"] = [r.cfg_ref for r in self.point_rows if r.cfg_ref["mmhg"] > 0]
        if not any(p["enabled"] for p in self.cfg["points"]):
            self._log("请至少勾选一个压力点")
            return
        try:
            tol_val = float(self.input_tol.text())
            if tol_val <= 0:
                self._log("容差必须大于 0")
                return
            self.cfg["compare"]["tol_mmhg"] = tol_val
        except ValueError:
            self._log("容差输入无效，请检查")
            return

        if self._worker is not None and self._worker.is_alive():
            self._log("上一轮流程仍在收尾，请稍候再开始")
            return

        # 复位结果区
        self.res_table.setRowCount(0)
        self._adjust_res_table_height()
        self.res_rows.clear()
        self._reports = {}
        self._report_trace = []
        self._report_aborted = False
        self._report_start_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        do_verify = self.chk_verify.isChecked()
        do_zero_cal = self.chk_zero_cal.isChecked()
        # 批次级配置存为实例变量，供报告生成时直接使用
        self._batch_tol = tol_val
        self._batch_do_verify = do_verify
        self._batch_zero_cal = do_zero_cal
        for ch in channels:
            self._reports[ch.slot] = {
                "meta": {
                    "mac": ch.identity.get("mac", "未知"),
                    "dut_ver": ch.identity.get("dut_ver", "未知"),
                    "dut_extra": ch.identity.get("dut_extra", ""),
                    "dut_port": ch.port or "",
                    "tol_mmhg": tol_val,
                    "start_time": self._report_start_ts,
                    "end_time": "",
                    "do_verify": do_verify,
                },
                "results": [],
                "verify": [],
            }

        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.prog_percent_lbl.setText("0%")
        self.prog_status_lbl.setText("正在初始化...")
        self.prog_status_lbl.setStyleSheet("color: #FF9500; font-size: 12px; font-weight: bold;")
        self.progress_bar.setStyleSheet(self._prog_style("#0071E3"))

        self._lock_ui()
        self.abort_evt.clear()

        def worker():
            try:
                cal = MultiCalibrator(self.cfg, self.bpa_srv, channels,
                                      self.ui_q, self.abort_evt, do_verify=do_verify)
                cal.do_zero_cal = do_zero_cal
                cal.sig.progress_bar.connect(self.sig_update_progress)
                self.bpa_srv.start_trace()
                cal.run()
            except Exception as e:
                self.ui_q.put(("progress",
                               f"线程崩溃: {e}\n{traceback.format_exc()}"))
            finally:
                self.ui_q.put(("trace", self.bpa_srv.stop_trace()))
                self.ui_q.put(("unlock_ui",))

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    def _stop_cal(self):
        if not self._running:
            return
        self.abort_evt.set()
        self._report_aborted = True
        self.btn_stop.setEnabled(False)
        self.btn_stop.setText("中止中…")
        self._log("正在中止，等待当前步骤安全退出...")
        self.sig_abort_progress.emit()

    # ==================== UI 状态 ====================
    def _lock_ui(self):
        self._running = True
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.input_tol.setEnabled(False)
        self.chk_verify.setEnabled(False)
        self.btn_add.setEnabled(False)
        for row in self.point_rows:
            row.set_enabled_state(False)
        self._refresh_slot_buttons()

    def _unlock_ui(self):
        self._running = False
        self.btn_stop.setEnabled(False)
        self.btn_stop.setText("中止")
        self.input_tol.setEnabled(True)
        self.chk_verify.setEnabled(True)
        self.btn_add.setEnabled(len(self.point_rows) < 4)
        for row in self.point_rows:
            row.set_enabled_state(True)
        self._refresh_slot_buttons()
        self._check_ready()

    def _refresh_slot_buttons(self):
        self._rebuild_slot_rows()

    def _check_ready(self):
        if self._running:
            self.btn_start.setEnabled(False)
            return
        n = len(self.manager.active_channels()) if self.manager else 0
        self.btn_start.setEnabled(self.bpa_srv.is_connected and n >= 1)

    def _update_status_bar(self):
        ok = self.bpa_srv.is_connected
        self.bpa_dot.setStyleSheet(
            f"color: {'#34C759' if ok else '#C7C7CC'}; font-size: 16px;")
        self.bpa_lbl.setText("已连接" if ok else "未连接")
        if ok:
            self.press_lbl.setText(
                f'<span style="font-size: 28px; font-weight: 900; font-family: Consolas;">'
                f'{self.bpa_srv.current_pressure:.1f}</span>'
                f'<span style="font-size: 13px; font-weight: bold; color: #6E6E73;"> mmHg</span>')
        self._check_ready()

    # ==================== 队列处理 ====================
    def _poll_queue(self):
        try:
            while True:
                msg = self.ui_q.get_nowait()
                cmd = msg[0]
                if cmd == "log":
                    self._log(msg[1])
                elif cmd == "progress":
                    self._log(msg[1])
                elif cmd == "slot_claimed":
                    _, slot, port = msg
                    self._on_slot_claimed(slot, port)
                elif cmd == "slot_released":
                    self._on_slot_released(msg[1])
                elif cmd == "slot_identity":
                    _, slot, ident, logs = msg
                    self._on_slot_identity(slot, ident, logs)
                elif cmd == "point":
                    _, slot, idx, total, r = msg
                    self._update_result(slot, idx, r)
                    self._collect_report_point(slot, r)
                elif cmd == "channel_exit":
                    if self.manager is not None:
                        self.manager.ignore_released(msg[1])
                elif cmd == "trace":
                    self._report_trace = msg[1] or []
                elif cmd == "unlock_ui":
                    self._unlock_ui()
                    self._finalize_reports()
        except queue.Empty:
            pass
        except Exception as e:
            # ★ 单个消息处理异常不能静默吞掉：之前 _ch 改名导致 AttributeError，
            #   槽位表一直空白却没有任何提示。这里至少把原因打到日志里。
            self._log(f"⚠ 界面消息处理异常: {e}")

    def _on_slot_claimed(self, slot, port):
        if self.manager is None:
            return
        ch = self.manager.channel(slot)
        self._set_slot_row(slot, ch)
        self._refresh_slots_summary()
        # 后台读身份
        d = self.cfg["dut"]

        def _read():
            try:
                ident, logs = ch.srv.read_identity(
                    d["read_mac"], 0x07, 0x90, d["read_mac_ver"], 0x05, 0x72, 1.5)
                ch.identity.update(ident)
                self.ui_q.put(("slot_identity", slot, ident,
                               [f"[槽位{slot + 1}] {x}" for x in logs]))
            except Exception as e:
                self.ui_q.put(("log", f"[槽位{slot + 1}] 读取身份异常: {e}"))

        threading.Thread(target=_read, daemon=True).start()

    def _on_slot_identity(self, slot, ident, logs):
        for line in logs:
            self._log(line)
        if self.manager is not None:
            ch = self.manager.channel(slot)
            if ch is not None and ident:
                ch.identity.update(ident)   # 兜底：不依赖后台线程是否已先写入
            self._set_slot_row(slot, ch)

    def _on_slot_released(self, slot):
        self._set_slot_row(slot, None)
        self._refresh_slots_summary()

    def _maybe_return_single(self):
        """稳定只剩 1 台时，切回单台自动化校准界面。

        防抖策略：
        - 启动 4s 内：不许自动关闭（manager 需要时间认领所有端口）
        - 0 台：继续观察（可能只是暂时拔线）
        - >1 台：放弃，不关闭
        """
        if self._running or not self._session_active or self.manager is None:
            return
        n = len(self.manager.active_channels())
        if n > 1:
            return
        if n == 0:
            self._return_timer.start(400)
            return
        # 启动期防抖：给 manager 时间认领所有设备（Windows 物理释放 + 多轮重试）
        if time.time() - self._session_started_at < 4.0:
            self._return_timer.start(400)
            return
        self._log("仅剩 1 台设备，自动返回单台自动化校准界面...")
        if callable(self.on_request_home):
            self.on_request_home()
        else:
            self.close()

    # ==================== 结果与报告 ====================
    def _adjust_res_table_height(self):
        """结果表高度随行数增长（与单通道一致），最多显示 4 行，超出后内部滚动。"""
        header_h = self.res_table.horizontalHeader().height()
        rows = self.res_table.rowCount()
        if rows == 0:
            self.res_table.setFixedHeight(header_h + 34)
        else:
            visible = min(rows, 4)
            self.res_table.setFixedHeight(header_h + visible * 34 + 4)
        if rows > 4:
            self.res_table.scrollToBottom()

    def _update_result(self, slot, idx, r):
        key = (slot, idx)
        if key not in self.res_rows:
            row = self.res_table.rowCount()
            self.res_table.insertRow(row)
            self.res_rows[key] = row
        row = self.res_rows[key]

        is_verify = r.get("is_verify", False)
        name = f"验证 {r['target']}" if is_verify else str(idx)
        bpa_v, dut_v = r.get("bpa"), r.get("dut")
        bpa_s = f"{bpa_v:.2f}" if bpa_v is not None else "--"
        dut_s = f"{dut_v:.2f}" if dut_v is not None else "--"
        diff_v = r.get("d2")
        if diff_v is None and bpa_v is not None and dut_v is not None:
            diff_v = abs(bpa_v - dut_v)
        diff_s = f"{diff_v:.2f}" if diff_v is not None else "--"
        verdict = "PASS" if r.get("pass") else "FAIL"
        color = QColor("#34C759") if r.get("pass") else QColor("#FF3B30")

        self.res_table.setItem(row, 0, self._mk_item(f"槽位{slot + 1}", bold=True))
        self.res_table.setItem(row, 1, self._mk_item(name))
        self.res_table.setItem(row, 2, self._mk_item(r.get("target", "--")))
        self.res_table.setItem(row, 3, self._mk_item(bpa_s))
        self.res_table.setItem(row, 4, self._mk_item(dut_s))
        self.res_table.setItem(row, 5, self._mk_item(diff_s))
        self.res_table.setItem(row, 6, self._mk_item(verdict, bold=True, fg=color))
        self._adjust_res_table_height()

    def _collect_report_point(self, slot, r):
        rep = self._reports.get(slot)
        if rep is None:
            return
        item = {"target": r.get("target"), "bpa": r.get("bpa"),
                "dut": r.get("dut"), "pass": r.get("pass")}
        if r.get("is_verify"):
            rep["verify"].append(item)
        else:
            rep["results"].append(item)

    def _finalize_reports(self):
        if not self._report_start_ts:
            return
        end_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        # 按槽位顺序组装各设备数据 → 合并生成一份批量报告
        channels = []
        for slot in sorted(self._reports.keys()):
            rep = self._reports[slot]
            rep["meta"]["end_time"] = end_ts
            channels.append({
                "slot": slot,
                "meta": rep["meta"],
                "results": rep["results"],
                "verify": rep["verify"],
            })
        try:
            info = report_manager.save_multi_report(
                batch_meta={
                    "tol_mmhg": self._batch_tol,
                    "start_time": self._report_start_ts,
                    "end_time": end_ts,
                    "do_verify": self._batch_do_verify,
                },
                channels=channels,
                trace=self._report_trace,
                abort_flag=self._report_aborted)
            if info.get("pdf"):
                self._log(f"📄 批量校准报告已保存（{len(channels)} 台设备）: {info['pdf']}")
            else:
                self._log("⚠ PDF 报告未生成（缺少 reportlab）")
        except Exception as e:
            self._log(f"⚠ 批量报告生成失败: {e}")
        self._report_start_ts = None

    def _update_progress(self, current, total, text):
        if total <= 0:
            total = 1
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        self.prog_percent_lbl.setText(f"{int(current / total * 100)}%")
        self.prog_status_lbl.setText(text)
        if current >= total:
            self.prog_status_lbl.setStyleSheet("color: #34C759; font-size: 12px; font-weight: bold;")
            self.progress_bar.setStyleSheet(self._prog_style("#34C759"))
        elif current > 0:
            self.prog_status_lbl.setStyleSheet("color: #0071E3; font-size: 12px; font-weight: bold;")
            self.progress_bar.setStyleSheet(self._prog_style("#0071E3"))

    def _abort_progress(self):
        self.prog_status_lbl.setText("流程已中止")
        self.prog_status_lbl.setStyleSheet("color: #FF3B30; font-size: 12px; font-weight: bold;")
        self.progress_bar.setStyleSheet(self._prog_style("#FF3B30"))

    # ==================== 压力点配置 ====================
    def _add_point_row(self, mmhg, enabled):
        if len(self.point_rows) >= 4:
            return
        row = PointRow(mmhg, enabled, self._delete_point)
        self.points_layout.addWidget(row)
        self.point_rows.append(row)
        self.btn_add.setEnabled(len(self.point_rows) < 4)

    def _add_point(self):
        self._add_point_row(150, False)

    def _delete_point(self, row):
        if row in self.point_rows:
            self.point_rows.remove(row)
            row.setParent(None)
            row.deleteLater()
            self.btn_add.setEnabled(len(self.point_rows) < 4)

    def _log(self, msg):
        self.log_txt.append(msg)

    # ==================== 页面生命周期 ====================
    def is_session_active(self):
        return self._session_active

    def is_busy(self):
        """批量校准进行中时禁止切换页面。"""
        return bool(self._running)

    def deactivate(self):
        """离开多通道页面：结束本轮会话并通知主窗口恢复侦测。"""
        self._return_timer.stop()
        remaining, ignored = self.end_session()
        try:
            if callable(self.on_session_end):
                self.on_session_end(remaining or [], ignored or [])
        except Exception:
            pass

    def shutdown(self):
        """主窗口关闭时彻底收尾，不再触发页面切换回调。"""
        if self._running:
            self.abort_evt.set()
        self._return_timer.stop()
        self.end_session()
        self.timer.stop()
        self.press_timer.stop()
