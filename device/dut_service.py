# device/dut_service.py
import serial
from serial.tools import list_ports
import threading, queue, time, os, json
from . import protocol as P

CACHE_FILE = os.path.join(os.path.dirname(__file__), "..", "config", "dut_cache.json")
MAX_BUF = 4096


class DutService:
    def __init__(self, baud=115200, exit_cmd_hex="EF02071096CCFE"):
        self.baud = baud
        self.exit_cmd_hex = exit_cmd_hex
        self.ser = None
        self.port = ""
        self._rx_q = queue.Queue()
        self._stop_evt = threading.Event()
        self._buf = bytearray()
        self._is_watching = False
        self._rx_thread = None
        self._watch_thread = None
        self._write_lock = threading.Lock()
        self._watch_lock = threading.Lock()
        self._cache_lock = threading.Lock()

        # ========== 状态总线 ==========
        self._state_listeners = []
        self._state_lock = threading.Lock()
        self._last_state = (False, "")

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

    def close(self):
        self._stop_evt.set()
        if self.ser:
            try: self.ser.close()
            except Exception: pass
            self.ser = None
            self.port = ""
        if self._watch_thread and self._watch_thread.is_alive():
            try: self._watch_thread.join(timeout=0.2)
            except Exception: pass
        if self._rx_thread and self._rx_thread.is_alive():
            try: self._rx_thread.join(timeout=0.2)
            except Exception: pass
        self._notify_state()

    def clear_rx(self):
        while True:
            try: self._rx_q.get_nowait()
            except queue.Empty: break

    def _handshake(self, port, enter_cmd, timeout, on_log):
        ser = None
        try:
            ser = serial.Serial(port, self.baud, timeout=0.05)
            ser.reset_input_buffer()
            ser.write(enter_cmd)
            ser.flush()
            buf = bytearray()
            start_t = time.time()
            while time.time() - start_t < timeout and self._is_watching:
                data = ser.read(256)
                if data:
                    buf.extend(data)
                    if len(buf) > MAX_BUF:
                        del buf[:len(buf) - MAX_BUF]
                    while True:
                        fr, used = P.try_extract_frame(buf)
                        if not fr: break
                        del buf[:used]
                        if P.parse_enter_factory(fr):
                            return port
                time.sleep(0.01)
            return None
        except Exception:
            return None
        finally:
            if ser is not None:
                try: ser.close()
                except Exception: pass

    def start_watcher(self, enter_cmd, on_success, on_log):
        with self._watch_lock:
            if self._is_watching:
                return False
            self._is_watching = True

        self._stop_evt.set()
        if self.ser:
            try: self.ser.close()
            except Exception: pass
            self.ser = None
            self.port = ""
            self._notify_state()

        def watch_loop():
            try:
                known_ports = {p.device for p in list_ports.comports()}
                on_log(f"📋 当前系统串口基线: {list(known_ports)}")

                def scan_ports(ports_to_scan, timeout_sec):
                    results = queue.Queue()
                    def worker(p):
                        res = self._handshake(p, enter_cmd, timeout_sec, on_log)
                        if res: results.put(res)
                    for p in ports_to_scan:
                        threading.Thread(target=worker, args=(p,), daemon=True).start()
                    try:
                        return results.get(timeout=timeout_sec + 2.0)
                    except queue.Empty:
                        return None

                if self.cached_ports:
                    on_log(f"🎯 检测到历史记录端口: {self.cached_ports}，尝试秒连...")
                    for port in self.cached_ports:
                        if not self._is_watching: return
                        on_log(f"👉 尝试连接缓存端口 {port} ...")
                        if self._handshake(port, enter_cmd, 1.5, on_log):
                            on_log(f"✅ 历史端口 {port} 秒连成功！")
                            try:
                                self.ser = serial.Serial(port, self.baud, timeout=0.05)
                                self.port = port
                                self._start_rx()
                                self._add_to_cache(port)
                                self._notify_state()
                                on_success(port)
                            except Exception as e:
                                on_log(f"❌ 锁定后重新打开失败: {e}")
                            return
                    on_log("⚠️ 历史端口均无响应，转入全盘扫描...")

                on_log("🔍 开始全盘并发扫描...")
                all_ports = [p.device for p in list_ports.comports()]
                for cp in self.cached_ports:
                    if cp not in all_ports:
                        all_ports.append(cp)

                if all_ports:
                    success_port = scan_ports(all_ports, timeout_sec=10.0)
                    if success_port and self._is_watching:
                        on_log(f"✅ 扫描成功，已锁定 {success_port}")
                        try:
                            self.ser = serial.Serial(success_port, self.baud, timeout=0.05)
                            self.port = success_port
                            self._start_rx()
                            self._add_to_cache(success_port)
                            self._notify_state()
                            on_success(success_port)
                        except Exception as e:
                            on_log(f"❌ 锁定后重新打开失败: {e}")
                        return

                if self._is_watching:
                    on_log("🔌 进入极速热插拔监听模式，请插入血压计数据线...")
                while self._is_watching:
                    current_ports = {p.device for p in list_ports.comports()}
                    new_ports = list(current_ports - known_ports)
                    if new_ports:
                        success_port = scan_ports(new_ports, timeout_sec=2.0)
                        if success_port and self._is_watching:
                            on_log(f"✅ 侦测并连接新设备: {success_port}")
                            try:
                                self.ser = serial.Serial(success_port, self.baud, timeout=0.05)
                                self.port = success_port
                                self._start_rx()
                                self._add_to_cache(success_port)
                                self._notify_state()
                                on_success(success_port)
                            except Exception as e:
                                on_log(f"❌ 锁定后重新打开失败: {e}")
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

    def _rx_loop(self):
        while not self._stop_evt.is_set() and self.ser:
            try:
                data = self.ser.read(256)
            except Exception:
                break
            if not data:
                continue
            self._buf.extend(data)
            if len(self._buf) > MAX_BUF:
                del self._buf[:len(self._buf) - MAX_BUF]
            while True:
                fr, used = P.try_extract_frame(self._buf)
                if not fr:
                    break
                del self._buf[:used]
                self._rx_q.put(fr)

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

    def send_cmd(self, cmd_hex, func, ctrl, timeout=1.5, abort_evt=None):
        self.clear_rx()
        try:
            self.write(bytes.fromhex(cmd_hex))
        except (ValueError, TypeError):
            return None
        return self.wait_frame(func, ctrl, timeout, abort_evt)

    def exit_factory(self, close_port=True):
        if not self.ser:
            # 串口已关，幂等广播一次
            self._notify_state()
            return False
        try:
            self.write(bytes.fromhex(self.exit_cmd_hex))
            time.sleep(0.1)
        except Exception:
            pass

        # ★ 无论 close_port 是什么，都必须关串口 + 广播断开
        self._stop_evt.set()
        if self.ser:
            try: self.ser.close()
            except Exception: pass
            self.ser = None
            self.port = ""
        self._notify_state()

        # close_port 只控制是否 join 线程
        if close_port:
            if self._watch_thread and self._watch_thread.is_alive():
                try: self._watch_thread.join(timeout=0.2)
                except Exception: pass
            if self._rx_thread and self._rx_thread.is_alive():
                try: self._rx_thread.join(timeout=0.2)
                except Exception: pass
        return True