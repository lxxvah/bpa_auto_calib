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


# ==================== ASCII 文本帧（按键上报）====================
# 设备的按键事件不走 EF 二进制帧，而是纯文本 + FE 结尾，如 b"power on\xFE"。
# 无帧头/LEN/CRC，所以必须与 EF 帧分开提取。
TEXT_FRAME_MAX = 32


def try_extract_text_frame(buf):
    """从缓冲区提取 ASCII 文本帧 [可打印ASCII...] FE。

    返回 (帧dict, 消耗字节数) 或 (None, 0)。
    帧dict: {"text": "power on", "func": None, "ctrl": None, "data": b"power on", "raw": ...}
    """
    if not buf:
        return None, 0
    end = min(len(buf), TEXT_FRAME_MAX)
    for i in range(end):
        if buf[i] == PKT_TAIL:
            if i == 0:
                return None, 0        # 单独的 FE，无内容，不是文本帧
            text = bytes(buf[:i])
            if all(0x20 <= b <= 0x7E for b in text):
                return {"text": text.decode("ascii"),
                        "func": None, "ctrl": None,
                        "data": text, "raw": bytes(buf[:i + 1])}, i + 1
            return None, 0            # FE 前有不可打印字节 → 不是文本帧
    return None, 0


def text_frame_payload(run):
    """若字节串是可打印文本（允许尾部 \\r\\n），返回文本内容，否则返回 None。

    用于按键上报这类无终止符的文本消息：固件直接发送如
    b"power on mcu test pressed mcu test pressed"，靠读取批次切分消息。
    """
    if not run:
        return None
    body = run
    while body and body[-1] in (0x0D, 0x0A):
        body = body[:-1]
    if not body:
        return None
    if all(0x20 <= b <= 0x7E for b in body):
        return body.decode("ascii")
    return None


def mmhg_to_le_bytes(mmhg):
    try:
        v = int(mmhg)
    except (ValueError, TypeError):
        v = 0
    v = max(0, min(65535, v))
    return v.to_bytes(2, "little")


# ==================== Hex 输入识别 / 自动组帧 ====================

# 单字节快捷输入的 CTRL → FUNC 映射；未列出的默认 0x07
CTRL_FUNC_MAP = {0x72: 0x05, 0x73: 0x05}


def parse_hex_text(text):
    """把多格式十六进制文本解析为字节序列。

    支持：连写 (EF020765572BFE)、空格/制表符分隔、逗号、连字符、冒号、
    0x / 0X 前缀、大小写混用。
    返回 (bytes, None) 或 (None, 错误描述)。
    """
    s = (text or "").strip()
    if not s:
        return None, "输入为空"
    s = s.replace("0x", " ").replace("0X", " ")
    for ch in " ,\t\r\n-:;":
        s = s.replace(ch, " ")
    parts = [p for p in s.split() if p]
    if not parts:
        return None, "输入为空"

    out = bytearray()
    for p in parts:
        if len(p) % 2 != 0:
            return None, f"“{p}” 长度为奇数，无法按字节解析"
        try:
            out.extend(bytes.fromhex(p))
        except ValueError:
            return None, f"“{p}” 含非十六进制字符"
    if not out:
        return None, "输入为空"
    return bytes(out), None


