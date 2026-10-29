# ui_qt/semi_auto_window.py
import time
import threading
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTextEdit, QFrame,
                               QGridLayout, QTableWidget, QTableWidgetItem,
                               QHeaderView, QAbstractItemView, QSizePolicy)
from PySide6.QtCore import QTimer, Qt, Signal, QThread
from PySide6.QtGui import QIntValidator, QDoubleValidator, QColor, QFont
from device import protocol as P
from report import report_manager
import config_store
from ui_qt.widgets import ShrinkLabel, device_identity_text


class CalibWorker(QThread):
    sig_log = Signal(str, str)
    sig_finish = Signal(str, str, object, object)

    def __init__(self, dut, target, tol, dut_cfg):
        super().__init__()
        self.dut = dut
        self.target = target
        self.tol = tol
        self.cfg = dut_cfg
        self._is_aborted = False

    def stop(self):
        self._is_aborted = True

    def run(self):
        try:
            self.sig_log.emit(f"正在启动压力传感器 (0x65)... 目标: {self.target}", "#0071E3")
            if not self.dut.ser:
                raise Exception("串口未连接")

            self.dut.write(bytes.fromhex(self.cfg["start_cmd"]))
            time.sleep(0.5)

            final_dut_reply = None
            passed = False

            for attempt in range(1, 4):
                if self._is_aborted:
                    return

                self.sig_log.emit(f"  ⏳ 第 {attempt}/3 遍校准交互...", "#6E6E73")

                data = P.mmhg_to_le_bytes(self.target)
                pkt = P.pkt_pack(int(self.cfg.get("calib_func", 7)),
                                 int(self.cfg.get("calib_ctrl", 0x66)), data)
                self.dut.write(pkt)
                time.sleep(0.6)

                self.dut.clear_rx()
                self.dut.write(bytes.fromhex(self.cfg["start_cmd"]))

                fr = self.dut.wait_frame(int(self.cfg.get("read_func", 7)),
                                         int(self.cfg.get("read_ctrl", 0x65)), timeout=3.0)
                dut_reply = P.parse_read_pressure(fr)

                if dut_reply is not None:
                    final_dut_reply = dut_reply
                    diff = abs(self.target - dut_reply)
                    if diff <= self.tol:
                        passed = True
                        self.sig_log.emit(f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} (✓ 合格，结束收敛)", "#34C759")
                        break
                    else:
                        self.sig_log.emit(f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} (✗ 超差，重试...)", "#FF9500")
                else:
                    self.sig_log.emit(f"  └─ 第 {attempt} 遍回读超时", "#FF3B30")

                if attempt < 3:
                    time.sleep(0.3)

            self.sig_log.emit("正在停止传感器 (0x67)...", "#0071E3")
            self.dut.write(bytes.fromhex(self.cfg["stop_cmd"]))

            if final_dut_reply is None:
                self.sig_finish.emit("ERR", "#FF3B30", None, None)
                return

            verdict = "PASS" if passed else "FAIL"
            color = "#34C759" if passed else "#FF3B30"
            diff = abs(self.target - final_dut_reply)

            self.sig_finish.emit(verdict, color, final_dut_reply, diff)

        except Exception as e:
            self.sig_log.emit(f"通信异常: {e}", "#FF3B30")
            self.sig_finish.emit("ERR", "#FF3B30", None, None)


