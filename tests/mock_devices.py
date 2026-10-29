# tests/mock_devices.py
import time
import queue
import threading
from device import protocol as P


class FakeSDK:
    """模拟 BPA SDK：可控地触发 Stable/Finish，并持续上报采样压力。

    behavior:
      - "ok"           : 50ms 内升到目标压力并回调 Stable
      - "slow"         : 500ms 内逐步升压并回调 Stable（测 abort 穿透）
      - "never_stable" : 气压永远为 0，不回调 Stable（测超时）
    """

    def __init__(self, behavior="ok"):
        self.behavior = behavior
        self._static_cb = None       # StaticPressureCallback
        self._sample_cb = None       # SamplingCallback
        self.calls = []
        self._stop_evt = threading.Event()
        self._target_pressure = 0.0

    # ---------------- 基础桩 ----------------
    def BPAConnect(self, port, t): return True
    def BPASetPressureUnit(self, u): return True
    def BPARebaseZero(self, e): return True
    def BPAEnableAirPort(self, p, o): return True
    def BPAGetWaitStableTime(self): return 0
    def BPAFree(self): self._stop_evt.set()

    def BPAStartSampling(self, cb):
        self._sample_cb = cb
        return True

    def BPAStopSampling(self):
        self._sample_cb = None

    def BPAStopTest(self):
        """停止时模拟 SDK 回调 Finish，并把气压泄到 0。"""
        self._stop_evt.set()
        time.sleep(0.12)                    # 等上报线程退出，确保最后一个是泄压值
        if self._sample_cb:
            try: self._sample_cb(0.0)
            except Exception: pass
        if self._static_cb:
            try:
                self._static_cb(4, 0.0, 0)   # 4 = Finish
            except Exception:
                pass

    # ---------------- 核心加压 ----------------
    def BPARunStaticPressure(self, pressure, sec, cb, inflate):
        self.calls.append(("run", pressure.value, sec.value))
        self._static_cb = cb
        self._target_pressure = float(pressure.value)
        self._stop_evt.clear()

        if self.behavior == "never_stable":
            def report():
                while not self._stop_evt.is_set():
                    if self._sample_cb:
                        try: self._sample_cb(0.0)
                        except Exception: pass
                    time.sleep(0.1)
            threading.Thread(target=report, daemon=True).start()
            return True

        if self.behavior == "slow":
            def fire_slow():
                steps = 10
                for i in range(steps):
                    if self._stop_evt.is_set(): return
                    time.sleep(0.05)
                    if self._sample_cb:
                        try: self._sample_cb(self._target_pressure * (i + 1) / steps)
                        except Exception: pass
                if self._stop_evt.is_set(): return
                cb(3, 0.0, 0)                # 3 = Stable
                while not self._stop_evt.is_set():
                    if self._sample_cb:
                        try: self._sample_cb(self._target_pressure)
                        except Exception: pass
                    time.sleep(0.1)
            threading.Thread(target=fire_slow, daemon=True).start()
            return True

        # ok
        def fire_ok():
            time.sleep(0.05)
            if self._stop_evt.is_set(): return
            if self._sample_cb:
                try: self._sample_cb(self._target_pressure)
                except Exception: pass
            cb(3, 0.0, 0)                    # 3 = Stable
            while not self._stop_evt.is_set():
                if self._sample_cb:
                    try: self._sample_cb(self._target_pressure)
                    except Exception: pass
                time.sleep(0.1)
        threading.Thread(target=fire_ok, daemon=True).start()
        return True


class FakeDut:
    """模拟 DUT：异步回帧（20ms 延迟），可按目标压力回读。"""

    def __init__(self, reply_delta=0.0, timeout=False):
        self.reply_delta = reply_delta
        self.timeout = timeout
        self._rx_q = queue.Queue()
        self.ser = object()
        self.writes = []
        self._pending_target = None
        self._lock = threading.Lock()

    def clear_rx(self):
        while True:
            try:
                self._rx_q.get_nowait()
            except queue.Empty:
                break

    def write(self, data):
        self.writes.append(bytes(data))
        if self.timeout:
            return True

        # 0x66 = 校准命令，记录目标压力
        if len(data) >= 6 and data[2] == 0x07 and data[3] == 0x66:
            target = data[4] | (data[5] << 8)
            with self._lock:
                self._pending_target = target
            threading.Thread(target=self._async_reply, daemon=True).start()

        # 0x65 = 启动/读压力，异步回读当前目标
        elif len(data) >= 6 and data[2] == 0x07 and data[3] == 0x65:
            with self._lock:
                target = self._pending_target
            if target is not None:
                threading.Thread(
                    target=self._async_reply, args=(target,), daemon=True
                ).start()
        return True

    def _async_reply(self, target=None):
        time.sleep(0.02)
        if target is None:
            with self._lock:
                target = self._pending_target
        if target is None:
            return
        val = int(round(target + self.reply_delta))
        payload = bytes([0, 0, 0, 0, val & 0xFF, (val >> 8) & 0xFF])
        fr = {"func": 7, "ctrl": 0x65, "data": payload, "raw": b""}
        self._rx_q.put(fr)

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

    def exit_factory(self, close_port=True):
        self.ser = None
        return True