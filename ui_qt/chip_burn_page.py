# ui_qt/chip_burn_page.py
import codecs
import datetime
import os

import serial
from serial.tools import list_ports
from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QLineEdit, QPushButton, QCheckBox, QProgressBar, QPlainTextEdit,
    QFileDialog, QMessageBox, QRadioButton, QButtonGroup, QListWidget,
)

from ui_qt.firmware_page import CleanComboBox


# 显示名称 -> FrDownloadSdk 芯片类型
CHIP_OPTIONS = [
    ("FR801XH", "801H"),
    ("FR801XT", "801T"),
    ("FR800X", "800X"),
    ("FR508X", "508X"),
    ("FR509X", "509X"),
    ("FR201X", "201X"),
    ("FR303X", "101X"),
    ("EX-FLASH", "ExternFlash"),
    ("FR803X", "8030"),
]

FLASH_OPTIONS = {
    "801H": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB")],
    "801T": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB")],
    "8030": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB")],
    "508X": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB")],
    "800X": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB"),
             ("2MB", "2MB"), ("4MB", "4MB"), ("8MB", "8MB"), ("16MB", "16MB")],
    "201X": [("256KB", "256KB"), ("512KB", "512KB"), ("1MB", "1MB"),
             ("2MB", "2MB"), ("4MB", "4MB"), ("8MB", "8MB"), ("16MB", "16MB")],
    "509X": [("1MB", "1MB"), ("2MB", "2MB")],
    "101X": [("1MB", "1MB")],
    "ExternFlash": [("整片 8MB", "bin size")],
}

BAUD_OPTIONS = ["921600", "460800", "230400", "115200", "57600", "38400", "19200", "9600"]
PHASE_NAMES = {
    "Erase": "擦除",
    "Write": "写入",
    "Verify": "校验",
    "Special": "附加数据",
    "MAC": "MAC",
}


