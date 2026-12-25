#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
固件升级页面（由玄武 USB 固件升级工具移植为 PySide6 内嵌页面）
作者：刘欣 「莫道桑榆晚，为霞尚满天」
"""

import os
import re
import sys
import time
import struct
import zlib
import threading

from PySide6.QtCore import Qt, QThread, Signal, QRectF, QPointF
from PySide6.QtGui import (
    QIcon, QPixmap, QPainter, QColor, QPen, QPainterPath,
    QTextCharFormat, QTextCursor
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QComboBox, QPushButton, QLineEdit, QProgressBar, QTextEdit,
    QFileDialog, QMessageBox, QCheckBox, QFrame, QGroupBox, QGridLayout,
    QDialog, QTextBrowser
)

import serial
from serial.tools import list_ports

PRINT_FRAME_DETAIL = True

# ============================ 程序信息 ============================
APP_TITLE = "玄武 USB 固件升级工具"
APP_AUTHOR = "刘欣"
APP_MOTTO = "莫道桑榆晚，为霞尚满天"
APP_VERSION = "1.1.7"

# ============================ 协议常量 ============================
HEAD, TAIL, FUNC = 0xEF, 0xFE, 0x07
VID, PID = 0xFFAA, 0x5555
BAUD = 921600

CMD_INFO        = 0x13
CMD_UI_PROFILE  = 0x19
CMD_BURN_ENTER  = 0x40
CMD_BURN_BEGIN  = 0x41
CMD_BURN_DATA   = 0x42
CMD_BURN_END    = 0x43
CMD_BURN_ABORT  = 0x44
CMD_BURN_STATUS = 0x45
CMD_BURN_EXIT   = 0x46
CMD_BOOT_BEGIN  = 0x47
CMD_BOOT_DATA   = 0x48
CMD_BOOT_END    = 0x49
CMD_BOOT_STATUS = 0x4A
CMD_BOOT_VER    = 0x4B
CMD_RES_BEGIN   = 0x4C
CMD_RES_DATA    = 0x4D
CMD_RES_STATUS  = 0x4E
CMD_RES_END     = 0x4F
CMD_RESET       = 0x50

BURN_MAGIC   = 0x4E525542
MERGED_MAGIC = 0x51525251
DATA_MAX     = 147
ACK_STEP     = 512
BOOT_MAX_LEN = 32 * 1024
RES_4M       = 4 * 1024 * 1024
RES_9M       = 9 * 1024 * 1024

CAP_APP_BURN = 1 << 3
CAP_BOOT     = 1 << 8
CAP_RES      = 1 << 9
CAP_RESET    = 1 << 10

APP_MAX = 0xEB000
BURN_STATE_IDLE, BURN_STATE_RECEIVING, BURN_STATE_FAILED = 0, 1, 4
RES_STATE_READY, RES_STATE_FAILED = 2, 5

CAP_NAMES = [
    (3, "APP烧录"), (4, "ECG"), (8, "Boot升级"),
    (9, "UI资源"), (10, "系统复位"), (11, "血压")
]

CARD_STYLE = """
QGroupBox {
    border: 1px solid #EBEBF0;
    border-radius: 14px;
    background: #FFFFFF;
}
"""
BOX_TITLE_STYLE = """
QGroupBox {
    border: 1px solid #EBEBF0;
    border-radius: 14px;
    background: #FFFFFF;
    margin-top: 8px;
    padding: 8px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: #1D1D1F;
    font-weight: bold;
}
"""
INFO_BOX_STYLE = """
QLabel {
    background: #F8F9FB;
    border: 1px solid #F0F0F2;
    border-radius: 8px;
    padding: 6px 8px;
    color: #0071E3;
    font-size: 12px;
}
"""
CELL_LABEL_STYLE = "color:#6E6E73; font-size:12px;"
CELL_VALUE_STYLE = "color:#0071E3; font-size:12px; font-weight:bold;"


class CleanComboBox(QComboBox):
    """去掉系统原生下拉箭头，改用自绘细线条箭头。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#6E6E73"), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx = self.width() - 15
        cy = self.height() / 2.0
        p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2))
        p.drawLine(QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2))
        p.end()

# ============================ 日志颜色 ============================
LOG_COLORS = {
    "Info":    "#4B5563",
    "Step":    "#1D63DC",
    "Tx":      "#0F766E",
    "Rx":      "#B45309",
    "Ok":      "#15803D",
    "Warn":    "#D97706",
    "Err":     "#DC2626",
    "Verify":  "#7C3AED",
    "Release": "#6B7280",
}


def color_for_text(text: str) -> str:
    t = text.strip()
    low = t.lower()
    if "[tx]" in low or "[step]" in low or "======" in t:
        return LOG_COLORS["Step"] if "[step]" in low or "======" in t else LOG_COLORS["Tx"]
    if "[rx]" in low:
        return LOG_COLORS["Rx"]
    if "[warn]" in low or "警告" in t:
        return LOG_COLORS["Warn"]
    if "[err]" in low or "失败" in t or "错误" in t:
        return LOG_COLORS["Err"]
    if "[verify]" in low or "核对" in t or "校验" in t:
        return LOG_COLORS["Verify"]
    if "[done]" in low or "[ok]" in low or "成功" in t or "已连接" in t:
        return LOG_COLORS["Ok"]
    if "[release]" in low or "释放" in t or "断开" in t:
        return LOG_COLORS["Release"]
    return LOG_COLORS["Info"]


