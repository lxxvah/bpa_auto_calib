# ui_qt/dut_debug_window.py
import queue
import threading
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTextEdit, QFrame,
                               QTabWidget, QGridLayout, QSizePolicy)
from PySide6.QtCore import QTimer, Qt
from device.dut_service import DutService
from device import protocol as P
from ui_qt.widgets import ShrinkLabel, device_identity_text


class DutDebugWindow(QMainWindow):
    def __init__(self, dut_service=None):
        super().__init__()
        self.dut = dut_service if dut_service is not None else DutService()
        self._owns_dut = dut_service is None
        self.ui_q = queue.Queue()
        self._is_connected = False
        self._identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}

        self.setWindowTitle("产测综合控制台")
        self.resize(880, 760)
        self.setStyleSheet("""
            QMainWindow { background-color: #F5F5F7; }
            QLabel { font-family: 'Microsoft YaHei'; font-size: 13px; color: #1D1D1F; }
            QLineEdit {
                background-color: #FFFFFF; border: 1px solid #E5E5EA;
                border-radius: 6px; padding: 6px; font-family: Consolas;
            }
            QLineEdit:focus { border: 1px solid #0071E3; }
        """)

        self._setup_ui()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_queue)
        self.timer.start(30)

        self._scan_timeout = QTimer(self)
        self._scan_timeout.setSingleShot(True)
        self._scan_timeout.timeout.connect(self._on_scan_timeout)

        self.dut.add_state_listener(self._on_dut_state)
        if self.dut.ser:
            self._update_ui_connected(self.dut.port)

    def _on_dut_state(self, connected: bool, port: str):
        self.ui_q.put(("dut_state", connected, port))

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        # ================= 1. 顶部连接区 =================
        conn_card = QFrame()
        conn_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        conn_lay = QHBoxLayout(conn_card)
        conn_lay.setContentsMargins(20, 15, 20, 15)
        conn_lay.setSpacing(10)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #AEAEB2; font-size: 20px; background: transparent; border: none;")
        conn_lay.addWidget(self.status_dot)

        self.status_lbl = QLabel("未连接")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #6E6E73; background: transparent; border: none;")
        conn_lay.addWidget(self.status_lbl)

        self.sub_lbl = QLabel("请扫描设备")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #AEAEB2; background: transparent; border: none; margin-left: 5px;")
        conn_lay.addWidget(self.sub_lbl)

        # MAC / 版本一行显示，宽度不足时自动缩小字号
        self.info_lbl = ShrinkLabel(device_identity_text(self._identity),
                                    size=12, min_size=8, color="#6E6E73")
        self.info_lbl.setContentsMargins(12, 0, 12, 0)
        conn_lay.addWidget(self.info_lbl, 1)

        self.btn_connect = QPushButton("扫描并进入产测")
        self.btn_connect.setStyleSheet("font-size: 13px; padding: 6px 16px; background-color: #0071E3; color: white; border-radius: 6px; font-weight: bold; border: none;")
        self.btn_connect.setCursor(Qt.PointingHandCursor)
        self.btn_connect.clicked.connect(self._auto_connect)
        conn_lay.addWidget(self.btn_connect)

        self.btn_exit = QPushButton("退出产测")
        self.btn_exit.setStyleSheet("font-size: 13px; padding: 6px 16px; background-color: #FF3B30; color: white; border-radius: 6px; font-weight: bold; border: none;")
        self.btn_exit.setCursor(Qt.PointingHandCursor)
        self.btn_exit.setEnabled(False)
        self.btn_exit.clicked.connect(self._exit_factory)
        conn_lay.addWidget(self.btn_exit)

        conn_lay.addSpacing(30)

        lay.addWidget(conn_card)

        # ================= 2. 中间标签页 =================
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabWidget::pane { border: 1px solid #E5E5EA; background: white; border-radius: 12px; top: -1px; }
            QTabBar::tab {
                background: #F5F5F7; padding: 8px 24px; border-radius: 8px;
                margin-right: 4px; margin-bottom: 4px; color: #6E6E73; font-weight: bold;
            }
            QTabBar::tab:selected { background: white; color: #0071E3; }
        """)

        self.tab_core = QWidget()
        self._build_tab_core()
        self.tabs.addTab(self.tab_core, "核心与压力")

        self.tab_sensor = QWidget()
        self._build_tab_sensor()
        self.tabs.addTab(self.tab_sensor, "外设与传感器")

        self.tab_custom = QWidget()
        self._build_tab_custom()
        self.tabs.addTab(self.tab_custom, "高级/自定义")

        self.tabs.currentChanged.connect(self._adjust_tab_height)
        lay.addWidget(self.tabs)

        # ================= 3. 底部日志区 =================
        log_card = QFrame()
        log_card.setStyleSheet("background: white; border-radius: 12px; border: 1px solid #E5E5EA;")
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(15, 15, 15, 15)
        log_lay.setSpacing(10)

        log_header = QLabel("<b>通讯日志与解析</b>")
        log_header.setStyleSheet("background: transparent; border: none;")
        log_lay.addWidget(log_header)

        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        self.log_txt.setStyleSheet("QTextEdit { font-family: Consolas; font-size: 13px; background: #F9F9FB; border: none; border-radius: 8px; padding: 10px; outline: none; }")
        log_lay.addWidget(self.log_txt)

        lay.addWidget(log_card, stretch=1)

    def _adjust_tab_height(self):
        current_widget = self.tabs.currentWidget()
        if current_widget:
            needed_height = current_widget.sizeHint().height() + self.tabs.tabBar().height() + 15
            self.tabs.setFixedHeight(needed_height)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(50, self._adjust_tab_height)

    # ================== Tab 1：核心与压力 ==================
    def _build_tab_core(self):
        lay = QVBoxLayout(self.tab_core)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        main_hbox = QHBoxLayout()
        main_hbox.setSpacing(30)

        left_vbox = QVBoxLayout()
        left_vbox.setSpacing(12)

        l_row1 = QHBoxLayout()
        l_row1.setSpacing(10)
        lbl1 = self._section_label("身份信息")
        lbl1.setFixedWidth(65)
        l_row1.addWidget(lbl1)
        l_row1.addWidget(self._create_btn("读取 MAC", lambda: self._send_quick("EF020790976CFE")))
        l_row1.addWidget(self._create_btn("读版本", lambda: self._send_quick("EF0205721645FE")))
        left_vbox.addLayout(l_row1)

        l_row2 = QHBoxLayout()
        l_row2.setSpacing(10)
        lbl2 = self._section_label("压力测试")
        lbl2.setFixedWidth(65)
        l_row2.addWidget(lbl2)
        l_row2.addWidget(self._create_btn("开始测压", lambda: self._send_quick("EF020765572BFE"), kind="primary"))
        l_row2.addWidget(self._create_btn("停止测压", lambda: self._send_quick("EF020767D6EAFE"), kind="danger"))
        left_vbox.addLayout(l_row2)
        left_vbox.addStretch()

        right_vbox = QVBoxLayout()
        right_vbox.setSpacing(12)

        r_row1 = QHBoxLayout()
        r_row1.setSpacing(10)
        lbl3 = self._section_label("袖带充气")
        lbl3.setFixedWidth(65)
        r_row1.addWidget(lbl3)
        self.cuff_p_input = QLineEdit("150")
        self.cuff_p_input.setFixedSize(45, 34)
        self.cuff_p_input.setAlignment(Qt.AlignCenter)
        r_row1.addWidget(self.cuff_p_input)
        r_row1.addWidget(QLabel("mmHg"))
        self.cuff_t_input = QLineEdit("60")
        self.cuff_t_input.setFixedSize(45, 34)
        self.cuff_t_input.setAlignment(Qt.AlignCenter)
        r_row1.addWidget(self.cuff_t_input)
        r_row1.addWidget(QLabel("秒"))
        r_row1.addWidget(self._create_btn("执行充气", self._send_cuff_inflate, kind="primary"))
        r_row1.addWidget(self._create_btn("停止充气", lambda: self._send_quick("EF0207C95756FE"), kind="danger"))
        right_vbox.addLayout(r_row1)

        r_row2 = QHBoxLayout()
        r_row2.setSpacing(10)
        lbl4 = self._section_label("血压测量")
        lbl4.setFixedWidth(65)
        r_row2.addWidget(lbl4)
        r_row2.addWidget(self._create_btn("开始测量", lambda: self._send_quick("EF0207CA1757FE"), kind="primary"))
        r_row2.addWidget(self._create_btn("停止测量", lambda: self._send_quick("EF0207CBD697FE"), kind="danger"))
        r_row2.addWidget(self._create_btn("结束测量", lambda: self._send_quick("EF0207CC9755FE"), kind="danger"))
        right_vbox.addLayout(r_row2)
        right_vbox.addStretch()

        main_hbox.addLayout(left_vbox, 1)
        main_hbox.addLayout(right_vbox, 1)
        lay.addLayout(main_hbox)

    # ================== Tab 2：外设与传感器 ==================
    def _build_tab_sensor(self):
        lay = QVBoxLayout(self.tab_sensor)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        # 使用网格布局来实现两行左右严格对齐
        grid = QGridLayout()
        grid.setSpacing(15)
        
        # 设置前四列各占 1 份宽度，保证左右对称
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        grid.setColumnStretch(3, 1)

        # ---- 第一行 ----
        # 音频
        h1 = QHBoxLayout(); h1.setSpacing(10)
        lbl1 = self._section_label("音频播放"); lbl1.setFixedWidth(65)
        h1.addWidget(lbl1); h1.addWidget(self._create_btn("播放", lambda: self._send_quick("EF02077096E4FE"))); h1.addWidget(self._create_btn("停止", lambda: self._send_quick("EF0207715724FE"), kind="danger"))
        grid.addLayout(h1, 0, 0)

        # 触控
        h2 = QHBoxLayout(); h2.setSpacing(10)
        lbl2 = self._section_label("屏幕触控"); lbl2.setFixedWidth(65)
        h2.addWidget(lbl2); h2.addWidget(self._create_btn("开启", lambda: self._send_quick("EF02075216FDFE"))); h2.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF020753D73DFE"), kind="danger"))
        grid.addLayout(h2, 0, 1)

        # 按键
        h3 = QHBoxLayout(); h3.setSpacing(10)
        lbl3 = self._section_label("按键测试"); lbl3.setFixedWidth(65)
        h3.addWidget(lbl3); h3.addWidget(self._create_btn("开启", lambda: self._send_quick("EF020750973CFE"))); h3.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF02075156FCFE"), kind="danger"))
        grid.addLayout(h3, 0, 2)

        # G-Sensor
        h4 = QHBoxLayout(); h4.setSpacing(10)
        lbl4 = self._section_label("G-Sensor"); lbl4.setFixedWidth(65)
        h4.addWidget(lbl4); h4.addWidget(self._create_btn("开启", lambda: self._send_quick("EF0207609728FE"))); h4.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF02076156E8FE"), kind="danger"))
        grid.addLayout(h4, 0, 3)

        # ---- 第二行 ----
        # 显色（跨一列）
        h5 = QHBoxLayout(); h5.setSpacing(10)
        lbl5 = self._section_label("显色测试"); lbl5.setFixedWidth(65)
        h5.addWidget(lbl5); h5.addWidget(self._create_btn("开启", lambda: self._send_quick("EF02075496FFFE"))); h5.addWidget(self._create_btn("循环", lambda: self._send_quick("EF020755573FFE")))
        grid.addLayout(h5, 1, 0)

        # Flash
        h6 = QHBoxLayout(); h6.setSpacing(10)
        lbl6 = self._section_label("Flash"); lbl6.setFixedWidth(65)
        h6.addWidget(lbl6); h6.addWidget(self._create_btn("开始", lambda: self._send_quick("EF09075753796E6170736F29A8FE"))); h6.addWidget(self._create_btn("结束", lambda: self._send_quick("EF02075896FAFE"), kind="danger"))
        grid.addLayout(h6, 1, 1)

        # 气泵阀门（跨两列）
        h7 = QHBoxLayout(); h7.setSpacing(10)
        lbl7 = self._section_label("气泵阀门"); lbl7.setFixedWidth(65)
        h7.addWidget(lbl7); h7.addWidget(self._create_btn("开气泵", lambda: self._send_quick("EF02076896EEFE"))); h7.addWidget(self._create_btn("关气泵", lambda: self._send_quick("EF020769572EFE"), kind="danger")); h7.addWidget(self._create_btn("开气阀", lambda: self._send_quick("EF02076A172FFE"))); h7.addWidget(self._create_btn("关气阀", lambda: self._send_quick("EF02076BD6EFFE"), kind="danger"))
        grid.addLayout(h7, 1, 2, 1, 2)

        lay.addLayout(grid)
        lay.addStretch()

    # ================== Tab 3：高级/自定义 ==================
    def _build_tab_custom(self):
        lay = QVBoxLayout(self.tab_custom)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        main_hbox = QHBoxLayout()
        main_hbox.setSpacing(0)
        main_hbox.setContentsMargins(0, 0, 0, 0)

        left_widget = QWidget()
        left_lay = QVBoxLayout(left_widget)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(15)

        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

        # 第一行
        lbl_hex = self._section_label("自定义 Hex")
        lbl_hex.setFixedWidth(80)
        grid.addWidget(lbl_hex, 0, 0, Qt.AlignVCenter)

        row1_hbox = QHBoxLayout()
        row1_hbox.setContentsMargins(0, 0, 0, 0)
        row1_hbox.setSpacing(10)

        self.hex_input = QLineEdit()
        self.hex_input.setPlaceholderText("输入十六进制，例如: EF 02 07 65 57 2B FE")
        self.hex_input.setFixedHeight(34)
        self.hex_input.returnPressed.connect(self._send_manual)

        row1_hbox.addWidget(self.hex_input, 1)
        self.btn_send = self._create_btn("发送指令", self._send_manual, kind="primary")
        row1_hbox.addWidget(self.btn_send, 0)
        grid.addLayout(row1_hbox, 0, 1)

        # 第二行
        lbl_key = self._section_label("写加密 KEY")
        lbl_key.setFixedWidth(80)
        grid.addWidget(lbl_key, 1, 0, Qt.AlignVCenter)

        row2_hbox = QHBoxLayout()
        row2_hbox.setContentsMargins(0, 0, 0, 0)
        row2_hbox.setSpacing(10)

        btn_key = self._create_btn("一键写入", lambda: self._send_quick("EF6307A00697CFFA0F02EA4FC04A53C666BA68FBC4E4DEA2F1E1F2E41E9056A4C3412D86FAC3FDD66CAD7736FC63AC15549583E575C30C40733997AF5BC457214A26E6A9EA554C15BDC33ABF0A9EE6C6C5298391BB922DF8F6A6E46ECA0F10EC46534B6592D644FE"), kind="primary")
        row2_hbox.addWidget(btn_key, 0)
        row2_hbox.addSpacing(20)

        # ★ 将 ECG 文本和两个按钮打包成一个不可拆分的整体
        ecg_group = QHBoxLayout()
        ecg_group.setSpacing(10) # 调整内部间距，让文本和按钮靠得近
        lbl_ecg = self._section_label("ECG 测试")
        ecg_group.addWidget(lbl_ecg, 0)
        ecg_group.addWidget(self._create_btn("开始 ECG", lambda: self._send_quick("EF04057305001503FE")), 0)
        ecg_group.addWidget(self._create_btn("结束 ECG", lambda: self._send_quick("EF0405730501D4C3FE"), kind="danger"), 0)
        
        row2_hbox.addLayout(ecg_group)
        row2_hbox.addStretch()

        grid.addLayout(row2_hbox, 1, 1)

        left_lay.addLayout(grid)
        left_lay.addStretch()

        right_widget = QWidget()
        right_lay = QVBoxLayout(right_widget)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.addStretch()

        main_hbox.addWidget(left_widget, 4)
        main_hbox.addWidget(right_widget, 1)

        lay.addLayout(main_hbox)

    # ================== 工具方法 ==================
    def _update_ui_connected(self, port):
        self._is_connected = True
        self.status_lbl.setText("已连接")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #34C759; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #34C759; font-size: 20px; background: transparent; border: none;")
        self.sub_lbl.setText(f"({port})")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #6E6E73; background: transparent; border: none; margin-left: 5px;")
        self.btn_exit.setEnabled(True)

        # 连接后自动读取 MAC / 版本，填满顶栏身份信息区
        QTimer.singleShot(300, lambda: self._send_quick("EF020790976CFE"))
        QTimer.singleShot(900, lambda: self._send_quick("EF0205721645FE"))

    def _update_ui_disconnected(self):
        self._is_connected = False
        self.status_lbl.setText("未连接")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #6E6E73; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #AEAEB2; font-size: 20px; background: transparent; border: none;")
        self.sub_lbl.setText("请扫描设备")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #AEAEB2; background: transparent; border: none; margin-left: 5px;")
        self._identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        self._refresh_identity()
        self.btn_exit.setEnabled(False)

    def _refresh_identity(self):
        self.info_lbl.setText(device_identity_text(self._identity))

    def _section_label(self, text):
        lbl = QLabel(f"<b>{text}</b>")
        lbl.setStyleSheet("color: #6E6E73; font-size: 13px; margin-right: 5px; background: transparent; border: none;")
        return lbl

    def _create_btn(self, text, slot, kind="normal"):
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(34)

        if kind == "primary":
            btn.setStyleSheet("QPushButton { padding: 0 12px; background-color: #0071E3; color: white; border-radius: 6px; font-weight: bold; border: none; } QPushButton:hover { background-color: #0062CC; }")
        elif kind == "danger":
            btn.setStyleSheet("QPushButton { padding: 0 12px; background-color: #FF3B30; color: white; border-radius: 6px; font-weight: bold; border: none; } QPushButton:hover { background-color: #D93025; }")
        else:
            btn.setStyleSheet("QPushButton { padding: 0 12px; background-color: #E9E9EE; color: #1D1D1F; border-radius: 6px; font-weight: bold; border: none; } QPushButton:hover { background-color: #D1D1D6; }")
        btn.clicked.connect(slot)
        return btn

    def _log(self, text, color="#333333"):
        self.log_txt.append(f'<span style="color: {color};">{text}</span>')
        sb = self.log_txt.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _send_quick(self, cmd_hex):
        if not self._is_connected or not self.dut.ser:
            self._log("请先连接设备", "#FF3B30")
            return
        s = cmd_hex.replace(" ", "").strip()
        if not s or len(s) % 2 != 0:
            self._log("Hex 长度非法", "#FF3B30")
            return
        try:
            data = bytes.fromhex(s)
        except ValueError as e:
            self._log(f"Hex 解析失败: {e}", "#FF3B30")
            return
        if len(data) < 6:
            self._log("帧过短（<6 字节）", "#FF3B30")
            return
        if self.dut.write(data):
            self._log(f"[TX] {data.hex().upper()}", "#0071E3")
        else:
            self._log("串口写入失败", "#FF3B30")

    def _send_manual(self):
        self._send_quick(self.hex_input.text())

    def _send_cuff_inflate(self):
        try:
            p = int(self.cuff_p_input.text())
            t = int(self.cuff_t_input.text())
            data = P.mmhg_to_le_bytes(p) + int(t).to_bytes(2, "little")
            pkt = P.pkt_pack(0x07, 0xC8, data)
            self._send_quick(pkt.hex())
        except Exception as e:
            self._log(f"袖带参数无效: {e}", "#FF3B30")

    def _auto_connect(self):
        if self.dut.ser:
            self._log(f"已连接 {self.dut.port}，无需重复扫描", "#34C759")
            return
        if self.dut.is_watching:
            self._log("扫描已由其他界面启动，成功后本界面会自动同步连接状态", "#FF9500")
            return

        self._log("正在扫描并进入产测...", "#0071E3")
        self.status_lbl.setText("正在扫描...")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #FF9500; font-size: 20px; background: transparent; border: none;")
        self.sub_lbl.setText("等待设备响应")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #FF9500; background: transparent; border: none; margin-left: 5px;")

        enter_cmd = bytes.fromhex("EF02070156C0FE")

        def on_success(port):
            self.ui_q.put(("connected", port))
        def on_log(msg):
            self.ui_q.put(("log", msg))

        ok = self.dut.start_watcher(enter_cmd, on_success, on_log)
        if not ok:
            self._log("扫描已由其他界面启动，成功后本界面会自动同步连接状态", "#FF9500")
            return
        self._scan_timeout.start(20000)

    def _on_scan_timeout(self):
        if not self.dut.ser:
            self._log("扫描未完成（20 秒），可再次点击扫描重试", "#FF3B30")
            self._update_ui_disconnected()

    def _exit_factory(self):
        close_port = self._owns_dut
        self.dut.exit_factory(close_port=close_port)
        self._log("已发送退出产测命令（全局）", "#FF3B30")
        self._scan_timeout.stop()
        self._update_ui_disconnected()

    def _poll_queue(self):
        while not self.ui_q.empty():
            msg = self.ui_q.get()
            if msg[0] == "dut_state":
                _, connected, port = msg
                if connected:
                    self._scan_timeout.stop()
                    self._update_ui_connected(port)
                else:
                    self._update_ui_disconnected()
            elif msg[0] == "connected":
                self._scan_timeout.stop()
                self._update_ui_connected(msg[1])
                self._log(f"成功进入产测，端口: {msg[1]}", "#34C759")
            elif msg[0] == "log":
                self._log(msg[1], "#6E6E73")

        if self._is_connected and self.dut.ser:
            while not self.dut._rx_q.empty():
                try:
                    fr = self.dut._rx_q.get_nowait()
                    raw_hex = fr["raw"].hex().upper()
                    self._log(f"[RX] {raw_hex}", "#1D1D1F")

                    if len(fr["data"]) == 1 and fr["data"][0] == 0x00:
                        self._log("  └─ 解析: 指令执行成功 (ACK)", "#34C759")
                    else:
                        if fr["ctrl"] == 0x90:
                            mac_info = P.parse_mac(fr)
                            if mac_info:
                                self._log(f"  └─ MAC = {mac_info.get('mac')}", "#FF9500")
                                self._identity["mac"] = mac_info.get("mac", "未知")
                                self._refresh_identity()
                        elif fr["ctrl"] == 0x72:
                            info = P.parse_mac_version(fr)
                            if info:
                                self._log(f"  └─ MAC = {info.get('mac')}", "#FF9500")
                                self._log(f"  └─ 版本 = {info.get('ver_num')} | 字符串 = {info.get('extra_str')}", "#FF9500")
                                self._identity["mac"] = info.get("mac") or self._identity["mac"]
                                self._identity["dut_ver"] = info.get("ver_num", "未知")
                                self._identity["dut_extra"] = info.get("extra_str", "")
                                self._refresh_identity()
                        elif fr["ctrl"] == 0x52:
                            coord = P.parse_touch_coord(fr)
                            if coord:
                                self._log(f"  └─ 触摸坐标: X={coord['x']}, Y={coord['y']}", "#FF9500")
                        elif fr["ctrl"] == 0x60:
                            gs = P.parse_gsensor_data(fr)
                            if gs:
                                self._log(f"  └─ 加速度: X={gs['x']}, Y={gs['y']}, Z={gs['z']}", "#FF9500")
                        elif fr["ctrl"] == 0xC8:
                            stat = P.parse_cuff_inflate_status(fr)
                            if stat:
                                self._log(f"  └─ 充气状态: 当前压力 {stat['pressure']} mmHg, 已运行 {stat['seconds']} 秒", "#FF9500")
                        elif fr["ctrl"] == 0xCA:
                            bp = P.parse_cuff_realtime(fr)
                            if bp:
                                if bp["type"] == "realtime":
                                    self._log(f"  └─ 血压测量实时压: {bp['pressure']} mmHg", "#FF9500")
                                else:
                                    self._log(f"  └─ 血压测量结果: 高压={bp['sys']}, 低压={bp['dia']}, 平均压={bp['map']}, 脉率={bp['pulse']}", "#34C759")
                except queue.Empty:
                    break

    def closeEvent(self, event):
        self.timer.stop()
        self._scan_timeout.stop()
        try:
            self.dut.remove_state_listener(self._on_dut_state)
        except Exception:
            pass
        if self._owns_dut:
            try: self.dut.close()
            except Exception: pass
        event.accept()