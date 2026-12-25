# ui_qt/dut_debug_window.py
import queue
import threading
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTextEdit, QFrame,
                               QTabWidget, QGridLayout, QSizePolicy)
from PySide6.QtCore import QTimer, Qt
from device.dut_service import DutService
from device import protocol as P
from ui_qt.widgets import ShrinkLabel, device_identity_text


# ==================== 命令名表（来自产测指令协议表）====================
# (FUNC, CTRL) -> 中文名，用于 TX 备注和 RX ACK 标注
CMD_NAMES = {
    (0x07, 0x01): "进入产测",
    (0x07, 0x10): "退出产测",
    (0x07, 0xA0): "写加密KEY",
    (0x07, 0x90): "读取MAC地址",
    (0x07, 0x70): "开始播放音频",
    (0x07, 0x71): "停止播放音频",
    (0x07, 0x72): "增加音量测试",
    (0x07, 0x73): "降低音量测试",
    (0x07, 0x52): "开始触键测试",
    (0x07, 0x53): "关闭触键测试",
    (0x07, 0x54): "开启显示屏测试",
    (0x07, 0x55): "显色测试切换颜色",
    (0x07, 0x56): "关闭显示屏测试",
    (0x07, 0x50): "按键测试开始",
    (0x07, 0x51): "按键测试结束",
    (0x07, 0x57): "flash读写开始",
    (0x07, 0x58): "flash读写结束",
    (0x07, 0x60): "G-Sensor加速传感器开始",
    (0x07, 0x61): "G-Sensor加速传感器关闭",
    (0x07, 0x62): "设置G-Sensor上传间隔",
    (0x07, 0x65): "压力传感器测试开始",
    (0x07, 0x66): "压力传感器标定",
    (0x07, 0x67): "压力传感器测试停止",
    (0x07, 0x68): "气泵测试开始",
    (0x07, 0x69): "气泵测试停止",
    (0x07, 0x6A): "打开气阀测试",
    (0x07, 0x6B): "关闭气阀测试",
    (0x07, 0xC8): "袖带充气到目标压力",
    (0x07, 0xC9): "袖带停止充气",
    (0x07, 0xCA): "开始一次血压测量",
    (0x07, 0xCB): "测量中停止血压测量",
    (0x07, 0xCC): "结束一次血压测量",
    (0x05, 0x72): "获取MAC+软件版本",
    (0x05, 0x73): "ECG测试",
}