def build_frame(raw):
    """把识别出的字节补成完整帧。

    规则：
      1) EF 开头且 LEN/CRC 自校验通过 → 视为完整帧，原样返回
      2) 1 字节 → 当 CTRL，FUNC 查 CTRL_FUNC_MAP（默认 0x07），DATA 空
      3) 首字节是 FUNC(0x05/0x07) 且长度 >= 2 → 当 FUNC + CTRL + DATA 组帧
      4) 其余情况报错（不做猜测）
    返回 (frame_bytes, 说明, 错误描述)，成功时错误为 None。
    """
    if not raw:
        return None, "", "输入为空"

    if raw[0] == PKT_HEAD:
        if len(raw) >= 6 and pkt_unpack(raw) is not None:
            return raw, f"完整帧 {len(raw)} 字节，CRC 校验通过", None
        return None, "", "以 EF 开头的整帧长度/CRC 校验不通过"

    if len(raw) == 1:
        ctrl = raw[0]
        func = CTRL_FUNC_MAP.get(ctrl, 0x07)
        if ctrl == 0x73:
            return None, "", "0x73（写加密 KEY）必须带数据，请用 FUNC CTRL DATA 形式输入"
        pkt = pkt_pack(func, ctrl, b"")
        if pkt is None:
            return None, "", "组帧失败"
        return pkt, f"识别为 CTRL=0x{ctrl:02X}，FUNC=0x{func:02X}，已自动补 CRC", None

    if raw[0] in (0x05, 0x07):
        func, ctrl, data = raw[0], raw[1], raw[2:]
        pkt = pkt_pack(func, ctrl, data)
        if pkt is None:
            return None, "", "组帧失败（数据过长）"
        tail = f"，DATA {len(data)} 字节" if data else ""
        return pkt, f"识别为 FUNC=0x{func:02X} + CTRL=0x{ctrl:02X}{tail}，已自动补 CRC", None

    return None, "", "无法识别：请输入完整帧、单字节 CTRL 或 FUNC CTRL [DATA...]"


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
    """解析压力帧 (FUNC=0x07 CTRL=0x65)。

    按产测指令表样本：DATA 6 字节 = [原始 ADC int32][压力 mmHg int16 小端]。
    样本 "FF FF FF FF 00 00" 即 raw=-1（无效哨兵）、压力=0，故压力取 DATA[4:6]。
    """
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x65:
        return None
    data = fr.get("data", b"")
    if len(data) < 6:
        return None
    val = data[4] | (data[5] << 8)
    if val in (0xFFFF, 0x7FFF):
        return None
    return float(val)

def parse_touch_coord(fr):
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x52:
        return None
    data = fr.get("data", b"")
    if len(data) >= 4:
        return {"x": data[0] | (data[1] << 8), "y": data[2] | (data[3] << 8)}
    return None

def _to_int16(v):
    return v - 65536 if v > 32767 else v

def parse_gsensor_data(fr):
    """解析加速度帧 (FUNC=0x07 CTRL=0x60)。

    按产测指令表样本帧布局：
      DATA[0:3]  头部（芯片 ID/保留）
      DATA[3:5]  上传间隔 ms（小端，与 0x62 设置间隔命令的 64 00=100ms 格式一致）
      DATA[5:11] XYZ 三个 int16 小端
      DATA[11:]  尾部扩展（暂不解析）
    返回原始无符号 (x,y,z)、带符号 (sx,sy,sz)、重力倾角 (pitch, roll) 均带正负。
    """
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0x60:
        return None
    data = fr.get("data", b"")
    if len(data) < 11:
        return None
    import math
    x = data[5] | (data[6] << 8)
    y = data[7] | (data[8] << 8)
    z = data[9] | (data[10] << 8)
    sx, sy, sz = _to_int16(x), _to_int16(y), _to_int16(z)
    denom = math.sqrt(sy * sy + sz * sz)
    pitch = math.degrees(math.atan2(-sx, denom)) if denom > 1 else 0.0
    roll  = math.degrees(math.atan2(sy, -sz))
    return {"x": x, "y": y, "z": z,
            "sx": sx, "sy": sy, "sz": sz,
            "pitch": pitch, "roll": roll}

def parse_cuff_realtime(fr):
    """解析血压测量帧 (FUNC=0x07 CTRL=0xCA)。

    按产测指令表：
      动态帧: LEN=04, DATA=[cuff_pressure 2B 小端]
      结果帧: LEN=0C, DATA=[current/sys/dia/map/pulse 各 2B 小端共 10B]
    """
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0xCA:
        return None
    data = fr.get("data", b"")
    if len(data) == 2:
        return {"type": "realtime", "pressure": data[0] | (data[1] << 8)}
    elif len(data) >= 10:
        return {
            "type": "result",
            "current": data[0] | (data[1] << 8),
            "sys": data[2] | (data[3] << 8),
            "dia": data[4] | (data[5] << 8),
            "map": data[6] | (data[7] << 8),
            "pulse": data[8] | (data[9] << 8),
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
    """解析充气状态帧 (FUNC=0x07 CTRL=0xC8)。

    按产测指令表：DATA = [当前压力 2B 小端][已运行秒数 2B 小端]（表样本 LEN=08
    提示数据可能有 2 字节扩展尾，字段仍从偏移 0 开始，故只要求 >= 4 字节）。
    """
    if not fr or fr.get("func") != 0x07 or fr.get("ctrl") != 0xC8:
        return None
    data = fr.get("data", b"")
    if len(data) >= 4:
        return {
            "pressure": data[0] | (data[1] << 8),
            "seconds": data[2] | (data[3] << 8)
        }
    return None