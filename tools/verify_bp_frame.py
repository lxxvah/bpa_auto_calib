# tools/verify_bp_frame.py — 用真实设备帧验证血压结果解析
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from device.protocol import pkt_unpack, parse_cuff_realtime

frames = [
    "EF0C07CA000079004E006200500097EAFE",   # 用户上报的测量结果帧 1
    "EF0C07CA000078004F00620050005777FE",   # 截图中的测量结果帧 2
    "EF0407CA4C00F16EFE",                    # 实时压力帧
]
for h in frames:
    raw = bytes.fromhex(h)
    fr = pkt_unpack(raw)
    print(f"帧: {h}")
    if fr is None:
        print("  ✗ CRC 校验失败或帧格式错误")
        continue
    bp = parse_cuff_realtime(fr)
    if bp is None:
        print("  ✗ 无法解析")
    elif bp["type"] == "realtime":
        print(f"  ✓ CRC 通过, 实时袖带压 = {bp['pressure']} mmHg")
    else:
        print(f"  ✓ CRC 通过, LEN=0x{raw[1]:02X}, 数据 {len(fr['data'])} 字节")
        print(f"  修复后解析: 当前={bp['current']} mmHg, 高压={bp['sys']}, "
              f"低压={bp['dia']}, 平均压={bp['map']}, 脉率={bp['pulse']}")
    print()
