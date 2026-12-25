"""静态压力逐档升压（独立模块，只给静态压力测试功能使用）。

直接调用 SDK 的静态压力 API：
    BPARunStaticPressure(档位压力, 量测时间, 回调, BPA充气=True)
每档返回一个稳定后的压力值，调用方只需拿这个值即可。
本模块不改动 BPAService 及其他功能的任何函数。

SDK 实测记录（BPA700x64.dll，SN WBA7002-250030，Port1 正常接袖带）：
  1. BPARunStaticPressure 每次 Finish 都会自动泄压到 0；
  2. 测试运行中不能再次下发（返回 False 并泄压），下一档必须等上一档结束；
  3. BPAStopTest 会立即泄压，无法用于档间保压；
  4. BPAPausePump 能暂停充气（26.8 mmHg 停住并保持），但再次调用不能恢复充气。
=> 档间保压无法实现，所以采用「每档结束泄压到 0 → 再进入下一档」的逐档升压流程。
   回调状态：Wait(1) → Busy(2) → Stable(3) → Finish(4)。
"""

import threading
import time
from ctypes import CFUNCTYPE, c_bool, c_double, c_int

STABLE = 3
StaticCallback = CFUNCTYPE(None, c_int, c_double, c_int)


class StaticStepSequencer:
    """按档位逐个调用 SDK 静态压 API 的执行器（默认 BPA 充气）。

    用法：
        seq = StaticStepSequencer(bpa)
        pressure = seq.run_step(60.0, 10)   # 档位压力 60 mmHg，稳压 10s
        # pressure 为稳定后压力值；失败或中止返回 None
    """

    # SDK 保持时间上限（秒）：SDK 参数为 c_int，且过长没有意义（读完即主动停测试）
    MAX_HOLD_SEC = 999
    POLL_SEC = 0.1           # 等待 Stable 的轮询间隔

    def __init__(self, bpa):
        self.bpa = bpa
        self._sdk = bpa._sdk
        self._stable_evt = threading.Event()
        self._cb = StaticCallback(self._on_static)

    def _on_static(self, status, wait_time, index):
        if status == STABLE:
            self._stable_evt.set()

    def _launch(self, pressure, hold_sec):
        """下发一次静态压测试；SDK 拒绝或异常返回 False。"""
        self._stable_evt.clear()
        try:
            return bool(self._sdk.BPARunStaticPressure(
                c_double(float(pressure)), c_int(int(hold_sec)),
                self._cb, c_bool(True)))
        except Exception:
            return False

    def _stop_test(self):
        try:
            self._sdk.BPAStopTest()
        except Exception:
            pass

    def run_step(self, pressure, hold_sec, abort_evt=None):
        """下发一档静态压测试，返回稳定后的压力值（float）；失败或中止返回 None。

        pressure：档位压力（mmHg）
        hold_sec：稳压时间（秒），直接作为 SDK 的保持时间
        abort_evt：中止信号，置位后立即停测试并返回 None

        下发失败不做内部重试：上一档残压导致的拒绝必须先泄压才能恢复，
        重试与泄压由调用方（引擎）统一负责。
        """
        if abort_evt is not None and abort_evt.is_set():
            return None

        hold = int(min(self.MAX_HOLD_SEC, max(1.0, float(hold_sec))))
        if not self._launch(pressure, hold):
            self._stop_test()
            return None

        deadline = time.monotonic() + max(15.0, hold + 40.0)
        while time.monotonic() < deadline:
            if abort_evt is not None and abort_evt.is_set():
                self._stop_test()
                return None
            if self._stable_evt.wait(self.POLL_SEC):
                return float(self.bpa.current_pressure)

        # 超时兜底：停掉测试避免设备一直憋着压力
        self._stop_test()
        return None
