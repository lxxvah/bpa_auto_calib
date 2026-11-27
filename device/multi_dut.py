# device/multi_dut.py
"""多血压计（DUT）接入管理模块 —— 与单通道逻辑完全解耦。

组成：
- DutChannel       一个槽位 = 一个独立的 DutService 实例（各自的收发线程/队列）
- DutDetector      后台侦测"系统里现在有几台 DUT"，只探测不长期占用串口；
                   DUT 数量跨越阈值时通过 on_event 通知上层做界面切换
- MultiDutManager  多通道模式下接管所有 DUT 的认领 / 释放 / 热插拔

on_event 回调（均在后台线程触发，调用方负责抛到 UI 线程）：
    ("log", msg)
    ("multi_required", ports)   侦测到 DUT >= 2 台
    ("single",)                 DUT 回落到 <= 1 台
    ("slot_claimed", slot, port)
    ("slot_released", slot)
"""
import errno
import threading
import time

import serial
from serial.tools import list_ports

from . import protocol as P
from .dut_service import DutService
from .port_blacklist import BLACKLIST

MAX_BUF = 4096


BUSY_ERRNOS = {5, 13, 16, errno.EBUSY, errno.EACCES, errno.EPERM, errno.EWOULDBLOCK}
BUSY_KEYWORDS = ("access is denied", "permission denied", "拒绝访问", "权限",
                 "already open", "being used", "in use", "busy", "占用")


def _is_port_busy(exc, _depth=0):
    """判断 serial.Serial 打开失败是否为"暂时被占用"（稍后重试可能成功）。

    ★ 必须沿异常链查找：pyserial 在 Windows 上会把原始 OSError 塞进
    SerialException 的 args 里，winerror/errno 不在外层异常上；而且中文系统
    的提示是"拒绝访问"，只匹配英文关键字会漏判（表现为端口反复打印 "(1/3)"）。
    """
    if exc is None or _depth > 4:
        return False
    for attr in ("winerror", "errno"):
        code = getattr(exc, attr, None)
        if isinstance(code, int) and code in BUSY_ERRNOS:
            return True
    txt = str(exc).lower()
    if any(kw in txt for kw in BUSY_KEYWORDS):
        return True
    for arg in (getattr(exc, "args", None) or ()):
        if isinstance(arg, BaseException) and _is_port_busy(arg, _depth + 1):
            return True
    return (_is_port_busy(getattr(exc, "__cause__", None), _depth + 1)
            or _is_port_busy(getattr(exc, "__context__", None), _depth + 1))