class ChipBurnPage(QWidget):
    """频率芯片串口烧录 + 串口助手页面。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self._running = False
        self._stop_requested = False
        self._result_ok = None
        self._result_msg = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._line_buf = ""

        self._ser = None
        self._ser_was_open = False
        self._rx_count = 0
        self._tx_count = 0
        self._serial_decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._file_path = ""
        self._page_active = False

        self._serial_timer = QTimer(self)
        self._serial_timer.setInterval(40)
        self._serial_timer.timeout.connect(self._poll_serial)

        self.setStyleSheet("""
            QLabel { font-family: 'Microsoft YaHei'; }
            QPushButton {
                background-color: #E9E9EE; color: #1D1D1F; border: none;
                border-radius: 7px; padding: 0 10px;
                font-family: 'Microsoft YaHei'; font-weight: bold; font-size: 12px;
            }
            QPushButton:hover { background-color: #D1D1D6; }
            QPushButton:disabled { background-color: #E5E5EA; color: #AEAEB2; }
            QLineEdit, QComboBox {
                background: #FFFFFF; border: 1px solid #E5E5EA; border-radius: 6px;
                padding: 4px 8px; font-family: 'Microsoft YaHei';
                font-size: 12px; color: #1D1D1F;
            }
            QLineEdit:focus, QComboBox:focus { border: 1px solid #0071E3; }
            QComboBox { padding-right: 26px; }
            QComboBox::drop-down { border: none; width: 26px; background: transparent; }
            QComboBox::down-arrow { image: none; width: 0px; height: 0px; }
            QComboBox QAbstractItemView {
                background: #FFFFFF; border: 1px solid #E5E5EA; border-radius: 8px;
                padding: 4px; outline: 0;
                selection-background-color: #E8F1FD; selection-color: #0071E3;
            }
            QComboBox QAbstractItemView::item { padding: 4px 8px; min-height: 22px; }
            QCheckBox { color: #1D1D1F; font-family: 'Microsoft YaHei'; font-size: 12px; }
            QRadioButton { color: #1D1D1F; font-family: 'Microsoft YaHei'; font-size: 12px; spacing: 4px; }
            QProgressBar {
                border: none; border-radius: 5px; background: #E9E9EE;
                height: 10px; text-align: center; color: transparent;
            }
            QProgressBar::chunk { background: #0071E3; border-radius: 5px; }
            QPlainTextEdit {
                background: #F8F9FB; border: 1px solid #EBEBF0; border-radius: 8px;
                padding: 8px; color: #1D1D1F; font-family: Consolas, 'Microsoft YaHei';
                font-size: 12px;
            }
            QListWidget {
                background: #F8F9FB; border: 1px solid #EBEBF0; border-radius: 6px;
                color: #1D1D1F; font-family: Consolas, 'Microsoft YaHei'; font-size: 11px;
                outline: 0;
            }
            QListWidget::item { padding: 3px 5px; }
            QListWidget::item:selected { background: #E8F1FD; color: #0071E3; }
        """)

        self._build_ui()
        self._refresh_ports()
        self._on_chip_changed()

    # ==================== UI 构建 ====================
    def _card(self, name):
        card = QFrame()
        card.setObjectName(name)
        card.setStyleSheet(
            f"QFrame#{name} {{ background:#FFFFFF; border:1px solid #EBEBF0; border-radius:12px; }}"
        )
        return card

    def _section_label(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet("color:#1D1D1F; font-size:13px; font-weight:bold;")
        return lbl

    def _field_label(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet("color:#6E6E73; font-size:12px;")
        return lbl

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(25, 20, 25, 20)
        root.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("串口烧录台")
        title.setStyleSheet("color:#1D1D1F; font-size:18px; font-weight:bold;")
        sub = QLabel("频率芯片串口烧录 / 串口助手")
        sub.setStyleSheet("color:#6E6E73; font-size:12px;")
        title_row.addWidget(title)
        title_row.addSpacing(10)
        title_row.addWidget(sub)
        title_row.addStretch()
        self.status_lbl = QLabel("空闲")
        self.status_lbl.setStyleSheet(
            "color:#6E6E73; font-size:12px; font-weight:bold; "
            "background:#F2F2F7; border-radius:10px; padding:4px 10px;"
        )
        title_row.addWidget(self.status_lbl)
        root.addLayout(title_row)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)
        body.addWidget(self._build_left_panel())
        body.addLayout(self._build_right_panels(), 1)

    def _build_left_panel(self):
        card = self._card("ChipConfigCard")
        card.setFixedWidth(330)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("烧录配置"))

        # 芯片单选
        chip_grid = QGridLayout()
        chip_grid.setHorizontalSpacing(4)
        chip_grid.setVerticalSpacing(4)
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self._chip_radios = []
        for i, (label, code) in enumerate(CHIP_OPTIONS):
            rb = QRadioButton(label)
            rb.setProperty("chip_code", code)
            self.chip_group.addButton(rb)
            self._chip_radios.append(rb)
            chip_grid.addWidget(rb, i // 3, i % 3)
            if code == "8030":
                rb.setChecked(True)
        self.chip_group.buttonToggled.connect(self._on_chip_changed)
        lay.addLayout(chip_grid)

        flash_row = QHBoxLayout()
        flash_row.addWidget(self._field_label("Flash容量"))
        self.cmb_flash = CleanComboBox()
        flash_row.addWidget(self.cmb_flash, 1)
        lay.addLayout(flash_row)

        file_row = QHBoxLayout()
        self.btn_file = QPushButton("加载烧录文件")
        self.btn_file.setFixedHeight(30)
        self.btn_file.clicked.connect(self._browse_file)
        file_row.addWidget(self.btn_file)
        lay.addLayout(file_row)

        self.lbl_file = QLabel("未选择固件文件")
        self.lbl_file.setStyleSheet("color:#6E6E73; font-size:11px;")
        self.lbl_file.setWordWrap(True)
        lay.addWidget(self.lbl_file)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(6)
        self.chk_erase = QCheckBox("整片擦除")
        self.chk_erase.setChecked(True)
        self.chk_crc = QCheckBox("CRC校验")
        self.chk_crc.setChecked(True)
        self.chk_reset = QCheckBox("自动复位")
        self.chk_reset.setChecked(True)
        opt_row.addWidget(self.chk_erase)
        opt_row.addWidget(self.chk_crc)
        opt_row.addWidget(self.chk_reset)
        opt_row.addStretch()
        lay.addLayout(opt_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_start = QPushButton("开始烧录")
        self.btn_start.setFixedHeight(34)
        self.btn_start.setStyleSheet(
            "QPushButton { background:#0071E3; color:#FFFFFF; border:none; border-radius:7px;"
            " font-family:'Microsoft YaHei'; font-weight:bold; font-size:13px; }"
            "QPushButton:hover { background:#0062CC; }"
            "QPushButton:disabled { background:#E5E5EA; color:#AEAEB2; }"
        )
        self.btn_start.clicked.connect(self._start_burn)
        btn_row.addWidget(self.btn_start, 1)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setFixedHeight(34)
        self.btn_stop.setFixedWidth(64)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setStyleSheet(
            "QPushButton { background:#FFEBEA; color:#FF3B30; border:none; border-radius:7px;"
            " font-family:'Microsoft YaHei'; font-weight:bold; font-size:12px; }"
            "QPushButton:hover { background:#FFD6D4; }"
            "QPushButton:disabled { background:#E5E5EA; color:#AEAEB2; }"
        )
        self.btn_stop.clicked.connect(self._stop_burn)
        btn_row.addWidget(self.btn_stop)
        lay.addLayout(btn_row)

        self.phase_lbl = QLabel("等待开始")
        self.phase_lbl.setStyleSheet("color:#6E6E73; font-size:11px;")
        lay.addWidget(self.phase_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(10)
        lay.addWidget(self.progress_bar)

        # 串口设置（同时服务烧录和串口助手）
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#EBEBF0; border:none;")
        lay.addWidget(line)
        lay.addWidget(self._section_label("串口设置"))

        port_row = QHBoxLayout()
        port_row.addWidget(self._field_label("串口"))
        self.cmb_port = CleanComboBox()
        port_row.addWidget(self.cmb_port, 1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedHeight(28)
        self.btn_refresh.setFixedWidth(46)
        self.btn_refresh.clicked.connect(self._refresh_ports)
        port_row.addWidget(self.btn_refresh)
        lay.addLayout(port_row)

        baud_row = QHBoxLayout()
        baud_row.addWidget(self._field_label("波特率"))
        self.cmb_baud = CleanComboBox()
        for b in BAUD_OPTIONS:
            self.cmb_baud.addItem(b, b)
        baud_row.addWidget(self.cmb_baud, 1)
        lay.addLayout(baud_row)

        self.btn_serial = QPushButton("打开串口")
        self.btn_serial.setFixedHeight(32)
        self.btn_serial.clicked.connect(self._toggle_serial)
        lay.addWidget(self.btn_serial)

        self.lbl_serial_state = QLabel("串口未打开")
        self.lbl_serial_state.setStyleSheet("color:#AEAEB2; font-size:11px;")
        lay.addWidget(self.lbl_serial_state)

        hint = QLabel("烧录时请勿断电或拔线；平时可直接打开串口作为串口助手收发 AT 指令。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#AEAEB2; font-size:11px;")
        lay.addWidget(hint)
        lay.addStretch()
        return card

    def _build_right_panels(self):
        right = QVBoxLayout()
        right.setSpacing(12)

        # ---------- 数据接收 ----------
        recv_card = self._card("ChipRecvCard")
        recv_lay = QVBoxLayout(recv_card)
        recv_lay.setContentsMargins(14, 12, 14, 12)
        recv_lay.setSpacing(8)
        recv_head = QHBoxLayout()
        recv_head.addWidget(self._section_label("数据接收"))
        recv_head.addStretch()
        self.lbl_rx_count = QLabel("接收: 0 字节")
        self.lbl_rx_count.setStyleSheet("color:#6E6E73; font-size:11px;")
        recv_head.addWidget(self.lbl_rx_count)
        recv_lay.addLayout(recv_head)

        recv_body = QHBoxLayout()
        recv_body.setSpacing(10)
        self.txt_recv = QPlainTextEdit()
        self.txt_recv.setReadOnly(True)
        self.txt_recv.setMaximumBlockCount(4000)
        recv_body.addWidget(self.txt_recv, 1)

        recv_ctrl = QVBoxLayout()
        recv_ctrl.setSpacing(6)
        self.chk_show_send = QCheckBox("显示发送")
        self.chk_show_send.setChecked(True)
        self.chk_hex_recv = QCheckBox("十六进制")
        self.chk_timestamp = QCheckBox("加时间戳")
        self.chk_timestamp.setChecked(True)
        self.btn_save = QPushButton("保存")
        self.btn_save.setFixedHeight(28)
        self.btn_save.clicked.connect(self._save_receive)
        self.btn_clear_recv = QPushButton("清空接收")
        self.btn_clear_recv.setFixedHeight(28)
        self.btn_clear_recv.clicked.connect(self._clear_receive)
        for w in (self.chk_show_send, self.chk_hex_recv, self.chk_timestamp,
                  self.btn_save, self.btn_clear_recv):
            recv_ctrl.addWidget(w)

        quick_lbl = QLabel("快捷指令")
        quick_lbl.setStyleSheet("color:#6E6E73; font-size:11px;")
        recv_ctrl.addWidget(quick_lbl)
        self.lst_quick = QListWidget()
        self.lst_quick.setMinimumHeight(80)
        self.lst_quick.setWordWrap(False)
        self.lst_quick.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lst_quick.setToolTip("单击发送快捷指令，选中后可点「删除」移除")
        self.lst_quick.itemClicked.connect(self._send_quick)
        recv_ctrl.addWidget(self.lst_quick, 1)
        ctrl_wrap = QWidget()
        ctrl_wrap.setFixedWidth(124)
        ctrl_wrap.setLayout(recv_ctrl)
        recv_body.addWidget(ctrl_wrap)
        recv_lay.addLayout(recv_body, 1)
        right.addWidget(recv_card, 3)

        # ---------- 数据发送 ----------
        send_card = self._card("ChipSendCard")
        send_lay = QVBoxLayout(send_card)
        send_lay.setContentsMargins(14, 12, 14, 12)
        send_lay.setSpacing(8)
        send_head = QHBoxLayout()
        send_head.addWidget(self._section_label("数据发送"))
        send_head.addStretch()
        self.lbl_tx_count = QLabel("发送计数: 0")
        self.lbl_tx_count.setStyleSheet("color:#6E6E73; font-size:11px;")
        send_head.addWidget(self.lbl_tx_count)
        send_lay.addLayout(send_head)

        # 发送控制项：一行放在“数据发送”标题下方
        send_toolbar = QHBoxLayout()
        send_toolbar.setSpacing(8)
        self.chk_hex_send = QCheckBox("十六进制")
        self.chk_newline = QCheckBox("加回车换行")
        self.chk_newline.setChecked(True)
        self.btn_send = QPushButton("发送")
        self.btn_send.setFixedHeight(28)
        self.btn_send.setFixedWidth(68)
        self.btn_send.setStyleSheet(
            "QPushButton { background:#0071E3; color:#FFFFFF; border:none; border-radius:6px;"
            " font-family:'Microsoft YaHei'; font-weight:bold; font-size:12px; }"
            "QPushButton:hover { background:#0062CC; }"
            "QPushButton:disabled { background:#E5E5EA; color:#AEAEB2; }"
        )
        self.btn_send.clicked.connect(self._send_data)
        self.btn_clear_send = QPushButton("清空发送")
        self.btn_clear_send.setFixedHeight(28)
        self.btn_clear_send.setFixedWidth(80)
        self.btn_clear_send.clicked.connect(lambda: self.txt_send.clear())
        send_toolbar.addWidget(self.chk_hex_send)
        send_toolbar.addWidget(self.chk_newline)
        send_toolbar.addWidget(self.btn_send)
        send_toolbar.addWidget(self.btn_clear_send)
        send_toolbar.addStretch()
        send_lay.addLayout(send_toolbar)

        self.txt_send = QPlainTextEdit()
        self.txt_send.setPlaceholderText("AT#AG")
        self.txt_send.setFixedHeight(100)
        send_lay.addWidget(self.txt_send)

        # 快捷指令管理：添加/删除左对齐，生成的快捷指令显示在右侧“清空接收”下方
        hist_btn_row = QHBoxLayout()
        hist_btn_row.setSpacing(8)
        self.btn_hist_add = QPushButton("添加")
        self.btn_hist_add.setFixedHeight(28)
        self.btn_hist_add.setFixedWidth(72)
        self.btn_hist_add.setToolTip("将发送框内容添加为快捷指令")
        self.btn_hist_add.clicked.connect(self._add_quick)
        self.btn_hist_del = QPushButton("删除")
        self.btn_hist_del.setFixedHeight(28)
        self.btn_hist_del.setFixedWidth(72)
        self.btn_hist_del.setToolTip("删除选中的快捷指令")
        self.btn_hist_del.clicked.connect(self._del_quick)
        hist_btn_row.addWidget(self.btn_hist_add)
        hist_btn_row.addWidget(self.btn_hist_del)
        hist_btn_row.addStretch()
        send_lay.addLayout(hist_btn_row)
        send_lay.addStretch()
        right.addWidget(send_card, 2)
        return right

    # ==================== 配置与串口枚举 ====================
    def _wrapper_paths(self):
        base = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "vendor", "freqchip"))
        return base, os.path.join(base, "FreqChipCli.exe")

    def _current_chip_code(self):
        for rb in self._chip_radios:
            if rb.isChecked():
                return rb.property("chip_code")
        return "8030"

    def _refresh_ports(self):
        if self._running or self._ser is not None:
            return
        current = self.cmb_port.currentData()
        self.cmb_port.blockSignals(True)
        self.cmb_port.clear()
        ports = list(list_ports.comports())
        for p in ports:
            desc = p.description or ""
            self.cmb_port.addItem(f"{p.device} - {desc}" if desc else p.device, p.device)
        if not ports:
            self.cmb_port.addItem("未检测到串口", "")
        else:
            idx = self.cmb_port.findData(current)
            if idx >= 0:
                self.cmb_port.setCurrentIndex(idx)
        self.cmb_port.blockSignals(False)

    def _on_chip_changed(self, *args):
        chip = self._current_chip_code()
        current = self.cmb_flash.currentData()
        self.cmb_flash.blockSignals(True)
        self.cmb_flash.clear()
        for text, value in FLASH_OPTIONS.get(chip, FLASH_OPTIONS["8030"]):
            self.cmb_flash.addItem(text, value)
        idx = self.cmb_flash.findData(current)
        if idx < 0:
            idx = self.cmb_flash.findData("1MB")
        if idx >= 0:
            self.cmb_flash.setCurrentIndex(idx)
        self.cmb_flash.blockSignals(False)

    def _browse_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择固件文件", "", "固件文件 (*.bin *.dat);;所有文件 (*.*)"
        )
        if path:
            self._file_path = path
            name = os.path.basename(path)
            self.lbl_file.setText(f"已选择: {name}")
            self.lbl_file.setToolTip(path)
            self.lbl_file.setStyleSheet("color:#0071E3; font-size:11px; font-weight:bold;")

    # ==================== 接收区输出 ====================
    def _ts(self):
        return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def _append_line(self, text, prefix="", color=None):
        if self._chk_timestamp():
            line = f"[{self._ts()}]{prefix}{text}"
        else:
            line = f"{prefix}{text}"
        if color:
            cursor = self.txt_recv.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            cursor.insertText(line + "\n", fmt)
            self.txt_recv.setTextCursor(cursor)
            self.txt_recv.ensureCursorVisible()
        else:
            self.txt_recv.appendPlainText(line)

    def _chk_timestamp(self):
        return self.chk_timestamp.isChecked()

    def _append_log(self, text):
        if not text:
            return
        self._append_line(text, "烧录→ ", color="#8E8E93")

    def _set_status(self, text, color="#6E6E73", bg="#F2F2F7"):
        self.status_lbl.setText(text)
        self.status_lbl.setStyleSheet(
            f"color:{color}; font-size:12px; font-weight:bold; "
            f"background:{bg}; border-radius:10px; padding:4px 10px;"
        )

    def _update_counts(self):
        self.lbl_rx_count.setText(f"接收: {self._rx_count} 字节")
        self.lbl_tx_count.setText(f"发送计数: {self._tx_count}")

    # ==================== 串口助手 ====================
    def _toggle_serial(self):
        if self._ser is not None:
            self._close_serial()
        else:
            self._open_serial()

    def _open_serial(self):
        if self._running or self._ser is not None:
            return False
        port = self.cmb_port.currentData()
        if not port:
            QMessageBox.warning(self, "无法打开串口", "请选择可用的串口。")
            return False
        baud = int(self.cmb_baud.currentData())
        try:
            self._ser = serial.Serial(port, baudrate=baud, timeout=0, write_timeout=0.5)
        except Exception as e:
            self._ser = None
            self.lbl_serial_state.setText(f"打开失败: {e}")
            self.lbl_serial_state.setStyleSheet("color:#FF3B30; font-size:11px;")
            self._append_log(f"打开串口 {port} 失败: {e}")
            return False
        self._serial_decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._serial_timer.start()
        self.btn_serial.setText("关闭串口")
        self.cmb_port.setEnabled(False)
        self.cmb_baud.setEnabled(False)
        self.btn_refresh.setEnabled(False)
        self.lbl_serial_state.setText(f"已打开 {port} @ {baud}")
        self.lbl_serial_state.setStyleSheet("color:#34C759; font-size:11px; font-weight:bold;")
        self._append_log(f"串口已打开: {port} @ {baud}")
        return True

    def _close_serial(self):
        self._serial_timer.stop()
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        self.btn_serial.setText("打开串口")
        self.cmb_port.setEnabled(True)
        self.cmb_baud.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self.lbl_serial_state.setText("串口未打开")
        self.lbl_serial_state.setStyleSheet("color:#AEAEB2; font-size:11px;")

    def _poll_serial(self):
        if self._ser is None:
            return
        try:
            n = self._ser.in_waiting
            if not n:
                return
            data = self._ser.read(n)
        except Exception as e:
            self._append_log(f"串口读取异常: {e}")
            self._close_serial()
            self._set_status("串口异常", "#FF3B30", "#FFEBEA")
            return
        if not data:
            return
        self._rx_count += len(data)
        self._update_counts()
        if self.chk_hex_recv.isChecked():
            text = " ".join(f"{b:02X}" for b in data)
        else:
            text = self._serial_decoder.decode(data)
        self._append_line(text, "收←◆ ", color="#1A7F37")

    def _encode_send_text(self):
        text = self.txt_send.toPlainText()
        if not text:
            return None, ""
        if self.chk_hex_send.isChecked():
            cleaned = text.replace("0x", "").replace("0X", "")
            cleaned = "".join(ch for ch in cleaned if ch.isalnum())
            if len(cleaned) % 2 != 0:
                cleaned += "0"
            try:
                payload = bytes.fromhex(cleaned)
            except ValueError:
                raise ValueError("十六进制格式不正确，请输入如 01 A2 FF 的十六进制字节")
            display = " ".join(f"{b:02X}" for b in payload)
            return payload, display
        if self.chk_newline.isChecked():
            text = text + "\r\n"
        payload = text.encode("gbk", errors="replace")
        return payload, text.rstrip("\r\n")

    def _send_data(self):
        if self._ser is None:
            QMessageBox.warning(self, "串口未打开", "请先点击「打开串口」再发送数据。")
            return
        try:
            payload, display = self._encode_send_text()
        except ValueError as e:
            QMessageBox.warning(self, "发送格式错误", str(e))
            return
        if not payload:
            return
        try:
            self._ser.write(payload)
            self._ser.flush()
        except Exception as e:
            self._append_log(f"串口发送失败: {e}")
            self._close_serial()
            self._set_status("串口异常", "#FF3B30", "#FFEBEA")
            return
        self._tx_count += len(payload)
        self._update_counts()
        if self.chk_show_send.isChecked():
            self._append_line(display, "发→◇ ", color="#0071E3")

    def _save_receive(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存接收数据", "串口接收数据.txt", "文本文件 (*.txt);;所有文件 (*.*)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.txt_recv.toPlainText())
            self._append_log(f"接收数据已保存: {path}")
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

    def _clear_receive(self):
        self.txt_recv.clear()
        self._rx_count = 0
        self._update_counts()

    def _add_quick(self):
        text = self.txt_send.toPlainText().strip()
        if not text:
            return
        data = {
            "text": text,
            "hex": self.chk_hex_send.isChecked(),
            "newline": self.chk_newline.isChecked(),
        }
        for i in range(self.lst_quick.count()):
            item = self.lst_quick.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == data:
                return
        display = " ".join(text.splitlines()).strip() or text
        self.lst_quick.addItem(display)
        item = self.lst_quick.item(self.lst_quick.count() - 1)
        item.setData(Qt.ItemDataRole.UserRole, data)
        item.setToolTip(text)

    def _del_quick(self):
        row = self.lst_quick.currentRow()
        if row >= 0:
            self.lst_quick.takeItem(row)

    def _send_quick(self, item):
        if self._running or item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return
        old_hex = self.chk_hex_send.isChecked()
        old_newline = self.chk_newline.isChecked()
        self.chk_hex_send.setChecked(bool(data.get("hex")))
        self.chk_newline.setChecked(bool(data.get("newline")))
        self.txt_send.setPlainText(data.get("text", item.text()))
        try:
            self._send_data()
        finally:
            self.chk_hex_send.setChecked(old_hex)
            self.chk_newline.setChecked(old_newline)

    # ==================== 页面生命周期 ====================
    def is_busy(self):
        return self._running

    def refresh_on_show(self):
        self._page_active = True
        if not self._running and self._ser is None:
            self._refresh_ports()

    def deactivate(self):
        self._page_active = False
        self._close_serial()

    def shutdown(self):
        self._page_active = False
        self._close_serial()
        if self.proc is not None:
            try:
                if self.proc.state() != QProcess.ProcessState.NotRunning:
                    self.proc.kill()
                    self.proc.waitForFinished(1500)
            except Exception:
                pass
        self._running = False

    # ==================== 烧录流程 ====================
    def _set_running(self, running):
        self._running = running
        for rb in self._chip_radios:
            rb.setEnabled(not running)
        for w in (self.cmb_flash, self.btn_file, self.chk_erase, self.chk_crc,
                  self.chk_reset, self.cmb_port, self.cmb_baud, self.btn_refresh,
                  self.btn_serial, self.lst_quick, self.btn_hist_add, self.btn_hist_del):
            w.setEnabled(not running)
        if not running:
            self.btn_serial.setEnabled(self._ser is None)
            if self._ser is not None:
                self.cmb_port.setEnabled(False)
                self.cmb_baud.setEnabled(False)
                self.btn_refresh.setEnabled(False)
            self.btn_send.setEnabled(True)
        else:
            self.btn_send.setEnabled(False)
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)

    def _start_burn(self):
        if self._running:
            return
        port = self.cmb_port.currentData()
        if not port:
            QMessageBox.warning(self, "无法开始", "请选择可用的串口。")
            return
        if not self._file_path or not os.path.isfile(self._file_path):
            QMessageBox.warning(self, "无法开始", "请先加载有效的固件文件。")
            return
        folder, wrapper = self._wrapper_paths()
        if not os.path.isfile(wrapper):
            QMessageBox.critical(self, "无法开始", f"找不到烧录组件：\n{wrapper}")
            return

        chip = self._current_chip_code()
        flash = self.cmb_flash.currentData()
        baud = self.cmb_baud.currentData()
        args = [
            "--port", port,
            "--chip", chip,
            "--flash", flash,
            "--file", self._file_path,
            "--baud", baud,
            "--all-erase", "true" if self.chk_erase.isChecked() else "false",
            "--crc", "true" if self.chk_crc.isChecked() else "false",
            "--auto-reset", "true" if self.chk_reset.isChecked() else "false",
            "--detect-timeout", "30",
        ]

        # 烧录子进程需要独占串口，先关闭串口助手，烧录结束后自动恢复
        self._ser_was_open = self._ser is not None
        if self._ser_was_open:
            self._close_serial()
            self._append_log("烧录前已自动关闭串口助手")

        self._result_ok = None
        self._result_msg = ""
        self._stop_requested = False
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._line_buf = ""
        self.progress_bar.setValue(0)
        self.phase_lbl.setText("正在启动烧录组件...")
        self._set_status("烧录中", "#FF9500", "#FFF3E0")
        self._append_log("=" * 36)
        self._append_log(f"开始烧录: {chip} / {flash} / {port} / {baud}")
        self._append_log(f"固件: {self._file_path}")
        self._set_running(True)

        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(folder)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_stdout)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        self.proc.start(wrapper, args)

    def _stop_burn(self):
        if not self._running or self.proc is None:
            return
        ret = QMessageBox.question(
            self, "停止烧录",
            "烧录过程中停止可能导致芯片停留在 Boot 模式，需要重新上电或重新握手。\n确定要停止吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return
        self._stop_requested = True
        self._append_log("用户请求停止烧录，正在结束烧录进程...")
        self.btn_stop.setEnabled(False)
        self.proc.kill()

    def _on_stdout(self):
        if self.proc is None:
            return
        data = bytes(self.proc.readAllStandardOutput())
        if not data:
            return
        text = self._decoder.decode(data)
        self._line_buf += text
        while "\n" in self._line_buf:
            line, self._line_buf = self._line_buf.split("\n", 1)
            self._handle_line(line.rstrip("\r"))

    def _handle_line(self, line):
        if line.startswith("@@PROGRESS "):
            parts = line[len("@@PROGRESS "):].split()
            if len(parts) >= 2:
                phase, pct_text = parts[0], parts[1]
                try:
                    pct = max(0, min(100, int(pct_text)))
                except ValueError:
                    return
                self.progress_bar.setValue(pct)
                phase_cn = PHASE_NAMES.get(phase, phase)
                self.phase_lbl.setText(f"{phase_cn} {pct}%")
            return
        if line.startswith("@@LOG "):
            self._append_log(line[len("@@LOG "):])
            return
        if line.startswith("@@RESULT "):
            rest = line[len("@@RESULT "):].strip()
            if rest.startswith("OK"):
                self._result_ok = True
                self._result_msg = ""
            else:
                self._result_ok = False
                self._result_msg = rest[4:].strip() if rest.startswith("FAIL") else rest
            return
        if line.strip():
            self._append_log(line)

    def _on_finished(self, exit_code, exit_status):
        if self.proc is not None:
            try:
                tail = self._decoder.decode(b"", final=True)
                if tail:
                    self._line_buf += tail
                if self._line_buf.strip():
                    self._handle_line(self._line_buf.rstrip("\r\n"))
            except Exception:
                pass
            self.proc.deleteLater()
            self.proc = None
        self._line_buf = ""
        self._set_running(False)

        if self._stop_requested:
            self.phase_lbl.setText("已停止")
            self._set_status("已停止", "#FF9500", "#FFF3E0")
            self._append_log("烧录已停止，芯片可能需要重新上电。")
        elif self._result_ok is True:
            self.progress_bar.setValue(100)
            self.phase_lbl.setText("烧录完成")
            self._set_status("烧录成功", "#34C759", "#E8F8EC")
            self._append_log("烧录完成。")
        elif self._result_ok is False:
            self.phase_lbl.setText("烧录失败")
            self._set_status("烧录失败", "#FF3B30", "#FFEBEA")
            self._append_log(f"烧录失败: {self._result_msg or '未知错误'}")
        else:
            self.phase_lbl.setText("烧录失败")
            self._set_status("烧录失败", "#FF3B30", "#FFEBEA")
            self._append_log(f"烧录进程异常退出（退出码 {exit_code}）。")

        if self._ser_was_open and not self._stop_requested:
            self._ser_was_open = False
            QTimer.singleShot(400, self._restore_serial)

    def _restore_serial(self):
        if not self._page_active or self._running or self.proc is not None:
            return
        self._open_serial()

    def _on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._append_log("无法启动烧录组件，请检查 vendor/freqchip 文件是否完整。")
            self._result_ok = False
            self._result_msg = "启动烧录组件失败"
            if self.proc is not None:
                try:
                    self.proc.deleteLater()
                except Exception:
                    pass
                self.proc = None
            self._set_running(False)
            self.phase_lbl.setText("烧录失败")
            self._set_status("烧录失败", "#FF3B30", "#FFEBEA")
            if self._ser_was_open:
                self._ser_was_open = False
                QTimer.singleShot(300, self._restore_serial)
