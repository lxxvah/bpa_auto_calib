# device/dut_service.py
import serial
from serial.tools import list_ports
import threading, queue, time, os, json
from . import protocol as P
from .port_blacklist import BLACKLIST

CACHE_FILE = os.path.join(os.path.dirname(__file__), "..", "config", "dut_cache.json")
MAX_BUF = 4096
RELEASE_HOLD = 10.0   # 退出产测后该端口在这段时间内禁止被自动重新打开，防止遗留通知又把串口占回去
REOPEN_COOLDOWN = 1.5  # 写失败后重开端口的最小间隔，避免坏端口被反复开关


class DutService:
    def __init__(self, baud=115200, exit_cmd_hex="EF02071096CCFE", enter_cmd_hex="",
                 read_mac_cmd_hex="", read_mac_ver_cmd_hex=""):
        self.baud = baud
        self.exit_cmd_hex = exit_cmd_hex
        self.enter_cmd_hex = enter_cmd_hex
        self.read_mac_cmd_hex = read_mac_cmd_hex
        self.read_mac_ver_cmd_hex = read_mac_ver_cmd_hex
        self.ser = None
        self.port = ""
        self.last_exited_port = ""   # 主动退出产测的端口，供上层加入忽略集（防止立刻被重新探测/占用）
        self._rx_q = queue.Queue()
        self._stop_evt = threading.Event()
        self._buf = bytearray()
        self._is_watching = False
        self._rx_thread = None
        self._watch_thread = None
        self._write_lock = threading.Lock()
        self._identity_lock = threading.Lock()
        self._watch_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._exit_lock = threading.Lock()
        # ========== 串口句柄登记：所有打开过的句柄都记录，退出产测时全部强制关闭 ==========
        self._handle_lock = threading.Lock()
        self._handles = set()
        self._released = {}          # port -> 释放时间：此时间窗内禁止自动重开该端口
        self._last_reopen_ts = 0.0   # 上次因写失败重开端口的时间（节流）

        # ========== 状态总线 ==========
        self._state_listeners = []
        self._state_lock = threading.Lock()
        self._last_state = (False, "")

        # ========== 帧总线（广播给多个界面，避免某个界面独吞 _rx_q 导致其他界面读不到回帧）==========
        self._frame_listeners = []
        self._frame_lock = threading.Lock()

        self.cached_ports = []
        if os.path.exists(CACHE_FILE):
            try:
                with open(CACHE_FILE, "r") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and "ports" in data:
                        self.cached_ports = data["ports"]
                    elif isinstance(data, dict) and "port" in data:
                        self.cached_ports = [data["port"]]
            except Exception:
                pass

    # ==================== 状态总线 ====================
    def add_state_listener(self, cb):
        with self._state_lock:
            if cb not in self._state_listeners:
                self._state_listeners.append(cb)

    def remove_state_listener(self, cb):
        with self._state_lock:
            if cb in self._state_listeners:
                self._state_listeners.remove(cb)

    def _notify_state(self):
        state = (self.ser is not None, self.port if self.ser is not None else "")
        with self._state_lock:
            if state == self._last_state:
                return
            self._last_state = state
            listeners = list(self._state_listeners)
        for cb in listeners:
            try:
                cb(*state)
            except Exception:
                pass

    def add_frame_listener(self, cb):
        with self._frame_lock:
            if cb not in self._frame_listeners:
                self._frame_listeners.append(cb)

    def remove_frame_listener(self, cb):
        with self._frame_lock:
            if cb in self._frame_listeners:
                self._frame_listeners.remove(cb)

    def _notify_frame(self, fr):
        with self._frame_lock:
            listeners = list(self._frame_listeners)
        for cb in listeners:
            try:
                cb(fr)
            except Exception:
                pass

    @property
    def is_watching(self):
        with self._watch_lock:
            return self._is_watching

    def stop_watcher(self):
        with self._watch_lock:
            self._is_watching = False
        self._stop_evt.set()

    # ==================== 旧方法 ====================
    def _add_to_cache(self, port_name):
        if not port_name:
            return
        with self._cache_lock:
            if port_name in self.cached_ports:
                self.cached_ports.remove(port_name)
            self.cached_ports.insert(0, port_name)
            if len(self.cached_ports) > 3:
                self.cached_ports = self.cached_ports[:3]
            try:
                os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
                with open(CACHE_FILE, "w") as f:
                    json.dump({"ports": self.cached_ports}, f)
            except Exception:
                pass

    def _start_rx(self):
        self._stop_evt.clear()
        self._buf.clear()
        if self._rx_thread is None or not self._rx_thread.is_alive():
            self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
            self._rx_thread.start()

    # ==================== 句柄登记 / 强制释放 ====================
    def _track(self, ser):
        with self._handle_lock:
            self._handles.add(ser)

    def _untrack(self, ser):
        with self._handle_lock:
            self._handles.discard(ser)

    def _track_open(self, port, ser):
        """登记新句柄，并清除该端口的“禁止自动重开”标记（人工/正常连接时生效）。"""
        with self._handle_lock:
            self._handles.add(ser)
            self._released.pop(port, None)

    def force_release(self, mark_port=None):
        """强制关闭本服务打开过的所有串口句柄（含扫描线程在飞行中的句柄）。

        ★ 只依赖 self.ser 是不够的：退出产测瞬间，扫描/侦测线程可能另有一份句柄，
        或者 self.ser 刚被置空但物理句柄仍在后台关闭，都会表现为“退出后端口仍被占用”。
        这里统一登记、统一关闭，并在 mark_port 上打一个短暂的重开禁令。
        """
        with self._handle_lock:
            handles = list(self._handles)
            self._handles.clear()
            if mark_port:
                self._released[mark_port] = time.time()
        for h in handles:
            threading.Thread(target=self._safe_close, args=(h,), daemon=True).start()

    def is_released(self, port):
        """该端口是否处于“刚退出产测、暂禁止自动重开”的时间窗内。"""
        if not port:
            return False
        with self._handle_lock:
            t = self._released.get(port)
        return t is not None and (time.time() - t) < RELEASE_HOLD

    def clear_released(self, port=None):
        with self._handle_lock:
            if port is None:
                self._released.clear()
            else:
                self._released.pop(port, None)

    def close(self):
        """摘除串口并广播断开；物理关闭放到后台，避免阻塞调用线程。"""
        ser = self.ser
        port = self.port
        self.ser = None
        self.port = ""
        self.last_exited_port = ""
        self._stop_evt.set()
        if ser is not None:
            self._untrack(ser)
        self.force_release(mark_port=port)
        self._notify_state()

    @staticmethod
    def _safe_close(ser):
        """串口物理关闭可能被驱动/RX 线程 pending 读卡住，统一在后台线程执行。"""
        try:
            ser.close()
        except Exception:
            pass

    def clear_rx(self):
        while True:
            try: self._rx_q.get_nowait()
            except queue.Empty: break

    def _handshake(self, port, enter_cmd, timeout, on_log, info=None):
        if not self._is_watching:
            return None
        ser = None
        try:
            # 退出产测后立刻重连时，上一份句柄/驱动可能还没释放，重试一次比直接失败更稳
            for attempt in range(2):
                try:
                    ser = serial.Serial(port, self.baud, timeout=0.05)
                    break
                except Exception:
                    ser = None
                    if attempt == 0:
                        time.sleep(0.2)
            if ser is None:
                return None
            self._track(ser)
            if info is not None:
                info["opened"] = True

            def _wait_enter(wait_timeout):
                buf = bytearray()
                start_t = time.time()
                while time.time() - start_t < wait_timeout and self._is_watching:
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
                                return True
                    time.sleep(0.01)
                return False

            def _read_frame(func, ctrl, wait_timeout):
                buf = bytearray()
                t0 = time.time()
                while time.time() - t0 < wait_timeout and self._is_watching:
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

            ser.reset_input_buffer()
            ser.write(enter_cmd)
            ser.flush()
            if _wait_enter(timeout):
                return port

            # ★ 温和接管：enter 无应答，说明设备很可能已经在产测模式。
            #   先发 read_mac / read_mac_ver 来确认——已在产测的设备不再应答 enter，
            #   但仍能被读 MAC。这样反复插拔第二次、或多通道退出后，
            #   都不会因"先发退出命令 → 设备已退出 boot"导致彻底失联。
            #   这一轮只读，不打设备的产测状态。
            def _try_read_identity():
                if self.read_mac_cmd_hex:
                    try:
                        ser.reset_input_buffer()
                        ser.write(bytes.fromhex(self.read_mac_cmd_hex))
                        ser.flush()
                        m = P.parse_mac(_read_frame(0x07, 0x90, 0.5))
                        if m:
                            return True
                    except Exception:
                        pass
                if self.read_mac_ver_cmd_hex:
                    try:
                        ser.reset_input_buffer()
                        ser.write(bytes.fromhex(self.read_mac_ver_cmd_hex))
                        ser.flush()
                        mv = P.parse_mac_version(_read_frame(0x05, 0x72, 0.5))
                        if mv:
                            return True
                    except Exception:
                        pass
                return False

            if _try_read_identity():
                if info is not None:
                    info["answered"] = True
                    info["pre_entered"] = True
                return port

            # ★ 最后兜底：发退出命令，让设备离开当前状态后再重新进入产测。
            #   这一步会打断设备当前的产测状态，只有在读 MAC 也失败时才走。
            if self.exit_cmd_hex and self._is_watching:
                try:
                    ser.reset_input_buffer()
                    ser.write(bytes.fromhex(self.exit_cmd_hex))
                    ser.flush()
                    time.sleep(0.15)
                    ser.write(enter_cmd)
                    ser.flush()
                    if _wait_enter(min(timeout, 1.0)):
                        if info is not None:
                            info["reentered"] = True
                        return port
                except Exception:
                    pass
            return None
        except Exception:
            return None
        finally:
            if ser is not None:
                self._untrack(ser)
                try: ser.close()
                except Exception: pass

    def _scan_ports(self, ports_to_scan, enter_cmd, on_log,
                    overall_timeout=4.0, per_port_timeout=1.5):
        """并发握手扫描：所有端口同时发进产测命令，任一成功立即返回。

        - 自动跳过黑名单里的已知非产测端口（电脑自带设备等）
        - 只扫“当前系统真实存在”的端口：历史缓存端口若已拔除，不扫描也不计失败
        - 端口能打开但无应答、或打不开（被占用/无权限）-> 都记一次失败，连续多次加入黑名单
        """
        try:
            present = {p.device for p in list_ports.comports()}
            BLACKLIST.sync_ports(present)
        except Exception:
            present = set(ports_to_scan)

        todo, skipped = [], []
        for p in ports_to_scan:
            if present and p not in present:
                continue          # 已拔除的历史端口：不扫、不计数
            (skipped if BLACKLIST.is_blocked(p) else todo).append(p)
        if skipped:
            on_log(f"⏭ 跳过 {len(skipped)} 个已确认非产测端口: {skipped}")
        if not todo:
            return None
        on_log(f"🔎 并发扫描 {len(todo)} 个端口: {todo}")

        found = queue.Queue()
        hit = threading.Event()

        def worker(p):
            info = {}
            ok = self._handshake(p, enter_cmd, per_port_timeout, on_log, info=info)
            if ok:
                BLACKLIST.report_ok(p)
                if info.get("reentered"):
                    on_log(f"♻ 端口 {p} 原本已在产测模式，已退出后重新进入并接管")
                hit.set()
                found.put(p)
            # ★ 失败计数不受“别的端口是否已命中”影响：扫到真设备时，
            #   其他静默/打不开的端口也应正常累计，否则它们永远不会被确认/跳过
            elif self._is_watching:
                n = BLACKLIST.fail_count(p) + 1
                reason = "无产测应答" if info.get("opened") else "无法打开（被占用或无权限）"
                if BLACKLIST.report_fail(p):
                    on_log(f"⏭ 端口 {p} 连续 {n} 次{reason}，已确认非产测设备，后续扫描自动跳过")
                else:
                    on_log(f"⏳ 端口 {p} {reason}（{n}/{BLACKLIST.limit()}），"
                           f"连续 {BLACKLIST.limit()} 次后自动跳过")

        threads = [threading.Thread(target=worker, args=(p,), daemon=True) for p in todo]
        for t in threads:
            t.start()
        deadline = time.time() + overall_timeout
        while time.time() < deadline:
            try:
                return found.get(timeout=0.1)
            except queue.Empty:
                if all(not t.is_alive() for t in threads):
                    return None
        return None

    def _adopt_port(self, port, on_log, on_success):
        """接管已握手成功的端口（扫描线程专用）。

        ★ 关键：打开期间若被 stop_watcher()（退出产测/停止扫描）打断，
        必须立刻关闭句柄，否则退出后 Windows 侧端口仍处于占用状态。
        """
        if not self._is_watching:
            return False
        if self.is_released(port):
            on_log(f"⏭ 端口 {port} 刚退出产测，跳过自动接管")
            return False
        try:
            ser = serial.Serial(port, self.baud, timeout=0.05)
        except Exception as e:
            on_log(f"❌ 锁定后重新打开失败: {e}")
            return False
        if not self._is_watching:
            try: ser.close()
            except Exception: pass
            on_log("⏹ 打开期间扫描已停止，已释放端口")
            return False
        self.ser = ser
        self.port = port
        self._track_open(port, ser)
        if not self._is_watching:
            # 检查与赋值之间可能刚好被 stop_watcher 打断，再兜底一次
            self.ser = None
            self.port = ""
            self._stop_evt.set()
            self.force_release(mark_port=port)
            self._notify_state()
            on_log("⏹ 接管瞬间扫描已停止，已释放端口")
            return False
        self.last_exited_port = ""
        self._start_rx()
        self._add_to_cache(port)
        self._notify_state()
        on_success(port)
        return True

    def start_watcher(self, enter_cmd, on_success, on_log):
        with self._watch_lock:
            if self._is_watching:
                return False
            self._is_watching = True

        # 人工扫描视为“主动重连”：清掉退出产测的重开禁令，并强制关掉所有旧句柄
        self.clear_released()
        self._stop_evt.set()
        if self.ser:
            self.ser = None
            self.port = ""
        self.force_release()
        self._notify_state()

        def watch_loop():
            try:
                known_ports = {p.device for p in list_ports.comports()}
                on_log(f"📋 当前系统串口基线: {list(known_ports)}")

                # 只对“当前真实存在”的历史端口做秒连；已拔除的端口不去打开（否则会被误计入黑名单）
                cached_now = [p for p in self.cached_ports if p in known_ports]
                if cached_now:
                    on_log(f"🎯 检测到历史记录端口: {cached_now}，并发秒连...")
                    port = self._scan_ports(cached_now, enter_cmd, on_log,
                                            overall_timeout=2.5, per_port_timeout=1.2)
                    if port and self._is_watching:
                        on_log(f"✅ 历史端口 {port} 秒连成功！")
                        self._adopt_port(port, on_log, on_success)
                        return
                    if self._is_watching:
                        on_log("⚠️ 历史端口均无响应，转入全盘扫描...")

                on_log("🔍 开始全盘并发扫描...")
                all_ports = [p.device for p in list_ports.comports()]

                if all_ports:
                    success_port = self._scan_ports(all_ports, enter_cmd, on_log,
                                                    overall_timeout=4.0, per_port_timeout=1.5)
                    if success_port:
                        on_log(f"✅ 扫描成功，已锁定 {success_port}")
                        self._adopt_port(success_port, on_log, on_success)
                        return

                if self._is_watching:
                    on_log("🔌 进入极速热插拔监听模式，请插入血压计数据线...")
                while self._is_watching:
                    current_ports = {p.device for p in list_ports.comports()}
                    new_ports = list(current_ports - known_ports)
                    if new_ports:
                        success_port = self._scan_ports(new_ports, enter_cmd, on_log,
                                                        overall_timeout=2.5, per_port_timeout=1.2)
                        if success_port:
                            on_log(f"✅ 侦测并连接新设备: {success_port}")
                            self._adopt_port(success_port, on_log, on_success)
                            return
                    known_ports = current_ports
                    time.sleep(0.2)
            finally:
                with self._watch_lock:
                    self._is_watching = False
                on_log("⏹ 扫描线程已退出")

        self._watch_thread = threading.Thread(target=watch_loop, daemon=True)
        self._watch_thread.start()
        return True

    def attach(self, port, force=False):
        """接管一个已完成握手确认的端口（多通道管理器专用，不走扫描/监视流程）。"""
        if self.ser is not None:
            return False
        # 刚退出产测的端口：禁止被遗留的“发现设备”通知重新打开（人工连接可 force=True）
        if not force and self.is_released(port):
            return False
        try:
            ser = serial.Serial(port, self.baud, timeout=0.05)
        except Exception:
            return False
        self.ser = ser
        self.port = port
        self._track_open(port, ser)
        self.last_exited_port = ""
        self._start_rx()
        self._notify_state()
        return True

    def _rx_loop(self):
        # ★ 接收线程必须“永不退出、可自愈”：
        #   一旦它死了，写能发出去但永远收不到回帧，MAC/版本/标定全部超时，
        #   而调用方完全看不出原因。这里改为连续失败只降速、不退出。
        bad_reads = 0
        slow_poll_logged = False
        while not self._stop_evt.is_set():
            ser = self.ser
            if ser is None:
                time.sleep(0.02)
                continue
            try:
                data = ser.read(256)
                bad_reads = 0
                slow_poll_logged = False
            except Exception:
                if self._stop_evt.is_set() or self.ser is None:
                    continue
                bad_reads += 1
                if bad_reads >= 20:
                    # 不退出，降到慢速轮询继续尝试（句柄被重开后本线程会自动跟到新句柄）
                    if not slow_poll_logged:
                        slow_poll_logged = True
                        bad_reads = 0
                        time.sleep(0.5)
                    else:
                        bad_reads = 20
                        time.sleep(0.2)
                    continue
                time.sleep(0.05)
                continue
            if not data:
                continue
            try:
                self._buf.extend(data)
                if len(self._buf) > MAX_BUF:
                    del self._buf[:len(self._buf) - MAX_BUF]
                while True:
                    # ① 缓冲区不以 EF 开头 → 处理按键上报等 ASCII 文本消息
                    if self._buf and self._buf[0] != P.PKT_HEAD:
                        # a) FE 终止的文本帧（如 b"power on\xFE"）
                        tf, tused = P.try_extract_text_frame(self._buf)
                        if tf is not None:
                            del self._buf[:tused]
                            self._notify_frame(tf)
                            continue
                        # b) 无终止符文本消息（如 b"power on mcu test pressed..."）:
                        #    截取到下一个 EF/FE 边界，纯可打印即视为一条按键上报
                        j = 1
                        n = len(self._buf)
                        while j < n and self._buf[j] != P.PKT_HEAD \
                                and self._buf[j] != P.PKT_TAIL:
                            j += 1
                        run = bytes(self._buf[:j])
                        del self._buf[:j]
                        txt = P.text_frame_payload(run)
                        if txt is not None:
                            self._notify_frame({"text": txt, "func": None, "ctrl": None,
                                                "data": run, "raw": run})
                        else:
                            # c) 无法归类的字节整段上报，绝不静默吞掉
                            self._notify_frame({"raw_bytes": run, "func": None, "ctrl": None,
                                                "data": b"", "raw": run})
                        continue
                    # ② 常规 EF 二进制帧
                    fr, used = P.try_extract_frame(self._buf)
                    if not fr:
                        break
                    del self._buf[:used]
                    self._rx_q.put(fr)
                    self._notify_frame(fr)
            except Exception:
                # 解析异常不应拖死接收线程
                try:
                    self._buf.clear()
                except Exception:
                    pass
                time.sleep(0.02)

    def _ensure_rx(self):
        """接收线程若已不在运行（异常退出/被外部杀掉），这里把它重新拉起来。"""
        t = self._rx_thread
        if (t is None or not t.is_alive()) and self.ser is not None:
            self._start_rx()

    def _reopen_port(self):
        """句柄失效（写入失败）时重开端口，返回是否恢复成功。"""
        port = self.port
        if not port:
            return False
        # 扫描线程还在找端口（尚未占有句柄）时不要抢；已占有句柄则允许重开
        if self._is_watching and self.ser is None:
            return False
        now = time.time()
        if now - self._last_reopen_ts < REOPEN_COOLDOWN:
            return False
        self._last_reopen_ts = now
        old = self.ser
        self.ser = None
        if old is not None:
            self._untrack(old)
            threading.Thread(target=self._safe_close, args=(old,), daemon=True).start()
        ok = self.attach(port, force=True)
        if ok:
            self._ensure_rx()
        return ok

    def write(self, data):
        with self._write_lock:
            if not self.ser:
                return False
            try:
                self.ser.write(data)
                self.ser.flush()
                return True
            except Exception:
                return False

    def wait_frame(self, func, ctrl, timeout=1.5, abort_evt=None):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if abort_evt is not None and abort_evt.is_set():
                return None
            try:
                fr = self._rx_q.get(timeout=0.05)
            except queue.Empty:
                continue
            if fr["func"] == func and fr["ctrl"] == ctrl:
                return fr
        return None

    def flush_rx(self):
        """清空接收队列、解析缓冲与串口底层缓冲，避免读到上一轮请求的残留帧。"""
        self.clear_rx()
        try:
            self._buf.clear()
        except Exception:
            pass
        ser = self.ser
        if ser is not None:
            try:
                ser.reset_input_buffer()
            except Exception:
                pass

    def read_pressure(self, start_cmd_hex, func, ctrl, timeout=1.5,
                      abort_evt=None, retries=1, min_value=0.05):
        """发送启动/读压力命令并读取有效压力帧。

        收到 0 值或无效（哨兵）帧时丢弃并继续等待，超时后重发命令。
        返回 (value, skipped)；value 为 None 表示本次没拿到有效值，
        skipped 为 [(解析值, data hex), ...]，供日志诊断。
        """
        skipped = []
        try:
            cmd = bytes.fromhex(start_cmd_hex)
        except (ValueError, TypeError):
            return None, skipped

        self._ensure_rx()
        for _ in range(max(1, int(retries) + 1)):
            if abort_evt is not None and abort_evt.is_set():
                return None, skipped
            self.flush_rx()
            try:
                if not self.write(cmd):
                    # 句柄失效：重开端口后再发，别在死句柄上空等
                    if not self._reopen_port():
                        return None, skipped
                    self.flush_rx()
                    if not self.write(cmd):
                        return None, skipped
            except Exception:
                return None, skipped

            deadline = time.time() + timeout
            while time.time() < deadline:
                if abort_evt is not None and abort_evt.is_set():
                    return None, skipped
                fr = self.wait_frame(func, ctrl,
                                     max(0.01, deadline - time.time()), abort_evt)
                if fr is None:
                    break
                val = P.parse_read_pressure(fr)
                if val is not None and val > min_value:
                    return val, skipped
                skipped.append((val, fr.get("data", b"").hex(" ")))
        return None, skipped

    def send_cmd(self, cmd_hex, func, ctrl, timeout=1.5, abort_evt=None):
        """发命令并等回帧。写入失败说明句柄已失效：重开端口后再试一次，
        而不是在死句柄上白等满 timeout。
        """
        self._ensure_rx()
        try:
            cmd = bytes.fromhex(cmd_hex)
        except (ValueError, TypeError):
            return None

        self.clear_rx()
        if not self.write(cmd):
            if not self._reopen_port():
                return None
            self.clear_rx()
            if not self.write(cmd):
                return None
        return self.wait_frame(func, ctrl, timeout, abort_evt)

    def read_identity(self, mac_cmd, mac_func, mac_ctrl,
                      ver_cmd, ver_func, ver_ctrl, timeout=1.5):
        """读取 MAC/版本（全局加锁，多个界面同时触发时串行执行，避免抢帧）。

        容错：如果 MAC 读取失败（可能设备已悄悄退出产测模式），先发一轮
        exit_factory → enter_factory 重新进入产测，再重试一次。
        """
        ident = {"mac": "未知", "dut_ver": "未知", "dut_extra": ""}
        logs = []
        with self._identity_lock:
            if not self.ser:
                logs.append("串口未连接，跳过身份读取")
                return ident, logs

            # 第一轮：正常读
            mac_ok = False
            if mac_cmd:
                fr = self.send_cmd(mac_cmd, mac_func, mac_ctrl, timeout)
                info = P.parse_mac(fr) if fr else None
                if info and info.get("mac"):
                    ident["mac"] = info["mac"]
                    logs.append(f"MAC: {ident['mac']}")
                    mac_ok = True
                else:
                    logs.append("⚠ MAC 读取失败（无回帧或解析失败）")

            time.sleep(0.08)   # 给设备一点命令处理时间

            ver_ok = False
            if ver_cmd:
                fr = self.send_cmd(ver_cmd, ver_func, ver_ctrl, timeout)
                info = P.parse_mac_version(fr) if fr else None
                if info:
                    ident["dut_ver"] = info.get("ver_num", "未知")
                    ident["dut_extra"] = info.get("extra_str", "")
                    if info.get("mac") and ident["mac"] == "未知":
                        ident["mac"] = info["mac"]
                    logs.append(f"版本: {ident['dut_ver']} | 扩展: {ident['dut_extra']}")
                    ver_ok = True
                else:
                    logs.append("⚠ 版本读取失败（DUT 可能不支持读版本）")

            # 第二轮：如果 MAC 和版本都失败了 → 可能设备悄悄退出了产测
            if not mac_ok and not ver_ok and self.exit_cmd_hex:
                try:
                    enter_cmd = bytes.fromhex(self.enter_cmd_hex) if self.enter_cmd_hex else None
                    self.flush_rx()
                    # 写失败 = 句柄已失效，先重开端口；重开不了就没必要继续折腾
                    if not self.write(bytes.fromhex(self.exit_cmd_hex)):
                        if not self._reopen_port():
                            logs.append("⚠ 串口写入失败且无法重开端口，放弃重新进入产测")
                            return ident, logs
                        logs.append("♻ 串口句柄已失效，已重新打开端口")
                    time.sleep(0.12)
                    if not enter_cmd:
                        logs.append("⚠ 未配置进入产测命令，无法自动恢复")
                        return ident, logs
                    self.flush_rx()
                    if not self.write(enter_cmd):
                        logs.append("⚠ 进入产测命令写入失败，放弃重试")
                        return ident, logs
                    # 等应答：用累积判断，ACK 可能在 flush 窗口内就已到达
                    t0 = time.time()
                    entered = False
                    while time.time() - t0 < 1.2:
                        fr = self.wait_frame(0x07, 0x01, max(0.05, 1.2 - (time.time() - t0)))
                        if fr and P.parse_enter_factory(fr):
                            entered = True
                            logs.append("♻ 设备可能已退出产测，已重新进入，重试身份读取...")
                            break
                        if fr is None:
                            break
                    if not entered:
                        logs.append("⚠ 重新进入产测无应答（设备无响应或已不在可通信状态）")
                        return ident, logs
                    time.sleep(0.1)
                    # 再读一次
                    if mac_cmd:
                        fr = self.send_cmd(mac_cmd, mac_func, mac_ctrl, timeout)
                        info = P.parse_mac(fr) if fr else None
                        if info and info.get("mac"):
                            ident["mac"] = info["mac"]
                            logs.append(f"MAC(重连后): {ident['mac']}")
                    time.sleep(0.08)
                    if ver_cmd:
                        fr = self.send_cmd(ver_cmd, ver_func, ver_ctrl, timeout)
                        info = P.parse_mac_version(fr) if fr else None
                        if info:
                            ident["dut_ver"] = info.get("ver_num", "未知")
                            ident["dut_extra"] = info.get("extra_str", "")
                            if info.get("mac") and ident["mac"] == "未知":
                                ident["mac"] = info["mac"]
                            logs.append(f"版本(重连后): {ident['dut_ver']} | 扩展: {ident['dut_extra']}")
                except Exception as e:
                    logs.append(f"⚠ 重进产测重试身份时异常: {e}")

        return ident, logs

    def exit_factory(self, close_port=True):
        """退出产测：发退出帧 → 立即摘除串口并广播断开 → 后台关闭句柄。

        ★ Windows 下 ser.close() 可能等待 RX 线程的 pending 读，耗时不可控；
        这里把物理关闭全部放到后台线程，调用方（UI/校准线程）立即返回，
        界面不会因为“关端口慢”而卡住、按钮也能马上恢复。
        """
        if not self._exit_lock.acquire(blocking=False):
            # 另一个线程正在退出，避免并发重复关串口
            self._notify_state()
            return False
        try:
            # ★ 先停扫描/热插拔监听，否则 watcher 会在退出后把串口重新打开，且下次点“连接”无反应
            self.stop_watcher()
            ser = self.ser
            exit_port = self.port
            if ser is None:
                # 即使没有主句柄，也要把扫描线程残留的句柄全部关掉，并禁止该端口自动重开
                self.force_release(mark_port=exit_port)
                self._notify_state()
                return False
            try:
                ser.write(bytes.fromhex(self.exit_cmd_hex))
                ser.flush()
            except Exception:
                pass

            # 先从对象上摘掉：UI 侧状态立刻变为“已断开”，不等物理关闭
            self.ser = None
            self.port = ""
            self.last_exited_port = exit_port
            self._stop_evt.set()
            # ★ 关闭所有已登记句柄（含扫描/侦测线程占用的），并给该端口加短暂重开禁令，
            #   确保退出产测后没有任何线程能把它重新占回去
            self.force_release(mark_port=exit_port)
            self._notify_state()
            return True
        finally:
            self._exit_lock.release()