# diag_dut.py
# 用法：python diag_dut.py
# 并发扫描所有串口，逐个打印原始字节，最后汇总"哪个端口握手成功"

import os
import json
import time
import queue
import threading
import serial
from serial.tools import list_ports

_CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "config.json")
with open(_CFG_PATH, "r", encoding="utf-8") as _f:
    _DUT_CFG = json.load(_f)["dut"]

BAUD = _DUT_CFG["baud"]
ENTER_CMD = bytes.fromhex(_DUT_CFG["enter_factory"])
TIMEOUT = 1.5
READ_CHUNK = 256

results = queue.Queue()   # (port, status, detail)
print_lock = threading.Lock()


def log(msg):
    with print_lock:
        print(msg)


def try_port(port):
    """返回 (status, detail)
       status: 'ok' / 'data' / 'no_data' / 'open_error'
    """
    ser = None
    try:
        ser = serial.Serial(port, BAUD, timeout=0.05)
        ser.reset_input_buffer()

        # 1) 先读 200ms 看主动上报
        t0 = time.time()
        pre = b""
        while time.time() - t0 < 0.2:
            d = ser.read(READ_CHUNK)
            if d: pre += d

        # 2) 发进入产测命令
        ser.write(ENTER_CMD)
        ser.flush()

        # 3) 读 1.5s
        t0 = time.time()
        buf = b""
        while time.time() - t0 < TIMEOUT:
            d = ser.read(READ_CHUNK)
            if d:
                buf += d
                if len(buf) > 4096:
                    del buf[:len(buf) - 4096]
            time.sleep(0.01)

        detail = {"pre": pre, "rx": buf}
        if buf:
            # 尝试找 EF 帧
            idx = buf.find(b"\xEF")
            if idx >= 0:
                detail["ef_offset"] = idx
                detail["ef_snippet"] = buf[idx:idx+20]
            # 判断是否进入产测应答
            # 期望: EF 02 07 01 00 xx xx FE
            if len(buf) >= 7 and buf[0] == 0xEF and buf[1] == 0x02 \
               and buf[2] == 0x07 and buf[3] == 0x01:
                detail["enter_ok"] = (buf[4] == 0x00)
                return ("ok" if detail["enter_ok"] else "data"), detail
            return "data", detail
        return "no_data", detail
    except Exception as e:
        return "open_error", {"error": str(e)}
    finally:
        if ser is not None:
            try: ser.close()
            except Exception: pass


def worker(port):
    status, detail = try_port(port)
    results.put((port, status, detail))


def main():
    ports = [p.device for p in list_ports.comports()]
    log(f"系统串口: {ports}")
    log(f"并发扫描中（每端口 {TIMEOUT}s 超时）...\n")

    threads = []
    for p in ports:
        t = threading.Thread(target=worker, args=(p,), daemon=True)
        t.start()
        threads.append(t)

    for t in threads:
        t.join(timeout=TIMEOUT + 2.0)

    # 汇总
    ok_ports = []
    data_ports = []
    none_ports = []
    err_ports = []

    while not results.empty():
        port, status, detail = results.get()
        log(f"===== {port} =====")
        if status == "open_error":
            log(f"  ❌ 打开异常: {detail['error']}")
            err_ports.append(port)
        elif status == "no_data":
            log(f"  [RX] (无数据)")
            none_ports.append(port)
        else:
            pre = detail.get("pre", b"")
            rx = detail.get("rx", b"")
            if pre:
                log(f"  [主动上报] {pre.hex().upper()}")
            log(f"  [RX] {rx.hex().upper()}")
            if "ef_snippet" in detail:
                log(f"  👉 EF 帧片段: {detail['ef_snippet'].hex().upper()}")
            if status == "ok":
                log(f"  ✅ 进入产测成功 (data[0]=0x00)")
                ok_ports.append(port)
            else:
                if "enter_ok" in detail:
                    log(f"  ⚠ 收到应答但 data[0]={rx[4]:02X}（期望 0x00）")
                data_ports.append(port)
        log("")

    log("=" * 50)
    log("汇总:")
    log(f"  ✅ 握手成功: {ok_ports if ok_ports else '无'}")
    log(f"  ⚠ 有数据但帧不对: {data_ports if data_ports else '无'}")
    log(f"  ❌ 无数据: {none_ports if none_ports else '无'}")
    log(f"  ❌ 打开异常: {err_ports if err_ports else '无'}")
    log("=" * 50)

    if ok_ports:
        log(f"\n👉 结论: DUT 在 {ok_ports[0]}，生产代码应该能连。")
        log("   如果生产代码仍失败，是 UI 刷新问题（方案 A 跨线程）。")
    elif data_ports:
        log(f"\n👉 结论: {data_ports} 有回数据但不是标准进入产测应答。")
        log("   可能是：波特率不对 / 固件版本不同 / enter_cmd 不匹配。")
        log("   请把上面 [RX] 原始字节发我。")
    elif err_ports and not none_ports:
        log(f"\n👉 结论: 所有端口打不开，被占用或驱动异常。")
        log("   检查：任务管理器结束所有 BloodPressureSensorAutoCalibration.exe。")
    else:
        log(f"\n👉 结论: 所有端口无数据。")
        log("   可能：设备没插 / 波特率不对 / 设备未进产测模式。")
        log("   尝试改 BAUD 为 9600 / 57600 / 230400 再跑。")


if __name__ == "__main__":
    main()