class DutDebugWindow(QWidget):
    def __init__(self, dut_service=None, on_full_rescan=None):
        super().__init__()
        self.dut = dut_service if dut_service is not None else DutService()
        self.on_full_rescan = on_full_rescan
        self._owns_dut = dut_service is None
        self.ui_q = queue.Queue()
        self._is_connected = False
        self._identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        self._identity_requested = False

        self.setStyleSheet("""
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
        self.dut.add_frame_listener(self._on_frame)
        if self.dut.ser:
            self._update_ui_connected(self.dut.port)

    def _on_frame(self, fr):
        """串口线程回调：转成队列消息，由主线程解析/打印（不抢占 _rx_q）。"""
        self.ui_q.put(("rx", fr))

    def _on_dut_state(self, connected: bool, port: str):
        self.ui_q.put(("dut_state", connected, port))

    def _setup_ui(self):
        lay = QVBoxLayout(self)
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

        self.btn_rescan_all = QPushButton("全量重扫")
        self.btn_rescan_all.setStyleSheet("font-size: 12px; padding: 6px 10px; background-color: #F2F2F7; color: #1D1D1F; border-radius: 6px; font-weight: bold; border: none;")
        self.btn_rescan_all.setCursor(Qt.PointingHandCursor)
        self.btn_rescan_all.setToolTip("清除非产测端口记录并重新扫描全部串口")
        self.btn_rescan_all.clicked.connect(self._on_full_rescan_clicked)
        conn_lay.addWidget(self.btn_rescan_all)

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
        self.log_txt.setStyleSheet("QTextEdit { font-family: Consolas; font-size: 13px; background: #F9F9FB; border: none; border-radius: 8px; padding: 10px; outline: none; } QScrollBar:vertical { width: 0px; background: transparent; } QScrollBar:horizontal { height: 0px; background: transparent; }")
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
        l_row2.addWidget(self._create_btn("开始压力传感器测试", lambda: self._send_quick("EF020765572BFE"), kind="primary"))
        l_row2.addWidget(self._create_btn("停止压力传感器测试", lambda: self._send_quick("EF020767D6EAFE"), kind="danger"))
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
        h3.addWidget(lbl3); h3.addWidget(self._create_btn("开始按键测试", lambda: self._send_quick("EF020750973CFE"), kind="primary")); h3.addWidget(self._create_btn("结束按键测试", lambda: self._send_quick("EF02075156FCFE"), kind="danger"))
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
        h5.addWidget(lbl5); h5.addWidget(self._create_btn("开启", lambda: self._send_quick("EF02075496FFFE"))); h5.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF020755573FFE"), kind="danger"))
        grid.addLayout(h5, 1, 0)

        # Flash
        h6 = QHBoxLayout(); h6.setSpacing(10)
        lbl6 = self._section_label("Flash"); lbl6.setFixedWidth(65)
        h6.addWidget(lbl6); h6.addWidget(self._create_btn("开始", lambda: self._send_quick("EF09075753796E6170736F29A8FE"))); h6.addWidget(self._create_btn("结束", lambda: self._send_quick("EF02075896FAFE"), kind="danger"))
        grid.addLayout(h6, 1, 1)

        # 气泵（第 2 行第 3 列，与其他分组保持一致的“开启/关闭”样式）
        h7 = QHBoxLayout(); h7.setSpacing(10)
        lbl7 = self._section_label("气泵测试"); lbl7.setFixedWidth(65)
        h7.addWidget(lbl7); h7.addWidget(self._create_btn("开启", lambda: self._send_quick("EF02076896EEFE"))); h7.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF020769572EFE"), kind="danger"))
        grid.addLayout(h7, 1, 2)

        # 阀门（第 2 行第 4 列）
        h8 = QHBoxLayout(); h8.setSpacing(10)
        lbl8 = self._section_label("阀门测试"); lbl8.setFixedWidth(65)
        h8.addWidget(lbl8); h8.addWidget(self._create_btn("开启", lambda: self._send_quick("EF02076A172FFE"))); h8.addWidget(self._create_btn("关闭", lambda: self._send_quick("EF02076BD6EFFE"), kind="danger"))
        grid.addLayout(h8, 1, 3)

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

        # 一行排布：Hex 输入 → 发送指令 ‖ 写加密 KEY → 一键写入 ‖ ECG 测试 → 开始/结束
        # 只有输入框弹性伸缩，其余控件固定宽度
        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(0, 0, 0, 0)

        lbl_hex = self._section_label("自定义 Hex")
        lbl_hex.setFixedWidth(80)
        row.addWidget(lbl_hex, 0, Qt.AlignVCenter)

        self.hex_input = QLineEdit()
        self.hex_input.setPlaceholderText("支持 0x67 / EF020765572BFE / EF 02 07 65…")
        self.hex_input.setFixedHeight(34)
        self.hex_input.setMinimumWidth(150)
        self.hex_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.hex_input.returnPressed.connect(self._send_manual)
        row.addWidget(self.hex_input, 1)

        self.btn_send = self._create_btn("发送指令", self._send_manual, kind="primary")
        row.addWidget(self.btn_send, 0, Qt.AlignVCenter)

        row.addSpacing(14)
        lbl_key = self._section_label("写加密 KEY")
        row.addWidget(lbl_key, 0, Qt.AlignVCenter)
        btn_key = self._create_btn("一键写入", lambda: self._send_quick("EF6307A00697CFFA0F02EA4FC04A53C666BA68FBC4E4DEA2F1E1F2E41E9056A4C3412D86FAC3FDD66CAD7736FC63AC15549583E575C30C40733997AF5BC457214A26E6A9EA554C15BDC33ABF0A9EE6C6C5298391BB922DF8F6A6E46ECA0F10EC46534B6592D644FE"), kind="primary")
        row.addWidget(btn_key, 0, Qt.AlignVCenter)

        row.addSpacing(14)
        lbl_ecg = self._section_label("ECG 测试")
        row.addWidget(lbl_ecg, 0, Qt.AlignVCenter)
        row.addWidget(self._create_btn("开始 ECG", lambda: self._send_quick("EF04057305001503FE")), 0, Qt.AlignVCenter)
        row.addWidget(self._create_btn("结束 ECG", lambda: self._send_quick("EF0405730501D4C3FE"), kind="danger"), 0, Qt.AlignVCenter)

        left_lay.addLayout(row)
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

        # 连接后自动读取 MAC / 版本（同一连接周期只发一次）
        # 仅在本页可见时触发，避免隐藏页面在后台抢占共享串口
        if self.isVisible():
            self._schedule_identity_reads()

    def _schedule_identity_reads(self):
        if self._identity_requested:
            return
        self._identity_requested = True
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
        self._identity_requested = False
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
            name = self._cmd_name(data)
            suffix = f"  ← {name}" if name else ""
            self._log(f"[TX] {data.hex().upper()}{suffix}", "#0071E3")
        else:
            self._log("串口写入失败", "#FF3B30")

    @staticmethod
    def _cmd_name(frame_bytes):
        """从完整帧字节里查命令中文名（用于 TX 备注）。"""
        try:
            fr = P.pkt_unpack(frame_bytes)
            if fr:
                return CMD_NAMES.get((fr["func"], fr["ctrl"]))
        except Exception:
            pass
        return None

    # 按键名映射：固件文本键名 -> 中文名（测到新键名后在此补充）
    KEY_NAME_MAP = {
        "power on": "开机键",
        "power off": "关机键",
        "measure": "测量键",
        "pressure": "加压键",
    }

    @classmethod
    def _parse_key_report(cls, txt):
        """解析按键上报文本。

        固件格式: "<键名> mcu test pressed"，可能重复拼接，如:
        "power on mcu test pressed mcu test pressed" （开机键在MCU产测中被按下，
        固件重复上报两次）。
        返回 (键名描述列表, "pressed"出现次数)。
        """
        MARK = "mcu test pressed"
        segs = [s.strip() for s in txt.lower().split(MARK)]
        presses = len(segs) - 1 if len(segs) > 1 else 1
        keys = []
        for s in segs:
            if not s:
                continue
            label = cls.KEY_NAME_MAP.get(s)
            keys.append(f"{label}（{s}）" if label else f"未知键“{s}”")
        return keys, presses

    def _send_manual(self):
        """自定义 Hex：自动识别多格式输入 → 自动补成完整帧 → 发送。"""
        raw, err = P.parse_hex_text(self.hex_input.text())
        if err:
            self._log(f"Hex 格式错误: {err}", "#FF3B30")
            return
        frame, info, err2 = P.build_frame(raw)
        if err2:
            self._log(f"命令无法识别: {err2}", "#FF3B30")
            return
        self._log(f"[识别] {info} → {frame.hex().upper()}", "#6E6E73")
        self._send_quick(frame.hex())

    def _send_cuff_inflate(self):
        try:
            p = int(self.cuff_p_input.text())
            t = int(self.cuff_t_input.text())
            data = P.mmhg_to_le_bytes(p) + int(t).to_bytes(2, "little")
            pkt = P.pkt_pack(0x07, 0xC8, data)
            self._send_quick(pkt.hex())
        except Exception as e:
            self._log(f"袖带参数无效: {e}", "#FF3B30")

    def _on_full_rescan_clicked(self):
        if callable(self.on_full_rescan):
            self.on_full_rescan()
        self._log("已清空非产测端口记录，开始全量重扫", "#0071E3")
        self._auto_connect()

    def _auto_connect(self):
        if self.dut.ser:
            self._log(f"已连接 {self.dut.port}，正在刷新 MAC/版本...", "#34C759")
            self._identity_requested = False   # 允许本次点击重新读取身份
            self._update_ui_connected(self.dut.port)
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
        self._scan_timeout.stop()
        self._update_ui_disconnected()
        self._log("正在退出产测（全局）...", "#FF3B30")

        def cleanup():
            try:
                self.dut.exit_factory(close_port=True)
            except Exception as e:
                self.ui_q.put(("log", f"退出产测异常: {e}"))
            self.ui_q.put(("log", "已退出产测，串口已关闭"))

        threading.Thread(target=cleanup, daemon=True).start()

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
            elif msg[0] == "rx":
                if self._is_connected:
                    self._handle_rx_frame(msg[1])
            elif msg[0] == "log":
                self._log(msg[1], "#6E6E73")

    def _handle_rx_frame(self, fr):
        raw_hex = fr["raw"].hex().upper()
        self._log(f"[RX] {raw_hex}", "#1D1D1F")

        # ---- ASCII 文本帧（按键上报，无 EF 头/CRC）----
        if fr.get("text") is not None:
            keys, presses = self._parse_key_report(fr["text"])
            if keys:
                body = "、".join(keys)
                if presses > 1:
                    self._log(f"  └─ 按键上报: {body}  （mcu test pressed ×{presses}）", "#34C759")
                else:
                    self._log(f"  └─ 按键上报: {body}", "#34C759")
            else:
                self._log(f"  └─ 文本上报: “{fr['text']}”", "#34C759")
            return

        # ---- 无法归类的原始字节（既不是 EF 帧也不是文本帧）----
        if fr.get("raw_bytes") is not None:
            jb = fr["raw_bytes"]
            try:
                ascii_txt = jb.decode("ascii")
                printable = all(32 <= ord(c) <= 126 for c in ascii_txt)
            except UnicodeDecodeError:
                printable = False
            extra = f"  (ASCII: “{ascii_txt}”)" if printable else ""
            self._log(f"  └─ ⚠ 未识别原始字节: {jb.hex().upper()}{extra}", "#FF3B30")
            return

        name = CMD_NAMES.get((fr["func"], fr["ctrl"]))
        d = fr.get("data", b"")
        ctrl = fr["ctrl"]

        # ---- ACK: DATA=[0x00]，标注是哪条命令的回执 ----
        if len(d) == 1 and d[0] == 0x00:
            if name:
                self._log(f"  └─ 解析: {name} 执行成功 (ACK)", "#34C759")
            else:
                self._log(f"  └─ 解析: 指令执行成功 (ACK) "
                          f"FUNC=0x{fr['func']:02X} CTRL=0x{ctrl:02X}", "#34C759")
            return

        # ---- 数据帧：逐类型解析；任何分支解析失败也必须落一行，绝不静默丢弃 ----
        lines = []   # (文本, 颜色)
        if ctrl == 0x90:
            mac_info = P.parse_mac(fr)
            if mac_info:
                lines.append((f"MAC = {mac_info.get('mac')}", "#FF9500"))
                self._identity["mac"] = mac_info.get("mac", "未知")
                self._refresh_identity()
            else:
                lines.append((f"MAC帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        elif fr["func"] == 0x05 and ctrl == 0x72:
            info = P.parse_mac_version(fr)
            if info:
                lines.append((f"MAC = {info.get('mac')}", "#FF9500"))
                lines.append((f"版本 = {info.get('ver_num')} | 字符串 = {info.get('extra_str')}", "#FF9500"))
                self._identity["mac"] = info.get("mac") or self._identity["mac"]
                self._identity["dut_ver"] = info.get("ver_num", "未知")
                self._identity["dut_extra"] = info.get("extra_str", "")
                self._refresh_identity()
            else:
                lines.append((f"版本帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        elif ctrl == 0x52:
            coord = P.parse_touch_coord(fr)
            if coord:
                lines.append((f"触摸坐标: X={coord['x']}, Y={coord['y']}", "#FF9500"))
            else:
                lines.append((f"触控帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        elif ctrl == 0x60:
            gs = P.parse_gsensor_data(fr)
            if gs:
                lines.append((f"加速度: X={gs['sx']:+5d}, Y={gs['sy']:+5d}, Z={gs['sz']:+5d}"
                              f"  |  角度: pitch={gs['pitch']:+6.1f}°, roll={gs['roll']:+6.1f}°", "#FF9500"))
            else:
                lines.append((f"G-Sensor帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        elif ctrl == 0x65:
            # 压力传感器帧: DATA = [原始ADC int32 小端][压力 mmHg uint16 小端]
            adc = int.from_bytes(d[:4], "little", signed=True) if len(d) >= 4 else None
            p = P.parse_read_pressure(fr)
            if p is None:
                lines.append((f"压力传感器: 无效数据（ADC={adc}，传感器未就绪）", "#FF9500"))
            else:
                lines.append((f"压力传感器: {p:.0f} mmHg  (原始ADC={adc})", "#FF9500"))
        elif ctrl == 0xC8:
            stat = P.parse_cuff_inflate_status(fr)
            if stat:
                lines.append((f"充气状态: 当前压力 {stat['pressure']} mmHg, 已运行 {stat['seconds']} 秒", "#FF9500"))
            else:
                lines.append((f"充气状态帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        elif ctrl == 0x50 or ctrl == 0x51:
            # 按键测试: 按下实体按键后设备上报键值帧
            if d:
                lines.append((f"按键上报: 键值=0x{d.hex().upper()}"
                              f"  (十进制: {' '.join(str(b) for b in d)})", "#34C759"))
            else:
                lines.append((f"按键帧 DATA 为空", "#FF3B30"))
        elif ctrl == 0xCA:
            bp = P.parse_cuff_realtime(fr)
            if bp and bp["type"] == "realtime":
                lines.append((f"血压测量实时压: {bp['pressure']} mmHg", "#FF9500"))
            elif bp:
                lines.append((f"血压测量结果: 当前={bp['current']} mmHg, 高压={bp['sys']}, "
                              f"低压={bp['dia']}, 平均压={bp['map']}, 脉率={bp['pulse']}", "#34C759"))
            else:
                lines.append((f"血压帧解析失败 DATA={d.hex().upper()}", "#FF3B30"))
        else:
            # 兜底: 未识别的数据帧也要显示出来，避免静默丢弃
            label = f"{name}帧" if name else "未识别帧"
            lines.append((f"{label}: FUNC=0x{fr['func']:02X} CTRL=0x{ctrl:02X}"
                          f" DATA={d.hex().upper()}", "#6E6E73"))

        for t, c in lines:
            self._log(f"  └─ {t}", c)

    def is_busy(self):
        """扫描进行中时禁止切换页面。"""
        return self._scan_timeout.isActive()

    def refresh_on_show(self):
        """切回本页时同步连接状态并按需触发身份读取。"""
        if self.dut.ser:
            self._update_ui_connected(self.dut.port)
            self._schedule_identity_reads()
        else:
            self._update_ui_disconnected()

    def shutdown(self):
        self.timer.stop()
        self._scan_timeout.stop()
        try:
            self.dut.remove_state_listener(self._on_dut_state)
        except Exception:
            pass
        try:
            self.dut.remove_frame_listener(self._on_frame)
        except Exception:
            pass
        if self._owns_dut:
            try: self.dut.close()
            except Exception: pass