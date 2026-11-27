# tools/verify_pressure_frame.py — 用真实设备帧验证压力帧解析
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from device.protocol import pkt_unpack, parse_read_pressure
import struct

frames = [
    "EF0807650100000000005690FE",
    "EF0807650000000000005741FE",
    "EF08076549FEFFFF0D007478FE",
    "EF080765C9FCFFFF19001D78FE",
    # 截图中的两帧（第二帧 OCR 可能有字符歧义，列几个变体用 CRC 定位真值）
    "EF08076500000000000056A3FE",
    "EF080765FFFFFFFE00D07D4EFE",
    "EF080765FFFFFFFE0D007D4EFE",
    "EF080765FFFFFFFF000D7D4EFE",
    "EF080765FFFFFFFF0D007D4EFE",
]
for h in frames:
    raw = bytes.fromhex(h)
    fr = pkt_unpack(raw)
    print(f"帧: {h}")
    if fr is None:
        print("  CRC 校验失败或帧格式错误")
        print()
        continue
    d = fr["data"]
    raw_adc = struct.unpack("<i", d[:4])[0]      # DATA[0:4] int32 LE
    mmhg = struct.unpack("<H", d[4:6])[0]        # DATA[4:6] uint16 LE
    p = parse_read_pressure(fr)
    print(f"  CRC 通过 | 原始ADC(int32) = {raw_adc} | 压力 = {mmhg} mmHg | parse_read_pressure -> {p}")
    print()
