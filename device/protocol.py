# device/protocol.py
from __future__ import annotations

PKT_HEAD = 0xEF
PKT_TAIL = 0xFE
PKT_DATA_MAX = 151


def pkt_crc16(data: bytes) -> int:
    """MODBUS CRC16"""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def pkt_pack(func, ctrl, data=b""):
    if data is None:
        data = b""
    if not isinstance(data, (bytes, bytearray)):
        try:
            data = bytes(data)
        except Exception:
            return None
    if len(data) > PKT_DATA_MAX:
        return None
    ln = 2 + len(data)
    if ln > 255:
        return None
    buf = bytearray([PKT_HEAD, ln, func & 0xFF, ctrl & 0xFF]) + data
    crc = pkt_crc16(bytes(buf))
    buf += bytes([crc & 0xFF, (crc >> 8) & 0xFF, PKT_TAIL])
    return bytes(buf)


def pkt_unpack(raw):
    if not raw or len(raw) < 6:
        return None
    if raw[0] != PKT_HEAD or raw[-1] != PKT_TAIL:
        return None
    ln = raw[1]
    if ln < 2 or ln > PKT_DATA_MAX + 2:
        return None
    total = 1 + 1 + ln + 2 + 1
    if len(raw) != total:
        return None
    if pkt_crc16(raw[:-3]) != (raw[-3] | raw[-2] << 8):
        return None
    return {
        "func": raw[2],
        "ctrl": raw[3],
        "data": bytes(raw[4:-3]),
        "raw": bytes(raw)
    }


def try_extract_frame(buf):
    while len(buf) >= 6:
        if buf[0] != PKT_HEAD:
            del buf[0]
            continue
        ln = buf[1]
        total = 1 + 1 + ln + 2 + 1
        if total < 6 or total > 1 + 1 + PKT_DATA_MAX + 2 + 1:
            del buf[0]
            continue
        if len(buf) < total:
            return None, 0
        if buf[total - 1] != PKT_TAIL:
            del buf[0]
            continue
        raw = bytes(buf[:total])
        fr = pkt_unpack(raw)
        if fr is None:
            del buf[0]
            continue
        return fr, total
    return None, 0


def mmhg_to_le_bytes(mmhg):
    try:
        v = int(mmhg)
    except (ValueError, TypeError):
        v = 0
    v = max(0, min(65535, v))
    return v.to_bytes(2, "little")


# ==================== 核心解析器 ====================

def parse_enter_factory(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x01:
        return False
    data = fr.get("data", b"")
    return len(data) >= 1 and data[0] == 0x00

def parse_mac(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x90:
        return None
    data = fr.get("data", b"")
    if len(data) < 6:
        return None
    return {"ok": True, "mac": ":".join("%02X" % b for b in data[:6])}

def parse_mac_version(fr):
    # 表格要求：返回 16 字节，前 6 字节 MAC，后 10 字节版本字符串
    if not fr or fr.get("func") != 0x05 or fr.get("ctrl") != 0x72:
        return None
    data = fr.get("data", b"")
    if len(data) < 7:
        return None
    mac = ":".join("%02X" % b for b in data[:6])
    # 尝试解析 ASCII 字符串版本
    ver_str = ""
    try:
        raw_str = data[6:].decode('ascii', errors='ignore')
        ver_str = "".join(c for c in raw_str if 32 <= ord(c) <= 126).strip()
    except Exception:
        pass
    # 兼容老格式（只有1个字节版本号）
    ver_num = data[6]
    return {"ok": True, "mac": mac, "ver_num": ver_num, "extra_str": ver_str}

def parse_read_pressure(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x65:
        return None
    data = fr.get("data", b"")
    if len(data) < 6:
        return None
    val = data[4] | (data[5] << 8)
    if val in (0xFFFF, 0x7FFF):
        return 0.0
    return float(val)

def parse_touch_coord(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x52:
        return None
    data = fr.get("data", b"")
    if len(data) >= 4:
        return {"x": data[0] | (data[1] << 8), "y": data[2] | (data[3] << 8)}
    return None

def parse_gsensor_data(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x60:
        return None
    data = fr.get("data", b"")
    if len(data) >= 10:
        return {
            "x": data[4] | (data[5] << 8),
            "y": data[6] | (data[7] << 8),
            "z": data[8] | (data[9] << 8)
        }
    return None

def parse_cuff_realtime(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0xCA:
        return None
    data = fr.get("data", b"")
    if len(data) == 2:
        return {"type": "realtime", "pressure": data[0] | (data[1] << 8)}
    elif len(data) >= 10:
        return {
            "type": "result",
            "sys": data[0] | (data[1] << 8),
            "dia": data[2] | (data[3] << 8),
            "map": data[4] | (data[5] << 8),
            "pulse": data[6] | (data[7] << 8),
        }
    return None

def parse_flash_result(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x58:
        return None
    data = fr.get("data", b"")
    if len(data) >= 2:
        try:
            text = data[:8].decode('ascii', errors='ignore')
            text = "".join(c for c in text if 32 <= ord(c) <= 126).strip()
            return {"status": "ok", "text": text}
        except Exception:
            pass
    return None

def parse_cuff_inflate_status(fr):
    # 表格要求：0xC8 返回 4 字节：当前压力(2) + 已运行秒数(2)
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0xC8:
        return None
    data = fr.get("data", b"")
    if len(data) >= 4:
        return {
            "pressure": data[0] | (data[1] << 8),
            "seconds": data[2] | (data[3] << 8)
        }
    return None