def handshake_port(port, baud, enter_cmd, timeout=1.2, stop_evt=None, info=None,
                   exit_cmd=None, mac_cmd=None, ver_cmd=None):
    """在指定端口发进产测命令并等应答；成功返回 True。用完即关，不长期占用。

    info（可选 dict）用于区分失败原因：
      info["opened"] = True   端口成功打开（失败则说明被占用/无权限）
      info["answered"] = True 收到了产测应答
      info["reentered"] = True 设备原本就在产测模式，经"退出→重新进入"后接管
      info["pre_entered"] = True 设备已经在产测模式，直接读到 MAC/版本确认，未打断它
      info["busy"] = True     端口暂时被占用（稍后可重试，不是黑名单理由）

    exit_cmd：设备已处于产测模式时可能不再应答进入命令，此时先发退出命令再重新进入。
    mac_cmd / ver_cmd：若提供，进入命令无应答时改为读 MAC / 版本——已在产测模式的
    设备不会重新应答"进入产测"，但它仍然能被读 MAC，这比"退出→重新进入"更温和。
    """
    ser = None
    try:
        # ★ 温和重试：刚释放的端口物理关闭可能还没完成；被占用时 sleep 一下再试。
        # 这里把"能打开但没应答"和"暂时打不开"区分开——后者不算黑名单理由。
        for attempt in range(3):
            try:
                ser = serial.Serial(port, baud, timeout=0.05)
                break
            except Exception as e:
                if info is not None and _is_port_busy(e):
                    info["busy"] = True
                if attempt < 2:
                    time.sleep(0.1)
                else:
                    if info is not None:
                        info["busy"] = _is_port_busy(e)
                    return False
        if info is not None:
            info["opened"] = True

        def _wait_enter(wait_timeout):
            buf = bytearray()
            t0 = time.time()
            while time.time() - t0 < wait_timeout:
                if stop_evt is not None and stop_evt.is_set():
                    return False
                data = ser.read(256)
                if data:
                    buf.extend(data)
                    if len(buf) > MAX_BUF:
                        del buf[:len(buf) - MAX_BUF]
                    while True:
                        fr, used = P.try_extract_frame(buf)
                        if not fr:
                            break
                        del buf[:used]
                        if P.parse_enter_factory(fr):
                            if info is not None:
                                info["answered"] = True
                            return True
                time.sleep(0.01)
            return False

        ser.reset_input_buffer()
        ser.write(enter_cmd)
        ser.flush()
        if _wait_enter(timeout):
            return True

        def _read_frame(func, ctrl, wait_timeout):
            """等指定 func/ctrl 的帧；超时返回 None。"""
            buf = bytearray()
            t0 = time.time()
            while time.time() - t0 < wait_timeout:
                if stop_evt is not None and stop_evt.is_set():
                    return None
                data = ser.read(256)
                if data:
                    buf.extend(data)
                    if len(buf) > MAX_BUF:
                        del buf[:len(buf) - MAX_BUF]
                    while True:
                        fr, used = P.try_extract_frame(buf)
                        if not fr:
                            break
                        del buf[:used]
                        if fr.get("func") == func and fr.get("ctrl") == ctrl:
                            return fr
                time.sleep(0.01)
            return None

        # ★ 设备可能"已经在产测模式"：它不会再应答进入命令，但仍能读 MAC / 版本。
        #   读到 MAC 就确认它是产测中的 DUT，直接接管——不发退出命令，避免把
        #   用户正在跑的设备踢出产测（比下面的"退出→重新进入"更温和）。
        if mac_cmd:
            try:
                ser.reset_input_buffer()
                ser.write(mac_cmd)
                ser.flush()
                m = P.parse_mac(_read_frame(0x07, 0x90, 0.5))
                if m:
                    if info is not None:
                        info["answered"] = True
                        info["pre_entered"] = True
                        info["mac"] = m.get("mac")
                    return True
            except Exception:
                pass
        if ver_cmd:
            try:
                ser.reset_input_buffer()
                ser.write(ver_cmd)
                ser.flush()
                mv = P.parse_mac_version(_read_frame(0x05, 0x72, 0.5))
                if mv:
                    if info is not None:
                        info["answered"] = True
                        info["pre_entered"] = True
                        info["mac"] = mv.get("mac")
                    return True
            except Exception:
                pass

        # 已处于产测模式时：退出后重新进入
        if exit_cmd and (stop_evt is None or not stop_evt.is_set()):
            try:
                ser.reset_input_buffer()
                ser.write(exit_cmd)
                ser.flush()
                time.sleep(0.15)
                ser.write(enter_cmd)
                ser.flush()
                if _wait_enter(min(timeout, 1.0)):
                    if info is not None:
                        info["reentered"] = True
                    return True
            except Exception:
                pass
        return False
    except Exception:
        return False
    finally:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


def _list_system_ports():
    try:
        return {p.device for p in list_ports.comports()}
    except Exception:
        return set()


class DutChannel:
    """多通道模式下的一个槽位。"""

    def __init__(self, slot, baud, exit_cmd_hex, enter_cmd_hex=""):
        self.slot = slot
        self.srv = DutService(baud, exit_cmd_hex, enter_cmd_hex)
        self.identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        self.last_port = ""   # 最近一次认领的端口（退出产测后 srv.port 会被清空，仍需它登记忽略）

    @property
    def connected(self):
        return self.srv.ser is not None

    @property
    def port(self):
        return self.srv.port


