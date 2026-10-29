# device/bpa_service.py
import os, struct, platform, threading, queue, time
from ctypes import *
from enum import Enum


class BPAStatus(Enum):
    Idle = 0
    Wait = 1
    Busy = 2
    Stable = 3
    Finish = 4


ConnectedCallback = CFUNCTYPE(None, c_bool)
StaticPressureCallback = CFUNCTYPE(None, c_int, c_double, c_int)
SamplingCallback = CFUNCTYPE(None, c_double)


def get_lib_path():
    lib_base = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "sdk"))
    if platform.system() == "Windows":
        lib_name = "BPA700x86.dll" if struct.calcsize("P") == 4 else "BPA700x64.dll"
    elif platform.machine() == "aarch64":
        lib_name = "libbpa700rpix64.so"
    elif platform.machine() == "armv7l":
        lib_name = "libbpa700rpix86.so"
    elif platform.machine() == "x86_64":
        lib_name = "libbpa700x64.so"
    else:
        lib_name = "libbpa700x86.so"
    return os.path.join(lib_base, lib_name)


class BPAService:
    def __init__(self, ui_q):
        self.ui_q = ui_q
        self._sdk = cdll.LoadLibrary(get_lib_path())
        self.is_connected = False
        self._sampling_q = queue.Queue()
        self._stable_evt = threading.Event()
        self._finish_evt = threading.Event()
        self.current_pressure = 0.0
        self._sampling_active = False

        self._gen = 0
        self._gen_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stable_gen = -1
        self._finish_gen = -1

        self._connected_cb = ConnectedCallback(self._on_connected)
        self._sampling_cb = SamplingCallback(self._on_sample)
        self._static_cb = StaticPressureCallback(self._on_static)

        self._init_done = False

    def connect(self):
        def task():
            try:
                if not self._init_done:
                    try:
                        self._sdk.BPAInit(self._connected_cb)
                        self._init_done = True
                    except Exception as e:
                        self.ui_q.put(("bpa_status", "disconnected",
                                       f"BPAInit 失败: {e}"))
                        return

                self.ui_q.put(("bpa_status", "connecting", "连接中..."))
                if self._sdk.BPAConnect(c_uint(-1), c_uint(5000)):
                    with self._state_lock:
                        self.is_connected = True
                    try: self._sdk.BPASetPressureUnit(0)
                    except Exception: pass
                    try: self._sdk.BPARebaseZero(True)
                    except Exception: pass
                    time.sleep(0.2)
                    try: self._sdk.BPAEnableAirPort(0, True)
                    except Exception: pass
                    self.ui_q.put(("bpa_status", "connected", "已连接"))
                    try:
                        self._sdk.BPAStartSampling(self._sampling_cb)
                        with self._state_lock:
                            self._sampling_active = True
                    except Exception as e:
                        self.ui_q.put(("progress", f"启动采样异常: {e}"))
                else:
                    with self._state_lock:
                        self.is_connected = False
                    self.ui_q.put(("bpa_status", "disconnected", "连接失败"))
            except Exception as e:
                with self._state_lock:
                    self.is_connected = False
                self.ui_q.put(("bpa_status", "disconnected", f"连接异常: {e}"))
        threading.Thread(target=task, daemon=True).start()

    def close(self):
        with self._state_lock:
            self._sampling_active = False
        for fn in ("BPAStopSampling", "BPAStopTest", "BPAFree"):
            try: getattr(self._sdk, fn)()
            except Exception: pass
        with self._state_lock:
            self.is_connected = False
        self._init_done = False

    def _on_connected(self, connected):
        try:
            if connected:
                return
            with self._state_lock:
                self.is_connected = False
                self._sampling_active = False
            self.ui_q.put(("bpa_status", "disconnected", "BPA 已断开"))
            self.ui_q.put(("bpa_lost",))
        except Exception:
            pass

    def _on_sample(self, data):
        self.current_pressure = data
        with self._state_lock:
            active = self._sampling_active
        if active:
            self._sampling_q.put(data)

    def _on_static(self, status, wait_time, index):
        with self._gen_lock:
            g = self._gen
            if status == BPAStatus.Stable.value:
                self._stable_gen = g
            elif status == BPAStatus.Finish.value:
                self._finish_gen = g
        if status == BPAStatus.Stable.value:
            self._stable_evt.set()
        elif status == BPAStatus.Finish.value:
            self._finish_evt.set()

    def start_pressurize(self, target, max_hold_sec=100, abort_evt=None):
        with self._state_lock:
            if not self.is_connected:
                self.ui_q.put(("progress", "❌ BPA 未连接，无法加压"))
                return False

        try: self._sdk.BPAStopTest()
        except Exception: pass
        time.sleep(0.2)

        while not self._sampling_q.empty():
            try: self._sampling_q.get_nowait()
            except queue.Empty: break

        with self._gen_lock:
            self._gen += 1
            my_gen = self._gen
        self._stable_evt.clear()
        self._finish_evt.clear()

        try:
            ok = self._sdk.BPARunStaticPressure(
                c_double(target), c_int(int(max_hold_sec)),
                self._static_cb, c_bool(True))
        except Exception as e:
            self.ui_q.put(("progress", f"BPARunStaticPressure 异常: {e}"))
            return False
        if not ok:
            return False

        deadline = time.time() + max_hold_sec + 5
        while time.time() < deadline:
            if abort_evt is not None and abort_evt.is_set():
                try: self._sdk.BPAStopTest()
                except Exception: pass
                return False
            if self._stable_evt.wait(0.1):
                with self._gen_lock:
                    matched = (self._stable_gen == my_gen)
                if matched:
                    return True
                self._stable_evt.clear()

        try: self._sdk.BPAStopTest()
        except Exception: pass
        return False

    def stop_pressure(self, abort_evt=None):
        """强制复位并泄压；abort 时快速返回，不再等 3s 排空。"""
        try: self._sdk.BPAStopTest()
        except Exception: pass

        t0 = time.time()
        while time.time() - t0 < 3.0:
            # ★ 支持中止：用户点退出/中止时立刻返回，不让 UI 等 3s
            if abort_evt is not None and abort_evt.is_set():
                break
            with self._state_lock:
                connected = self.is_connected
            if not connected:
                break
            if self.current_pressure < 5.0:
                break
            time.sleep(0.05)

        self._finish_evt.clear()
        # 极短等待，让 SDK 内部状态收敛
        time.sleep(0.05)

    def average_pressure(self, duration=5.0, abort_evt=None):
        """稳压后采集 duration 秒的实际气压，返回均值/极差/样本数。

        只统计稳压窗口内的采样，加压过程中的历史采样会被丢弃。
        abort 时返回 None。
        """
        while True:
            try:
                self._sampling_q.get_nowait()
            except queue.Empty:
                break

        samples = []
        t0 = time.time()
        while time.time() - t0 < duration:
            if abort_evt is not None and abort_evt.is_set():
                return None
            try:
                samples.append(self._sampling_q.get(timeout=0.05))
            except queue.Empty:
                continue

        if not samples:
            return None
        return {
            "mean": sum(samples) / len(samples),
            "min": min(samples),
            "max": max(samples),
            "range": max(samples) - min(samples),
            "count": len(samples),
        }

    def get_wait_stable_time(self):
        try:
            self._sdk.BPAGetWaitStableTime.restype = c_int
            return int(self._sdk.BPAGetWaitStableTime())
        except Exception:
            return 0