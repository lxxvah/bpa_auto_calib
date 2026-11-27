# tools/verify_crc2.py — 用 CRC 反推确认几个不确定的帧
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from device.protocol import pkt_crc16

def crc(hexstr):
    raw = bytes.fromhex(hexstr.replace(" ", ""))
    return pkt_crc16(raw)

def frame_crc(name, body_hex, expect=None):
    """body = EF LEN func ctrl data (不含 CRC/FE)。计算 CRC 并与 expect(小端显示值)比对"""
    c = crc(body_hex)
    mark = ""
    if expect is not None:
        mark = "  ✓匹配" if c == expect else f"  ✗≠{expect:04X}"
    print(f"  {name}: CRC={c:04X}{mark}")
    return c

print("Q1: G-Sensor 响应帧 (0x60)，表尾 CRC 字节为 E8 15")
d15 = "1212122800DDFFFC030910126624 00".replace(" ", "")
d16 = "1212122800DDFFFC0309101266240015"
frame_crc("LEN=0x11 + 15B数据", "EF11 0760 " + d15, 0xE815)
frame_crc("LEN=0x12 + 16B数据", "EF12 0760 " + d16, 0xE815)

print()
print("Q2: 压力响应帧 (0x65)，表尾 CRC 字节为 56 AF")
base = "EF080765"
perms = {"FFFFFFFF0000", "0000FFFFFFFF", "FFFFFF00 00FF", "FFFFFFFF 0000"}
for p in ["FFFFFFFF0000", "0000FFFFFFFF", "FFFFFFFFFF00", "FFFF0000FFFF", "00FFFFFFFFFF"]:
    frame_crc("data=" + p, base + p, 0x56AF)
# LEN 变体
frame_crc("LEN=06+FFFFFFFF", "EF060765FFFFFFFF", 0x56AF)
frame_crc("LEN=07+FFFFFFFF00", "EF070765FFFFFFFF00", 0x56AF)
frame_crc("LEN=08+FFFFFFFF0000", "EF080765FFFFFFFF0000", 0x56AF)
frame_crc("LEN=09+FFFFFFFF000000", "EF090765FFFFFFFF000000", 0x56AF)
frame_crc("LEN=0A+FFFFFFFF00000000", "EF0A0765FFFFFFFF00000000", 0x56AF)

print()
print("Q3: MAC+版本响应 (05 72)，表尾 CRC 字节为 BD 08，MAC=0C5A7A4ED203")
mac = "0C5A7A4ED203"
candidates = {
    "V0.1.POR26404":  "V0.1.POR26404",
    "V60.1.POR26404": "V60.1.POR26404",
    "V0.1.0.POR26404": "V0.1.0.POR26404",
    "V0.1.POR2640":   "V0.1.POR2640",
    "V0.1.POR26404+0": "V0.1.POR2640",
}
for name, s in candidates.items():
    b = s.encode("ascii").hex().upper()
    ln = 2 + 6 + len(s)
    frame_crc(f"LEN={ln:02X} ver={s}", f"EF{ln:02X}0572{mac}{b}", 0x08BD)

print()
print("Q4: 调试窗口的写加密 KEY 帧")
key = "EF6307A00697CFFA0F02EA4FC04A53C666BA68FBC4E4DEA2F1E1F2E41E9056A4C3412D86FAC3FDD66CAD7736FC63AC15549583E575C30C40733997AF5BC457214A26E6A9EA554C15BDC33ABF0A9EE6C6C5298391BB922DF8F6A6E46ECA0F10EC46534B6592D644FE"
raw = bytes.fromhex(key)
c = pkt_crc16(raw[:-3])
given = raw[-3] | (raw[-2] << 8)
print(f"  LEN字节=0x{raw[1]:02X} 实际帧长={len(raw)} 期望长={1+1+raw[1]+2+1}")
print(f"  帧内CRC={given:04X} 计算CRC={c:04X}  {'✓' if c==given else '✗ 不符'}")
print(f"  去掉CRC/FE后的数据长度 = {raw[1]-2} 字节")

print()
print("Q5: ECG 帧结构确认 (FUNC=0x05 CTRL=0x73)")
frame_crc("开始ECG", "EF0405730500")
frame_crc("结束ECG", "EF0405730501")

print()
print("Q6: 袖带充气响应 (0xC8) LEN=8 → 数据6字节，描述只有4字节(压力2+秒数2)")
print("  → 响应数据可能多 2 字节，解析需按偏移0读压力/秒数（兼容4或6字节）")
