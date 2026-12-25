# ui_qt/main_window.py
import os
import threading
import queue
import time
import traceback

from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QTextEdit, QFrame, QLineEdit, QCheckBox,
                               QPushButton, QMessageBox, QProgressBar,
                               QTableWidget, QTableWidgetItem, QHeaderView,
                               QAbstractItemView, QSizePolicy, QStackedWidget)
from PySide6.QtCore import QTimer, Qt, QMetaObject, Slot, Signal
from PySide6.QtGui import QIntValidator, QAction, QDoubleValidator, QColor, QFont

import config_store
from version import APP_VERSION
from ui_qt.widgets import (GlassCard, MacButton, ShrinkLabel,
                           device_identity_text, PointRow, NavButton)
from ui_qt.app_icon import generate_bpa_icon
from device.bpa_service import BPAService
from device.dut_service import DutService
from device.port_blacklist import BLACKLIST
from device.multi_dut import DutDetector
from engine.calibrator import Calibrator
from device import protocol as P
from ui_qt.dut_debug_window import DutDebugWindow
from ui_qt.about_dialog import AboutDialog
from ui_qt.semi_auto_window import SemiAutoWindow
from ui_qt.multi_window import MultiWindow
from ui_qt.firmware_page import FirmwarePage
from ui_qt.deflation_page import DeflationPage
from ui_qt.static_pressure_page import StaticPressurePage
from ui_qt.chip_burn_page import ChipBurnPage
from report import report_manager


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
        self._worker_thread = None
        self._cleanup_thread = None

        self.bpa_srv = BPAService(self.ui_q)
        self.bpa_srv.configure_timing(self.cfg.get("timing", {}))
        self.dut_srv = DutService(self.cfg["dut"]["baud"], self.cfg["dut"]["exit_factory"],
                                  self.cfg["dut"]["enter_factory"],
                                  self.cfg["dut"].get("read_mac", ""),
                                  self.cfg["dut"].get("read_mac_ver", ""))
        self.dut_srv.ui_lost_cb = lambda: self.ui_q.put(("dut_lost",))

        # 页面实例：懒加载后常驻 QStackedWidget，切页不销毁
        self.debug_page = None
        self.semi_auto_page = None
        self.multi_page = None
        self.firmware_page = None
        self.deflation_page = None
        self.static_page = None
        self.chip_page = None
        self._pages = {}
        self._current_page = 0
        self._switching = False
        self._closing = False
        self._pending_multi = False

        # ========== 多设备侦测：DUT >= 2 台时自动切换到多通道模式 ==========
        self.detector = DutDetector(
            self.cfg["dut"]["baud"], self.cfg["dut"]["enter_factory"],
            on_event=lambda *a: self.ui_q.put(a),
            get_owned_ports=self._owned_dut_ports,
            exit_cmd_hex=self.cfg["dut"]["exit_factory"],
            mac_cmd_hex=self.cfg["dut"].get("read_mac", ""),
            ver_cmd_hex=self.cfg["dut"].get("read_mac_ver", ""))

        self.point_rows = []

        # ========== 报告数据容器 ==========
        self._report_meta = {}
        self._report_results = []
        self._report_verify = []
        self._report_trace = []
        self._report_start_ts = None
        self._report_aborted = False

        # ========== 设备身份缓存 ==========
        self._dev_identity = {
            "mac": "未知",
            "dut_ver": "未知",
            "dut_extra": "",
        }
        self._identity_reading = False
        self._want_identity = False
        self._identity_retry = 0
        self._last_identity_ts = 0.0
        self._exit_in_progress = False       # 手动退出产测进行中，期间禁止自动接管端口
        self._auto_connect_block_until = 0.0  # 退出后短暂抑制自动连接，吞掉队列里的过期通知
        self._multi_cooldown_until = 0.0      # 刚从多通道退回单通道后的冷却期，防"开了又关"抖动
        # 身份兜底定时器：只要已连接但还没读到 MAC/版本，就周期性重试
        self.identity_timer = QTimer(self)
        self.identity_timer.timeout.connect(self._auto_identity_refresh)

        self.setWindowTitle("血压计综合测试系统")
        self.resize(1440, 920)
        self.setMinimumWidth(1360)

        self.setStyleSheet("""
            QMainWindow { 
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, 
                            stop:0 #F2F6FA, stop:1 #F8F5FC); 
            }
        """)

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
            self._identity_retry = 0
            self.identity_timer.start(2500)
            QTimer.singleShot(600, self._auto_identity_refresh)

        self.detector.start()

    # ==================== 多通道模式切换 ====================
    def _owned_dut_ports(self):
        if self.dut_srv.ser is not None and self.dut_srv.port:
            return {self.dut_srv.port}
        return set()

    # ==================== 页面切换 ====================
    def _set_nav_active(self, index):
        for i, btn in ((0, self.nav_home), (1, self.nav_semi),
                       (2, self.nav_multi), (3, self.nav_debug),
                       (4, self.nav_firmware), (5, self.nav_deflation),
                       (6, self.nav_chip), (7, self.nav_static)):
            btn.set_active(i == index)

    def _on_nav_clicked(self, index):
        self._switch_page(index)

    def _current_page_busy(self):
        if self._current_page == 0:
            return self._is_worker_running
        if self._current_page == 1:
            return self.semi_auto_page is not None and self.semi_auto_page.is_busy()
        if self._current_page == 2:
            return self.multi_page is not None and self.multi_page.is_busy()
        if self._current_page == 3:
            return self.debug_page is not None and self.debug_page.is_busy()
        if self._current_page == 4:
            return self.firmware_page is not None and self.firmware_page.is_busy()
        if self._current_page == 5:
            return self.deflation_page is not None and self.deflation_page.is_busy()
        if self._current_page == 6:
            return self.chip_page is not None and self.chip_page.is_busy()
        if self._current_page == 7:
            return self.static_page is not None and self.static_page.is_busy()
        return False

    def _is_multi_session_active(self):
        return self.multi_page is not None and self.multi_page.is_session_active()

    def _ensure_page(self, index):
        if index in self._pages:
            return self._pages[index]
        if index == 1:
            tol = self.cfg["compare"]["tol_mmhg"]
            page = SemiAutoWindow(self.dut_srv, tol, self.cfg["dut"],
                                  identity=dict(self._dev_identity),
                                  on_full_rescan=self._prepare_full_rescan)
            self.semi_auto_page = page
        elif index == 2:
            page = MultiWindow(self.cfg, self.bpa_srv,
                               on_session_end=self._on_multi_session_end,
                               on_request_home=self._on_multi_request_home,
                               on_reconnect_bpa=self._connect_bpa_only)
            self.multi_page = page
        elif index == 4:
            page = FirmwarePage()
            self.firmware_page = page
        elif index == 5:
            page = DeflationPage()
            self.deflation_page = page
        elif index == 7:
            page = StaticPressurePage(self.dut_srv, self.cfg["dut"],
                                      self.cfg.get("timing", {}))
            self.static_page = page
        elif index == 6:
            page = ChipBurnPage()
            self.chip_page = page
        else:
            page = DutDebugWindow(dut_service=self.dut_srv,
                                  on_full_rescan=self._prepare_full_rescan)
            self.debug_page = page
        self._pages[index] = page
        self.stack.addWidget(page)
        return page

    def _switch_page(self, index):
        if self._closing or self._switching:
            return
        if index == self._current_page:
            return
        if self._current_page_busy():
            QMessageBox.information(
                self, "无法切换",
                "当前任务正在进行中，请等待完成或先中止后再切换页面。")
            return
        # 先处理离开当前页面的资源收尾
        if self._current_page == 2 and self.multi_page is not None:
            self.multi_page.deactivate()
        elif self._current_page == 4 and self.firmware_page is not None:
            self.firmware_page.release_connection()
            try:
                self.detector.resume()
            except Exception:
                pass
        elif self._current_page == 5 and self.deflation_page is not None:
            self.deflation_page.deactivate()
            if index != 7:
                self._resume_main_bpa()
        elif self._current_page == 6 and self.chip_page is not None:
            self.chip_page.deactivate()
            try:
                self.detector.resume()
            except Exception:
                pass
        elif self._current_page == 7 and self.static_page is not None:
            self.static_page.deactivate()
            if index != 5:
                self._resume_main_bpa()
        if index == 2:
            self._enter_multi_mode()
            return
        if index == 4:
            self._enter_firmware_mode()
            return
        if index == 5:
            self._enter_deflation_mode()
            return
        if index == 6:
            self._enter_chip_mode()
            return
        if index == 7:
            self._enter_static_mode()
            return
        page = self._ensure_page(index)
        self._current_page = index
        self.stack.setCurrentWidget(page)
        self._set_nav_active(index)
        if hasattr(page, "refresh_on_show"):
            page.refresh_on_show()

    def _enter_multi_mode(self):
        """切换到多产品批量校准页面：释放单通道串口（设备保持产测态）并启动会话。

        ★ Windows 串口物理关闭通常在 ~200ms 内完成，这里给 250ms 保险。
        同时暂停侦测器，避免它在物理释放期间抢先重新探测/接管端口。
        """
        if self._closing or self._switching:
            return
        if self._current_page == 2 and self._is_multi_session_active():
            return
        if self._is_worker_running:
            # 单通道校准进行中：延后到流程结束再切换
            self._pending_multi = True
            self._log("检测到多台设备，将在当前校准结束后切换到多通道模式")
            return
        self._switching = True
        self.dut_scan_timeout.stop()
        self._want_identity = False
        try:
            self.dut_srv.stop_watcher()
        except Exception:
            pass
        try:
            self.dut_srv.close()     # 仅关串口，设备保持产测状态
        except Exception:
            pass
        self._apply_disconnected_ui()
        # ★ 暂停侦测器：close() 后 250ms 内物理关闭未完成，侦测器若继续探测会
        # 得到"被占用"并刷日志。等多通道页面起来后再 resume。
        self.detector.pause()

        def _open_multi_later():
            self._switching = False
            if self._closing:
                return
            try:
                self.detector.resume()
            except Exception:
                pass
            page = self._ensure_page(2)
            self._current_page = 2
            self.stack.setCurrentWidget(page)
            self._set_nav_active(2)
            page.begin_session()

        QTimer.singleShot(250, _open_multi_later)

    def _enter_firmware_mode(self):
        """切换到固件升级页面：先释放 DUT 串口并暂停侦测器，避免串口抢占。"""
        if self._closing or self._switching:
            return
        if self._current_page == 4:
            return
        self._switching = True
        self._auto_connect_block_until = time.time() + 3.0
        self.dut_scan_timeout.stop()
        self._want_identity = False
        try:
            self.dut_srv.stop_watcher()
        except Exception:
            pass
        try:
            self.dut_srv.close()
        except Exception:
            pass
        self._apply_disconnected_ui()
        self.detector.pause()

        def _open_firmware_later():
            self._switching = False
            if self._closing:
                return
            page = self._ensure_page(4)
            self._current_page = 4
            self.stack.setCurrentWidget(page)
            self._set_nav_active(4)
            page.refresh_on_show()

        QTimer.singleShot(250, _open_firmware_later)

    def _enter_chip_mode(self):
        """切换到芯片烧录台：先释放 DUT 串口并暂停侦测器，避免串口抢占。"""
        if self._closing or self._switching:
            return
        if self._current_page == 6:
            return
        self._switching = True
        self._auto_connect_block_until = time.time() + 3.0
        self.dut_scan_timeout.stop()
        self._want_identity = False
        try:
            self.dut_srv.stop_watcher()
        except Exception:
            pass
        try:
            self.dut_srv.close()
        except Exception:
            pass
        self._apply_disconnected_ui()
        self.detector.pause()

        def _open_chip_later():
            self._switching = False
            if self._closing:
                return
            page = self._ensure_page(6)
            self._current_page = 6
            self.stack.setCurrentWidget(page)
            self._set_nav_active(6)
            page.refresh_on_show()

        QTimer.singleShot(250, _open_chip_later)

    def _enter_deflation_mode(self):
        """切换到慢气阀测试页：先释放主 BPAService，把 BPA700 交给页面 SDK。"""
        if self._closing or self._switching:
            return
        if self._current_page == 5:
            return
        self._switching = True
        try:
            self.bpa_srv.close()
        except Exception:
            pass
        self.bpa_dot.setStyleSheet("color: #C7C7CC; font-size: 16px;")
        self.bpa_lbl.setText("已释放（慢气阀测试占用）")
        self.btn_connect_bpa.setEnabled(False)
        self._check_ready()

        def _open_deflation_later():
            self._switching = False
            if self._closing:
                return
            page = self._ensure_page(5)
            self._current_page = 5
            self.stack.setCurrentWidget(page)
            self._set_nav_active(5)
            page.refresh_on_show()

        QTimer.singleShot(300, _open_deflation_later)

    def _enter_static_mode(self):
        """切换到静态压测试页：先释放主 BPAService，把 BPA700 交给页面。"""
        if self._closing or self._switching:
            return
        if self._current_page == 7:
            return
        self._switching = True
        try:
            self.bpa_srv.close()
        except Exception:
            pass
        self.bpa_dot.setStyleSheet("color: #C7C7CC; font-size: 16px;")
        self.bpa_lbl.setText("已释放（静态压测试占用）")
        self.btn_connect_bpa.setEnabled(False)
        self._check_ready()

        def _open_static_later():
            self._switching = False
            if self._closing:
                return
            page = self._ensure_page(7)
            self._current_page = 7
            self.stack.setCurrentWidget(page)
            self._set_nav_active(7)
            page.refresh_on_show()

        QTimer.singleShot(300, _open_static_later)

    def _resume_main_bpa(self):
        """慢气阀测试页释放 BPA700 后，恢复主 BPAService 连接。"""
        if self._closing:
            return
        self.bpa_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.bpa_lbl.setText("连接中...")
        self.btn_connect_bpa.setEnabled(False)
        try:
            self.bpa_srv.connect()
        except Exception:
            pass

    def _on_multi_request_home(self):
        """多通道页仅剩 1 台设备时，请求切回自动化校准页。"""
        if self._closing or self._current_page != 2:
            return
        self._switch_page(0)

    def _on_multi_session_end(self, remaining_ports, ignored_ports):
        """多通道会话结束：恢复侦测，按需自动重连仅剩的一台设备。"""
        # 多通道刚结束：短时间内不再自动进入（防"闪窗"循环）
        self._multi_cooldown_until = time.time() + 4.0
        if self._closing:
            return
        try:
            self.detector.ignore_ports(ignored_ports)
            self.detector.resume()
        except Exception:
            pass
        if len(remaining_ports) == 1:
            port = remaining_ports[0]
            self._log(f"已返回单通道模式，重连 {port} ...")

            def _reconnect_later():
                if self._closing or self._switching or self._current_page in (4, 5, 6):
                    return
                try:
                    self.dut_srv.clear_released(port)
                    self._connect_dut_only()
                except Exception:
                    pass

            QTimer.singleShot(250, _reconnect_later)

    def _on_dut_state(self, connected: bool, port: str):
        self.ui_q.put(("dut_state", connected, port))

    def _prepare_full_rescan(self):
        """清空非产测端口记录并重置侦测器扫描状态，供各页面全量重扫入口复用。"""
        try:
            BLACKLIST.clear()
            self.detector.reset_scan_state()
        except Exception:
            pass
        self._log("已清空非产测端口记录，开始全量重扫")

    def _open_dut_debug(self):
        self._switch_page(3)

    def _open_semi_auto(self):
        self._switch_page(1)

    def _show_about(self):
        about = AboutDialog(self)
        about.exec()

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(180)
        sidebar.setStyleSheet("""
            QFrame#sidebar { background-color: #FFFFFF; border-right: 1px solid #E5E5EA; }
            QLabel#sidebarTitle { color: #1D1D1F; font-family: 'Microsoft YaHei';
                font-size: 13px; font-weight: bold; background: transparent; border: none; }
            QLabel#sidebarSub { color: #8E8E93; font-family: 'Microsoft YaHei';
                font-size: 11px; background: transparent; border: none; }
            QLabel#sidebarSection { color: #8E8E93; font-family: 'Microsoft YaHei';
                font-size: 11px; background: transparent; border: none; }
            QLabel#sidebarVersion { color: #AEAEB2; font-family: 'Microsoft YaHei';
                font-size: 11px; background: transparent; border: none; }
        """)
        lay = QVBoxLayout(sidebar)
        lay.setContentsMargins(12, 18, 12, 14)
        lay.setSpacing(6)

        brand = QHBoxLayout()
        brand.setSpacing(8)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(generate_bpa_icon().pixmap(32, 32))
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setStyleSheet("background: transparent; border: none;")
        brand.addWidget(icon_lbl)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_lbl = QLabel("血压计")
        title_lbl.setObjectName("sidebarTitle")
        sub_lbl = QLabel("综合测试系统")
        sub_lbl.setObjectName("sidebarSub")
        title_box.addWidget(title_lbl)
        title_box.addWidget(sub_lbl)
        brand.addLayout(title_box)
        brand.addStretch()
        lay.addLayout(brand)
        lay.addSpacing(18)

        sec_lbl = QLabel("功能导航")
        sec_lbl.setObjectName("sidebarSection")
        lay.addWidget(sec_lbl)
        lay.addSpacing(4)

        self.nav_home = NavButton("自动化校准", "home", active=True)
        self.nav_home.clicked.connect(lambda: self._on_nav_clicked(0))
        lay.addWidget(self.nav_home)

        self.nav_semi = NavButton("半自动校准", "semi")
        self.nav_semi.clicked.connect(lambda: self._on_nav_clicked(1))
        lay.addWidget(self.nav_semi)

        self.nav_multi = NavButton("多产品校准", "multi")
        self.nav_multi.clicked.connect(lambda: self._on_nav_clicked(2))
        lay.addWidget(self.nav_multi)

        self.nav_deflation = NavButton("慢气阀测试", "deflation")
        self.nav_deflation.clicked.connect(lambda: self._on_nav_clicked(5))
        lay.addWidget(self.nav_deflation)

        self.nav_static = NavButton("静态压测试", "static")
        self.nav_static.clicked.connect(lambda: self._on_nav_clicked(7))
        lay.addWidget(self.nav_static)

        self.nav_firmware = NavButton("固件包升级", "firmware")
        self.nav_firmware.clicked.connect(lambda: self._on_nav_clicked(4))
        lay.addWidget(self.nav_firmware)

        self.nav_chip = NavButton("串口烧录台", "chip")
        self.nav_chip.clicked.connect(lambda: self._on_nav_clicked(6))
        lay.addWidget(self.nav_chip)

        self.nav_debug = NavButton("产测调试台", "debug")
        self.nav_debug.clicked.connect(lambda: self._on_nav_clicked(3))
        lay.addWidget(self.nav_debug)

        lay.addStretch()
        self.nav_about = NavButton("关于本工具", "about")
        self.nav_about.clicked.connect(self._show_about)
        lay.addWidget(self.nav_about)
        lay.addSpacing(4)
        ver_lbl = QLabel(f"v{APP_VERSION}")
        ver_lbl.setObjectName("sidebarVersion")
        lay.addWidget(ver_lbl)
        return sidebar

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        root_layout.addWidget(self.stack, 1)

        self.home_page = QWidget()
        main_layout = QVBoxLayout(self.home_page)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(15)
        self.stack.addWidget(self.home_page)

        dev_card = GlassCard(radius=14)
        dev_lay = QHBoxLayout(dev_card)
        dev_lay.setContentsMargins(20, 15, 20, 15)

        bpa_box = QVBoxLayout()
        bpa_row = QHBoxLayout()
        self.bpa_dot = QLabel("●"); self.bpa_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.bpa_lbl = QLabel("连接中..."); self.bpa_lbl.setStyleSheet("color: #6E6E73;")
        self.btn_connect_bpa = MacButton("连接/重连 BPA", "primary")
        self.btn_connect_bpa.setFixedHeight(32)
        self.btn_connect_bpa.setToolTip("连接或重新初始化 BPA700")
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
        self.btn_connect_dut.setToolTip("扫描并连接血压计；已连接时刷新 MAC/版本")
        self.btn_connect_dut.clicked.connect(lambda: self._connect_dut_only())
        self.btn_rescan_all = QPushButton("全量重扫")
        self.btn_rescan_all.setFixedHeight(32)
        self.btn_rescan_all.setCursor(Qt.PointingHandCursor)
        self.btn_rescan_all.setToolTip("清除非产测端口记录并重新扫描全部串口")
        self.btn_rescan_all.setStyleSheet(
            "QPushButton { background:#F2F2F7; color:#1D1D1F; border:none; border-radius:7px;"
            " padding:0 10px; font-family:'Microsoft YaHei'; font-size:12px; font-weight:bold; }"
            "QPushButton:hover { background:#E5E5EA; }"
            "QPushButton:disabled { background:#E5E5EA; color:#AEAEB2; }"
        )
        self.btn_rescan_all.clicked.connect(lambda: self._connect_dut_only(force=True))
        self.btn_exit_dut = MacButton("退出产测", "danger")
        self.btn_exit_dut.setFixedHeight(32)
        self.btn_exit_dut.setEnabled(False)
        self.btn_exit_dut.clicked.connect(self._manual_exit_factory)
        dut_row.addWidget(self.dut_dot)
        dut_row.addWidget(QLabel("<b>DUT 血压计</b>"))
        dut_row.addWidget(self.dut_lbl)
        dut_row.addSpacing(10)
        dut_row.addWidget(self.btn_connect_dut)
        dut_row.addWidget(self.btn_rescan_all)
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

        self.chk_zero_cal = QCheckBox("压力为0时先标定零点")
        self.chk_zero_cal.setStyleSheet("font-weight: bold; color: #0071E3;")
        self.chk_zero_cal.setChecked(False)
        self.chk_zero_cal.setToolTip("勾选后：BPA泄压到0时，先向DUT发送0x66(0mmHg)零点参考标定，再充气到目标档位。\n某些固件需要“零点+满度”两个参考点才能计算正确映射，只发目标点会导致回读偏差。")

        act_lay.addWidget(self.btn_start)
        act_lay.addWidget(self.btn_stop)
        act_lay.addSpacing(15)
        act_lay.addWidget(self.chk_verify)
        act_lay.addSpacing(15)
        act_lay.addWidget(lbl_tol)
        act_lay.addWidget(self.input_tol)
        act_lay.addWidget(lbl_tol_unit)
        act_lay.addSpacing(15)
        act_lay.addWidget(self.chk_zero_cal)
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
        self.btn_open_report = QPushButton("打开报告目录")
        self.btn_open_report.setCursor(Qt.PointingHandCursor)
        self.btn_open_report.setStyleSheet(
            "QPushButton { background:#F2F2F7; color:#1D1D1F; border:none; border-radius:6px;"
            " padding:5px 10px; font-family:'Microsoft YaHei'; font-size:12px; font-weight:bold; }"
            "QPushButton:hover { background:#E5E5EA; }"
        )
        self.btn_open_report.clicked.connect(
            lambda: report_manager.open_report_dir("auto"))

        res_header_lay.addStretch()
        res_header_lay.addWidget(self.btn_open_report)
        res_header_lay.addSpacing(12)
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

        # 结果区：表格形式，卡片高度随行数增长，第 4 行起封顶并内部滚动
        self.res_table = QTableWidget(0, 6)
        self.res_table.setHorizontalHeaderLabels(
            ["#", "目标压力 (mmHg)", "BPA 实际 (mmHg)", "DUT 回读 (mmHg)", "|BPA-DUT|", "判定"])
        self.res_table.verticalHeader().setVisible(False)
        self.res_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.res_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.res_table.setFocusPolicy(Qt.NoFocus)
        self.res_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.res_table.setStyleSheet("""
            QTableWidget {
                background-color: #FAFAFA;
                border: 1px solid #E5E5EA;
                border-radius: 8px;
                gridline-color: #E5E5EA;
                font-family: 'Consolas', 'Microsoft YaHei';
                font-size: 13px;
            }
            QHeaderView::section {
                background-color: #F5F5F7;
                border: none;
                border-bottom: 1px solid #E5E5EA;
                padding: 6px;
                font-weight: bold;
                color: #6E6E73;
                font-family: 'Microsoft YaHei';
            }
            QTableWidget::item { padding: 4px; }
        """)
        for col in range(6):
            self.res_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        self._adjust_res_table_height()
        self.res_lay.addWidget(self.res_table)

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
        self.log_txt.setMinimumHeight(200)
        self.log_txt.setStyleSheet("background-color: #F8F9FB; border: 1px solid #F0F0F2; border-radius: 8px; padding: 10px; font-family: Consolas; QScrollBar:vertical { width: 0px; background: transparent; } QScrollBar:horizontal { height: 0px; background: transparent; }")
        log_lay.addWidget(self.log_txt)
        main_layout.addWidget(log_card, stretch=1)

        self._pages = {0: self.home_page}

    def _lock_ui(self):
        self._is_worker_running = True
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_connect_dut.setEnabled(False)
        self.btn_rescan_all.setEnabled(False)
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
        self.btn_stop.setText("中止")
        self.input_tol.setEnabled(True)
        self.chk_verify.setEnabled(True)
        self.btn_add.setEnabled(len(self.point_rows) < 4)
        for row in self.point_rows:
            row.set_enabled_state(True)
        self._check_ready()
        # 校准期间挂起的多设备切换，在流程安全结束后执行
        if self._pending_multi:
            self._pending_multi = False
            self._enter_multi_mode()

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
                trace=self._report_trace,
            )
            if info.get("pdf"):
                self._log(f"📄 自动化校准报告已保存: {info['pdf']}")
            else:
                self._log("⚠ PDF 报告未生成（缺少 reportlab 依赖）")
            self._report_start_ts = None
        except Exception as e:
            self._log(f"⚠ 生成自动化报告失败: {e}")

    def _apply_disconnected_ui(self):
        self.identity_timer.stop()
        self._identity_retry = 0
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
        self.res_table.setRowCount(0)
        self._adjust_res_table_height()
        self.res_rows.clear()

        self._report_results = []
        self._report_verify = []
        self._report_trace = []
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
        do_zero_cal = self.chk_zero_cal.isChecked()
        self._report_meta["zero_cal"] = do_zero_cal

        # ★ 上一轮线程若仍在收尾（极少见），不允许并发启动，避免串口被两个线程抢
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._log("上一轮流程仍在收尾，请稍候再开始")
            self._report_start_ts = None
            return

        self._lock_ui()
        self.abort_evt.clear()

        enabled_count = sum(1 for p in self.cfg["points"] if p.get("enabled"))
        total_steps = enabled_count + (2 if do_verify else 0)

        def worker():
            try:
                cal = Calibrator(self.cfg, self.bpa_srv, self.dut_srv, self.ui_q,
                                 self.abort_evt, do_verify=do_verify)
                cal.do_zero_cal = do_zero_cal

                cal.sig.progress_bar.connect(self.sig_update_progress)

                self.bpa_srv.start_trace()   # 记录本次校准的压力波形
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
                        exit_port = self.dut_srv.port
                        try:
                            self.dut_srv.exit_factory(close_port=True)
                        except Exception:
                            pass
                        # 立即登记忽略，避免侦测器在 UI 处理断连消息前抢先重新握手占用端口
                        if exit_port:
                            try:
                                self.detector.ignore_ports([exit_port])
                            except Exception:
                                pass
                    self.ui_q.put(("dut_disconnected",))

            except Exception as e:
                err_trace = traceback.format_exc()
                self.ui_q.put(("error", f"线程崩溃: {e}\n{err_trace}"))
                try:
                    if self.dut_srv.ser:
                        exit_port = self.dut_srv.port
                        self.dut_srv.exit_factory(close_port=True)
                        if exit_port:
                            self.detector.ignore_ports([exit_port])
                except Exception:
                    pass
                self.ui_q.put(("dut_disconnected",))
            finally:
                self.ui_q.put(("trace", self.bpa_srv.stop_trace()))
                self.ui_q.put(("unlock_ui",))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _wait_release(self, max_sec=None):
        """主动泄压并确认回到 0 点（worker 线程调用）；到 0 点立即返回。"""
        if max_sec is None:
            max_sec = float(self.cfg["timing"].get("bpa_deflate_timeout_secs", 5.0))
        try:
            self.bpa_srv.ensure_zero(abort_evt=self.abort_evt, timeout=max_sec)
        except Exception:
            pass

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

            # ★ 验证点同样取稳压窗口均值：原来的 0.3s 单点采样会把充气余压/瞬态
            #   当成真值，是 80/270 验证点超差的直接原因之一。
            m = self.bpa_srv.average_pressure(
                float(self.cfg["timing"].get("bpa_sample_secs", 5.0)),
                abort_evt=self.abort_evt,
                min_secs=float(self.cfg["timing"].get("bpa_stable_min_secs", 2.0)),
                stable_range=float(self.cfg["timing"].get("bpa_stable_range", 0.15)),
                stable_window=float(self.cfg["timing"].get("bpa_stable_window", 0.5)),
            )
            if not m or m.get("count", 0) <= 0:
                self.ui_q.put(("progress", f"❌ 验证环节 {target} 稳压后采样失败，跳过对比"))
                try: self.bpa_srv.stop_pressure(abort_evt=self.abort_evt)
                except Exception: pass
                all_pass = False
                r = {"target": target, "bpa": None, "dut": None, "pass": False, "is_verify": True}
                self.ui_q.put(("point", 1000 + target, 2, r))
                current += 1
                self.sig_update_progress.emit(current, total, f"验证 {target} 完成 (异常)")
                continue

            bpa_actual = m["mean"]
            limit = float(self.cfg["timing"].get("bpa_offset_limit", 1.5))
            if abs(bpa_actual - target) > limit:
                self.ui_q.put(("progress",
                    f"❌ 验证环节 {target} 未稳压到位（均值 {bpa_actual:.1f}，偏离 "
                    f"{abs(bpa_actual - target):.1f} > {limit}），跳过对比"))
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
                dut_reply, skipped = self.dut_srv.read_pressure(
                    self.cfg["dut"]["start_cmd"], 0x07, 0x65,
                    timeout=2.0, abort_evt=self.abort_evt, retries=1)
                for val, data_hex in skipped:
                    self.ui_q.put(("progress", f"  ⚠ 已丢弃无效帧: {data_hex}（解析={val}）"))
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

            # ★ 不再固定等 10s：泄压确认回到 0 点即进入下一个验证点
            self._wait_release()

        if not self.abort_evt.is_set():
            final_verdict = "✅ 压力验证全部通过" if all_pass else "❌ 压力验证存在失败"
            self.ui_q.put(("progress", f"==== 80/270 压力验证结束: {final_verdict} ====\n"))

        return all_pass

    def _stop_cal(self):
        if not self._is_worker_running:
            return
        self.abort_evt.set()
        self._report_aborted = True
        self.btn_stop.setEnabled(False)
        self.btn_stop.setText("中止中…")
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
                        self._log("BPA700 连接成功")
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
                elif cmd == "multi_required":
                    if time.time() < self._multi_cooldown_until:
                        self._log("⏳ 多通道刚退出，稍后重新检测多台设备...")
                    elif self._current_page == 0:
                        self._enter_multi_mode()
                    elif self._current_page != 2:
                        self._log("检测到多台设备，可切换到左侧「多产品校准」")
                elif cmd == "single":
                    self._pending_multi = False
                elif cmd == "dut_found":
                    self._auto_connect_dut(msg[1])
                elif cmd == "dut_state":
                    _, connected, port = msg
                    if connected:
                        self.dut_dot.setStyleSheet("color: #34C759; font-size: 16px;")
                        self.dut_lbl.setText(port)
                        self.btn_exit_dut.setEnabled(True)
                        self._identity_retry = 0
                        # 无论谁连上的（热插拔/其他界面），都启动身份兜底读取
                        self.identity_timer.start(2500)
                        if self._want_identity:
                            self._want_identity = False
                            self._log(f"设备已连接: {port}，正在读取 MAC/版本...")
                            self._refresh_identity_async()
                        else:
                            QTimer.singleShot(600, self._auto_identity_refresh)
                    else:
                        self.dut_scan_timeout.stop()
                        self.identity_timer.stop()
                        self._want_identity = False
                        self._identity_retry = 0
                        # ★ 主动退出产测（校准结束/手动按钮/半自动窗口等）：设备仍插着，
                        # 端口加入侦测器忽略集，避免被判"发现设备"后重新握手、重新占用串口
                        exited = self.dut_srv.last_exited_port
                        if exited:
                            try:
                                self.detector.ignore_ports([exited])
                            except Exception:
                                pass
                            self._auto_connect_block_until = time.time() + 3.0
                        self._exit_in_progress = False
                        self._apply_disconnected_ui()
                elif cmd == "dut_ok":
                    _, port, ident, logs = msg
                    if self.dut_scan_timeout.isActive():
                        self.dut_scan_timeout.stop()
                    self._log(f"DUT 就绪: {port}")
                    for line in logs:
                        self._log(line)
                    changed = self._dev_identity != ident
                    self._dev_identity.update(ident)
                    self.dut_info.setText(device_identity_text(self._dev_identity))
                    self._check_ready()
                    if self._dev_identity.get("mac", "未知") != "未知":
                        # 已拿到身份，停止兜底重试
                        self.identity_timer.stop()
                    elif changed:
                        QTimer.singleShot(2000, self._auto_identity_refresh)
                elif cmd in ("dut_disconnected", "dut_lost"):
                    self._exit_in_progress = False
                    self._apply_disconnected_ui()
                    if cmd == "dut_lost":
                        self._log("⚠ DUT 已断开，请检查连接")
                elif cmd == "trace":
                    self._report_trace = msg[1]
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

    def _adjust_res_table_height(self):
        """结果表高度随行数增长，最多显示 4 行，超出后内部滚动。"""
        header_h = self.res_table.horizontalHeader().height()
        rows = self.res_table.rowCount()
        if rows == 0:
            self.res_table.setFixedHeight(header_h + 34)
        else:
            visible = min(rows, 4)
            self.res_table.setFixedHeight(header_h + visible * 34 + 4)
        if rows > 4:
            self.res_table.scrollToBottom()

    def _update_result(self, idx, r):
        if idx not in self.res_rows:
            row_idx = self.res_table.rowCount()
            self.res_table.insertRow(row_idx)
            self.res_rows[idx] = row_idx
        row_idx = self.res_rows[idx]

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

        def _mk(text, bold=False, fg=None):
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignCenter)
            if bold:
                f = QFont(); f.setBold(True)
                item.setFont(f)
            if fg is not None:
                item.setForeground(fg)
            return item

        self.res_table.setItem(row_idx, 0, _mk(name))
        self.res_table.setItem(row_idx, 1, _mk(str(r.get("target", "--"))))
        self.res_table.setItem(row_idx, 2, _mk(bpa_s))
        self.res_table.setItem(row_idx, 3, _mk(dut_s))
        self.res_table.setItem(row_idx, 4, _mk(diff_s))
        self.res_table.setItem(row_idx, 5, _mk(verdict, bold=True, fg=color))

        self._adjust_res_table_height()

    def _connect_bpa_only(self):
        if self._current_page == 5:
            self._log("慢气阀测试页面占用 BPA700 期间禁止重新连接，请先切换到其他页面")
            return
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

    def _auto_connect_dut(self, port):
        """侦测到单台 DUT 时自动接管串口并读取 MAC/版本，无需手动点“连接设备”。"""
        if self._is_worker_running or self._is_multi_session_active() or self._current_page in (4, 6):
            return
        # 手动退出产测期间/刚退出时，队列里可能还残留旧的“发现设备”通知，
        # 此时绝不能再接管端口，否则退出后串口又会被重新占用
        if self._exit_in_progress or time.time() < self._auto_connect_block_until:
            return
        # 刚退出产测的端口在短时间窗内禁止自动重开（防队列里残留的“发现设备”通知）
        try:
            if self.dut_srv.is_released(port):
                return
        except Exception:
            pass
        if self.dut_srv.ser is not None:
            return
        if self.dut_srv.is_watching:
            # 其他界面正在扫描，等其状态事件即可
            self._want_identity = True
            return
        if not port:
            return
        self.dut_dot.setStyleSheet("color: #FF9500; font-size: 16px;")
        self.dut_lbl.setText("正在连接...")
        self._want_identity = True
        try:
            ok = self.dut_srv.attach(port)
        except Exception as e:
            ok = False
            self._log(f"自动连接异常: {e}")
        if ok:
            self._log(f"自动连接 DUT: {port}，正在读取 MAC/版本...")
        else:
            self._want_identity = False
            self.dut_lbl.setText("未识别")
            self._log(f"自动连接 {port} 失败，可手动点“连接设备”")

    def _connect_dut_only(self, force=False):
        if self._current_page in (4, 6):
            page_name = "固件升级" if self._current_page == 4 else "串口烧录台"
            self._log(f"{page_name}页面使用串口期间禁止扫描血压计，请先切换到其他页面")
            return
        if force:
            try:
                BLACKLIST.clear()
                self.detector.reset_scan_state()   # 让侦测器立即重试全部端口（含冷却中的）
                self._log("已清空端口黑名单，本次全量扫描")
            except Exception:
                pass
        if self.dut_srv.ser:
            self._log(f"已连接 {self.dut_srv.port}，正在刷新 MAC/版本...")
            self._refresh_identity_async()
            return
        if self.dut_srv.is_watching:
            self._want_identity = True
            self._log("扫描已由其他界面启动，连接成功后本界面会同步 MAC/版本")
            return

        try:
            skipped = sorted(BLACKLIST.blocked_ports())
            if skipped:
                self._log(f"⏭ 已确认非产测端口，本次扫描自动跳过: {skipped}")
        except Exception:
            pass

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
        """读取 MAC / 固件版本，必须在后台线程中调用（串口阻塞操作）。"""
        d = self.cfg["dut"]
        ident, logs = self.dut_srv.read_identity(
            d["read_mac"], 0x07, 0x90,
            d["read_mac_ver"], 0x05, 0x72, 1.5)
        self._last_identity_ts = time.time()
        return ident, logs

    def _refresh_identity_async(self):
        """已连接状态下点“连接/刷新身份”：后台读一次 MAC/版本。"""
        if self._identity_reading:
            return
        self._identity_reading = True

        def task():
            try:
                ident, logs = self._read_dut_identity()
                self.ui_q.put(("dut_ok", self.dut_srv.port or "", ident, logs))
            except Exception as e:
                self.ui_q.put(("log", f"读取身份异常: {e}"))
            finally:
                self._identity_reading = False

        threading.Thread(target=task, daemon=True).start()

    def _auto_identity_refresh(self):
        """身份兜底：已连接但还没拿到 MAC/版本时周期性重试，任何连接路径都适用。"""
        # 静态压测试页正在占用 DUT 串口读压力，避免身份轮询抢帧
        if self._current_page == 7:
            return
        if self._dev_identity.get("mac", "未知") != "未知":
            self.identity_timer.stop()
            return
        if self._identity_reading or self._is_worker_running:
            return
        if self.dut_srv.ser is None:
            return
        # 与扫描线程/手动刷新刚发起的读取错开，避免同一帧被抢
        if time.time() - self._last_identity_ts < 2.0:
            return
        if self._identity_retry >= 5:
            self.identity_timer.stop()
            self._log("⚠ 多次自动读取 MAC/版本失败，可点“连接设备”重试")
            return
        self._identity_retry += 1
        self._log(f"设备已连接，正在读取 MAC/版本…（第 {self._identity_retry} 次）")
        self._refresh_identity_async()

    def _on_dut_scan_timeout(self):
        if self.dut_srv.ser:
            return
        self.dut_srv.stop_watcher()
        self.dut_srv.close()
        self.dut_dot.setStyleSheet("color: #FF3B30; font-size: 16px;")
        self.dut_lbl.setText("扫描未完成")
        self._log("扫描未完成（20 秒），可再次点击扫描重试")
        try:
            skipped = sorted(BLACKLIST.blocked_ports())
            if skipped:
                self._log(f"已跳过非产测端口 {skipped}；若插好的血压计仍找不到，"
                          f"请点击 DUT 行「全量重扫」")
        except Exception:
            pass

    def _manual_exit_factory(self):
        self.abort_evt.set()
        self.dut_scan_timeout.stop()
        self._want_identity = False
        self._exit_in_progress = True
        self._auto_connect_block_until = time.time() + 3.0
        # ★ 手动退出产测后该端口保持插入，加入忽略集避免被侦测器立刻又自动连上
        port = self.dut_srv.port
        if port:
            try:
                self.detector.ignore_ports([port])
            except Exception:
                pass
        # ★ exit_factory 已改为“发退出帧 + 后台关端口”的非阻塞实现，
        #   这里立即恢复按钮，不再等校准线程收尾（旧线程未结束由 _start_cal 拦截）
        self._unlock_ui()
        self._apply_disconnected_ui()
        self.sig_abort_progress.emit()
        self._log("正在退出产测（全局）...")

        def cleanup():
            try:
                # 无论当前是否已连上串口，都停扫描 + 退出产测 + 关端口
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
        """统一维护“连接设备/开始校准/退出产测”的可用状态。"""
        if self._is_worker_running:
            self.btn_start.setEnabled(False)
            self.btn_connect_dut.setEnabled(False)
            self.btn_rescan_all.setEnabled(False)
            return
        self.btn_connect_dut.setEnabled(True)
        self.btn_rescan_all.setEnabled(True)
        self.btn_start.setEnabled(self.bpa_srv.is_connected and self.dut_srv.ser is not None)
        self.btn_exit_dut.setEnabled(self.dut_srv.ser is not None or self.dut_srv.is_watching)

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
        self._closing = True
        # 兜底：若清理过程被串口/驱动调用卡住，限时后强制退出进程，
        # 避免留下无窗口的残留进程（会导致重新安装时无法自动关闭程序）。
        watchdog = threading.Timer(2.5, lambda: os._exit(0))
        watchdog.daemon = True
        watchdog.start()
        self.abort_evt.set()
        self.timer.stop()
        self.press_timer.stop()
        self.dut_scan_timeout.stop()
        try: self.detector.stop()
        except Exception: pass
        if self.multi_page is not None:
            try: self.multi_page.shutdown()
            except Exception: pass
        if self.debug_page is not None:
            try: self.debug_page.shutdown()
            except Exception: pass
        if self.semi_auto_page is not None:
            try: self.semi_auto_page.shutdown()
            except Exception: pass
        if self.firmware_page is not None:
            try: self.firmware_page.shutdown()
            except Exception: pass
        if self.deflation_page is not None:
            try: self.deflation_page.shutdown()
            except Exception: pass
        if self.static_page is not None:
            try: self.static_page.shutdown()
            except Exception: pass
        if self.chip_page is not None:
            try: self.chip_page.shutdown()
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