class DutDetector:
    """后台 DUT 数量侦测（只探测，不占用）。

    owned 端口（单通道模式已连接的）由 get_owned_ports() 提供，直接计为 DUT，
    不重复探测；其余系统端口按冷却周期逐个握手探测。
    探测确认过的 DUT 端口在物理拔除前不再重复握手。
    """

    PROBE_TIMEOUT = 1.2
    FAIL_COOLDOWN = 2.0      # 握手失败的端口多久后再重试（缩短到 2s，让新插入设备更快被发现）
    LOOP_SECS = 0.2          # 轮询间隔从 0.5s 压到 0.2s，减少探测空洞
    BUSY_COOLDOWN = 0.5      # 端口暂时被占用时的短冷却（比 FAIL_COOLDOWN 短得多）
    SLOW_COOLDOWN = 8.0      # 白名单端口暂时打不开时的慢冷却（重试但不刷屏）
    IGNORE_TTL = 10.0        # ignore 集自动过期时间（秒）：防"永久忽略"导致闲置设备无法重连

    def __init__(self, baud, enter_cmd_hex, on_event, get_owned_ports=None,
                 exit_cmd_hex="", mac_cmd_hex="", ver_cmd_hex=""):
        self.baud = baud
        self.enter_cmd = bytes.fromhex(enter_cmd_hex)
        self.exit_cmd = bytes.fromhex(exit_cmd_hex) if exit_cmd_hex else None
        self.mac_cmd = bytes.fromhex(mac_cmd_hex) if mac_cmd_hex else None
        self.ver_cmd = bytes.fromhex(ver_cmd_hex) if ver_cmd_hex else None
        self.on_event = on_event
        self._get_owned = get_owned_ports or (lambda: set())
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._dut_ports = set()      # 探测确认过的 DUT 端口（不含 owned）
        self._fail_cd = {}           # 端口 -> 上次握手失败时间（长冷却：真失败）
        self._busy_cd = {}           # 端口 -> 被占用时间（短冷却：暂时 busy）
        self._busy_n = {}            # 端口 -> 连续 busy 次数（超过阈值转真失败）
        self._slow_cd = {}           # 端口 -> 白名单端口打不开的时间（慢冷却，防刷屏）
        self._ignore = {}            # 端口 -> 加入时间（带 TTL）：释放过的端口，物理拔除前不再计数
        self._announced = None       # None / "single" / "multi"
        self._announced_single_port = None  # 已通知过"发现单台DUT"的端口
        self._probing = set()        # 正在探测中的端口（防止同一端口被多轮循环重复开串口）
        self._last_scan_log = None   # 上次打印的候选端口列表（变化时才打印，避免刷屏）
        self._last_scan_log_ts = 0.0 # 上次打印时间（节流）

    # ---------------- 生命周期 ----------------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def pause(self):
        self._paused.set()

    def resume(self):
        with self._lock:
            self._announced = None
            self._announced_single_port = None
        self._paused.clear()

    def reset_scan_state(self):
        """清空失败/占用冷却，让侦测器立即重扫全部端口（手动"连接设备"强制重扫时调用）。"""
        with self._lock:
            self._fail_cd.clear()
            self._busy_cd.clear()
            self._busy_n.clear()
            self._slow_cd.clear()
            self._last_scan_log = None

    @property
    def paused(self):
        return self._paused.is_set()

    def ignore_ports(self, ports):
        """上层释放过的端口加入忽略集（带 TTL），TTL 过期或物理拔除前不再计数。"""
        now = time.time()
        with self._lock:
            for p in ports:
                self._ignore[p] = now
            self._dut_ports.difference_update(ports)
            if self._announced_single_port in ports:
                self._announced_single_port = None

    def current_dut_count(self):
        with self._lock:
            owned = set(self._get_owned() or ())
            return len(owned | self._dut_ports)

    # ---------------- 主循环 ----------------
    def _loop(self):
        while not self._stop.is_set():
            if self._paused.is_set():
                time.sleep(0.3)
                continue
            try:
                self._tick()
            except Exception as e:
                # ★ 单个异常不能杀死侦测线程：否则界面会永久"扫不到第二台设备"
                self.on_event("log", f"⚠ 侦测器异常（已自动继续）: {e}")
                time.sleep(0.5)
            time.sleep(self.LOOP_SECS)

    def _tick(self):
        current = _list_system_ports()
        BLACKLIST.sync_ports(current)
        blocked = set(BLACKLIST.blocked_ports())
        owned = {p for p in (self._get_owned() or ()) if p}

        now = time.time()
        with self._lock:
            # 物理拔除清理
            self._dut_ports.intersection_update(current)
            self._fail_cd = {p: t for p, t in self._fail_cd.items() if p in current}
            self._busy_cd = {p: t for p, t in self._busy_cd.items()
                             if p in current and (now - t) < self.BUSY_COOLDOWN}
            self._busy_n = {p: n for p, n in self._busy_n.items() if p in current}
            self._slow_cd = {p: t for p, t in self._slow_cd.items() if p in current}
            self._dut_ports.difference_update(owned)
            # ★ ignore 集带 TTL：过期自动清，防永久忽略
            self._ignore = {p: t for p, t in self._ignore.items()
                            if p in current and (now - t) < self.IGNORE_TTL}
            known = set(self._dut_ports)
            ignored = set(self._ignore.keys())
            fail_cd = dict(self._fail_cd)
            busy = set(self._busy_cd.keys())
            slow_cd = dict(self._slow_cd)
            probing = set(self._probing)

        cands = []
        for port in sorted(current - owned - known - ignored - blocked - busy - probing):
            if now - fail_cd.get(port, 0) < self.FAIL_COOLDOWN:
                continue
            if now - slow_cd.get(port, 0) < self.SLOW_COOLDOWN:
                continue
            cands.append(port)

        # 候选集变化时打印，最频繁 2 秒一次，避免冷却抖动刷屏
        if cands != self._last_scan_log and now - self._last_scan_log_ts >= 2.0:
            self._last_scan_log_ts = now
            self._last_scan_log = list(cands)
            if cands:
                self.on_event("log", f"🔎 侦测器扫描端口: {cands}")

        if cands:
            with self._lock:
                self._probing.update(cands)
            for port in cands:
                threading.Thread(target=self._probe, args=(port,), daemon=True).start()

        self._maybe_announce(owned)

    def _probe(self, port):
        try:
            info = {}
            ok = handshake_port(port, self.baud, self.enter_cmd,
                                timeout=self.PROBE_TIMEOUT, stop_evt=self._stop, info=info,
                                exit_cmd=self.exit_cmd,
                                mac_cmd=self.mac_cmd, ver_cmd=self.ver_cmd)
            announce_now = False
            with self._lock:
                if self._stop.is_set() or self._paused.is_set():
                    return
                if ok:
                    # ★ 探测期间该端口可能已被上层（MainWindow）占走 → 不算探测发现的 DUT
                    # 否则会和 owned 竞态：探测线程先开先得，上层反而断连
                    owned = {p for p in (self._get_owned() or ()) if p}
                    if port in owned:
                        return
                    # ★ 探测期间该端口可能已被释放并加入忽略集（退出产测），此时不能再计数，
                    # 否则会在退出后把它拉回产测并重新占用串口
                    if port in self._ignore:
                        return
                    self._dut_ports.add(port)
                    self._fail_cd.pop(port, None)
                    self._busy_cd.pop(port, None)
                    self._busy_n.pop(port, None)
                    self._slow_cd.pop(port, None)
                    BLACKLIST.report_ok(port)
                    self.on_event("log", f"🔎 侦测到 DUT: {port}")
                    announce_now = True   # 标记需要立即 announce，锁外执行（避免死锁）
                else:
                    # ★ busy 不直接进黑名单：用短冷却快速重试；但连续 busy 太久
                    #   （≈12 次 × 0.5s ≈ 6s，说明端口被别的程序长期占用）就按真失败处理，
                    #   否则会每 0.5s 无限重试。
                    #   ★ 此处已持有 self._lock，不能再次加锁（Lock 不可重入 → 死锁）。
                    if info.get("busy"):
                        n_busy = self._busy_n.get(port, 0) + 1
                        if n_busy < 12:
                            self._busy_n[port] = n_busy
                            self._busy_cd[port] = time.time()
                            return
                        self._busy_n.pop(port, None)
                        self._busy_cd.pop(port, None)
                    # ★ 白名单端口（曾成功进过产测的真实设备）打不开时：既不进黑名单
                    #   （保护设备），也不要每 2s 刷一行 —— 改走 8s 慢冷却，只提示一次。
                    if not info.get("opened") and BLACKLIST.is_ok(port):
                        if port not in self._slow_cd:
                            self._slow_cd[port] = time.time()
                            self.on_event(
                                "log", f"⏳ 端口 {port} 暂时无法打开（可能被其他程序占用），"
                                       f"稍后自动重试")
                        else:
                            self._slow_cd[port] = time.time()
                        return
                    # 打不开（被占用/无权限）与能打开但无应答都计入：这类端口都不可能是可用 DUT
                    n = BLACKLIST.fail_count(port) + 1
                    reason = "无产测应答" if info.get("opened") else "无法打开（被占用或无权限）"
                    if BLACKLIST.report_fail(port):
                        self.on_event(
                            "log", f"⏭ 端口 {port} 连续 {n} 次{reason}，"
                                   f"已确认非产测设备，后续扫描自动跳过")
                    else:
                        self.on_event(
                            "log", f"⏳ 端口 {port} {reason}（{n}/{BLACKLIST.limit()}）")
                    self._fail_cd[port] = time.time()
            # ★ 锁外触发 announce：不能在 with self._lock 内部调 _maybe_announce，
            # 因为它自己也会 self._lock.acquire()，Python Lock 不可重入 → 死锁
            if announce_now:
                owned = {p for p in (self._get_owned() or ()) if p}
                self._maybe_announce(owned)
        finally:
            with self._lock:
                self._probing.discard(port)

    def _maybe_announce(self, owned):
        """DUT 数量变化时即时通知上层切换 UI。

        极简逻辑：
          total >= 2 → multi_required（有 2 台以上 DUT）
          total <= 1 → single（只剩 1 台）
        上层负责 race protection（pause detector + 短延迟 + MultiWindow 启动期防抖），
        侦测器本身只做"数清楚有几台然后喊一声"。
        """
        trigger_multi = False
        trigger_single = False
        with self._lock:
            total = len(owned | self._dut_ports)
            ports = sorted(owned | self._dut_ports)
            announced = self._announced

            if total >= 2 and announced != "multi":
                self._announced = "multi"
                trigger_multi = True
            elif total <= 1 and announced == "multi":
                self._announced = "single"
                trigger_single = True

        # ★ 锁外触发 event：on_event 可能间接回到侦测器逻辑，锁内调会死锁
        if trigger_multi:
            self.on_event("multi_required", ports)
        if trigger_single:
            self.on_event("single")

        # 单台 DUT 且未被本界面占用：通知上层自动连接（每端口只通知一次）
        if total == 1 and not owned:
            port = ports[0]
            with self._lock:
                if port == self._announced_single_port:
                    return
                self._announced_single_port = port
            self.on_event("dut_found", port)
        elif total == 0:
            with self._lock:
                self._announced_single_port = None


