# ui_qt/main_window.py
import threading
import queue
import time
import traceback

from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QTextEdit, QFrame, QLineEdit, QCheckBox,
                               QPushButton, QMessageBox, QProgressBar)
from PySide6.QtCore import QTimer, Qt, QMetaObject, Slot, Signal
from PySide6.QtGui import QIntValidator, QAction, QDoubleValidator

import config_store
from ui_qt.widgets import GlassCard, MacButton, ShrinkLabel, device_identity_text
from device.bpa_service import BPAService
from device.dut_service import DutService
from engine.calibrator import Calibrator
from device import protocol as P
from ui_qt.dut_debug_window import DutDebugWindow
from ui_qt.about_dialog import AboutDialog
from ui_qt.semi_auto_window import SemiAutoWindow
from report import report_manager


class PointRow(QWidget):
    def __init__(self, mmhg, enabled, on_delete):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.cb = QCheckBox(); self.cb.setChecked(enabled)
        self.entry = QLineEdit(str(mmhg))
        self.entry.setFixedWidth(55)
        self.entry.setAlignment(Qt.AlignCenter)
        self.entry.setValidator(QIntValidator(20, 300))
        self.entry.setStyleSheet("QLineEdit { border: 1px solid #E5E5EA; border-radius: 6px; padding: 3px; background-color: #FFFFFF; font-weight: bold; color: #1D1D1F; }")
        unit = QLabel("mmHg"); unit.setStyleSheet("color: #6E6E73; font-size: 11px;")
        self.del_btn = QPushButton("×")
        self.del_btn.setFixedSize(20, 20)
        self.del_btn.setStyleSheet("QPushButton { background: transparent; color: #AEAEB2; font-weight: bold; border: none; font-size: 16px; } QPushButton:hover { color: #FF3B30; }")
        self.del_btn.clicked.connect(lambda: on_delete(self))
        lay.addWidget(self.cb); lay.addWidget(self.entry)
        lay.addWidget(unit); lay.addWidget(self.del_btn)

    def set_enabled_state(self, state):
        self.cb.setEnabled(state)
        self.entry.setEnabled(state)
        self.del_btn.setEnabled(state)

    def get_val(self):
        try: return int(self.entry.text())
        except Exception: return 0
    def is_checked(self): return self.cb.isChecked()