class SemiAutoWindow(QMainWindow):
    sig_connect_status = Signal(bool, str)
    sig_log = Signal(str, str)
    sig_identity = Signal(object)

    def __init__(self, dut_service, tol_mmhg=0.9, dut_cfg=None, identity=None):
        super().__init__()
        self.dut = dut_service
        self.cfg = dut_cfg if dut_cfg is not None else config_store.load()["dut"]
        self.default_tol = tol_mmhg
        self.worker = None
        self._identity_reading = False

        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._on_scan_timeout)

        self.sig_connect_status.connect(self._update_ui_state)
        self.sig_log.connect(self._log)
        self.sig_identity.connect(self._apply_identity)

        # ========== 设备身份缓存 ==========
        self._dev_identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        if identity:
            self._dev_identity.update(identity)

        # ========== 校准状态机 ==========
        self._multi_results = []
        self._is_testing = False

        self.setWindowTitle("血压计压力传感器半自动化校准")
        self.resize(750, 750)

        self.setStyleSheet("""
            QMainWindow { background-color: #F5F5F7; }
            QLabel { font-family: 'Microsoft YaHei'; font-size: 14px; color: #1D1D1F; }
            QLineEdit { 
                background-color: #FFFFFF; border: 1px solid #E5E5EA; 
                border-radius: 6px; padding: 6px; font-family: Consolas; font-size: 14px;
            }
            QLineEdit:focus { border: 1px solid #0071E3; }
        """)

        self._setup_ui()
        self._update_ui_state(self.dut.ser is not None, self.dut.port)
        self.status_info.setText(device_identity_text(self._dev_identity))
        self.dut.add_state_listener(self._on_dut_state)

    def _on_dut_state(self, connected: bool, port: str):
        self.sig_connect_status.emit(connected, port)

    def _make_label(self, text, bold=False, size=14):
        lbl = QLabel(text)
        lbl.setAttribute(Qt.WA_TranslucentBackground)
        font_css = "font-weight: bold;" if bold else ""
        lbl.setStyleSheet(f"font-family: 'Microsoft YaHei'; font-size: {size}px; color: #1D1D1F; background: transparent; border: none; {font_css}")
        return lbl

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        # 1. 顶部连接
        top_card = QFrame()
        top_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        top_lay = QHBoxLayout(top_card)
        top_lay.setContentsMargins(20, 15, 20, 15)

        self.status_dot = self._make_label("●")
        self.status_dot.setStyleSheet("color: #AEAEB2; font-size: 18px; background: transparent; border: none;")
        top_lay.addWidget(self.status_dot)

        self.status_lbl = self._make_label("未连接", bold=True)
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #6E6E73; background: transparent; border: none;")
        top_lay.addWidget(self.status_lbl)

        # MAC / 版本一行显示，宽度不足时自动缩小字号
        self.status_info = ShrinkLabel(device_identity_text(self._dev_identity),
                                       size=12, min_size=8, color="#6E6E73")
        top_lay.addWidget(self.status_info, 1)

        self.btn_enter = QPushButton("扫描并进入产测")
        self.btn_enter.setStyleSheet("font-size: 13px; padding: 8px 16px; background-color: #0071E3; color: white; border-radius: 6px; font-weight: bold; border: none;")
        self.btn_enter.setCursor(Qt.PointingHandCursor)
        self.btn_enter.clicked.connect(self._manual_enter)
        top_lay.addWidget(self.btn_enter)

        self.btn_exit = QPushButton("退出产测")
        self.btn_exit.setStyleSheet("font-size: 13px; padding: 8px 16px; background-color: #FF3B30; color: white; border-radius: 6px; font-weight: bold; border: none;")
        self.btn_exit.setCursor(Qt.PointingHandCursor)
        self.btn_exit.clicked.connect(self._manual_exit)
        top_lay.addWidget(self.btn_exit)
        lay.addWidget(top_card)

        # 2. 参数区
        cfg_card = QFrame()
        cfg_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        cfg_lay = QGridLayout(cfg_card)
        cfg_lay.setContentsMargins(20, 15, 20, 15)
        cfg_lay.setSpacing(10)

        cfg_lay.addWidget(self._make_label("目标压力:", bold=True), 0, 0)
        self.input_target = QLineEdit("100")
        self.input_target.setFixedSize(80, 34)
        self.input_target.setAlignment(Qt.AlignCenter)
        self.input_target.setValidator(QIntValidator(20, 300))
        # 监听输入变化实时更新大字提示
        self.input_target.textChanged.connect(self._on_target_changed)
        cfg_lay.addWidget(self.input_target, 0, 1)
        cfg_lay.addWidget(self._make_label("mmHg"), 0, 2)

        cfg_lay.addWidget(self._make_label("容差:", bold=True), 0, 3)
        self.input_tol = QLineEdit(str(self.default_tol))
        self.input_tol.setFixedSize(60, 34)
        self.input_tol.setAlignment(Qt.AlignCenter)
        self.input_tol.setValidator(QDoubleValidator(0.0, 99.9, 2))
        cfg_lay.addWidget(self.input_tol, 0, 4)
        cfg_lay.addWidget(self._make_label("mmHg"), 0, 5)
        cfg_lay.setColumnStretch(6, 1)

        self.btn_start = QPushButton("开始校准")
        self.btn_start.setStyleSheet("""
            QPushButton { font-size: 14px; padding: 0 20px; background-color: #0071E3; color: white; border-radius: 6px; font-weight: bold; border: none; }
            QPushButton:hover { background-color: #0062CC; }
            QPushButton:disabled { background-color: #E5E5EA; color: #AEAEB2; }
        """)
        self.btn_start.setFixedHeight(34)
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.clicked.connect(self._on_btn_clicked)
        cfg_lay.addWidget(self.btn_start, 0, 7)
        
        self.btn_finish = QPushButton("结束并生成报告")
        self.btn_finish.setStyleSheet("""
            QPushButton { font-size: 14px; padding: 0 20px; background-color: #34C759; color: white; border-radius: 6px; font-weight: bold; border: none; }
            QPushButton:hover { background-color: #28A745; }
            QPushButton:disabled { background-color: #E5E5EA; color: #AEAEB2; }
        """)
        self.btn_finish.setFixedHeight(34)
        self.btn_finish.setCursor(Qt.PointingHandCursor)
        self.btn_finish.clicked.connect(self._finish_and_report)
        self.btn_finish.setEnabled(False)
        cfg_lay.addWidget(self.btn_finish, 0, 8)
        lay.addWidget(cfg_card)

        # 3. 结果区
        self.res_card = QFrame()
        self.res_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        res_main_lay = QVBoxLayout(self.res_card)
        res_main_lay.setContentsMargins(20, 20, 20, 20)
        res_main_lay.setSpacing(15)

        top_res_lay = QHBoxLayout()
        data_layout = QVBoxLayout()
        data_layout.setSpacing(10)
        self.lbl_res_target = self._make_label("目标: --", bold=True, size=15)
        self.lbl_res_dut = self._make_label("回读: --", bold=True, size=15)
        self.lbl_res_diff = self._make_label("偏差: --", bold=True, size=15)
        for l in (self.lbl_res_target, self.lbl_res_dut, self.lbl_res_diff):
            data_layout.addWidget(l)
        top_res_lay.addLayout(data_layout)
        top_res_lay.addStretch()

        self.lbl_verdict = self._make_label("请加压至 100 mmHg，等待稳定后点击开始校准", bold=True, size=22)
        self.lbl_verdict.setStyleSheet("font-size: 22px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
        top_res_lay.addWidget(self.lbl_verdict)
        res_main_lay.addLayout(top_res_lay)

        # 表格：随内容自适应高度
        self.table_history = QTableWidget(0, 5)
        self.table_history.setHorizontalHeaderLabels(["校准次数", "目标压力 (mmHg)", "DUT 回读 (mmHg)", "偏差", "判定"])
        self.table_history.verticalHeader().setVisible(False)
        self.table_history.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_history.setSelectionMode(QAbstractItemView.NoSelection)
        self.table_history.setFocusPolicy(Qt.NoFocus)
        self.table_history.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        
        self.table_history.setStyleSheet("""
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
            QScrollBar:vertical { width: 0px; background: transparent; }
            QScrollBar:horizontal { height: 0px; background: transparent; }
        """)
        
        header = self.table_history.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        
        # 初始高度设为表头高度 + 预留1行
        self._adjust_table_height()
        
        res_main_lay.addWidget(self.table_history)
        lay.addWidget(self.res_card)

        # 4. 日志区（给足空间拉伸）
        log_card = QFrame()
        log_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(15, 15, 15, 15)
        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        self.log_txt.setStyleSheet("""
            QTextEdit { background: #F9F9FB; border: none; border-radius: 8px; font-family: Consolas; padding: 10px; font-size: 13px; }
            QScrollBar:vertical { width: 0px; background: transparent; }
            QScrollBar:horizontal { height: 0px; background: transparent; }
        """)
        log_lay.addWidget(self.log_txt)
        
        # 用 stretch=1 让日志区吃掉所有剩余空间
        lay.addWidget(log_card, stretch=1)

    def _adjust_table_height(self):
        """根据表格行数动态调整高度"""
        header_h = self.table_history.horizontalHeader().height()
        row_count = self.table_history.rowCount()
        if row_count == 0:
            self.table_history.setFixedHeight(header_h + 60)
        else:
            total_h = header_h + row_count * 35 + 5
            self.table_history.setFixedHeight(total_h)

    def _on_target_changed(self, text):
        """输入框变化时，实时更新提示大字"""
        if not self._is_testing and self.dut.ser:
            if text.strip():
                self.lbl_verdict.setText(f"请加压至 {text} mmHg，等待稳定后点击开始校准")
                self.lbl_verdict.setStyleSheet("font-size: 22px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
            else:
                self.lbl_verdict.setText("请输入目标压力")
                self.lbl_verdict.setStyleSheet("font-size: 24px; font-weight: bold; color: #FF9500; background: transparent; border: none;")

    def _log(self, text, color="#333333"):
        self.log_txt.append(f'<span style="color:{color};">[{time.strftime("%H:%M:%S")}] {text}</span>')
        self.log_txt.ensureCursorVisible()

    def _update_ui_state(self, connected, port=""):
        last = getattr(self, "_last_state", None)
        if last == (connected, port):
            return
        self._last_state = (connected, port)

        if connected:
            self.status_dot.setStyleSheet("color: #34C759; font-size: 18px; background: transparent; border: none;")
            self.status_lbl.setText(f"已连接 ({port})")
            self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #34C759; background: transparent; border: none;")
            self.btn_exit.setEnabled(True)
            if not self._is_testing:
                self.btn_start.setEnabled(True)
            # 已连接但身份未知（例如由主窗口/调试台先连上）时，后台补读 MAC/版本
            if (not self._identity_reading
                    and self._dev_identity.get("mac") in (None, "", "未知")
                    and self._dev_identity.get("dut_ver") in (None, "", "未知")):
                self._identity_reading = True
                self.status_info.setText("MAC: 读取中…    版本: 读取中…")
                threading.Thread(target=self._read_dut_identity, daemon=True).start()
        else:
            self.status_dot.setStyleSheet("color: #AEAEB2; font-size: 18px; background: transparent; border: none;")
            self.status_lbl.setText("未连接")
            self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #6E6E73; background: transparent; border: none;")
            self._dev_identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
            self.status_info.setText(device_identity_text(self._dev_identity))
            self.btn_exit.setEnabled(False)
            self.btn_start.setEnabled(False)
            self.btn_finish.setEnabled(False)

    def _apply_identity(self, ident):
        """身份读取线程通过信号回到主线程，避免跨线程操作控件。"""
        self._dev_identity.update(ident or {})
        self.status_info.setText(device_identity_text(self._dev_identity))

    def _manual_enter(self):
        if self.dut.ser:
            self._log(f"已连接 {self.dut.port}，无需重复扫描", "#34C759")
            return
        if self.dut.is_watching:
            self._log("扫描已由其他界面启动...", "#FF9500")
            return

        self._log("正在扫描并进入产测...", "#0071E3")
        self.status_lbl.setText("正在扫描...")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #FF9500; font-size: 18px; background: transparent; border: none;")

        enter_cmd = bytes.fromhex(self.cfg["enter_factory"])

        def on_success(port):
            self._scan_timer.stop()
            self.sig_connect_status.emit(True, port)
            self._log(f"成功进入产测，端口: {port}", "#34C759")
            
            # 初始化清空
            self._multi_results = []
            self.table_history.setRowCount(0)
            self._adjust_table_height()
            self.btn_finish.setEnabled(False)

            self.lbl_verdict.setText(f"请加压至 {self.input_target.text()} mmHg，等待稳定后点击开始校准")
            self.lbl_verdict.setStyleSheet("font-size: 22px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
            
        def on_log(msg):
            self._log(msg, "#6E6E73")

        ok = self.dut.start_watcher(enter_cmd, on_success, on_log)
        if not ok:
            self._log("扫描已由其他界面启动...", "#FF9500")
            return
        self._scan_timer.start(20000)

    def _read_dut_identity(self):
        try:
            mac_fr = self.dut.send_cmd(self.cfg["read_mac"], 0x07, 0x90, 1.5)
            if mac_fr:
                info = P.parse_mac(mac_fr)
                if info:
                    self._dev_identity["mac"] = info.get("mac", "未知")
            ver_fr = self.dut.send_cmd(self.cfg["read_mac_ver"], 0x05, 0x72, 1.5)
            if ver_fr:
                info = P.parse_mac_version(ver_fr)
                if info:
                    self._dev_identity["dut_ver"] = info.get("ver_num", "未知")
                    self._dev_identity["dut_extra"] = info.get("extra_str", "")
        except Exception:
            pass
        self._identity_reading = False
        self.sig_identity.emit(dict(self._dev_identity))

    def _on_scan_timeout(self):
        if not self.dut.ser:
            self.dut.stop_watcher()
            self.dut.close()
            self.sig_connect_status.emit(False, "")
            self._log("扫描未完成（20 秒），可再次点击扫描重试", "#FF3B30")

    def _manual_exit(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            
        self._log("正在发送停止传感器指令 (0x67)...")
        try:
            if self.dut.ser:
                self.dut.write(bytes.fromhex(self.cfg["stop_cmd"]))
            time.sleep(0.2)
        except Exception:
            pass
        try:
            self.dut.exit_factory(close_port=True)
        except Exception:
            pass
        self._log("已断开连接", "#FF3B30")
        self._scan_timer.stop()
        self.sig_connect_status.emit(False, "")
        self._dev_identity["mac"] = "未知"
        self._dev_identity["dut_ver"] = "未知"
        self._dev_identity["dut_extra"] = ""
        self._multi_results = []
        self.table_history.setRowCount(0)
        self._adjust_table_height()
        self.btn_finish.setEnabled(False)

    def _finish_and_report(self):
        if not self._multi_results:
            self._log("没有校准数据，无法生成报告", "#FF3B30")
            return
            
        try:
            meta = {
                "mac": self._dev_identity.get("mac", "未知"),
                "dut_ver": self._dev_identity.get("dut_ver", "未知"),
                "dut_extra": self._dev_identity.get("dut_extra", ""),
                "dut_port": self.dut.port or "",
                "start_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "tol": float(self.input_tol.text() or self.default_tol),
            }
            info = report_manager.save_semi_report(meta, self._multi_results)
            self._log(f"📄 半自动化校准报告已保存: {info['html']}", "#0071E3")
            if info.get("pdf"):
                self._log(f"📄 PDF 报告: {info['pdf']}", "#0071E3")
            else:
                self._log("⚠ PDF 未生成（缺少 reportlab 依赖），HTML/JSON 报告不受影响", "#FF9500")
            
            self._multi_results = []
            self.table_history.setRowCount(0)
            self._adjust_table_height()
            self.btn_finish.setEnabled(False)
            self.lbl_res_target.setText("目标: --")
            self.lbl_res_dut.setText("回读: --")
            self.lbl_res_diff.setText("偏差: --")
            
            # 明确结束提示
            self.lbl_verdict.setText("校准结束，报告已生成，请点击退出产测")
            self.lbl_verdict.setStyleSheet("font-size: 24px; font-weight: bold; color: #34C759; background: transparent; border: none;")
            
        except Exception as e:
            self._log(f"⚠ 生成报告失败: {e}", "#FF3B30")

    def _on_btn_clicked(self):
        if not self.dut.ser: return
        
        val = self.input_target.text().strip()
        if not val:
            self._log("请输入目标压力", "#FF3B30")
            return
        try:
            target_val = int(val)
            if target_val <= 0: raise ValueError
        except:
            self._log("目标压力不是有效数字", "#FF3B30")
            return

        self._is_testing = True
        self.btn_start.setEnabled(False)
        self.btn_start.setText(f"正在测试 {target_val}...")
        self.btn_finish.setEnabled(False)
        
        self.input_target.setEnabled(False)

        self.lbl_verdict.setText("采集中...")
        self.lbl_verdict.setStyleSheet("font-size: 26px; font-weight: bold; color: #0071E3; background: transparent; border: none;")
        self.lbl_res_target.setText(f"目标: {target_val} mmHg")
        self.lbl_res_dut.setText("回读: --")
        self.lbl_res_diff.setText("偏差: --")
        
        self._log(f"开始校准，目标 {target_val} mmHg ...")

        try:
            current_tol = float(self.input_tol.text())
        except:
            current_tol = self.default_tol

        self.worker = CalibWorker(self.dut, target_val, current_tol, self.cfg)
        self.worker.sig_log.connect(self._log)
        self.worker.sig_finish.connect(self._on_ui_finish)
        self.worker.start()

    def _on_ui_finish(self, verdict, color, dut_reply, diff):
        try:
            target = int(self.input_target.text())
        except:
            target = -1
            
        try:
            current_tol = float(self.input_tol.text())
        except:
            current_tol = -1

        diff_val = diff if isinstance(diff, (int, float)) else None
        passed = (dut_reply is not None and diff_val is not None
                  and current_tol > 0 and diff_val <= current_tol)
        
        self._multi_results.append({
            "target": target,
            "dut": dut_reply,
            "diff": diff_val,
            "pass": passed
        })

        if dut_reply is not None:
            self.lbl_res_target.setText(f"目标: {target} mmHg")
            self.lbl_res_dut.setText(f"回读: {dut_reply:.1f} mmHg")
            self.lbl_res_diff.setText(f"偏差: {diff:.1f} mmHg (容差 {current_tol})")
        else:
            self.lbl_res_target.setText(f"目标: {target} mmHg")
            self.lbl_res_dut.setText("回读: ERR")
            self.lbl_res_diff.setText("偏差: --")

        self.lbl_verdict.setText(verdict)
        self.lbl_verdict.setStyleSheet(f"font-size: 26px; font-weight: bold; color: {color}; background: transparent; border: none;")

        # 写入表格
        row_idx = self.table_history.rowCount()
        self.table_history.insertRow(row_idx)
        
        item_1 = QTableWidgetItem(f"第 {row_idx + 1} 次")
        item_1.setTextAlignment(Qt.AlignCenter)
        
        item_2 = QTableWidgetItem(str(target))
        item_2.setTextAlignment(Qt.AlignCenter)
        
        dut_s = f"{dut_reply:.1f}" if dut_reply is not None else "ERR"
        item_3 = QTableWidgetItem(dut_s)
        item_3.setTextAlignment(Qt.AlignCenter)
        
        diff_s = f"{diff_val:.2f}" if diff_val is not None else "-"
        item_4 = QTableWidgetItem(diff_s)
        item_4.setTextAlignment(Qt.AlignCenter)
        
        item_5 = QTableWidgetItem(verdict)
        item_5.setTextAlignment(Qt.AlignCenter)
        item_5.setForeground(QColor(color))
        font = QFont()
        font.setBold(True)
        item_5.setFont(font)

        self.table_history.setItem(row_idx, 0, item_1)
        self.table_history.setItem(row_idx, 1, item_2)
        self.table_history.setItem(row_idx, 2, item_3)
        self.table_history.setItem(row_idx, 3, item_4)
        self.table_history.setItem(row_idx, 4, item_5)

        # 动态调高表格
        self._adjust_table_height()

        self._is_testing = False
        
        # 解锁输入，全选文字方便直接替换
        self.input_target.setEnabled(True)
        self.input_target.setFocus()
        self.input_target.selectAll()

        self.btn_start.setEnabled(True)
        self.btn_start.setText("开始校准")
        self.btn_finish.setEnabled(True)
        
        # 提示进入输入状态
        self.lbl_verdict.setText("请输入下一个目标压力")
        self.lbl_verdict.setStyleSheet("font-size: 24px; font-weight: bold; color: #FF9500; background: transparent; border: none;")

    def closeEvent(self, event):
        if self._scan_timer.isActive(): self._scan_timer.stop()
        try: self.dut.remove_state_listener(self._on_dut_state)
        except: pass
        if self.worker:
            self.worker.stop()
            self.worker.sig_log.disconnect(self._log)
            self.worker.sig_finish.disconnect(self._on_ui_finish)
            self.worker = None
        event.accept()