class MultiDutManager:
    """多通道模式下的 DUT 总管：自动扫描认领、热插拔、按槽位释放。"""

    PROBE_TIMEOUT = 1.5
    FAIL_COOLDOWN = 5.0
    LOOP_SECS = 0.15          # 从 0.4s 压到 0.15s，拔线后更快释放槽位并通知 UI
    BUSY_COOLDOWN = 0.5       # 端口暂时被占用时的短冷却
    IGNORE_TTL = 10.0         # 同 DutDetector：ignore 带 TTL，防永久忽略

    def __init__(self, max_slots, baud, enter_cmd_hex, exit_cmd_hex, on_event,
                 mac_cmd_hex="", ver_cmd_hex=""):
        self.max_slots = max(1, int(max_slots))
        self.baud = baud
        self.enter_cmd = bytes.fromhex(enter_cmd_hex)
        self.exit_cmd_hex = exit_cmd_hex
        self.mac_cmd = bytes.fromhex(mac_cmd_hex) if mac_cmd_hex else None
        self.ver_cmd = bytes.fromhex(ver_cmd_hex) if ver_cmd_hex else None
        self.on_event = on_event
        self.channels = [DutChannel(i, baud, exit_cmd_hex, enter_cmd_hex) for i in range(self.max_slots)]
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._fail_cd = {}       # 长冷却：真失败
        self._busy_cd = {}       # 短冷却：暂时被占用
        self._busy_n = {}        # 端口 -> 连续 busy 次数（超过阈值转真失败）
        self._ignore = {}        # 端口 -> 加入时间（带 TTL）：释放过的端口，TTL 内不再认领

    # ---------------- 生命周期 ----------------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self, close_all=True):
        """停止管理；返回 (仍连接的端口列表, 忽略端口列表) 供上层交接。

        ★ 只关串口不发 exit 命令 —— 设备保持产测态，MainWindow 重连后可直接用。
        对称于 MainWindow._enter_multi_mode 里只做 dut_srv.close() 的行为。
        """
        self._stop.set()
        remaining = []
        for ch in self.channels:
            if ch.connected:
                remaining.append(ch.port)
                if close_all:
                    try:
                        ch.srv.close()
                    except Exception:
                        pass
        ignored = list(self._ignore.keys())
        return remaining, ignored

    def active_channels(self):
        return [ch for ch in self.channels if ch.connected]

    def claim_slot(self, port):
        """把某个端口认领到任意空闲槽位（外部热插拔事件触发）。"""
        # ★ 不持锁做握手/开串口：_claim 内部是阻塞 I/O（最长 1.5s），
        #   持锁会让 tick/stop 全部卡住。
        if self._free_channel() is None:
            return False
        self._claim(port)
        return any(ch.port == port for ch in self.channels)

    def release_slot(self, slot, send_exit=True):
        ch = self.channel(slot)
        if ch is None:
            return False
        port = ch.port
        try:
            if send_exit:
                ch.srv.exit_factory(close_port=False)
            ch.srv.close()
        except Exception:
            pass
        ch.last_port = port
        ch.identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        with self._lock:
            # ★ ignore 带 TTL：只在 IGNORE_TTL 秒内有效，过期自动清除
            if port:
                self._ignore[port] = time.time()
            self._fail_cd.pop(port, None)
            self._busy_cd.pop(port, None)
            self._busy_n.pop(port, None)
        self.on_event("slot_released", slot)
        return True

    def channel(self, slot):
        for ch in self.channels:
            if ch.slot == slot:
                return ch
        return None

    def ignore_released(self, slot):
        """某槽位刚退出产测：把它用过的端口短暂加入忽略集，避免立刻被重新认领。"""
        ch = self.channel(slot)
        if ch is None:
            return False
        port = ch.last_port or ch.port
        if not port:
            return False
        with self._lock:
            self._ignore[port] = time.time()
            self._fail_cd.pop(port, None)
            self._busy_cd.pop(port, None)
            self._busy_n.pop(port, None)
        return True

    def _free_channel(self):
        for ch in self.channels:
            if not ch.connected:
                return ch
        return None

    # ---------------- 主循环 ----------------
    def _owned_ports(self):
        return {ch.port for ch in self.channels if ch.connected and ch.port}

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                # ★ 同侦测器：异常不得终止管理线程，否则多通道会永久不再认领新设备
                self.on_event("log", f"⚠ 多通道管理器异常（已自动继续）: {e}")
                time.sleep(0.5)
            time.sleep(self.LOOP_SECS)

    def _tick(self):
        current = _list_system_ports()
        BLACKLIST.sync_ports(current)
        blocked = set(BLACKLIST.blocked_ports())
        owned = self._owned_ports()
        now = time.time()

        # ① 掉线检测：端口从系统消失 -> 释放槽位（物理拔除，无需忽略登记）
        for ch in self.channels:
            if ch.connected and ch.port not in current:
                self.on_event("log", f"🔌 槽位{ch.slot + 1} 设备已拔除: {ch.port}")
                ch.srv.close()
                ch.last_port = ""
                ch.identity = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
                self.on_event("slot_released", ch.slot)

        with self._lock:
            # ★ ignore 带 TTL：过期自动清
            self._ignore = {p: t for p, t in self._ignore.items()
                            if p in current and (now - t) < self.IGNORE_TTL}
            self._fail_cd = {p: t for p, t in self._fail_cd.items() if p in current}
            self._busy_cd = {p: t for p, t in self._busy_cd.items()
                             if p in current and (now - t) < self.BUSY_COOLDOWN}
            self._busy_n = {p: n for p, n in self._busy_n.items() if p in current}
            ignored = set(self._ignore.keys())
            fail_cd = dict(self._fail_cd)
            busy = set(self._busy_cd.keys())

        # ② 认领新端口（跳过已知非产测端口）
        if self._free_channel() is not None:
            for port in sorted(current - owned - ignored - blocked - busy):
                if self._stop.is_set() or self._free_channel() is None:
                    break
                if now - fail_cd.get(port, 0) < self.FAIL_COOLDOWN:
                    continue
                with self._lock:
                    self._fail_cd[port] = now      # 先登记，避免下个循环重复探测
                self._claim(port)

    def _claim(self, port):
        info = {}
        if not handshake_port(port, self.baud, self.enter_cmd,
                              timeout=self.PROBE_TIMEOUT, stop_evt=self._stop, info=info,
                              exit_cmd=bytes.fromhex(self.exit_cmd_hex) if self.exit_cmd_hex else None,
                              mac_cmd=self.mac_cmd, ver_cmd=self.ver_cmd):
            # ★ 端口暂时被占用（busy）：清掉 _tick 预登记的长冷却（5s），改用短冷却（0.5s），
            #   否则 BUSY_COOLDOWN 形同虚设；连续 busy 太久则按真失败处理。
            if info.get("busy"):
                with self._lock:
                    self._fail_cd.pop(port, None)
                    n_busy = self._busy_n.get(port, 0) + 1
                    if n_busy < 12:
                        self._busy_n[port] = n_busy
                        self._busy_cd[port] = time.time()
                        return
                    self._busy_n.pop(port, None)
                    self._busy_cd.pop(port, None)
            # 打不开或无应答都计入黑名单，后续扫描直接跳过
            n = BLACKLIST.fail_count(port) + 1
            reason = "无产测应答" if info.get("opened") else "无法打开（被占用或无权限）"
            if BLACKLIST.report_fail(port):
                self.on_event("log", f"⏭ 端口 {port} 连续 {n} 次{reason}，"
                               f"已确认非产测设备，后续扫描自动跳过")
            else:
                self.on_event("log", f"⏳ 端口 {port} {reason}（{n}/{BLACKLIST.limit()}）")
            return
        BLACKLIST.report_ok(port)
        ch = self._free_channel()
        if ch is None or self._stop.is_set():
            return
        if ch.srv.attach(port):
            ch.last_port = port
            with self._lock:
                self._fail_cd.pop(port, None)
            self.on_event("log", f"✅ 槽位{ch.slot + 1} 认领设备: {port}")
            self.on_event("slot_claimed", ch.slot, port)
