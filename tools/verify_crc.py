# tools/verify_crc.py — 校验产测协议表中所有帧的 CRC16 (MODBUS)，以及代码/配置里的命令帧
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from device.protocol import pkt_crc16, pkt_unpack

def check(name, hexstr):
    h = hexstr.replace(" ", "").upper()
    raw = bytes.fromhex(h)
    if len(raw) < 6:
        print(f"  ✗ {name}: 太短 {h}")
        return
    ok = pkt_unpack(raw) is not None
    calc = pkt_crc16(raw[:-3])
    given = raw[-3] | (raw[-2] << 8)
    mark = "✓" if ok else "✗ CRC不符"
    print(f"  {mark} {name}: {h}  帧内CRC={given:04X} 计算CRC={calc:04X}")

print("=" * 30, "表格请求帧", "=" * 30)
req = [
    ("01 进入产测",        "EF02070156C0FE"),
    ("02 退出产测",        "EF02071096CCFE"),
    ("04 读取MAC地址",     "EF0207909796FE"),
    ("05 开始播放音频",    "EF02077096E4FE"),
    ("06 停止播放音频",    "EF0207715724FE"),
    ("07 增加音量",        "EF0207721725FE"),
    ("08 降低音量",        "EF020773D6E5FE"),
    ("09 开始触键测试",    "EF02075216FDFE"),
    ("10 关闭触键测试",    "EF020753D73DFE"),
    ("11 开启显示屏测试",  "EF02075496FFFE"),
    ("12 切换颜色",        "EF020755573FFE"),
    ("13 关闭显示屏测试",  "EF020756173EFE"),
    ("14 按键测试开始",    "EF020750973CFE"),
    ("15 按键测试结束",    "EF02075156FCFE"),
    ("16 flash读写开始",   "EF09075753796E6170736F29A8FE"),
    ("17 flash读写结束",   "EF02075896FAFE"),
    ("18 G-Sensor开始",    "EF0207609728FE"),
    ("19 设置GSensor间隔", "EF04076264006D2EFE"),
    ("20 G-Sensor关闭",    "EF02076156E8FE"),
    ("21 压力测试开始",    "EF0207655728FE"),
    ("22 压力标定100mmHg", "EF04076664002CEFFE"),
    ("23 压力测试停止",    "EF020767D6EAFE"),
    ("24 气泵开始",        "EF02076896EEFE"),
    ("25 气泵停止",        "EF020769572EFE"),
    ("26 关闭气阀",        "EF02076BD6EFFE"),
    ("27 打开气阀",        "EF02076A172FFE"),
    ("28 袖带充气150/60",  "EF0607C896003C00B4ECFE"),
    ("29 袖带停止充气",    "EF0207C95756FE"),
    ("30 开始血压测量",    "EF0207CA1757FE"),
    ("31 停止血压测量",    "EF0207CBD697FE"),
    ("32 结束血压测量",    "EF0207CC9755FE"),
    ("35 获取MAC+版本",    "EF0205721645FE"),
    ("36 开始ECG",         "EF04057305001503FE"),
    ("37 结束ECG",         "EF0405730501D4C3FE"),
]
for n, h in req:
    check(n, h)

print("=" * 30, "表格响应帧", "=" * 30)
resp = [
    ("01 进入产测 ack",     "EF0307010041C2FE"),
    ("02 退出产测 ack",     "EF030710004D92FE"),
    ("03 写KEY ack",        "EF0307A0003852FE"),
    ("04 读MAC resp",       "EF0807900C5A7A4ED203CF21FE"),
    ("14 按键开始 ack",     "EF030750007C52FE"),
    ("15 按键结束 ack",     "EF030751007DC2FE"),
    ("16 flash开始 ack",    "EF030757007E62FE"),
    ("20 GSensor关 ack",    "EF0307610069C2FE"),
    ("21 压力开始 resp",    "EF080765FFFFFFFF000056AFFE"),
    ("22 压力标定 ack",     "EF030766006BF2FE"),
    ("23 压力停止 ack",     "EF030767006A62FE"),
    ("24 气泵开始 ack",     "EF030768006F92FE"),
    ("25 气泵停止 ack",     "EF030769006E02FE"),
    ("29 袖带停止 ack",     "EF0307C9001602FE"),
    ("31 停止测量 ack",     "EF0307CB001762FE"),
    ("32 结束测量 ack",     "EF0307CC001552FE"),
    # 35 MAC+版本响应含变长 ASCII 版本串，OCR 无法可靠还原，见 verify_crc2.py Q3
]
for n, h in resp:
    check(n, h)

print("=" * 30, "代码/配置中的命令", "=" * 30)
code = [
    ("cfg enter_factory",   "EF02070156C0FE"),
    ("cfg exit_factory",    "EF02071096CCFE"),
    ("cfg read_mac",        "EF020790976CFE"),
    ("cfg read_mac_ver",    "EF0205721645FE"),
    ("cfg start_cmd",       "EF020765572BFE"),
    ("cfg stop_cmd",        "EF020767D6EAFE"),
    ("cfg calib 100mmHg",   "EF04076664002CEFFE"),
    ("cfg calib 200mmHg",   "EF040766C80051EFFE"),
    ("cfg calib 150mmHg",   "EF0407669600698FFE"),
    ("cfg calib 250mmHg",   "EF040766FA00448FFE"),
    ("dbg 停止充气",        "EF0207C95756FE"),
    ("dbg 开始测量",        "EF0207CA1757FE"),
    ("dbg 停止测量",        "EF0207CBD697FE"),
    ("dbg 结束测量",        "EF0207CC9755FE"),
    ("dbg 音频播放",        "EF02077096E4FE"),
    ("dbg 音频停止",        "EF0207715724FE"),
    ("dbg 触控开启",        "EF02075216FDFE"),
    ("dbg 触控关闭",        "EF020753D73DFE"),
    ("dbg 按键开启",        "EF020750973CFE"),
    ("dbg 按键关闭",        "EF02075156FCFE"),
    ("dbg GSensor开启",     "EF0207609728FE"),
    ("dbg GSensor关闭",     "EF02076156E8FE"),
    ("dbg 显色开启",        "EF02075496FFFE"),
    ("dbg 显色关闭",        "EF020755573FFE"),
    ("dbg flash开始",       "EF09075753796E6170736F29A8FE"),
    ("dbg flash结束",       "EF02075896FAFE"),
    ("dbg 气泵开启",        "EF02076896EEFE"),
    ("dbg 气泵关闭",        "EF020769572EFE"),
    ("dbg 阀门开启",        "EF02076A172FFE"),
    ("dbg 阀门关闭",        "EF02076BD6EFFE"),
    ("dbg 写KEY",           "EF6307A00697CFFA0F02EA4FC04A53C666BA68FBC4E4DEA2F1E1F2E41E9056A4C3412D86FAC3FDD66CAD7736FC63AC15549583E575C30C40733997AF5BC457214A26E6A9EA554C15BDC33ABF0A9EE6C6C5298391BB922DF8F6A6E46ECA0F10EC46534B6592D644FE"),
    ("dbg 开始ECG",         "EF04057305001503FE"),
    ("dbg 结束ECG",         "EF0405730501D4C3FE"),
]
for n, h in code:
    check(n, h)
