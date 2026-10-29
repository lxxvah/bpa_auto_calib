# ui_qt/dut_debug_window.py
import queue
import threading
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTextEdit, QFrame,
                               QTabWidget, QGridLayout, QSizePolicy)
from PySide6.QtCore import QTimer, Qt
from device.dut_service import DutService
from device import protocol as P


class DutDebugWindow(QMainWindow):
    def __init__(self, dut_service=None):
        super().__init__()
        self.dut = dut_service if dut_service is not None else DutService()
        self._owns_dut = dut_service is None
        self.ui_q = queue.Queue()
        self._is_connected = False

        self.setWindowTitle("产测综合控制台")
        # 将默认宽度设置得贴合卡片2内容所需的自然宽度
        self.resize(860, 750) 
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
        self.timer.start(50)

        if self.dut.ser:
            self._update_ui_connected(self.dut.port)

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

        # 将按钮推向右侧的自动弹簧
        conn_lay.addStretch()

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

        # ★ 核心修改：在按钮最右侧加一个固定宽度的弹簧，把按钮向左挤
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

    # ================== Tab 1：左右 1:1，两行严格对齐铺满 ==================
    def _build_tab_core(self):
        lay = QVBoxLayout(self.tab_core)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(15)

        main_hbox = QHBoxLayout()
        main_hbox.setSpacing(25) 

        # ===== 左半区 =====
        left_vbox = QVBoxLayout()
        left_vbox.setSpacing(10)
        
        # 左 第一行
        l_row1 = QHBoxLayout()
        l_row1.setSpacing(10)
        lbl1 = self._section_label("身份信息")
        lbl1.setFixedWidth(65)
        l_row1.addWidget(lbl1)
        l_row1.addWidget(self._create_btn("读取 MAC", lambda: self._send_quick("EF020790976CFE")))
        l_row1.addWidget(self._create_btn("读版本", lambda: self._send_quick("EF0205721645FE")))
        l_row1.addSpacing(5)
        lbl2 = self._section_label("压力测试")
        lbl2.setFixedWidth(65)
        l_row1.addWidget(lbl2)
        l_row1.addWidget(self._create_btn("开始测压", lambda: self._send_quick("EF020765572BFE"), kind="primary"))
        l_row1.addWidget(self._create_btn("停止测压", lambda: self._send_quick("EF020767D6EAFE"), kind="danger"))
        left_vbox.addLayout(l_row1)

        # 左 第二行
        l_row2 = QHBoxLayout()
        l_row2.setSpacing(10)
        lbl3 = self._section_label("袖带充气")
        lbl3.setFixedWidth(65)
        l_row2.addWidget(lbl3)
        
        self.cuff_p_input = QLineEdit("150")
        self.cuff_p_input.setFixedSize(45, 34)
        self.cuff_p_input.setAlignment(Qt.AlignCenter)
        l_row2.addWidget(self.cuff_p_input)
        l_row2.addWidget(QLabel("mmHg"))
        
        self.cuff_t_input = QLineEdit("60")
        self.cuff_t_input.setFixedSize(45, 34)
        self.cuff_t_input.setAlignment(Qt.AlignCenter)
        l_row2.addWidget(self.cuff_t_input)
        l_row2.addWidget(QLabel("秒"))
        
        l_row2.addWidget(self._create_btn("执行充气", self._send_cuff_inflate, kind="primary"))
        left_vbox.addLayout(l_row2)

        # ===== 右半区 =====
        right_vbox = QVBoxLayout()
        right_vbox.setSpacing(10)

        # 右 第一行
        r_row1 = QHBoxLayout()
        r_row1.setSpacing(10)
        lbl4 = self._section_label("屏幕触控")
        lbl4.setFixedWidth(65)
        r_row1.addWidget(lbl4)
        r_row1.addWidget(self._create_btn("触摸开", lambda: self._send_quick("EF02075216FDFE")))
        r_row1.addWidget(self._create_btn("触摸关", lambda: self._send_quick("EF020753D73DFE"), kind="danger"))
        r_row1.addWidget(self._create_btn("显色开", lambda: self._send_quick("EF02075496FFFE")))
        r_row1.addWidget(self._create_btn("显色换", lambda: self._send_quick("EF020755573FFE")))
        r_row1.addWidget(self._create_btn("显色关", lambda: self._send_quick("EF020756173EFE"), kind="danger"))
        right_vbox.addLayout(r_row1)

        # 右 第二行
        r_row2 = QHBoxLayout()
        r_row2.setSpacing(10)
        lbl5 = self._section_label("气泵/阀门")
        lbl5.setFixedWidth(65)
        r_row2.addWidget(lbl5)
        r_row2.addWidget(self._create_btn("开始气泵", lambda: self._send_quick("EF02076896EEFE")))
        r_row2.addWidget(self._create_btn("停止气泵", lambda: self._send_quick("EF020769572EFE")))
        r_row2.addWidget(self._create_btn("打开泄气阀", lambda: self._send_quick("EF02076A172FFE")))
        r_row2.addWidget(self._create_btn("关闭泄气阀", lambda: self._send_quick("EF02076BD6EFFE"), kind="danger"))
        right_vbox.addLayout(r_row2)

        main_hbox.addLayout(left_vbox, 1)
        main_hbox.addLayout(right_vbox, 1)
        lay.addLayout(main_hbox)

        # 设置按钮铺满
        for vbox in (left_vbox, right_vbox):
            for i in range(vbox.count()):
                row_layout = vbox.itemAt(i).layout()
                if row_layout:
                    for j in range(row_layout.count()):
                        item = row_layout.itemAt(j)
                        if item.widget() and isinstance(item.widget(), QPushButton):
                            item.widget().setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # ================== Tab 2：自然紧凑作为宽度基准 ==================
    def _build_tab_sensor(self):
        lay = QHBoxLayout(self.tab_sensor)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(12)

        lay.addWidget(self._section_label("音频"))
        lay.addWidget(self._create_btn("播放", lambda: self._send_quick("EF02077096E4FE")))
        lay.addWidget(self._create_btn("停止", lambda: self._send_quick("EF0207715724FE"), kind="danger"))
        lay.addSpacing(10)

        lay.addWidget(self._section_label("按键"))
        lay.addWidget(self._create_btn("开启", lambda: self._send_quick("EF020750973CFE")))
        lay.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF02075156FCFE"), kind="danger"))
        lay.addSpacing(10)

        lay.addWidget(self._section_label("G-Sensor"))
        lay.addWidget(self._create_btn("开启", lambda: self._send_quick("EF0207609728FE")))
        lay.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF02076156E8FE"), kind="danger"))
        lay.addSpacing(10)

        lay.addWidget(self._section_label("Flash"))
        lay.addWidget(self._create_btn("读写开始", lambda: self._send_quick("EF09075753796E6170736F29A8FE")))
        lay.addWidget(self._create_btn("读写结束", lambda: self._send_quick("EF02075896FAFE"), kind="danger"))
        
        lay.addStretch()

    # ================== Tab 3：左右 4:1 ==================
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

        lbl_key = self._section_label("写加密 KEY")
        lbl_key.setFixedWidth(80)
        grid.addWidget(lbl_key, 1, 0, Qt.AlignVCenter)

        row2_hbox = QHBoxLayout()
        row2_hbox.setContentsMargins(0, 0, 0, 0)
        row2_hbox.setSpacing(10)
        
        btn_key = self._create_btn("一键写入", lambda: self._send_quick("EF6307A00697CFFA0F02EA4FC04A53C666BA68FBC4E4DEA2F1E1F2E41E9056A4C3412D86FAC3FDD66CAD7736FC63AC15549583E575C30C40733997AF5BC457214A26E6A9EA554C15BDC33ABF0A9EE6C6C5298391BB922DF8F6A6E46ECA0F10EC46534B6592D644FE"), kind="primary")
        row2_hbox.addWidget(btn_key, 0)
        row2_hbox.addSpacing(20)

        lbl_ecg = self._section_label("ECG 测试")
        row2_hbox.addWidget(lbl_ecg, 0)
        
        row2_hbox.addWidget(self._create_btn("开始 ECG", lambda: self._send_quick("EF04057305001503FE")), 0)
        row2_hbox.addWidget(self._create_btn("结束 ECG", lambda: self._send_quick("EF0405730501D4C3FE"), kind="danger"), 0)
        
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
        self.btn_connect.setEnabled(True)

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
        self.log_txt.ensureCursorVisible()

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
            self._update_ui_connected(self.dut.port)
            self._log(f"复用已连接端口 {self.dut.port}", "#34C759")
            return

        self.btn_connect.setEnabled(False)
        self.status_lbl.setText("正在扫描 DUT...")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #FF9500; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #FF9500; font-size: 20px; background: transparent; border: none;")
        self.sub_lbl.setText("等待插入数据线")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #FF9500; background: transparent; border: none; margin-left: 5px;")
        
        self._log("开始扫描串口并发送进入产测命令...")

        enter_cmd = bytes.fromhex("EF02070156C0FE")

        def task():
            def on_success(port):
                self.ui_q.put(("connected", port))
            def on_log(msg):
                self.ui_q.put(("log", msg))
            self.dut.start_watcher(enter_cmd, on_success, on_log)

        threading.Thread(target=task, daemon=True).start()

    def _exit_factory(self):
        close_port = self._owns_dut
        self.dut.exit_factory(close_port=close_port)
        self._is_connected = False
        
        self.status_lbl.setText("未连接")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #6E6E73; background: transparent; border: none;")
        self.status_dot.setStyleSheet("color: #AEAEB2; font-size: 20px; background: transparent; border: none;")
        self.sub_lbl.setText("请扫描设备")
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #AEAEB2; background: transparent; border: none; margin-left: 5px;")
        
        self._log("已发送退出产测命令", "#FF3B30")
        self.btn_exit.setEnabled(False)
        self.btn_connect.setEnabled(True)

    def _poll_queue(self):
        while not self.ui_q.empty():
            msg = self.ui_q.get()
            if msg[0] == "connected":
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
                        elif fr["ctrl"] == 0x72:
                            info = P.parse_mac_version(fr)
                            if info:
                                self._log(f"  └─ MAC = {info.get('mac')}", "#FF9500")
                                self._log(f"  └─ 版本 = {info.get('ver_num')} | 信息 = {info.get('extra_str')}", "#FF9500")
                        elif fr["ctrl"] == 0x52:
                            coord = P.parse_touch_coord(fr)
                            if coord:
                                self._log(f"  └─ 触摸坐标: X={coord['x']}, Y={coord['y']}", "#FF9500")
                        elif fr["ctrl"] == 0x60:
                            gs = P.parse_gsensor_data(fr)
                            if gs:
                                self._log(f"  └─ 加速度: X={gs['x']}, Y={gs['y']}, Z={gs['z']}", "#FF9500")
                        elif fr["ctrl"] == 0xCA:
                            bp = P.parse_cuff_realtime(fr)
                            if bp:
                                if bp["type"] == "realtime":
                                    self._log(f"  └─ 实时压力: {bp['pressure']} mmHg", "#FF9500")
                                else:
                                    self._log(f"  └─ 血压结果: 高压={bp['sys']}, 低压={bp['dia']}, 脉率={bp['pulse']}", "#34C759")
                except queue.Empty:
                    break

    def closeEvent(self, event):
        self.timer.stop()
        if self._owns_dut:
            try: self.dut.close()
            except Exception: pass
        event.accept()