class MainWindow(QMainWindow):
    sig_update_progress = Signal(int, int, str)
    sig_abort_progress = Signal()

    def __init__(self):
        super().__init__()
        try:
            self.cfg = config_store.load()
        except Exception as e:
            QMessageBox.critical(None, "配置错误", f"config.json 加载失败:\n{e}")
            raise

        self.ui_q = queue.Queue()
        self.abort_evt = threading.Event()
        self._is_worker_running = False
        self._cleanup_thread = None

        self.bpa_srv = BPAService(self.ui_q)
        self.dut_srv = DutService(self.cfg["dut"]["baud"], self.cfg["dut"]["exit_factory"])
        self.dut_srv.ui_lost_cb = lambda: self.ui_q.put(("dut_lost",))

        self.debug_win = None
        self.semi_auto_win = None

        self.point_rows = []

        # ========== 报告数据容器 ==========
        self._report_meta = {}
        self._report_results = []
        self._report_verify = []
        self._report_start_ts = None
        self._report_aborted = False

        # ========== 设备身份缓存 ==========
        self._dev_identity = {
            "mac": "未知",
            "dut_ver": "未知",
            "dut_extra": "",
        }

        self.setWindowTitle("血压计压力传感器自动化校准")
        self.resize(900, 850)

        self.setStyleSheet("""
            QMainWindow { 
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, 
                            stop:0 #F2F6FA, stop:1 #F8F5FC); 
            }
        """)

        self._setup_menu()
        self._setup_ui()

        self.sig_update_progress.connect(self._update_progress)
        self.sig_abort_progress.connect(self._abort_progress)

        self.dut_scan_timeout = QTimer(self)
        self.dut_scan_timeout.setSingleShot(True)
        self.dut_scan_timeout.timeout.connect(self._on_dut_scan_timeout)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_queue)
        self.timer.start(50)

        self.press_timer = QTimer(self)
        self.press_timer.timeout.connect(self._update_pressure_display)
        self.press_timer.start(150)

        self.bpa_srv.connect()

        self.dut_srv.add_state_listener(self._on_dut_state)
        if self.dut_srv.ser:
            self.dut_dot.setStyleSheet("color: #34C759; font-size: 16px;")
            self.dut_lbl.setText(self.dut_srv.port)
            self.btn_exit_dut.setEnabled(True)

    def _on_dut_state(self, connected: bool, port: str):
        self.ui_q.put(("dut_state", connected, port))

    def _setup_menu(self):
        menubar = self.menuBar()
        menubar.setStyleSheet("""
            QMenuBar { background-color: transparent; color: #1D1D1F;
                font-family: 'Microsoft YaHei'; font-size: 13px; padding: 2px; }
            QMenuBar::item { padding: 4px 10px; background: transparent; border-radius: 4px; }
            QMenuBar::item:selected { background-color: #E5E5EA; }
            QMenu { background-color: #FFFFFF; border: 1px solid #E5E5EA;
                border-radius: 6px; padding: 4px; }
            QMenu::item { padding: 6px 24px 6px 12px; border-radius: 4px; }
            QMenu::item:selected { background-color: #0071E3; color: #FFFFFF; }
        """)

        dev_menu = menubar.addMenu("设备")
        act_bpa = QAction("重新连接 BPA700", self)
        act_bpa.triggered.connect(self._connect_bpa_only)
        dev_menu.addAction(act_bpa)
        act_dut = QAction("重新扫描血压计", self)
        act_dut.triggered.connect(self._connect_dut_only)
        dev_menu.addAction(act_dut)
        dev_menu.addSeparator()
        act_exit_factory = QAction("强制退出 DUT 产测", self)
        act_exit_factory.triggered.connect(self._manual_exit_factory)
        dev_menu.addAction(act_exit_factory)

        tool_menu = menubar.addMenu("工具")
        act_debug_dut = QAction("DUT 串口深度调试", self)
        act_debug_dut.triggered.connect(self._open_dut_debug)
        tool_menu.addAction(act_debug_dut)

        act_semi_auto = QAction("半自动化校准 (手动控压)", self)
        act_semi_auto.triggered.connect(self._open_semi_auto)
        tool_menu.addAction(act_semi_auto)

        # ========== 报告菜单 ==========
        report_menu = menubar.addMenu("报告")
        act_open_auto = QAction("打开自动化报告目录", self)
        act_open_auto.triggered.connect(lambda: report_manager.open_report_dir("auto"))
        report_menu.addAction(act_open_auto)
        act_open_semi = QAction("打开半自动化报告目录", self)
        act_open_semi.triggered.connect(lambda: report_manager.open_report_dir("semi"))
        report_menu.addAction(act_open_semi)

        help_menu = menubar.addMenu("帮助")
        act_about = QAction("关于本工具", self)
        act_about.triggered.connect(self._show_about)
        help_menu.addAction(act_about)

    def _open_dut_debug(self):
        if self.debug_win is not None and self.debug_win.isVisible():
            self.debug_win.activateWindow()
            self.showMinimized()
            return
        
        self.debug_win = DutDebugWindow(dut_service=self.dut_srv)
        
        # 绑定关闭恢复信号
        self.debug_win.setAttribute(Qt.WA_DeleteOnClose)
        self.debug_win.destroyed.connect(self._on_dut_debug_closed)
        
        self.debug_win.show()
        self.showMinimized()  # ★ 打开调试台后，主窗口最小化

    def _open_semi_auto(self):
        if self.semi_auto_win is not None and self.semi_auto_win.isVisible():
            self.semi_auto_win.activateWindow()
            self.showMinimized()
            return
        
        tol = self.cfg["compare"]["tol_mmhg"]
        self.semi_auto_win = SemiAutoWindow(self.dut_srv, tol, self.cfg["dut"],
                                            identity=dict(self._dev_identity))
        
        # 绑定关闭恢复信号
        self.semi_auto_win.setAttribute(Qt.WA_DeleteOnClose)
        self.semi_auto_win.destroyed.connect(self._on_semi_auto_closed)
        
        self.semi_auto_win.show()
        self.showMinimized()  # ★ 打开半自动后，主窗口最小化

    def _on_dut_debug_closed(self):
        from PySide6.QtCore import QTimer
        QTimer.singleShot(50, self._restore_from_child)

    def _on_semi_auto_closed(self):
        from PySide6.QtCore import QTimer
        QTimer.singleShot(50, self._restore_from_child)

    def _restore_from_child(self):
        # 清理引用，防止下次打开判定为已存在
        self.debug_win = None
        self.semi_auto_win = None
        
        if self.isMinimized():
            self.showNormal()
        self.activateWindow()

    def _show_about(self):
        about = AboutDialog(self)
        about.exec()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(15)

        dev_card = GlassCard(radius=14)
        dev_lay = QHBoxLayout(dev_card)
        dev_lay.setContentsMargins(20, 15, 20, 15)

        bpa_box = QVBoxLayout()
        bpa_row = QHBoxLayout()
        self.bpa_dot = QLabel("●"); self.bpa_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.bpa_lbl = QLabel("连接中..."); self.bpa_lbl.setStyleSheet("color: #6E6E73;")
        self.btn_connect_bpa = MacButton("连接 BPA", "primary")
        self.btn_connect_bpa.setFixedHeight(32)
        self.btn_connect_bpa.setEnabled(False)
        self.btn_connect_bpa.clicked.connect(self._connect_bpa_only)

        self.press_lbl = QLabel()
        self.press_lbl.setStyleSheet("color: #0071E3; margin-left: 35px; background: transparent; border: none;")
        self.press_lbl.setTextFormat(Qt.RichText)
        self.press_lbl.setText('<span style="font-size: 36px; font-weight: 900; font-family: Consolas;">0.0</span><span style="font-size: 14px; font-weight: bold; color: #6E6E73;"> mmHg</span>')

        bpa_row.addWidget(self.bpa_dot)
        bpa_row.addWidget(QLabel("<b>BPA700</b>"))
        bpa_row.addWidget(self.bpa_lbl)
        bpa_row.addWidget(self.btn_connect_bpa)
        bpa_row.addSpacing(25)
        bpa_row.addWidget(self.press_lbl)
        bpa_row.addStretch()
        bpa_box.addLayout(bpa_row)
        dev_lay.addLayout(bpa_box)
        dev_lay.addStretch()
        line = QFrame(); line.setFrameShape(QFrame.VLine); line.setStyleSheet("color: #E5E5EA;")
        dev_lay.addWidget(line)
        dev_lay.addStretch()

        dut_box = QVBoxLayout()
        dut_row = QHBoxLayout()
        self.dut_dot = QLabel("●"); self.dut_dot.setStyleSheet("color: #C7C7CC; font-size: 16px;")
        self.dut_lbl = QLabel("未识别"); self.dut_lbl.setStyleSheet("color: #6E6E73;")
        self.btn_connect_dut = MacButton("连接设备", "primary")
        self.btn_connect_dut.setFixedHeight(32)
        self.btn_connect_dut.clicked.connect(self._connect_dut_only)
        self.btn_exit_dut = MacButton("退出产测", "danger")
        self.btn_exit_dut.setFixedHeight(32)
        self.btn_exit_dut.setEnabled(False)
        self.btn_exit_dut.clicked.connect(self._manual_exit_factory)
        dut_row.addWidget(self.dut_dot)
        dut_row.addWidget(QLabel("<b>DUT 血压计</b>"))
        dut_row.addWidget(self.dut_lbl)
        dut_row.addSpacing(10)
        dut_row.addWidget(self.btn_connect_dut)
        dut_row.addWidget(self.btn_exit_dut)
        dut_box.addLayout(dut_row)
        self.dut_info = ShrinkLabel(device_identity_text(self._dev_identity),
                                    size=12, min_size=8, color="#0071E3")
        dut_box.addWidget(self.dut_info)
        dev_lay.addLayout(dut_box)
        main_layout.addWidget(dev_card)

        cfg_card = GlassCard(radius=14)
        cfg_lay = QHBoxLayout(cfg_card)
        cfg_lay.setContentsMargins(20, 15, 20, 15)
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
        main_layout.addWidget(cfg_card)

        act_lay = QHBoxLayout()
        self.btn_start = MacButton("开始校准", "primary")
        self.btn_start.setFixedSize(120, 36)
        self.btn_start.clicked.connect(self._start_cal)
        self.btn_start.setEnabled(False)

        self.btn_stop = MacButton("中止", "danger")
        self.btn_stop.setFixedSize(100, 36)
        self.btn_stop.clicked.connect(self._stop_cal)
        self.btn_stop.setEnabled(False)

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
        lbl_tol_unit = QLabel("mmHg")
        lbl_tol_unit.setStyleSheet("color: #6E6E73;")

        act_lay.addWidget(self.btn_start)
        act_lay.addWidget(self.btn_stop)
        act_lay.addSpacing(15)
        act_lay.addWidget(self.chk_verify)
        act_lay.addSpacing(15)
        act_lay.addWidget(lbl_tol)
        act_lay.addWidget(self.input_tol)
        act_lay.addWidget(lbl_tol_unit)
        act_lay.addStretch()
        main_layout.addLayout(act_lay)

        self.res_card = GlassCard(radius=14)
        self.res_lay = QVBoxLayout(self.res_card)
        self.res_lay.setContentsMargins(20, 15, 20, 15)
        self.res_lay.setSpacing(10)

        res_header_lay = QHBoxLayout()
        res_header_lay.addWidget(QLabel("<b>执行结果</b>"))

        self.prog_status_lbl = QLabel("等待开始...")
        self.prog_status_lbl.setStyleSheet("color: #6E6E73; font-size: 12px; font-weight: bold;")
        self.prog_percent_lbl = QLabel("0%")
        self.prog_percent_lbl.setStyleSheet("color: #0071E3; font-size: 12px; font-weight: bold;")

        res_header_lay.addStretch()
        res_header_lay.addWidget(self.prog_status_lbl)
        res_header_lay.addWidget(self.prog_percent_lbl)

        self.res_lay.addLayout(res_header_lay)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar { border: none; border-radius: 4px; background-color: #E5E5EA; }
            QProgressBar::chunk { border-radius: 4px; background-color: #0071E3; }
        """)
        self.res_lay.addWidget(self.progress_bar)

        self.res_rows_layout = QVBoxLayout()
        self.res_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.res_rows_layout.setSpacing(10)
        self.res_lay.addLayout(self.res_rows_layout)

        self.res_rows = {}
        main_layout.addWidget(self.res_card)

        log_card = GlassCard(radius=14)
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(20, 15, 20, 15)
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("<b>执行日志</b>"))
        log_header.addStretch()
        btn_clear_log = QPushButton("清空日志")
        btn_clear_log.setCursor(Qt.PointingHandCursor)
        btn_clear_log.setStyleSheet("QPushButton { background: transparent; color: #AEAEB2; font-size: 12px; font-weight: bold; border: none; padding: 4px 8px; } QPushButton:hover { color: #FF3B30; }")
        btn_clear_log.clicked.connect(lambda: self.log_txt.clear())
        log_header.addWidget(btn_clear_log)
        log_lay.addLayout(log_header)
        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        self.log_txt.setStyleSheet("background-color: #F8F9FB; border: 1px solid #F0F0F2; border-radius: 8px; padding: 10px; font-family: Consolas;")
        log_lay.addWidget(self.log_txt)
        main_layout.addWidget(log_card, stretch=1)

    def _lock_ui(self):
        self._is_worker_running = True
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_connect_dut.setEnabled(False)
        self.btn_exit_dut.setEnabled(True)
        self.input_tol.setEnabled(False)
        self.chk_verify.setEnabled(False)
        self.btn_add.setEnabled(False)
        for row in self.point_rows:
            row.set_enabled_state(False)

    @Slot()
    def _unlock_ui(self):
        self._is_worker_running = False
        self.btn_stop.setEnabled(False)
        self.input_tol.setEnabled(True)
        self.chk_verify.setEnabled(True)
        self.btn_add.setEnabled(len(self.point_rows) < 4)
        for row in self.point_rows:
            row.set_enabled_state(True)
        self._check_ready()

    def _finalize_auto_report(self):
        try:
            if not self._report_start_ts:
                return
            self._report_meta["end_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._report_meta["mac"] = self._report_meta.get("mac", "未知")
            info = report_manager.save_auto_report(
                meta=self._report_meta,
                results=self._report_results,
                verify_results=self._report_verify,
                abort_flag=self._report_aborted,
            )
            self._log(f"📄 自动化校准报告已保存: {info['html']}")
            if info.get("pdf"):
                self._log(f"📄 PDF 报告: {info['pdf']}")
            else:
                self._log("⚠ PDF 未生成（缺少 reportlab 依赖），HTML/JSON 报告不受影响")
            self._report_start_ts = None
        except Exception as e:
            self._log(f"⚠ 生成自动化报告失败: {e}")

    def _apply_disconnected_ui(self):
        self.dut_dot.setStyleSheet("color: #C7C7CC; font-size: 16px;")
        self.dut_lbl.setText("未识别")
        self._dev_identity["mac"] = "未知"
        self._dev_identity["dut_ver"] = "未知"
        self._dev_identity["dut_extra"] = ""
        self.dut_info.setText(device_identity_text(self._dev_identity))
        self.btn_exit_dut.setEnabled(False)
        self._check_ready()

    @Slot(int, int, str)
    def _update_progress(self, current, total, text):
        if total <= 0: total = 1
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        pct = int((current / total) * 100)
        self.prog_percent_lbl.setText(f"{pct}%")
        self.prog_status_lbl.setText(text)

        if current >= total:
            self.prog_status_lbl.setStyleSheet("color: #34C759; font-size: 12px; font-weight: bold;")
            self.progress_bar.setStyleSheet("QProgressBar { border: none; border-radius: 4px; background-color: #E5E5EA; } QProgressBar::chunk { border-radius: 4px; background-color: #34C759; }")
        elif current > 0:
            self.prog_status_lbl.setStyleSheet("color: #0071E3; font-size: 12px; font-weight: bold;")
            self.progress_bar.setStyleSheet("QProgressBar { border: none; border-radius: 4px; background-color: #E5E5EA; } QProgressBar::chunk { border-radius: 4px; background-color: #0071E3; }")

    @Slot()
    def _abort_progress(self):
        self.prog_status_lbl.setText("流程已中止")
        self.prog_status_lbl.setStyleSheet("color: #FF3B30; font-size: 12px; font-weight: bold;")
        self.progress_bar.setStyleSheet("QProgressBar { border: none; border-radius: 4px; background-color: #E5E5EA; } QProgressBar::chunk { border-radius: 4px; background-color: #FF3B30; }")

    def _start_cal(self):
        while self.res_rows_layout.count() > 0:
            item = self.res_rows_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)
                item.widget().deleteLater()
        self.res_rows.clear()

        self._report_results = []
        self._report_verify = []
        self._report_aborted = False
        self._report_start_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        
        self._report_meta = {
            "mac": self._dev_identity.get("mac", "未知"),
            "dut_ver": self._dev_identity.get("dut_ver", "未知"),
            "dut_extra": self._dev_identity.get("dut_extra", ""),
            "dut_port": self.dut_srv.port or "",
            "tol_mmhg": float(self.input_tol.text() or self.cfg["compare"]["tol_mmhg"]),
            "start_time": self._report_start_ts,
            "end_time": "",
            "do_verify": self.chk_verify.isChecked(),
        }

        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.prog_percent_lbl.setText("0%")
        self.prog_status_lbl.setText("正在初始化...")
        self.prog_status_lbl.setStyleSheet("color: #FF9500; font-size: 12px; font-weight: bold;")
        self.progress_bar.setStyleSheet("QProgressBar { border: none; border-radius: 4px; background-color: #E5E5EA; } QProgressBar::chunk { border-radius: 4px; background-color: #0071E3; }")

        for row in self.point_rows:
            row.cfg_ref = {"mmhg": row.get_val(), "enabled": row.is_checked()}
        self.cfg["points"] = [row.cfg_ref for row in self.point_rows if row.cfg_ref["mmhg"] > 0]

        if not any(p["enabled"] for p in self.cfg["points"]):
            self._log("请至少勾选一个压力点")
            self._report_start_ts = None
            return

        try:
            tol_val = float(self.input_tol.text())
            if tol_val <= 0:
                self._log("容差必须大于 0")
                self._report_start_ts = None
                return
            self.cfg["compare"]["tol_mmhg"] = tol_val
            self._report_meta["tol_mmhg"] = tol_val
            self._log(f"当前判定容差设置为: {tol_val} mmHg")
        except ValueError:
            self._log("容差输入无效，请检查")
            self._report_start_ts = None
            return

        do_verify = self.chk_verify.isChecked()
        self._lock_ui()
        self.abort_evt.clear()

        enabled_count = sum(1 for p in self.cfg["points"] if p.get("enabled"))
        total_steps = enabled_count + (2 if do_verify else 0)

        def worker():
            try:
                cal = Calibrator(self.cfg, self.bpa_srv, self.dut_srv, self.ui_q,
                                 self.abort_evt, do_verify=do_verify)

                cal.sig.progress_bar.connect(self.sig_update_progress)

                cal.run()

                if do_verify and not self.abort_evt.is_set():
                    self.ui_q.put(("progress", "\n==== 开始 80/270 压力验证 ===="))
                    self._run_boundary_verification(total_steps, enabled_count)

                    if not self.abort_evt.is_set():
                        self.ui_q.put(("progress", "验证结束，正在发送停止传感器命令 (0x67)..."))
                        if self.dut_srv.ser:
                            try:
                                self.dut_srv.write(bytes.fromhex(self.cfg["dut"]["stop_cmd"]))
                            except Exception:
                                pass
                            time.sleep(self.cfg["timing"]["dut_cmd_delay"])
                        self.ui_q.put(("progress", "正在自动退出产测..."))
                        try:
                            self.dut_srv.exit_factory(close_port=True)
                        except Exception:
                            pass
                    self.ui_q.put(("dut_disconnected",))

            except Exception as e:
                err_trace = traceback.format_exc()
                self.ui_q.put(("error", f"线程崩溃: {e}\n{err_trace}"))
                try:
                    if self.dut_srv.ser:
                        self.dut_srv.exit_factory(close_port=True)
                except Exception:
                    pass
                self.ui_q.put(("dut_disconnected",))
            finally:
                self.ui_q.put(("unlock_ui",))

        threading.Thread(target=worker, daemon=True).start()

    def _run_boundary_verification(self, total, start_current):
        """在 worker 线程执行；进度只通过 sig_update_progress 回到 UI，不直接读控件。"""
        verify_points = [80, 270]
        tol = self.cfg["compare"]["tol_mmhg"] + 0.5
        all_pass = True
        current = start_current

        for target in verify_points:
            if self.abort_evt.is_set():
                break

            if not self.dut_srv.ser:
                self.ui_q.put(("progress", "⚠ DUT 已掉线，终止压力验证。"))
                all_pass = False
                break

            self.ui_q.put(("progress", f"▶ 正在验证压力点 {target} mmHg..."))

            if not self.bpa_srv.start_pressurize(target,
                                                max_hold_sec=self.cfg["timing"]["pressurize_max_hold"],
                                                abort_evt=self.abort_evt):
                self.ui_q.put(("progress", f"❌ 验证环节 {target} 加压失败"))
                all_pass = False
                continue

            time.sleep(0.3)
            bpa_actual = self.bpa_srv.current_pressure

            if bpa_actual < target - 10:
                time.sleep(1.0)
                bpa_actual = self.bpa_srv.current_pressure
                if bpa_actual < target - 10:
                    self.ui_q.put(("progress", f"❌ 验证环节 {target} BPA采样异常 (当前 {bpa_actual:.1f})，跳过对比"))
                    try: self.bpa_srv.stop_pressure(abort_evt=self.abort_evt)
                    except Exception: pass
                    all_pass = False
                    r = {"target": target, "bpa": bpa_actual, "dut": None, "pass": False, "is_verify": True}
                    self.ui_q.put(("point", 1000 + target, 2, r))

                    current += 1
                    self.sig_update_progress.emit(current, total, f"验证 {target} 完成 (异常)")
                    continue

            dut_reply = None
            try:
                self.dut_srv.clear_rx()
                self.dut_srv.write(bytes.fromhex(self.cfg["dut"]["start_cmd"]))
                time.sleep(0.3)
                fr = self.dut_srv.wait_frame(0x07, 0x65, timeout=2.0, abort_evt=self.abort_evt)
                dut_reply = P.parse_read_pressure(fr)
            except Exception as e:
                self.ui_q.put(("progress", f"❌ 验证环节 {target} 通讯异常: {e}"))
            finally:
                try: self.bpa_srv.stop_pressure(abort_evt=self.abort_evt)
                except Exception: pass

            if dut_reply is None:
                self.ui_q.put(("progress", f"❌ 验证环节 {target} 读取超时或失败"))
                r = {"target": target, "bpa": bpa_actual, "dut": None, "pass": False, "is_verify": True}
                all_pass = False
            else:
                diff = abs(bpa_actual - dut_reply)
                passed = diff <= tol
                if not passed: all_pass = False
                self.ui_q.put(("progress",
                    f"  验证回读: DUT={dut_reply:.1f} / BPA={bpa_actual:.1f}，偏差 {diff:.1f} -> "
                    f"{'✓ 合格' if passed else '✗ 超差'}"))
                r = {"target": target, "bpa": bpa_actual, "dut": dut_reply,
                     "pass": passed, "is_verify": True}

            self.ui_q.put(("point", 1000 + target, 2, r))

            current += 1
            self.sig_update_progress.emit(current, total, f"验证 {target} 完成")

            wait = self.bpa_srv.get_wait_stable_time()
            if wait > 0:
                time.sleep(wait)

        if not self.abort_evt.is_set():
            final_verdict = "✅ 压力验证全部通过" if all_pass else "❌ 压力验证存在失败"
            self.ui_q.put(("progress", f"==== 80/270 压力验证结束: {final_verdict} ====\n"))

        return all_pass

    def _stop_cal(self):
        self.abort_evt.set()
        self._report_aborted = True
        self._log("正在中止，等待当前步骤安全退出...")
        # ★ UI 解锁只由 worker 的 unlock_ui 驱动，避免旧线程未收尾就能再次启动
        self.sig_abort_progress.emit()

    def _poll_queue(self):
        try:
            while True:
                msg = self.ui_q.get_nowait()
                cmd = msg[0]
                if cmd == "bpa_status":
                    _, ok, text = msg
                    if ok == "connected":
                        self.bpa_dot.setStyleSheet("color: #34C759; font-size: 16px;")
                        self.bpa_lbl.setText(text)
                        self.btn_connect_bpa.setEnabled(True)
                        self._log("BPA700 连接成功，实时采样已开启")
                        self._check_ready()
                    elif ok == "connecting":
                        self.bpa_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
                        self.bpa_lbl.setText(text)
                    else:
                        self.bpa_dot.setStyleSheet("color: #FF3B30; font-size: 16px;")
                        self.bpa_lbl.setText(text)
                        self.btn_connect_bpa.setEnabled(True)
                        self._check_ready()
                elif cmd == "bpa_lost":
                    self.bpa_dot.setStyleSheet("color: #FF3B30; font-size: 16px;")
                    self.bpa_lbl.setText("已断开")
                    self._check_ready()
                elif cmd == "dut_state":
                    _, connected, port = msg
                    if connected:
                        self.dut_dot.setStyleSheet("color: #34C759; font-size: 16px;")
                        self.dut_lbl.setText(port)
                        self.btn_exit_dut.setEnabled(True)
                    else:
                        self._apply_disconnected_ui()
                elif cmd == "dut_ok":
                    _, port, ident, logs = msg
                    if self.dut_scan_timeout.isActive():
                        self.dut_scan_timeout.stop()
                    self._log(f"DUT 连接成功: {port}")
                    for line in logs:
                        self._log(line)
                    self._dev_identity.update(ident)
                    self.dut_info.setText(device_identity_text(self._dev_identity))
                    self._check_ready()
                elif cmd in ("dut_disconnected", "dut_lost"):
                    self._apply_disconnected_ui()
                    if cmd == "dut_lost":
                        self._log("⚠ DUT 已断开，请检查连接")
                elif cmd == "unlock_ui":
                    self._unlock_ui()
                    self._finalize_auto_report()
                elif cmd == "progress":
                    self._log(msg[1])
                elif cmd == "log":
                    self._log(msg[1])
                elif cmd == "point":
                    _, idx, total, r = msg
                    self._update_result(idx, r)
                    if r.get("is_verify"):
                        self._report_verify.append({
                            "target": r.get("target"),
                            "bpa": r.get("bpa"),
                            "dut": r.get("dut"),
                            "pass": r.get("pass"),
                        })
                    else:
                        self._report_results.append({
                            "target": r.get("target"),
                            "bpa": r.get("bpa"),
                            "dut": r.get("dut"),
                            "pass": r.get("pass"),
                        })
                elif cmd == "error":
                    self._log(f"引擎报错: {msg[1]}")
                    # worker 随后会发 dut_disconnected / unlock_ui，这里不再抢先解锁
                    self.sig_abort_progress.emit()
        except queue.Empty:
            pass

    def _update_result(self, idx, r):
        if idx not in self.res_rows:
            container = QFrame()
            container.setStyleSheet("QFrame { border: none; border-radius: 8px; }")
            lay = QHBoxLayout(container)
            lay.setContentsMargins(15, 8, 15, 8)

            is_verify = r.get("is_verify", False)
            if is_verify:
                display_name = f"【验证】{r['target']} mmHg"
            else:
                display_name = f"第 {idx} 个压力点 ({r['target']} mmHg)"

            lbl_name = QLabel(display_name)
            lbl_name.setFixedWidth(200)
            lbl_name.setStyleSheet("color: #1D1D1F; font-weight: bold; border: none; background: transparent;")

            lbl_bpa = QLabel("BPA: -")
            lbl_bpa.setFixedWidth(120)
            lbl_bpa.setStyleSheet("border: none; background: transparent; color: #333333;")

            lbl_dut = QLabel("DUT: -")
            lbl_dut.setFixedWidth(120)
            lbl_dut.setStyleSheet("border: none; background: transparent; color: #333333;")

            lbl_res = QLabel("-")
            lbl_res.setFixedWidth(60)
            lbl_res.setAlignment(Qt.AlignCenter)

            lay.addWidget(lbl_name); lay.addWidget(lbl_bpa); lay.addWidget(lbl_dut)
            lay.addStretch(); lay.addWidget(lbl_res)

            self.res_rows_layout.addWidget(container)
            self.res_rows[idx] = {"container": container, "bpa": lbl_bpa, "dut": lbl_dut, "res": lbl_res}

        w = self.res_rows[idx]
        bpa_str = f"{r['bpa']:.1f}" if r['bpa'] is not None else "ERR"
        dut_str = f"{r['dut']:.1f}" if r['dut'] is not None else "ERR"
        w["bpa"].setText(f"BPA: {bpa_str}")
        w["dut"].setText(f"DUT: {dut_str}")

        if r["pass"]:
            w["container"].setStyleSheet("QFrame { background-color: #F0FDF4; border-radius: 8px; border: none; }")
            w["res"].setText("PASS")
            w["res"].setStyleSheet("""
                QLabel {
                    color: #166534; 
                    font-weight: bold; 
                    background-color: #DCFCE7; 
                    border: 2px solid #DCFCE7; 
                    border-radius: 6px; 
                    padding: 1px 6px;
                }
            """)
        else:
            w["container"].setStyleSheet("QFrame { background-color: #FEF2F2; border-radius: 8px; border: none; }")
            w["res"].setText("FAIL")
            w["res"].setStyleSheet("""
                QLabel {
                    color: #991B1B; 
                    font-weight: bold; 
                    background-color: #FEE2E2; 
                    border: 2px solid #FEE2E2; 
                    border-radius: 6px; 
                    padding: 1px 6px;
                }
            """)
        w["container"].update()

    def _connect_bpa_only(self):
        self.btn_connect_bpa.setEnabled(False)
        self.bpa_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.bpa_lbl.setText("连接中...")
        try:
            self.bpa_srv._sdk.BPAFree()
        except Exception:
            pass
        self.bpa_srv.is_connected = False
        self.bpa_srv._init_done = False
        self.bpa_srv.connect()

    def _connect_dut_only(self):
        if self.dut_srv.ser:
            self._log(f"已连接 {self.dut_srv.port}，无需重复扫描")
            return

        if self.dut_srv.is_watching:
            self._log("扫描已由其他界面启动，成功后本界面会自动同步连接状态")
            return

        self._log("正在扫描并进入产测...")
        self.dut_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.dut_lbl.setText("正在扫描...")
        self.dut_info.setText(device_identity_text(self._dev_identity))

        enter_cmd = bytes.fromhex(self.cfg["dut"]["enter_factory"])

        def on_success(port):
            # ★ 身份读取在扫描线程完成，避免在主线程阻塞最多 3 秒
            ident, logs = self._read_dut_identity()
            self.ui_q.put(("dut_ok", port, ident, logs))
        def on_log(msg):
            self.ui_q.put(("log", msg))

        ok = self.dut_srv.start_watcher(enter_cmd, on_success, on_log)
        if not ok:
            self._log("扫描已由其他界面启动，成功后本界面会自动同步连接状态")
            return

        self.dut_scan_timeout.start(20000)

    def _read_dut_identity(self):
        """读取 MAC / 固件版本，必须在扫描线程中调用（串口阻塞操作）。"""
        ident = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        logs = []
        try:
            # 读 MAC (0x90)
            mac_fr = self.dut_srv.send_cmd(self.cfg["dut"]["read_mac"], 0x07, 0x90, 1.5)
            if mac_fr:
                mac_info = P.parse_mac(mac_fr)
                if mac_info:
                    ident["mac"] = mac_info.get("mac", "未知")
                    logs.append(f"DUT MAC 识别成功: {ident['mac']}")
                else:
                    logs.append("⚠ 0x90 回帧解析失败，MAC 记为未知")
            else:
                logs.append("⚠ 0x90 无回帧，MAC 记为未知")

            # 读版本 (0x72)
            ver_fr = self.dut_srv.send_cmd(self.cfg["dut"]["read_mac_ver"], 0x05, 0x72, 1.5)
            if ver_fr:
                ver_info = P.parse_mac_version(ver_fr)
                if ver_info:
                    ident["dut_ver"] = ver_info.get("ver_num", "未知")
                    ident["dut_extra"] = ver_info.get("extra_str", "")
                    logs.append(f"DUT 版本: {ident['dut_ver']} | 扩展: {ident['dut_extra']}")
                else:
                    logs.append("⚠ 0x72 回帧解析失败，版本记为未知")
            else:
                logs.append("⚠ 0x72 无回帧（DUT 可能不支持读版本），版本记为未知")
        except Exception as e:
            logs.append(f"⚠ 读取 DUT 身份异常: {e}")
        return ident, logs

    def _on_dut_scan_timeout(self):
        if self.dut_srv.ser:
            return
        self.dut_srv.stop_watcher()
        self.dut_srv.close()
        self.dut_dot.setStyleSheet("color: #FF3B30; font-size: 16px;")
        self.dut_lbl.setText("扫描未完成")
        self._log("扫描未完成（20 秒），可再次点击扫描重试")

    def _manual_exit_factory(self):
        self.abort_evt.set()
        # ★ 校准线程还在跑时，解锁交给它的 unlock_ui，避免并发启动
        if not self._is_worker_running:
            self._unlock_ui()
            self._apply_disconnected_ui()
        self.sig_abort_progress.emit()
        self._log("正在退出产测（全局）...")

        def cleanup():
            try:
                if self.dut_srv.ser:
                    self.dut_srv.exit_factory(close_port=True)
            except Exception as e:
                self.ui_q.put(("log", f"退出产测异常: {e}"))
            finally:
                self.ui_q.put(("dut_disconnected",))
                self.ui_q.put(("log", "已退出产测，串口已断开"))

        if self._cleanup_thread and self._cleanup_thread.is_alive():
            return
        self._cleanup_thread = threading.Thread(target=cleanup, daemon=True)
        self._cleanup_thread.start()

    def _update_pressure_display(self):
        if self.bpa_srv.is_connected:
            val = self.bpa_srv.current_pressure
            self.press_lbl.setText(
                f'<span style="font-size: 36px; font-weight: 900; font-family: Consolas;">{val:.1f}</span>'
                f'<span style="font-size: 14px; font-weight: bold; color: #6E6E73;"> mmHg</span>'
            )

    def _check_ready(self):
        if self._is_worker_running:
            self.btn_start.setEnabled(False)
            return
        self.btn_start.setEnabled(self.bpa_srv.is_connected and self.dut_srv.ser is not None)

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

    def closeEvent(self, event):
        self.abort_evt.set()
        self.timer.stop()
        self.press_timer.stop()
        self.dut_scan_timeout.stop()
        if self.debug_win:
            try: self.debug_win.close()
            except Exception: pass
        if self.semi_auto_win:
            try: self.semi_auto_win.close()
            except Exception: pass
        try:
            self.dut_srv.remove_state_listener(self._on_dut_state)
        except Exception:
            pass
        try: self.dut_srv.close()
        except Exception: pass
        try: self.bpa_srv.close()
        except Exception: pass
        event.accept()