# ============================ 图标 ============================
def make_app_icon(size: int = 256) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = size
    bg_path = QPainterPath()
    bg_path.addRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92), s * 0.18, s * 0.18)
    p.fillPath(bg_path, QColor("#123B4F"))
    p.setPen(QPen(QColor("#39C6B8"), s * 0.035))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(bg_path)
    shield = QPainterPath()
    shield.moveTo(s * 0.50, s * 0.16)
    shield.lineTo(s * 0.78, s * 0.27)
    shield.lineTo(s * 0.78, s * 0.50)
    shield.cubicTo(s * 0.78, s * 0.68, s * 0.65, s * 0.80, s * 0.50, s * 0.86)
    shield.cubicTo(s * 0.35, s * 0.80, s * 0.22, s * 0.68, s * 0.22, s * 0.50)
    shield.lineTo(s * 0.22, s * 0.27)
    shield.closeSubpath()
    p.setPen(QPen(QColor("#8FE9DF"), s * 0.025))
    p.setBrush(QColor("#1B5A70"))
    p.drawPath(shield)
    p.setPen(QPen(QColor("#E8F7F5"), s * 0.02))
    p.setBrush(QColor("#E8F7F5"))
    p.drawRoundedRect(QRectF(s * 0.39, s * 0.42, s * 0.22, s * 0.14), s * 0.03, s * 0.03)
    p.drawRoundedRect(QRectF(s * 0.445, s * 0.34, s * 0.035, s * 0.08), s * 0.01, s * 0.01)
    p.drawRoundedRect(QRectF(s * 0.52, s * 0.34, s * 0.035, s * 0.08), s * 0.01, s * 0.01)
    p.setPen(QPen(QColor("#39C6B8"), s * 0.045, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(s * 0.50, s * 0.56), QPointF(s * 0.50, s * 0.70))
    arrow = QPainterPath()
    arrow.moveTo(s * 0.50, s * 0.66)
    arrow.lineTo(s * 0.38, s * 0.54)
    arrow.lineTo(s * 0.44, s * 0.54)
    arrow.lineTo(s * 0.44, s * 0.44)
    arrow.lineTo(s * 0.56, s * 0.44)
    arrow.lineTo(s * 0.56, s * 0.54)
    arrow.lineTo(s * 0.62, s * 0.54)
    arrow.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#39C6B8"))
    p.drawPath(arrow)
    p.end()
    return QIcon(pm)


# ============================ 帧/CRC ============================
def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def pack(ctrl: int, data: bytes = b"") -> bytes:
    payload = bytes([FUNC, ctrl]) + data
    frame = bytes([HEAD, len(payload)]) + payload
    return frame + struct.pack("<H", crc16_modbus(frame)) + bytes([TAIL])


def read_frame(ser, timeout=1.0, log=None):
    deadline = time.time() + timeout
    buf = bytearray()
    while time.time() < deadline:
        try:
            b = ser.read(1)
        except Exception:
            return None
        if not b:
            continue
        if not buf:
            if b[0] == HEAD:
                buf.append(b[0])
            continue
        buf.append(b[0])
        if len(buf) < 2:
            continue
        plen = buf[1]
        total = plen + 5
        if len(buf) >= total:
            fr = bytes(buf[:total])
            if fr[-1] != TAIL:
                buf.clear()
                continue
            expect = struct.unpack("<H", fr[-3:-1])[0]
            if crc16_modbus(fr[:-3]) != expect:
                buf.clear()
                continue
            if log:
                log(f"[RX] frame={fr.hex(' ').upper()}")
            return fr[2], fr[3], fr[4:2 + plen]
    return None


# ============================ 设备信息/回包翻译 ============================
class Identity:
    def __init__(self, status, major, minor, mode, caps, hz, version, raw):
        self.status, self.major, self.minor = status, major, minor
        self.mode, self.caps, self.hz = mode, caps, hz
        self.version, self.raw = version, raw
        self.premium = ".TOR.P" in version

    @property
    def upgrade(self): return self.minor >= 3 and (self.caps & 0x208) != 0
    @property
    def cap_app(self): return bool(self.caps & CAP_APP_BURN)
    @property
    def cap_boot(self): return bool(self.caps & CAP_BOOT)
    @property
    def cap_res(self): return bool(self.caps & CAP_RES)
    @property
    def cap_reset(self): return bool(self.caps & CAP_RESET)
    @property
    def ui_size(self): return RES_4M if self.premium else RES_9M

    def __repr__(self):
        return (f"Identity(ver={self.version}, minor={self.minor}, mode={self.mode}, "
                f"caps=0x{self.caps:04X}, premium={self.premium})")


def parse_identity(pl):
    if not pl or len(pl) < 12:
        raise ValueError("07/13 回包过短")
    if pl[0] != 0 or pl[1] != 2 or pl[3] > 1:
        raise ValueError(f"07/13 非法 status={pl[0]} major={pl[1]} mode={pl[3]}")
    vlen = pl[10]
    if len(pl) != 11 + vlen:
        raise ValueError(f"07/13 长度不符 {len(pl)} != 11+{vlen}")
    ver = pl[11:11 + vlen].decode("ascii", "replace")
    if not re.fullmatch(r"V\d+\.\d+\.\d+\.TOR\.[BP]\d{6}(?:-[A-Za-z0-9]+)?", ver):
        raise ValueError(f"版本串不匹配: {ver!r}")
    return Identity(pl[0], pl[1], pl[2], pl[3],
                    struct.unpack_from("<H", pl, 4)[0],
                    struct.unpack_from("<H", pl, 6)[0],
                    ver, pl)


def caps_text(caps: int) -> str:
    names = [name for bit, name in CAP_NAMES if caps & (1 << bit)]
    return ",".join(names) if names else "无"


def describe_payload(ctrl: int, pl: bytes) -> str:
    if not pl:
        return "空"
    if ctrl in (CMD_BURN_ENTER, CMD_BURN_BEGIN, CMD_BURN_DATA, CMD_BURN_END,
                CMD_BOOT_BEGIN, CMD_BOOT_DATA, CMD_BOOT_END,
                CMD_RES_BEGIN, CMD_RES_DATA, CMD_RES_END, CMD_RESET):
        code = pl[0]
        return f"status=0x{code:02X} ({'成功' if code == 0 else '失败/拒绝'})"
    if ctrl == CMD_INFO:
        try:
            ident = parse_identity(pl)
            return (f"status={ident.status} 协议v{ident.major}.{ident.minor} "
                    f"mode={ident.mode}({'正常应用' if ident.mode == 0 else 'ECG台架'}) "
                    f"caps=0x{ident.caps:04X}[{caps_text(ident.caps)}] "
                    f"hz={ident.hz} 版本={ident.version} "
                    f"机型={'高端款' if ident.premium else '基础款'}")
        except Exception as e:
            return f"07/13 解析失败: {e} raw={pl.hex(' ').upper()}"
    if ctrl == CMD_BURN_STATUS:
        if len(pl) == 13:
            state, recv, fw_len, crc = struct.unpack("<BIII", pl)
            state_name = {0: "IDLE空闲", 1: "RECEIVING接收中", 4: "FAILED失败"}.get(
                state, f"state={state}(忙碌/提交中)")
            return (f"state={state}({state_name}) recv={recv}B "
                    f"len={fw_len}B crc=0x{crc:08X}")
        return f"07/45 长度异常 len={len(pl)}"
    if ctrl == CMD_BOOT_VER:
        if len(pl) == 6 and pl[0] == 0 and pl[1] == 1:
            ver = struct.unpack_from("<I", pl, 2)[0]
            return f"Boot版本=0x{ver:08X}"
        return f"07/4B 异常 raw={pl.hex(' ').upper()}"
    if ctrl == CMD_RES_STATUS:
        if len(pl) >= 9 and pl[0] == 0:
            state = pl[4]
            recv = struct.unpack_from("<I", pl, 5)[0]
            names = {0: "空闲", 1: "擦除中", 2: "就绪", 3: "写入中", 4: "完成", 5: "失败"}
            return f"state={state}({names.get(state, '未知')}) received={recv}B"
        return f"07/4E 异常 raw={pl.hex(' ').upper()}"
    if ctrl == CMD_UI_PROFILE:
        if len(pl) == 7 and pl[:2] == b"\x00\x01":
            ui_cap = struct.unpack_from("<I", pl, 3)[0]
            ble = "开" if pl[2] & 1 else "关"
            return f"BLE={ble} UI分区={ui_cap}B ({ui_cap >> 20}MiB)"
        return f"07/19 异常 raw={pl.hex(' ').upper()}"
    return f"raw={pl[:24].hex(' ').upper()}"


def transact(ser, ctrl, data=b"", timeout=2.0, expect_ctrl=None, log=None):
    want = ctrl if expect_ctrl is None else expect_ctrl
    fr = pack(ctrl, data)
    if log:
        log(f"[TX] ctrl=0x{ctrl:02X} len={len(data)} frame={fr.hex(' ').upper()}")
    try:
        ser.write(fr)
        ser.flush()
    except Exception as e:
        if log:
            log(f"[ERR] 写入失败: {e}")
        return None
    deadline = time.time() + timeout
    while time.time() < deadline:
        f = read_frame(ser, 0.3, log=log)
        if f is None:
            continue
        func, got_ctrl, payload = f
        if log:
            log(f"[RX] ctrl=0x{got_ctrl:02X} len={len(payload)} "
                f"raw={payload[:24].hex(' ').upper()} | {describe_payload(got_ctrl, payload)}")
        if func == FUNC and got_ctrl == want:
            return payload
    if log:
        log(f"[WARN] TIMEOUT ctrl=0x{ctrl:02X}")
    return None


# ============================ 端口/释放 ============================
def port_label(p):
    return f"{p.device} ({p.description})"


def port_exists(port: str) -> bool:
    return any(p.device.upper() == port.upper() for p in list_ports.comports())


def safe_close(ser, settle=0.15):
    if ser is None:
        return
    try:
        ser.close()
    except Exception:
        pass
    time.sleep(settle)


def release_port(port: str, log=None):
    if not port:
        return
    time.sleep(0.3)
    if not port_exists(port):
        if log:
            log(f"[release] {port} 当前不在列表中，已释放")
        return
    try:
        s = serial.Serial()
        s.port = port
        s.baudrate = BAUD
        s.timeout = 0.05
        s.write_timeout = 1
        s.open()
        try:
            s.reset_input_buffer()
            s.reset_output_buffer()
        except Exception:
            pass
        safe_close(s, settle=0.2)
        if log:
            log(f"[release] {port} 已强制释放")
    except Exception as e:
        if log:
            log(f"[release] {port} 释放尝试完成（{e}）")


def open_port(port, retries=20, delay=0.3):
    last = None
    for _ in range(retries):
        try:
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = BAUD
            ser.timeout = 0.05
            ser.write_timeout = 5
            ser.open()
            try:
                ser.dtr = False
                ser.rts = False
            except Exception:
                pass
            return ser
        except (FileNotFoundError, PermissionError) as e:
            last = e
            time.sleep(delay)
        except Exception as e:
            last = e
            time.sleep(delay)
    raise last


def probe_port(port, log):
    if not port_exists(port):
        log(f"[WARN] {port} 已不在列表中")
        return None
    try:
        ser = open_port(port)
    except Exception as e:
        log(f"[ERR] 打开 {port} 失败: {e}")
        return None
    try:
        log(f"[Info] 握手 {port} @ {BAUD} 发 07/13")
        pl = transact(ser, CMD_INFO, timeout=1.2, log=log)
        if pl is None:
            return None
        ident = parse_identity(pl)
        log(f"[Ok] 握手成功 {port} -> {ident}")
        return ident
    except Exception as e:
        log(f"[ERR] 握手 {port} 失败: {e}")
        return None
    finally:
        safe_close(ser)


# ============================ 镜像识别/版本 ============================
def crc32_cal_by_byte(data: bytes, init: int = 0) -> int:
    table = []
    for v in range(256):
        x = v
        for _ in range(8):
            x = (x >> 1) ^ (0xEDB88320 if x & 1 else 0)
        table.append(x)
    crc = init & 0xFFFFFFFF
    for b in data:
        signed = crc if crc < 0x80000000 else crc - 0x100000000
        high = signed // 256 if signed >= 0 else -((-signed) // 256)
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[(high ^ b) & 0xFF]
    return crc & 0xFFFFFFFF


def crc32_zlib(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def resource_geometry_matches(header, size):
    if size not in (RES_4M, RES_9M):
        return False
    for off in (8, 4104):
        if len(header) < off + 24 or header[off:off + 8] != b"littlefs":
            continue
        ver, block, blocks = struct.unpack_from("<III", header, off + 12)
        if ver >> 16 == 2 and block == 4096 and block * blocks == size:
            return True
    return False


def extract_app_version(data, fw_len):
    m = re.search(rb"V\d+\.\d+\.\d+\.TOR\.[BP]\d{6}(?:-[A-Za-z0-9]+)?", data[:fw_len])
    return m.group(0).decode("ascii") if m else None


def extract_boot_version(payload: bytes):
    for i in range(0, max(0, len(payload) - 16)):
        if payload[i:i + 4] == b"BOOT" and payload[i + 12:i + 16] == b"VESR":
            ver, inv = struct.unpack_from("<II", payload, i + 4)
            if (ver ^ inv) == 0xFFFFFFFF:
                return ver
    return None


def detect_image(path):
    data = open(path, "rb").read()
    size = len(data)
    name = os.path.basename(path).lower()

    if size in (RES_4M, RES_9M) and resource_geometry_matches(data[:8192], size):
        return "RES", data, None, None, f"UI 资源 {size >> 20}MiB (LittleFS)", None

    if size >= 8:
        fw_len, crc = struct.unpack("<II", data[-8:])
        if fw_len == size - 8 and fw_len > 0:
            if fw_len > APP_MAX:
                raise ValueError("APP 超过 0xEB000")
            calc = crc32_cal_by_byte(data[:fw_len], init=0)
            if calc != crc:
                raise ValueError(f"APP CRC 不符: 期望 0x{crc:08X}, 计算 0x{calc:08X}")
            ver = extract_app_version(data, fw_len)
            return "APP", data, fw_len, crc, f"por.bin {fw_len}B", ver

    if len(data) >= 0x30:
        image_len = struct.unpack_from("<I", data, 8)[0]
        magic = struct.unpack_from("<I", data, 0x1C)[0]
        if magic == MERGED_MAGIC and size == 0x2000 + image_len:
            if 0 < image_len <= BOOT_MAX_LEN:
                info_crc = struct.unpack_from("<I", data, 0x24)[0]
                if crc32_zlib(data[:36]) != info_crc:
                    raise ValueError("Boot 头 info_crc 不符")
                payload = data[0x2000:0x2000 + image_len]
                image_crc = struct.unpack_from("<I", data, 0x18)[0]
                if crc32_zlib(payload) != image_crc:
                    raise ValueError("Boot payload zlib CRC 不符")
                bver = extract_boot_version(payload)
                bver_txt = f"BootVer=0x{bver:08X}" if bver is not None else None
                return "BOOT", data, image_len, None, f"bootloader_burn.bin payload={image_len}B", bver_txt
            return "MERGED", data, image_len, None, f"整片包 {image_len}B(不支持USB)", None

    if len(data) >= 4:
        sp = struct.unpack("<I", data[:4])[0]
        if 0x20000000 <= sp <= 0x200FFFFF:
            return "RAW", data, size, None, f"裸 bin(无CRC尾, {size}B)", None

    return "UNKNOWN", data, None, None, f"无法识别 ({name}, {size}B)", None


def extract_boot_payload(data):
    image_len = struct.unpack_from("<I", data, 8)[0]
    payload = data[0x2000:0x2000 + image_len]
    if len(payload) != image_len:
        raise ValueError("Boot 载荷长度不符")
    return payload


def boot_crc_chunked(payload: bytes) -> int:
    crc = 0
    for i in range(0, len(payload), 256):
        crc = crc32_cal_by_byte(payload[i:i + 256], init=crc)
    return crc


# ============================ 升级核心 ============================
def check_caps(ser, required, log, require_mode_zero=False):
    pl = transact(ser, CMD_INFO, timeout=2.0, log=log)
    if pl is None:
        raise RuntimeError("07/13 无响应")
    ident = parse_identity(pl)
    log(f"[Info] caps {ident}")
    if ident.status != 0 or ident.major != 2 or ident.minor < 3:
        raise RuntimeError("协议版本不支持")
    if require_mode_zero and ident.mode != 0:
        raise RuntimeError("当前不在正常应用模式")
    if (ident.caps & required) != required:
        raise RuntimeError(f"能力位不足 need=0x{required:04X} got=0x{ident.caps:04X}")
    return ident


def wait_burn_ready(old_port, fw_len, crc, timeout=20.0, log=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        cands = [old_port]
        for p in list_ports.comports():
            if p.device != old_port and p.vid == VID and p.pid == PID:
                cands.append(p.device)
        for dev in cands:
            if not port_exists(dev):
                continue
            try:
                ser = open_port(dev, retries=1, delay=0)
            except Exception:
                continue
            try:
                pl = transact(ser, CMD_BURN_STATUS, timeout=0.8, log=None)
                if pl and len(pl) == 13:
                    _, _, dl, dc = struct.unpack("<BIII", pl)
                    if dl == fw_len and dc == crc:
                        if log:
                            log(f"[Ok] 重枚举确认 {dev} len={dl} crc=0x{dc:08X}")
                        return ser
            except Exception:
                pass
            safe_close(ser)
        time.sleep(0.3)
    return None


def confirm_app_after_end(old_port, expected_version, timeout=40.0, log=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        cands = [old_port]
        for p in list_ports.comports():
            if p.device != old_port and p.vid == VID and p.pid == PID:
                cands.append(p.device)
        for dev in cands:
            if not port_exists(dev):
                continue
            try:
                ser = open_port(dev, retries=1, delay=0)
            except Exception:
                continue
            try:
                st = transact(ser, CMD_BURN_STATUS, timeout=0.5, log=None)
                if st and len(st) == 13:
                    safe_close(ser)
                    continue
                pl = transact(ser, CMD_INFO, timeout=1.2, log=None)
                if pl:
                    ident = parse_identity(pl)
                    if log:
                        log(f"[Verify] {dev} -> {ident.version}")
                    if expected_version is None or ident.version == expected_version:
                        return ser, ident
            except Exception:
                pass
            safe_close(ser)
        time.sleep(0.5)
    return None, None


def confirm_boot_after_end(old_port, expected_boot_ver, timeout=40.0, log=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        cands = [old_port]
        for p in list_ports.comports():
            if p.device != old_port and p.vid == VID and p.pid == PID:
                cands.append(p.device)
        for dev in cands:
            if not port_exists(dev):
                continue
            try:
                ser = open_port(dev, retries=1, delay=0)
            except Exception:
                continue
            try:
                st = transact(ser, CMD_BURN_STATUS, timeout=0.5, log=None)
                if st and len(st) == 13:
                    safe_close(ser)
                    continue
                pl = transact(ser, CMD_BOOT_VER, timeout=1.2, log=None)
                if pl and len(pl) == 6 and pl[0] == 0 and pl[1] == 1:
                    ver = struct.unpack_from("<I", pl, 2)[0]
                    if log:
                        log(f"[Verify] {dev} Boot -> 0x{ver:08X}")
                    if expected_boot_ver is None or ver == expected_boot_ver:
                        return ser, ver
            except Exception:
                pass
            safe_close(ser)
        time.sleep(0.5)
    return None, None


def confirm_res_after_end(old_port, timeout=25.0, log=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        cands = [old_port]
        for p in list_ports.comports():
            if p.device != old_port and p.vid == VID and p.pid == PID:
                cands.append(p.device)
        for dev in cands:
            if not port_exists(dev):
                continue
            try:
                ser = open_port(dev, retries=1, delay=0)
            except Exception:
                continue
            try:
                pl = transact(ser, CMD_INFO, timeout=1.2, log=None)
                if pl:
                    ident = parse_identity(pl)
                    if log:
                        log(f"[Verify] {dev} 复位完成 -> APP {ident.version}")
                    return ser, ident
            except Exception:
                pass
            safe_close(ser)
        time.sleep(0.5)
    return None, None


def do_app_upgrade(port, data, fw_len, crc, progress, log, cancel_event):
    if not port_exists(port):
        raise RuntimeError(f"{port} 已不在列表中，请插拔 USB 后刷新")
    ser = open_port(port)
    log(f"[Info] 打开 {port} @ {BAUD}")
    try:
        ident = check_caps(ser, CAP_APP_BURN, log)
        log(f"[Info] 当前设备 {ident}")
        expected_version = extract_app_version(data, fw_len)
        log(f"[Info] 镜像 APP 版本 = {expected_version or '未识别'}")

        req = struct.pack("<III", BURN_MAGIC, fw_len, crc)
        log(f"[Step] 07/40 magic=0x{BURN_MAGIC:08X} len={fw_len} crc=0x{crc:08X}")
        ack = transact(ser, CMD_BURN_ENTER, req, timeout=3.0, log=log)
        if ack is not None and (len(ack) != 1 or ack[0] != 0):
            raise RuntimeError(f"07/40 被拒绝: {ack!r}")
        safe_close(ser)
        log("[Step] 等待重枚举...")
        ser = wait_burn_ready(port, fw_len, crc, 20.0, log)
        if ser is None:
            raise RuntimeError("设备未进入烧录模式或会话不匹配")
        log(f"[Ok] 已连接烧录模式 {ser.port}")
        try:
            check_caps(ser, CAP_APP_BURN, log)
        except Exception as e:
            log(f"[Warn] 烧录模式 07/13 失败，继续: {e}")
        st = transact(ser, CMD_BURN_STATUS, timeout=2.0, log=log)
        if st is None or len(st) != 13:
            raise RuntimeError("07/45 状态失败")
        state, recv, dl, dc = struct.unpack("<BIII", st)
        log(f"[Info] state={state} recv={recv} len={dl} crc=0x{dc:08X}")
        if dl != fw_len or dc != crc:
            raise RuntimeError("会话不一致")
        if state in (BURN_STATE_IDLE, BURN_STATE_FAILED):
            ack = transact(ser, CMD_BURN_BEGIN, struct.pack("<I", fw_len),
                           timeout=8.0, log=log)
            if ack != b"\x00":
                raise RuntimeError(f"07/41 擦除失败: {ack!r}")
            sent = 0
            log("[Ok] 擦除完成")
        elif state == BURN_STATE_RECEIVING:
            if recv > len(data):
                raise RuntimeError("recv 超界")
            sent = recv
            log(f"[Step] 从 {sent} 继续")
        else:
            raise RuntimeError(f"状态不支持: {state}")
        total = len(data)
        prev_window = sent
        t0 = time.time()
        while sent < total:
            if cancel_event and cancel_event.is_set():
                raise KeyboardInterrupt("用户取消")
            chunk = data[sent:sent + DATA_MAX]
            fr = pack(CMD_BURN_DATA, struct.pack("<I", sent) + chunk)
            if log:
                log(f"[TX] ctrl=0x{CMD_BURN_DATA:02X} len={len(chunk)} frame={fr.hex(' ').upper()}")
            ser.write(fr)
            sent += len(chunk)
            if sent // ACK_STEP != prev_window // ACK_STEP or sent == total:
                ack = None
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    f = read_frame(ser, 0.3, log=log)
                    if f and f[0] == FUNC and f[1] == CMD_BURN_DATA:
                        ack = f[2]
                        break
                if ack is None:
                    raise RuntimeError(f"数据 ACK 超时 @{sent}")
                if ack != b"\x00":
                    raise RuntimeError(f"数据被拒 @{sent}")
                prev_window = sent
            progress(sent, total)
        log(f"[Ok] 数据完成 {sent}/{total} 用时 {time.time()-t0:.1f}s")
        ack = transact(ser, CMD_BURN_END, struct.pack("<II", fw_len, crc),
                       timeout=20.0, log=log)
        end_ok = (ack == b"\x00")
        if ack is not None and not end_ok:
            raise RuntimeError(f"07/43 被拒: {ack!r}")
        if ack is None:
            log("[Warn] 07/43 ACK 丢失，转重启核对")
        safe_close(ser)

        log(f"[Verify] 等待设备复位并查询版本，期望={expected_version}")
        new_ser, ident2 = confirm_app_after_end(port, expected_version, 40.0, log)
        if new_ser:
            safe_close(new_ser)
            return f"升级成功，重启后版本={ident2.version}"
        if end_ok:
            raise RuntimeError("设备已提交，但 40s 内未核对到目标 APP 版本")
        raise RuntimeError("END 未确认且重启后未核对到版本")
    finally:
        safe_close(ser)


def do_res_upgrade(port, data, progress, log, cancel_event):
    if not port_exists(port):
        raise RuntimeError(f"{port} 已不在列表中，请插拔 USB 后刷新")
    size = len(data)
    ser = open_port(port)
    try:
        ident = check_caps(ser, CAP_RES, log, require_mode_zero=True)
        if size != ident.ui_size:
            raise RuntimeError(f"UI 镜像 {size} != 机型容量 {ident.ui_size}")
        prof = transact(ser, CMD_UI_PROFILE, timeout=0.4, log=log)
        if prof and len(prof) == 7 and prof[:2] == b"\x00\x01":
            ui_cap = struct.unpack_from("<I", prof, 3)[0]
            if ui_cap != size:
                raise RuntimeError(f"UI 分区 {ui_cap} != 镜像 {size}")
        st = transact(ser, CMD_RES_STATUS, timeout=3.0, log=log)
        if st and len(st) >= 9 and st[0] == 0:
            state = st[4]
            if state != 0:
                log(f"[Warn] 残留资源会话 state={state}，发 0x4F 取消")
                transact(ser, CMD_RES_END, timeout=3.0, log=log)
        ack = transact(ser, CMD_RES_BEGIN, struct.pack("<I", size), timeout=15.0, log=log)
        if not ack or ack[0] != 0:
            raise RuntimeError(f"07/4C 失败: {ack!r}")
        log("[Step] 资源区擦除中...")
        t0 = time.time()
        while True:
            if cancel_event and cancel_event.is_set():
                transact(ser, CMD_RES_END, timeout=3.0, log=log)
                raise KeyboardInterrupt("用户取消")
            st = transact(ser, CMD_RES_STATUS, timeout=3.0, log=None)
            if st is None or len(st) < 9 or st[0] != 0:
                raise RuntimeError("07/4E 失败")
            state = st[4]
            if state == RES_STATE_READY:
                log(f"[Ok] 擦除完成 {time.time()-t0:.1f}s")
                break
            if state == RES_STATE_FAILED:
                raise RuntimeError("擦除失败")
            if time.time() - t0 > 900:
                raise RuntimeError("擦除超时")
            time.sleep(0.5)
        total, sent, prev_window, retries = size, 0, 0, 0
        t1 = time.time()
        while sent < total:
            if cancel_event and cancel_event.is_set():
                raise KeyboardInterrupt("用户取消")
            chunk = data[sent:sent + DATA_MAX]
            fr = pack(CMD_RES_DATA, struct.pack("<I", sent) + chunk)
            if log:
                log(f"[TX] ctrl=0x{CMD_RES_DATA:02X} len={len(chunk)} frame={fr.hex(' ').upper()}")
            ser.write(fr)
            sent += len(chunk)
            if sent // ACK_STEP != prev_window // ACK_STEP or sent == total:
                ack = None
                deadline = time.time() + 5.0
                while time.time() < deadline:
                    f = read_frame(ser, 0.3, log=log)
                    if f and f[0] == FUNC and f[1] == CMD_RES_DATA:
                        ack = f[2]
                        break
                if ack is None or ack != b"\x00":
                    st = transact(ser, CMD_RES_STATUS, timeout=3.0, log=None)
                    if not st or len(st) < 9 or st[0] != 0:
                        raise RuntimeError("续传状态失败")
                    dev_recv = struct.unpack_from("<I", st, 5)[0]
                    retries += 1
                    if retries > 8:
                        raise RuntimeError("续传超过 8 次")
                    log(f"[Warn] 资源 ACK 失败，回退 {sent}->{dev_recv} ({retries}/8)")
                    sent = dev_recv
                    prev_window = sent
                    try:
                        ser.reset_input_buffer()
                    except Exception:
                        pass
                    continue
                prev_window = sent
            progress(sent, total)
        log(f"[Ok] 资源数据完成 {sent}/{total} 用时 {time.time()-t1:.1f}s")
        ack = transact(ser, CMD_RES_END, timeout=10.0, log=log)
        if not ack or ack[0] != 0:
            raise RuntimeError(f"07/4F 失败: {ack!r}")
        safe_close(ser)

        log("[Verify] 等待设备复位并重新应答 07/13...")
        new_ser, ident2 = confirm_res_after_end(port, 25.0, log)
        if new_ser:
            safe_close(new_ser)
            return f"资源升级成功，设备已复位，当前 APP={ident2.version}"
        return "资源升级成功，设备约 1s 后复位（未等到重新枚举）"
    finally:
        safe_close(ser)


def do_boot_upgrade(port, data, progress, log, cancel_event):
    if not port_exists(port):
        raise RuntimeError(f"{port} 已不在列表中，请插拔 USB 后刷新")
    payload = extract_boot_payload(data)
    boot_crc = boot_crc_chunked(payload)
    expected_boot_ver = extract_boot_version(payload)
    log(f"[Info] Boot payload={len(payload)}B boot_crc=0x{boot_crc:08X} "
        f"期望Boot版本={hex(expected_boot_ver) if expected_boot_ver is not None else '未识别'}")
    ser = open_port(port)
    try:
        check_caps(ser, CAP_APP_BURN | CAP_BOOT, log)
        req = struct.pack("<III", BURN_MAGIC, len(payload), boot_crc)
        log(f"[Step] 07/40(boot) magic=0x{BURN_MAGIC:08X} len={len(payload)} crc=0x{boot_crc:08X}")
        ack = transact(ser, CMD_BURN_ENTER, req, timeout=3.0, log=log)
        if ack is not None and (len(ack) != 1 or ack[0] != 0):
            raise RuntimeError(f"07/40 被拒绝: {ack!r}")
        safe_close(ser)
        log("[Step] 等待重枚举...")
        ser = wait_burn_ready(port, len(payload), boot_crc, 20.0, log)
        if ser is None:
            raise RuntimeError("Boot 烧录会话未确认")
        log(f"[Ok] 已连接烧录模式 {ser.port}")
        st = transact(ser, CMD_BURN_STATUS, timeout=2.0, log=log)
        if st is None or len(st) != 13:
            raise RuntimeError("07/45 失败")
        state, recv, dl, dc = struct.unpack("<BIII", st)
        log(f"[Info] state={state} recv={recv} len={dl} crc=0x{dc:08X}")
        if dl != len(payload) or dc != boot_crc:
            raise RuntimeError("Boot 会话不一致")
        ack = transact(ser, CMD_BOOT_BEGIN, struct.pack("<II", len(payload), boot_crc),
                       timeout=8.0, log=log)
        if ack != b"\x00":
            raise RuntimeError(f"07/47 擦除失败: {ack!r}")
        log("[Ok] Boot 区擦除完成")
        total = len(payload)
        sent = 0
        prev_window = 0
        t0 = time.time()
        while sent < total:
            if cancel_event and cancel_event.is_set():
                raise KeyboardInterrupt("用户取消")
            chunk = payload[sent:sent + DATA_MAX]
            fr = pack(CMD_BOOT_DATA, struct.pack("<I", sent) + chunk)
            if log:
                log(f"[TX] ctrl=0x{CMD_BOOT_DATA:02X} len={len(chunk)} frame={fr.hex(' ').upper()}")
            ser.write(fr)
            sent += len(chunk)
            if sent // ACK_STEP != prev_window // ACK_STEP or sent == total:
                ack = None
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    f = read_frame(ser, 0.3, log=log)
                    if f and f[0] == FUNC and f[1] == CMD_BOOT_DATA:
                        ack = f[2]
                        break
                if ack is None:
                    raise RuntimeError(f"Boot 数据 ACK 超时 @{sent}")
                if ack != b"\x00":
                    raise RuntimeError(f"Boot 数据被拒 @{sent}")
                prev_window = sent
            progress(sent, total)
        log(f"[Ok] Boot 数据完成 {sent}/{total} 用时 {time.time()-t0:.1f}s")
        ack = transact(ser, CMD_BOOT_END, struct.pack("<II", len(payload), boot_crc),
                       timeout=20.0, log=log)
        end_ok = (ack == b"\x00")
        if ack is not None and not end_ok:
            raise RuntimeError(f"07/49 被拒: {ack!r}")
        if ack is None:
            log("[Warn] 07/49 ACK 丢失，转 Boot 版本核对")
        safe_close(ser)

        log("[Verify] 等待设备复位并核对 Boot 版本...")
        new_ser, got_ver = confirm_boot_after_end(port, expected_boot_ver, 40.0, log)
        if new_ser:
            safe_close(new_ser)
            if expected_boot_ver is not None and got_ver != expected_boot_ver:
                raise RuntimeError(f"Boot 版本不一致: 期望 0x{expected_boot_ver:08X}, 实际 0x{got_ver:08X}")
            return f"Boot 升级成功，Boot版本=0x{got_ver:08X}"
        if end_ok:
            raise RuntimeError("Boot 已提交，但 40s 未核对到 Boot 版本")
        raise RuntimeError("Boot END 未确认且未核对到版本")
    finally:
        safe_close(ser)


# ============================ 线程 ============================
class ConnectWorker(QThread):
    log = Signal(str)
    done = Signal(bool, object, str)

    def __init__(self, port):
        super().__init__()
        self.port = port

    def run(self):
        ident = probe_port(self.port, self.log.emit)
        if ident:
            self.done.emit(True, ident, self.port)
        else:
            self.done.emit(False, None, "07/13 无应答")


class DetectWorker(QThread):
    log = Signal(str)
    done = Signal(bool, str, str, object)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        try:
            kind, data, fw_len, crc, desc, ver = detect_image(self.path)
            meta = {"size": len(data), "fw_len": fw_len, "crc": crc, "version": ver}
            self.done.emit(True, kind, desc, meta)
        except Exception as e:
            self.done.emit(False, "UNKNOWN", str(e), None)


class UpgradeWorker(QThread):
    log = Signal(str)
    progress = Signal(int, int)
    done = Signal(bool, str)

    def __init__(self, port, kind, path):
        super().__init__()
        self.port, self.kind, self.path = port, kind, path
        self.cancel_event = threading.Event()

    def run(self):
        try:
            kind, data, fw_len, crc, desc, ver = detect_image(self.path)
            self.log.emit(f"[Info] {desc} kind={kind} size={len(data)} version={ver}")
            if kind == "APP":
                msg = do_app_upgrade(self.port, data, fw_len, crc,
                                     lambda d, t: self.progress.emit(d, t),
                                     self.log.emit, self.cancel_event)
            elif kind == "RES":
                msg = do_res_upgrade(self.port, data,
                                     lambda d, t: self.progress.emit(d, t),
                                     self.log.emit, self.cancel_event)
            elif kind == "BOOT":
                msg = do_boot_upgrade(self.port, data,
                                      lambda d, t: self.progress.emit(d, t),
                                      self.log.emit, self.cancel_event)
            else:
                raise RuntimeError(f"不支持的镜像 {kind} ({desc})")
            self.done.emit(True, msg)
        except Exception as e:
            self.done.emit(False, str(e))


# ============================ 主窗口 ============================
class FirmwarePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ident = None
        self.port = ""
        self.busy = False
        self.connect_worker = None
        self.detect_worker = None
        self.up_worker = None
        self.detected_kind = "UNKNOWN"
        self.log_count = 0

        self.setStyleSheet("""
            QLabel { font-family: 'Microsoft YaHei'; }
            QPushButton {
                background-color: #E9E9EE; color: #1D1D1F; border: none;
                border-radius: 8px; padding: 0 12px;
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
            QComboBox { padding-right: 28px; }
            QComboBox::drop-down {
                border: none; width: 28px; background: transparent;
            }
            QComboBox::down-arrow { image: none; width: 0px; height: 0px; }
            QComboBox QAbstractItemView {
                background: #FFFFFF; border: 1px solid #E5E5EA; border-radius: 8px;
                padding: 4px; outline: 0;
                selection-background-color: #E8F1FD; selection-color: #0071E3;
            }
            QComboBox QAbstractItemView::item { padding: 4px 8px; min-height: 22px; }
            QCheckBox { color: #1D1D1F; font-family: 'Microsoft YaHei'; font-size: 12px; }
        """)

        self._build_ui()
        self.refresh_ports()

    def _kv_cell(self, grid: QGridLayout, row: int, col: int, key: str, value: str):
        """在 grid 中放一个 key/value 单元（key 灰、value 蓝粗）。"""
        key_lbl = QLabel(key)
        key_lbl.setStyleSheet(CELL_LABEL_STYLE)
        val_lbl = QLabel(value)
        val_lbl.setStyleSheet(CELL_VALUE_STYLE)
        val_lbl.setWordWrap(True)
        grid.addWidget(key_lbl, row, col * 2)
        grid.addWidget(val_lbl, row, col * 2 + 1)

    def _info_card(self, grid: QGridLayout, row: int, col: int, key: str, value: str):
        card = QFrame()
        card.setStyleSheet(
            "QFrame {"
            "  background:#FFFFFF;"
            "  border:1px solid #EBEBF0;"
            "  border-radius:8px;"
            "}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(5, 3, 5, 3)
        layout.setSpacing(1)

        key_lbl = QLabel(key)
        key_lbl.setStyleSheet("color:#6E6E73; font-size:10px;")

        val_lbl = QLabel(value)
        val_lbl.setStyleSheet(
            "color:#0071E3; font-size:10px; "
            "font-weight:bold;"
        )
        val_lbl.setWordWrap(True)
        val_lbl.setMinimumHeight(22)

        layout.addWidget(key_lbl)
        layout.addWidget(val_lbl)
        grid.addWidget(card, row, col)

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(12)

        # 顶部高级操作卡片
        adv_box = QGroupBox("高级 / 应急操作")
        adv_box.setStyleSheet(BOX_TITLE_STYLE)
        adv_inner = QVBoxLayout(adv_box)
        adv_inner.setContentsMargins(12, 10, 12, 10)
        adv_inner.setSpacing(8)

        adv_btns = QHBoxLayout()
        self.btn_abort = QPushButton("中止会话")
        self.btn_abort.clicked.connect(self.do_abort)
        self.btn_exit = QPushButton("退出烧录")
        self.btn_exit.clicked.connect(self.do_exit)
        self.btn_reset = QPushButton("复位设备")
        self.btn_reset.clicked.connect(self.do_reset)
        for b in (self.btn_abort, self.btn_exit, self.btn_reset):
            b.setMinimumHeight(30)
            adv_btns.addWidget(b)
        self.btn_about = QPushButton("关于")
        self.btn_about.setMinimumHeight(30)
        self.btn_about.clicked.connect(self.show_about)
        adv_btns.addWidget(self.btn_about)
        self.chk_detail = QCheckBox("打印每个数据帧（日志更详细，调试用）")
        self.chk_detail.setChecked(True)
        self.chk_detail.stateChanged.connect(self.set_frame_detail)
        adv_btns.addWidget(self.chk_detail)
        adv_btns.addStretch(1)
        adv_inner.addLayout(adv_btns)

        main_layout.addWidget(adv_box)

        # 主体 5:7
        body = QHBoxLayout()
        body.setSpacing(12)

        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        # ① 设备连接
        g1 = QGroupBox()
        g1.setStyleSheet(CARD_STYLE)
        l1 = QVBoxLayout(g1)
        l1.setContentsMargins(14, 12, 14, 12)
        l1.setSpacing(8)

        t1 = QLabel("① 设备连接")
        t1.setStyleSheet("font-weight:bold; font-size:14px; color:#1D1D1F;")
        l1.addWidget(t1)

        port_title_row = QHBoxLayout()
        port_title_row.setContentsMargins(0, 0, 0, 0)
        port_title_row.addWidget(QLabel("串口号（可手动输入，如 COM19）"))
        port_title_row.addStretch(1)
        self.chk_filter = QCheckBox("只显示 VID_FFAA&PID_5555")
        self.chk_filter.setChecked(True)
        self.chk_filter.stateChanged.connect(self.refresh_ports)
        port_title_row.addWidget(self.chk_filter)
        l1.addLayout(port_title_row)

        combo_row = QHBoxLayout()
        self.cmb_port = CleanComboBox()
        self.cmb_port.setEditable(True)
        self.cmb_port.setMinimumHeight(30)
        combo_row.addWidget(self.cmb_port, 1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setMinimumHeight(30)
        self.btn_refresh.clicked.connect(self.refresh_ports)
        combo_row.addWidget(self.btn_refresh)
        l1.addLayout(combo_row)

        conn_row = QHBoxLayout()
        self.btn_connect = QPushButton("连接")
        self.btn_connect.setMinimumHeight(34)
        self.btn_connect.setStyleSheet("background:#0071E3; color:white; font-weight:bold; border-radius:8px;")
        self.btn_connect.clicked.connect(self.connect_selected)
        self.btn_disconnect = QPushButton("断开")
        self.btn_disconnect.setMinimumHeight(34)
        self.btn_disconnect.clicked.connect(self.do_disconnect)
        conn_row.addWidget(self.btn_connect, 2)
        conn_row.addWidget(self.btn_disconnect, 1)
        l1.addLayout(conn_row)

        self.lbl_conn = QLabel("尚未连接")
        self.lbl_conn.setStyleSheet("color:#6E6E73; font-size:12px;")
        l1.addWidget(self.lbl_conn)

        # 设备信息：多列少行
        dev_box = QFrame()
        dev_box.setStyleSheet("QFrame { background:#F8F9FB; border:1px solid #F0F0F2; border-radius:8px; }")
        dev_grid = QGridLayout(dev_box)
        dev_grid.setContentsMargins(8, 6, 8, 6)
        dev_grid.setHorizontalSpacing(6)
        dev_grid.setVerticalSpacing(6)
        for column in range(4):
            dev_grid.setColumnStretch(column, 1)
        self.dev_grid = dev_grid
        self._fill_device_empty()
        l1.addWidget(dev_box)
        left_col.addWidget(g1)

        # ② 选择固件
        g2 = QGroupBox()
        g2.setStyleSheet(CARD_STYLE)
        l2 = QVBoxLayout(g2)
        l2.setContentsMargins(14, 12, 14, 12)
        l2.setSpacing(8)

        t2 = QLabel("② 选择固件")
        t2.setStyleSheet("font-weight:bold; font-size:14px; color:#1D1D1F;")
        l2.addWidget(t2)

        file_row = QHBoxLayout()
        self.edt_path = QLineEdit()
        self.edt_path.setMinimumHeight(30)
        self.edt_path.setPlaceholderText("选择 por.bin / bootloader_burn.bin / UI 资源包")
        file_row.addWidget(self.edt_path, 1)
        self.btn_browse = QPushButton("浏览")
        self.btn_browse.setMinimumHeight(30)
        self.btn_browse.clicked.connect(self.browse)
        file_row.addWidget(self.btn_browse)
        self.cmb_kind = CleanComboBox()
        self.cmb_kind.addItems(["自动", "APP", "RES", "BOOT"])
        self.cmb_kind.setMinimumHeight(30)
        file_row.addWidget(self.cmb_kind)
        l2.addLayout(file_row)

        fw_box = QFrame()
        fw_box.setStyleSheet("QFrame { background:#F8F9FB; border:1px solid #F0F0F2; border-radius:8px; }")
        fw_grid = QGridLayout(fw_box)
        fw_grid.setContentsMargins(8, 6, 8, 6)
        fw_grid.setHorizontalSpacing(10)
        fw_grid.setVerticalSpacing(4)
        self.fw_grid = fw_grid
        self._fill_fw_empty()
        l2.addWidget(fw_box)
        left_col.addWidget(g2)

        # ③ 执行升级
        g3 = QGroupBox()
        g3.setStyleSheet(CARD_STYLE)
        l3 = QVBoxLayout(g3)
        l3.setContentsMargins(14, 12, 14, 12)
        l3.setSpacing(6)

        t3 = QLabel("③ 执行升级")
        t3.setStyleSheet("font-weight:bold; font-size:14px; color:#1D1D1F;")
        l3.addWidget(t3)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setMinimumHeight(16)
        l3.addWidget(self.prog)

        self.lbl_verify = QLabel("升级完成后自动等待复位并核对版本")
        self.lbl_verify.setStyleSheet("color:#34C759; font-size:12px;")
        self.lbl_verify.setWordWrap(True)
        l3.addWidget(self.lbl_verify)

        run_row = QHBoxLayout()
        self.btn_start = QPushButton("开始升级")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.setStyleSheet("background:#0071E3; color:white; font-weight:bold; border-radius:8px;")
        self.btn_start.clicked.connect(self.start_upgrade)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setMinimumHeight(36)
        self.btn_cancel.clicked.connect(self.do_abort)
        run_row.addWidget(self.btn_start, 3)
        run_row.addWidget(self.btn_cancel, 1)
        l3.addLayout(run_row)

        self.lbl_status = QLabel("就绪 ｜ APP/资源需型号匹配(B=9MiB, P=4MiB)，升级中勿拔插")
        self.lbl_status.setStyleSheet("color:#6E6E73; font-size:11px;")
        self.lbl_status.setWordWrap(True)
        l3.addWidget(self.lbl_status)

        left_col.addWidget(g3)
        left_col.addStretch(1)

        left_wrap = QWidget()
        left_wrap.setLayout(left_col)

        # 右栏日志
        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        log_card = QGroupBox()
        log_card.setStyleSheet(CARD_STYLE)
        rl = QVBoxLayout(log_card)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(6)

        log_head = QHBoxLayout()
        log_title = QLabel("升级日志")
        log_title.setStyleSheet("font-weight:bold; font-size:14px; color:#1D1D1F;")
        log_head.addWidget(log_title)

        self.lbl_log_count = QLabel("0 条")
        self.lbl_log_count.setStyleSheet(
            "background:#E8F1FD; color:#0071E3; border-radius:10px; padding:2px 8px; font-size:11px;"
        )
        log_head.addWidget(self.lbl_log_count)
        log_head.addStretch(1)

        btn_copy = QPushButton("复制")
        btn_copy.setMaximumHeight(26)
        btn_copy.clicked.connect(self.copy_log)
        btn_save = QPushButton("导出")
        btn_save.setMaximumHeight(26)
        btn_save.clicked.connect(self.save_log)
        btn_clear = QPushButton("清空")
        btn_clear.setMaximumHeight(26)
        btn_clear.clicked.connect(self.clear_log)
        log_head.addWidget(btn_copy)
        log_head.addWidget(btn_save)
        log_head.addWidget(btn_clear)
        rl.addLayout(log_head)

        self.txt_log = QTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.txt_log.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.txt_log.setStyleSheet(
            "font-family: Consolas, 'Courier New'; font-size: 12px; "
            "background:#F8F9FB; border:1px solid #F0F0F2; border-radius:8px;"
            "QScrollBar:vertical {"
            "  width:10px;"
            "  margin:4px 2px 4px 2px;"
            "  background:transparent;"
            "  border:none;"
            "}"
            "QScrollBar::handle:vertical {"
            "  min-height:28px;"
            "  background:#C7D4DF;"
            "  border-radius:3px;"
            "}"
            "QScrollBar::handle:vertical:hover { background:#A8BBCB; }"
            "QScrollBar::handle:vertical:pressed { background:#8FA9BE; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {"
            "  height:0px;"
            "  border:none;"
            "  background:none;"
            "}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {"
            "  background:transparent;"
            "}"
            "QScrollBar:horizontal {"
            "  height:10px;"
            "  margin:2px 4px 2px 4px;"
            "  background:transparent;"
            "  border:none;"
            "}"
            "QScrollBar::handle:horizontal {"
            "  min-width:28px;"
            "  background:#C7D4DF;"
            "  border-radius:3px;"
            "}"
            "QScrollBar::handle:horizontal:hover { background:#A8BBCB; }"
            "QScrollBar::handle:horizontal:pressed { background:#8FA9BE; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {"
            "  width:0px;"
            "  border:none;"
            "  background:none;"
            "}"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {"
            "  background:transparent;"
            "}"
        )
        rl.addWidget(self.txt_log, 1)
        right_col.addWidget(log_card, 1)

        right_wrap = QWidget()
        right_wrap.setLayout(right_col)

        body.addWidget(left_wrap, 5)
        body.addWidget(right_wrap, 7)
        main_layout.addLayout(body, 1)

    # ---------- 网格信息填充 ----------
    def _clear_grid(self, grid: QGridLayout):
        while grid.count():
            item = grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _fill_device_empty(self):
        self._clear_grid(self.dev_grid)
        tip = QLabel("未连接。选择/输入串口后点「连接」；「刷新」可按 VID_FFAA&PID_5555 过滤。")
        tip.setStyleSheet("color:#6E6E73; font-size:12px;")
        tip.setWordWrap(True)
        self.dev_grid.addWidget(tip, 0, 0, 1, 4)

    def _fill_device_info(self, ident: Identity):
        self._clear_grid(self.dev_grid)
        model = "高端款(P,4MiB)" if ident.premium else "基础款(B,9MiB)"
        items = [
            ("串口", f"{self.port}"),
            ("APP版本", ident.version),
            ("协议模式", f"v{ident.major}.{ident.minor}/m{ident.mode}"),
            ("机型", model),
            ("采样率", f"{ident.hz}Hz"),
            ("能力", f"0x{ident.caps:04X}"),
            ("升级", "具备" if ident.upgrade else "不具备"),
            ("握手", f"{BAUD}/8N1"),
        ]
        for index, (key, value) in enumerate(items):
            self._info_card(self.dev_grid, index // 4, index % 4, key, value)

    def _fill_fw_empty(self):
        self._clear_grid(self.fw_grid)
        tip = QLabel("未选择镜像。支持 por.bin / bootloader_burn.bin / 4或9MiB LittleFS 资源包。")
        tip.setStyleSheet("color:#6E6E73; font-size:12px;")
        tip.setWordWrap(True)
        self.fw_grid.addWidget(tip, 0, 0, 1, 4)

    def _fill_fw_info(self, kind: str, desc: str, meta: dict):
        self._clear_grid(self.fw_grid)
        self._kv_cell(self.fw_grid, 0, 0, "类型", kind)
        self._kv_cell(self.fw_grid, 0, 1, "说明", desc)
        size = meta.get("size")
        fw_len = meta.get("fw_len")
        crc = meta.get("crc")
        ver = meta.get("version")
        self._kv_cell(self.fw_grid, 1, 0, "文件大小", f"{size} B" if size is not None else "-")
        self._kv_cell(self.fw_grid, 1, 1, "载荷长度", f"{fw_len} B" if fw_len is not None else "-")
        self._kv_cell(self.fw_grid, 2, 0, "CRC32", f"0x{crc:08X}" if crc is not None else "-")
        self._kv_cell(self.fw_grid, 2, 1, "固件版本", ver if ver else "未识别")

    # ---------------- 日志 ----------------
    def set_frame_detail(self, state):
        global PRINT_FRAME_DETAIL
        PRINT_FRAME_DETAIL = bool(state)

    def log(self, s: str):
        if not PRINT_FRAME_DETAIL and (s.startswith("[TX]") or s.startswith("[RX]")):
            return
        self.log_count += 1
        self.lbl_log_count.setText(f"{self.log_count} 条")
        color = color_for_text(s)
        cursor = self.txt_log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.insertText(s + "\n", fmt)
        self.txt_log.setTextCursor(cursor)
        self.txt_log.verticalScrollBar().setValue(self.txt_log.verticalScrollBar().maximum())

    def clear_log(self):
        self.txt_log.clear()
        self.log_count = 0
        self.lbl_log_count.setText("0 条")

    def copy_log(self):
        QApplication.clipboard().setText(self.txt_log.toPlainText())
        self.log("[Info] 日志已复制")

    def save_log(self):
        f, _ = QFileDialog.getSaveFileName(self, "导出日志", "upgrade_log.txt", "Text (*.txt)")
        if f:
            with open(f, "w", encoding="utf-8") as fp:
                fp.write(self.txt_log.toPlainText())
            self.log(f"[Info] 日志已导出 {f}")

    # ---------------- 端口 ----------------
    def selected_port(self):
        t = self.cmb_port.currentText().strip()
        return t.split()[0] if t else ""

    def set_busy(self, b):
        self.busy = b
        self.btn_refresh.setEnabled(not b)
        self.btn_connect.setEnabled(not b)
        self.btn_start.setEnabled(not b)
        self.btn_disconnect.setEnabled(not b)
        self.btn_browse.setEnabled(not b)

    def refresh_ports(self):
        if self.busy:
            self.log("[Info] 正忙，忽略刷新")
            return
        all_ports = list(list_ports.comports())
        self.log(f"[Info] 枚举到 {len(all_ports)} 个串口：")
        for p in all_ports:
            self.log(f"    {p.device} | VID={p.vid} PID={p.pid} "
                     f"SN={p.serial_number} | {p.description} | HWID={p.hwid}")
        if self.chk_filter.isChecked():
            filtered = [p for p in all_ports if p.vid == VID and p.pid == PID]
            if filtered:
                items = [port_label(p) for p in filtered]
                self.log(f"[Info] 过滤 VID_FFAA&PID_5555 后 {len(filtered)} 个: "
                         f"{[p.device for p in filtered]}")
            else:
                items = [p.device for p in all_ports]
                self.log("[Warn] 过滤后为 0，退回显示全部串口")
        else:
            items = [port_label(p) if p.vid else p.device for p in all_ports]
            self.log(f"[Info] 显示全部串口: {[p.device for p in all_ports]}")
        current = self.cmb_port.currentText().strip()
        self.cmb_port.blockSignals(True)
        self.cmb_port.clear()
        self.cmb_port.addItems(items)
        if current and current in items:
            self.cmb_port.setCurrentText(current)
        self.cmb_port.blockSignals(False)

    def connect_selected(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            QMessageBox.warning(self, "提示", "请选择串口")
            return
        self.set_busy(True)
        self.lbl_conn.setText("握手中...")
        self.connect_worker = ConnectWorker(port)
        self.connect_worker.log.connect(self.log)
        self.connect_worker.done.connect(self.on_connect_done)
        self.connect_worker.finished.connect(lambda: self.set_busy(False))
        self.connect_worker.start()

    def on_connect_done(self, ok, ident, msg):
        if ok:
            self.ident = ident
            self.port = msg
            self.lbl_conn.setText(f"已连接 {self.port}  设备 {ident.version}")
            self._fill_device_info(ident)
            self.log(f"[Ok] 已连接 {self.port}: {ident}")
        else:
            self.ident = None
            self.port = ""
            self.lbl_conn.setText("未连接")
            self._fill_device_empty()
            self.log(f"[Err] 握手失败: {msg}")

    def do_disconnect(self):
        if self.busy:
            self.log("[Info] 正忙，无法断开")
            return
        if not self.port:
            self.log("[Info] 当前未连接")
            return
        port = self.port
        self.ident = None
        self.port = ""
        self.lbl_conn.setText("未连接")
        self._fill_device_empty()
        release_port(port, self.log)
        self.log(f"[Info] 已断开并释放 {port}")

    # ---------------- 固件 ----------------
    def browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "选择镜像", "", "Bin (*.bin);;所有文件 (*.*)")
        if not f:
            return
        self.edt_path.setText(f)
        self.detected_kind = "UNKNOWN"
        self._fill_fw_empty()
        self.detect_worker = DetectWorker(f)
        self.detect_worker.log.connect(self.log)
        self.detect_worker.done.connect(self.on_detect_done)
        self.detect_worker.start()

    def on_detect_done(self, ok, kind, desc, meta):
        if ok:
            self.detected_kind = kind
            if kind in ("APP", "RES", "BOOT"):
                idx = self.cmb_kind.findText(kind)
                if idx >= 0:
                    self.cmb_kind.setCurrentIndex(idx)
            self._fill_fw_info(kind, desc, meta or {})
            self.log(f"[Info] 自动识别 -> {kind} ({desc}) 版本={meta.get('version') if meta else None}")
        else:
            self.detected_kind = "UNKNOWN"
            self._clear_grid(self.fw_grid)
            lbl = QLabel(f"自动识别失败：{desc}")
            lbl.setStyleSheet("color:#DC2626; font-size:12px;")
            lbl.setWordWrap(True)
            self.fw_grid.addWidget(lbl, 0, 0, 1, 4)
            self.log(f"[Err] 识别失败: {desc}")

    # ---------------- 升级 ----------------
    def start_upgrade(self):
        if self.busy:
            self.log("[Info] 正忙，忽略升级")
            return
        if not self.ident or not self.port:
            QMessageBox.warning(self, "提示", "请先选择串口并点“连接”")
            return
        path = self.edt_path.text().strip()
        if not path:
            QMessageBox.warning(self, "提示", "请选择镜像")
            return
        try:
            kind, data, fw_len, crc, desc, ver = detect_image(path)
        except Exception as e:
            QMessageBox.critical(self, "镜像错误", str(e))
            return
        if kind not in ("APP", "RES", "BOOT"):
            QMessageBox.warning(self, "不支持", f"自动识别为 {kind}（{desc}），不能 USB 升级")
            return
        kind_sel = self.cmb_kind.currentText()
        if kind_sel != "自动" and kind_sel != kind:
            QMessageBox.warning(self, "类型不一致",
                                f"下拉选的是 {kind_sel}，自动识别结果是 {kind}（{desc}）")
            return
        if kind == "BOOT":
            r = QMessageBox.warning(self, "Boot 高风险",
                                    "Boot 升级高风险，确定继续？",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
        if kind == "RES" and len(data) != self.ident.ui_size:
            QMessageBox.warning(self, "UI 容量不符",
                                f"镜像 {len(data)} B != 当前机型 {self.ident.ui_size} B")
            return
        self.set_busy(True)
        self.lbl_status.setText("升级中...")
        self.lbl_verify.setText("升级完成后将自动等待设备复位并核对版本")
        self.up_worker = UpgradeWorker(self.port, kind, path)
        self.up_worker.log.connect(self.log)
        self.up_worker.progress.connect(self.on_progress)
        self.up_worker.done.connect(self.on_done)
        self.up_worker.finished.connect(lambda: self.set_busy(False))
        self.up_worker.start()

    def on_progress(self, d, t):
        self.prog.setValue(int(d * 100 / t) if t else 0)
        self.lbl_status.setText(f"{d}/{t} ({d * 100 // t if t else 0}%)")

    def on_done(self, ok, msg):
        self.lbl_status.setText(msg if ok else f"失败: {msg}")
        self.lbl_verify.setText(("核对结果：" if ok else "失败原因：") + msg)
        self.log(f"[{'Ok' if ok else 'Err'}] {msg}")
        if ok and self.port:
            port = self.port
            release_port(port, self.log)
            self.ident = None
            self.port = ""
            self.lbl_conn.setText("未连接")
            self._fill_device_empty()
            self.log(f"[Info] 升级成功，端口 {port} 已释放")

    def show_about(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("关于与协议说明")
        dialog.resize(760, 620)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(12, 12, 12, 12)

        browser = QTextBrowser(dialog)
        browser.setOpenExternalLinks(True)
        browser.setStyleSheet(
            "QTextBrowser {"
            "  background:#FBFDFF;"
            "  border:1px solid #DCE5EC;"
            "  border-radius:8px;"
            "  font-size:12px;"
            "  padding:10px;"
            "}"
        )
        browser.setHtml(
            f"""
            <h2 style="color:#1F4E79;">{APP_TITLE}</h2>
            <p><b>版本：</b>{APP_VERSION}&nbsp;&nbsp;
               <b>作者：</b>{APP_AUTHOR}&nbsp;&nbsp;
               <b>USB 识别：</b>VID 0x{VID:04X} / PID 0x{PID:04X}</p>
            <hr>

            <h3>软件介绍</h3>
            <p>用于通过 USB 串口识别并升级血压计固件，支持 APP、Boot 和 UI 资源包，
            可显示握手、协议帧、发送/回包内容、CRC 校验和升级进度。</p>

            <h3>使用步骤</h3>
            <ol>
              <li>连接设备并选择或手动输入串口号。</li>
              <li>确认“只显示 VID_FFAA&amp;PID_5555”过滤状态后，点击“刷新”。</li>
              <li>点击“连接”完成 07/13 握手及设备能力识别。</li>
              <li>选择固件，确认自动识别结果与机型容量一致。</li>
              <li>点击“升级”。升级过程中勿拔插、勿关闭串口，必要时使用“中止会话”。</li>
              <li>升级完成后核对回显版本，并确认设备已经复位或重新连接。</li>
            </ol>

            <h3>串口与帧协议</h3>
            <ul>
              <li>串口波特率：{BAUD}，数据位 8，停止位 1，无校验（8N1）。</li>
              <li>协议功能码固定为 0x07；帧头 0xEF，帧尾 0xFE。</li>
              <li>帧格式：<code>EF + 长度 + 07 + 控制码 + 数据 + CRC16(低字节在前) + FE</code>。</li>
              <li>CRC 使用 Modbus CRC16 算法；多字节数值按小端序传输。</li>
              <li>每帧长度最大由协议长度字段和分包参数限制；普通数据分包为 {DATA_MAX} 字节。</li>
              <li>握手与能力：0x13；设备信息命令：0x19；复位：0x50。</li>
            </ul>

            <h3>升级控制码</h3>
            <table border="1" cellspacing="0" cellpadding="5"
                   style="border-collapse:collapse;border-color:#DCE5EC;">
              <tr><th>类型</th><th>进入/开始</th><th>数据</th><th>结束/状态/退出</th></tr>
              <tr><td>APP</td><td>0x40 / 0x41</td><td>0x42</td><td>0x43 / 0x45 / 0x46</td></tr>
              <tr><td>Boot</td><td>0x40 / 0x47</td><td>0x48</td><td>0x49 / 0x4A / 0x4B</td></tr>
              <tr><td>UI资源</td><td>0x4C</td><td>0x4D</td><td>0x4F / 0x4E</td></tr>
            </table>

            <h3>固件格式要求</h3>
            <p><b>APP 固件：</b>文件名通常为 <code>por.bin</code>。
            文件末尾为 <code>&lt;I&lt;I</code> 小端序的“载荷长度 + CRC32”；
            实际载荷长度不能超过 0x{APP_MAX:X}字节，
            载荷末尾保留 8 字节后，计算出的 CRC32 必须与末尾 CRC 一致。
            APP 版本应包含 <code>V主.次.修.TOR.[B/P]机型码</code> 格式。</p>

            <p><b>Boot 固件：</b>通常为 <code>bootloader_burn.bin</code>。
            固件合并区头部包含 0x51525251 魔数；总长度必须为
            <code>0x2000 + payload_length</code>，
            payload 长度不能超过 {BOOT_MAX_LEN} 字节，
            头部 info_crc 与 payload CRC 均需校验通过。</p>

            <p><b>UI资源固件：</b>只能是完整的 LittleFS 镜像，
            总长度必须准确为 4 MiB（0x{RES_4M:X}）或 9 MiB（0x{RES_9M:X}）。
            镜像头部需要匹配 LittleFS 标识、主版本和块几何参数，
            资源容量必须与当前设备机型一致。</p>

            <h3>固件迭代兼容原则</h3>
            <ul>
              <li>不要随意修改握手帧、帧头帧尾、功能码、控制码及长度字段。</li>
              <li>新增字段应保持原字段小端序和原顺序，或同步更新解析与回包翻译。</li>
              <li>保留低版本协议兼容判断：先校验长度，再校验命令、状态和能力位。</li>
              <li>新增设备能力位时同步更新设备能力映射及“只显示 VID/PID”逻辑。</li>
              <li>升级前必须校验容量、文件格式、长度和 CRC；升级失败需保留原回包日志。</li>
            </ul>
            """
        )
        layout.addWidget(browser, 1)

        dialog.exec()

    # ---------------- 应急操作 ----------------
    def do_abort(self):
        if self.up_worker:
            self.up_worker.cancel_event.set()
        if self.port:
            try:
                ser = open_port(self.port, retries=3)
                fr = pack(CMD_BURN_ABORT)
                if self.chk_detail.isChecked():
                    self.log(f"[TX] ctrl=0x{CMD_BURN_ABORT:02X} frame={fr.hex(' ').upper()}")
                ser.write(fr)
                ser.flush()
                safe_close(ser)
                self.log("[Info] 已发 07/44")
            except Exception as e:
                self.log(f"[Err] 07/44 失败: {e}")

    def do_exit(self):
        if self.port:
            try:
                ser = open_port(self.port, retries=3)
                fr = pack(CMD_BURN_EXIT)
                if self.chk_detail.isChecked():
                    self.log(f"[TX] ctrl=0x{CMD_BURN_EXIT:02X} frame={fr.hex(' ').upper()}")
                ser.write(fr)
                ser.flush()
                safe_close(ser)
                self.log("[Info] 已发 07/46")
            except Exception as e:
                self.log(f"[Err] 07/46 失败: {e}")

    def do_reset(self):
        if not self.port:
            return
        try:
            ser = open_port(self.port, retries=3)
            pl = transact(ser, CMD_RESET, timeout=1.5, log=self.log)
            safe_close(ser)
            self.log(f"[Info] 07/50 结果: {pl!r}")
        except Exception as e:
            self.log(f"[Err] 07/50 失败: {e}")

    # ==================== 页面生命周期 ====================
    def is_busy(self):
        """连接/识别/升级进行中时禁止切换页面。"""
        if self.busy:
            return True
        for attr in ("connect_worker", "detect_worker", "up_worker"):
            w = getattr(self, attr, None)
            if w is not None and w.isRunning():
                return True
        return False

    def refresh_on_show(self):
        """切到本页时刷新串口列表。"""
        self.refresh_ports()

    def release_connection(self):
        """离开页面时释放已占用的串口并清空连接状态。"""
        if self.busy or not self.port:
            return
        port = self.port
        self.port = ""
        self.ident = None
        self.lbl_conn.setText("未连接")
        self._fill_device_empty()
        release_port(port, self.log)
        self.log(f"[Info] 已释放 {port}")

    def shutdown(self):
        try:
            if self.up_worker and self.up_worker.isRunning():
                self.up_worker.cancel_event.set()
                self.up_worker.wait(2000)
        except Exception:
            pass
        if self.port:
            release_port(self.port, self.log)
            self.port = ""