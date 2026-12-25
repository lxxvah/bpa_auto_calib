# device/bpa_service.py
import os, struct, platform, threading, queue, time
from ctypes import *
from enum import Enum

MAX_TRACE = 60000


class BPAStatus(Enum):
    Idle = 0
    Wait = 1
    Busy = 2
    Stable = 3
    Finish = 4


ConnectedCallback = CFUNCTYPE(None, c_bool)
StaticPressureCallback = CFUNCTYPE(None, c_int, c_double, c_int)
SamplingCallback = CFUNCTYPE(None, c_double)


class HWInformation(Structure):
    """BPA700 硬件/固件版本结构（用于报告中的仪器信息）。"""
    _fields_ = [
        ("FWMajorVersion", c_int),
        ("FWMinorVersion", c_int),
        ("FWBuildVersion", c_int),
        ("HWMajorVersion", c_int),
        ("HWMinorVersion", c_int),
    ]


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
    # ---- 泄压/归零参数（由 configure_timing 用 config 的 timing 段覆盖）----
    # 判定“回到 0 点”的阈值。原来的 5 mmHg 会让下一轮加压带着残压起步。
    zero_threshold = 1.0
    # 主动泄压最长等待（秒）。回到 0 点会立即返回，不做固定等待。
    deflate_timeout = 5.0
    # 是否打开快速泄气阀加速泄压（BPAValve.FastValve = 3）
    use_fast_valve = True
    deflate_valve = 3
    # 回到 0 点后是否重新归零，消除传感器零点漂移
    rebase_zero_each_test = True
    # 压力需持续低于阈值的时间，避免瞬时经过 0 点就误判
    zero_stable_secs = 0.3
    # 校准前归零：每次“打开使能”后判断一次压力的最大尝试次数
    zero_retries = 3
    # 打开使能后等待零点偏置生效的时间
    zero_settle_secs = 0.3
    # 单次判断压力的采样时长（取均值，避免单点噪声）
    zero_check_secs = 0.3

    def __init__(self, ui_q):
        self.ui_q = ui_q
        self._sdk = cdll.LoadLibrary(get_lib_path())
        self.is_connected = False
        self._sampling_q = queue.Queue()
        self._last_sample_ts = 0.0   # 最近一次采样回调时间，用于检测采样停摆
        self._stable_evt = threading.Event()
        self._finish_evt = threading.Event()
        self.current_pressure = 0.0
        self._sampling_active = False

        # ========== 压力波形采集（供校准报告绘图） ==========
        self._trace_lock = threading.Lock()
        self._trace = []
        self._trace_on = False

        self._gen = 0
        self._gen_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stable_gen = -1
        self._finish_gen = -1

        self._connected_cb = ConnectedCallback(self._on_connected)
        self._sampling_cb = SamplingCallback(self._on_sample)
        self._static_cb = StaticPressureCallback(self._on_static)

        self._init_done = False
        self._connect_cancel = threading.Event()

    # ------------------------------------------------------------------
    # SDK 能力封装：BPAEnableAirPort 只改本地阀门掩码，
    # BPAUpdateAirPort 才真正把掩码下发给硬件（BPA700.h 未收录）。
    # ------------------------------------------------------------------
    def configure_timing(self, timing):
        """用 config.json 的 timing 段覆盖泄压/归零参数。"""
        t = timing or {}
        try:
            self.zero_threshold = float(t.get("bpa_zero_mmhg", self.zero_threshold))
            self.deflate_timeout = float(t.get("bpa_deflate_timeout_secs", self.deflate_timeout))
            self.use_fast_valve = bool(t.get("bpa_fast_valve", self.use_fast_valve))
            self.deflate_valve = int(t.get("bpa_deflate_valve", self.deflate_valve))
            self.rebase_zero_each_test = bool(t.get("bpa_rebase_zero", self.rebase_zero_each_test))
            self.zero_stable_secs = float(t.get("bpa_zero_stable_secs", self.zero_stable_secs))
            self.zero_retries = int(t.get("bpa_zero_retries", self.zero_retries))
            self.zero_settle_secs = float(t.get("bpa_zero_settle_secs", self.zero_settle_secs))
            self.zero_check_secs = float(t.get("bpa_zero_check_secs", self.zero_check_secs))
        except Exception:
            pass

    def _sdk_call(self, name, *args):
        """安全调用 SDK 函数；函数不存在或调用异常时返回 None。"""
        fn = getattr(self._sdk, name, None)
        if fn is None:
            return None
        try:
            return fn(*args)
        except Exception:
            return None

    def _apply_valve(self, valve, on):
        """开关某个气阀并立即下发到硬件（不依赖下一次测试）。"""
        if self._sdk_call("BPAEnableAirPort", int(valve), bool(on)) is None:
            return False
        self._sdk_call("BPAUpdateAirPort")
        return True

    def ensure_zero(self, abort_evt=None, timeout=None):
        """主动泄压并确认压力真正回到 0 点。

        流程：停测试 → 开快速泄气阀 → 等压力 <= zero_threshold
        并持续 zero_stable_secs → 关快速泄气阀 → 常压下重新归零。

        返回 (是否回到 0 点, 最终压力)。
        """
        timeout = self.deflate_timeout if timeout is None else float(timeout)
        with self._state_lock:
            if not self.is_connected:
                return True, self.current_pressure

        self._sdk_call("BPAStopTest")
        if self.use_fast_valve:
            self._apply_valve(self.deflate_valve, True)

        deadline = time.time() + timeout
        pressure = self.current_pressure
        stable_since = None
        aborted_at = None
        while time.time() < deadline:
            # 采样停摆后压力值不会再更新，继续等只会空等满超时
            if self._last_sample_ts > 0 and (time.time() - self._last_sample_ts) > 2.0:
                self.ui_q.put(("progress",
                               f"❌ BPA700 实时采样已停摆"
                               f"（{time.time() - self._last_sample_ts:.1f}s 无新数据），"
                               f"当前显示的 {pressure:.1f} mmHg 是冻结值"))
                if self.use_fast_valve:
                    self._apply_valve(self.deflate_valve, False)
                return False, pressure
            pressure = self.current_pressure
            if pressure <= self.zero_threshold:
                if stable_since is None:
                    stable_since = time.time()
                elif time.time() - stable_since >= self.zero_stable_secs:
                    break
            else:
                stable_since = None

            # 中止时仍然要泄压（安全第一），但最多再等 1.5s，避免拖慢退出
            if abort_evt is not None and abort_evt.is_set():
                if aborted_at is None:
                    aborted_at = time.time()
                elif time.time() - aborted_at >= 1.5:
                    break
            time.sleep(0.05)

        if self.use_fast_valve:
            self._apply_valve(self.deflate_valve, False)

        ok = pressure <= self.zero_threshold
        if ok and self.rebase_zero_each_test:
            # 只在常压下归零，避免把残压错当成零点
            self._sdk_call("BPARebaseZero", True)
        return ok, pressure

    def sampling_alive(self, max_gap=2.0):
        """实时采样回调是否仍在刷新；长时间无新样本说明采样通道已停摆。"""
        if not self.is_connected or not self._sampling_active:
            return False
        if self._last_sample_ts <= 0:
            return False
        return (time.time() - self._last_sample_ts) <= float(max_gap)

    def sample_age(self):
        """距最近一次采样回调的秒数（从未收到样本时返回 inf）。"""
        if self._last_sample_ts <= 0:
            return float("inf")
        return time.time() - self._last_sample_ts

    def _stable_pressure(self, secs=None, abort_evt=None):
        """在 secs 秒内多次读取当前压力并取均值（不依赖采样队列）。"""
        secs = self.zero_check_secs if secs is None else float(secs)
        t0 = time.time()
        vals = []
        while time.time() - t0 < secs:
            if abort_evt is not None and abort_evt.is_set():
                break
            vals.append(self.current_pressure)
            time.sleep(0.05)
        if not vals:
            return self.current_pressure
        return sum(vals) / len(vals)

    def _wait_secs(self, secs, abort_evt=None):
        """等待指定秒数；期间收到中止信号则返回 False。"""
        t_end = time.time() + max(0.0, float(secs))
        while time.time() < t_end:
            if abort_evt is not None and abort_evt.is_set():
                return False
            time.sleep(0.05)
        return True

    def zero_before_calibration(self, abort_evt=None):
        """自动校准前的 BPA 归零流程：

        1) 常压下判断压力是否为 0，是则直接开始；
        2) 否则先物理泄压（避免把真实残压用软件零点“藏”起来）；
        3) 仍不为 0 时，每次「泄压 → 关使能 → 开使能 → 判断压力」，
           最多 zero_retries 次；
        4) 仍不为 0 返回 False，调用方必须中止校准。

        返回 (是否归零成功, 最终压力)。
        """
        t0 = time.time()
        # 采样停摆时压力读数冻结，任何"归零成功"判断都不可信，直接中止
        if self._last_sample_ts > 0 and not self.sampling_alive():
            self.ui_q.put(("progress",
                           f"❌ BPA700 实时采样已停摆（{self.sample_age():.1f}s 无新数据），"
                           f"无法确认常压零点；请断开并重新连接 BPA700（或断电重启）后再试"))
            return False, self.current_pressure
        p = self._stable_pressure(abort_evt=abort_evt)
        self.ui_q.put(("progress",
                       f"▶ BPA 预归零检查：当前 {p:.1f} mmHg（阈值 {self.zero_threshold:.1f}）"))
        if p <= self.zero_threshold:
            self.ui_q.put(("progress", "✅ 常压下压力已为 0，直接开始自动校准"))
            return True, p

        # 先物理泄压：只靠归零开关会把真实残压变成“假 0”
        ok, p = self.ensure_zero(abort_evt=abort_evt)
        if ok and p <= self.zero_threshold:
            self.ui_q.put(("progress", f"✅ 泄压后已回到 0 点（{p:.1f} mmHg）"))
            return True, p
        self.ui_q.put(("progress",
                       f"⚠ 泄压后仍有残压 {p:.1f} mmHg，开始归零使能重试"))

        for i in range(1, self.zero_retries + 1):
            if abort_evt is not None and abort_evt.is_set():
                return False, p

            # 每次重试都先物理泄压，避免把真实残压用软件零点“藏”起来
            ok, p = self.ensure_zero(abort_evt=abort_evt)
            if ok and p <= self.zero_threshold:
                self.ui_q.put(("progress",
                               f"✅ 第 {i} 次泄压后已回到 0 点（{p:.1f} mmHg）"))
                return True, p

            # 归零是使能开关：先关闭再打开，设备才会重新取零点
            self._sdk_call("BPARebaseZero", False)
            if not self._wait_secs(self.zero_settle_secs, abort_evt):
                return False, p
            ret = self._sdk_call("BPARebaseZero", True)
            if not self._wait_secs(self.zero_settle_secs, abort_evt):
                return False, p

            p = self._stable_pressure(abort_evt=abort_evt)
            flag = "" if ret is None else ("，返回值 " + ("成功" if ret else "失败"))
            self.ui_q.put(("progress",
                           f"  归零 {i}/{self.zero_retries}：泄压 → 关 → 开使能{flag} → "
                           f"{p:.1f} mmHg"))
            if p <= self.zero_threshold:
                self.ui_q.put(("progress",
                               f"✅ BPA 已归零（{p:.1f} mmHg，耗时 {time.time()-t0:.1f}s，"
                               f"归零 {i} 次）"))
                return True, p

        self.ui_q.put(("progress",
                       f"❌ BPA 归零失败：{self.zero_retries} 次后仍为 {p:.1f} mmHg，"
                       f"已中止校准。请手动将 BPA700 归零（前面板 Null 键）后重试，"
                       f"并检查气路/阀门是否泄净"))
        return False, p

    def connect(self):
        self._connect_cancel.clear()

        def task():
            try:
                if not self._init_done:
                    self.ui_q.put(("progress", "▶ 正在初始化 BPA700 SDK..."))
                    try:
                        self._sdk.BPAInit(self._connected_cb)
                        self._init_done = True
                        self.ui_q.put(("progress", "✅ SDK 初始化完成"))
                    except Exception as e:
                        self.ui_q.put(("bpa_status", "disconnected",
                                       f"BPAInit 失败: {e}"))
                        return
                    if self._connect_cancel.is_set():
                        try: self._sdk.BPAFree()
                        except Exception: pass
                        self._init_done = False
                        return

                self.ui_q.put(("progress", "▶ 正在连接 BPA700（自动端口，超时 5000ms）..."))
                self.ui_q.put(("bpa_status", "connecting", "连接中..."))
                if self._connect_cancel.is_set():
                    return
                if self._sdk.BPAConnect(c_uint(-1), c_uint(5000)):
                    if self._connect_cancel.is_set():
                        try: self._sdk.BPAFree()
                        except Exception: pass
                        self._init_done = False
                        with self._state_lock:
                            self.is_connected = False
                        return
                    with self._state_lock:
                        self.is_connected = True
                    try: self._sdk.BPASetPressureUnit(0)
                    except Exception: pass
                    try: self._sdk.BPARebaseZero(True)
                    except Exception: pass
                    time.sleep(0.2)
                    try:
                        self._sdk.BPAEnableAirPort(0, True)
                        # 立即下发阀门状态，连接后端口即为通气状态
                        self._sdk_call("BPAUpdateAirPort")
                    except Exception: pass
                    self.ui_q.put(("progress",
                                   "  └─ 压力单位 mmHg / 通气口 Port1 已开启 / 归零使能已打开"))
                    self.ui_q.put(("bpa_status", "connected", "已连接"))
                    try:
                        self._sdk.BPAStartSampling(self._sampling_cb)
                        self._last_sample_ts = time.time()
                        with self._state_lock:
                            self._sampling_active = True
                        self.ui_q.put(("progress", "✅ BPA700 实时采样已启动"))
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

    def reconnect(self, timeout=20.0):
        """断开后重新连接 BPA700 并重启实时采样（用于采样停摆恢复）。

        close/connect 都是同步 SDK 调用，设备无响应时可能长时间阻塞，
        因此在独立线程里执行并加超时保护，超时即放弃，不拖住测试线程。

        返回是否在 timeout 内恢复到「已连接 + 采样持续刷新」的状态。
        """
        timeout = max(5.0, float(timeout))
        self.ui_q.put(("progress", "↻ 正在重新连接 BPA700 并重启实时采样..."))
        done = threading.Event()
        result = {"ok": False}

        def task():
            try:
                try:
                    self.close()
                except Exception:
                    pass
                time.sleep(0.5)
                self.connect()
                deadline = time.time() + timeout - 1.0
                while time.time() < deadline:
                    with self._state_lock:
                        active = self._sampling_active
                    if self.is_connected and active and self.sampling_alive():
                        result["ok"] = True
                        return
                    time.sleep(0.2)
            except Exception as e:
                self.ui_q.put(("progress", f"❌ 重连异常: {e}"))
            finally:
                done.set()

        threading.Thread(target=task, daemon=True).start()
        if not done.wait(timeout):
            self.ui_q.put(("progress",
                           f"❌ BPA700 重连超时（{timeout:.0f}s 内 SDK 无响应），"
                           f"请断电重启 BPA700 后再连接"))
            return False
        return bool(result["ok"])

    def close(self):
        self._connect_cancel.set()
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
        self._last_sample_ts = time.time()
        self.current_pressure = data
        with self._state_lock:
            active = self._sampling_active
        if active:
            self._sampling_q.put(data)
        with self._trace_lock:
            if self._trace_on:
                self._trace.append((time.time(), data))
                if len(self._trace) > MAX_TRACE:
                    del self._trace[:len(self._trace) - MAX_TRACE]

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

        # 残压清零：上一次测试若没泄到 0 点，先主动泄到 0 点再开始，
        # 否则本轮稳压值会整体偏移（残压 + 零点漂移），验证点必然超差。
        if self.current_pressure > self.zero_threshold:
            ok_zero, residual = self.ensure_zero(abort_evt=abort_evt)
            if not ok_zero:
                self.ui_q.put(("progress",
                               f"⚠ 加压前泄压未回到 0 点（{residual:.1f} mmHg），仍尝试加压"))
        else:
            try: self._sdk.BPAStopTest()
            except Exception: pass
            time.sleep(0.1)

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

    def bleed_to(self, target, abort_evt=None, tolerance=1.0, timeout=120.0):
        """打开慢气阀放气，逼近目标压力后关阀（静态压测试的降压法使用）。

        先从高压侧用快阀点动粗放到目标附近，再用慢气阀精细逼近，避免长时间等待。
        返回 (是否到达, 最终压力)。
        """
        with self._state_lock:
            if not self.is_connected:
                return False, self.current_pressure
        fast_valve = 3   # BPAValve.FastValve
        slow_valve = 4   # BPAValve.SlowValve
        deadline = time.time() + float(timeout)
        pressure = self.current_pressure

        # 粗调：快阀点动脉冲，快速接近目标（保留 25 mmHg 余量给慢阀）
        while pressure > target + 25:
            if time.time() >= deadline:
                break
            if abort_evt is not None and abort_evt.is_set():
                break
            self._apply_valve(fast_valve, True)
            time.sleep(0.03 if pressure > 120 else 0.015)
            self._apply_valve(fast_valve, False)
            time.sleep(0.05)
            pressure = self.current_pressure

        # 精调：慢气阀连续放气到目标
        if pressure > target + tolerance:
            if not self._apply_valve(slow_valve, True):
                return False, pressure
            try:
                while time.time() < deadline:
                    pressure = self.current_pressure
                    if pressure <= target + tolerance:
                        break
                    if abort_evt is not None and abort_evt.is_set():
                        break
                    time.sleep(0.01)
            finally:
                self._apply_valve(slow_valve, False)
        return pressure <= target + tolerance, pressure

    def get_device_summary(self):
        """读取序列号/固件版本/采样率，供报告使用；失败项返回空串。"""
        summary = {"sn": "", "firmware": "", "sample_rate": ""}
        try:
            fn = getattr(self._sdk, "BPAGetSerialNumber", None)
            if fn is not None:
                fn.restype = c_char_p
                sn = fn()
                if sn:
                    summary["sn"] = sn.decode("utf-8", errors="ignore")
        except Exception:
            pass
        try:
            fn = getattr(self._sdk, "BPAGetHWInformation", None)
            if fn is not None:
                info = HWInformation()
                if fn(byref(info)):
                    summary["firmware"] = (
                        f"v{info.FWMajorVersion}.{info.FWMinorVersion}."
                        f"{info.FWBuildVersion}"
                    )
        except Exception:
            pass
        try:
            fn = getattr(self._sdk, "BPAGetSampleRate", None)
            if fn is not None:
                summary["sample_rate"] = int(fn())
        except Exception:
            pass
        return summary

    def start_trace(self):
        """开始记录压力波形（时间戳, 压力 mmHg）。"""
        with self._trace_lock:
            self._trace = []
            self._trace_on = True

    def stop_trace(self):
        """停止记录并返回本段波形。"""
        with self._trace_lock:
            self._trace_on = False
            return list(self._trace)

    def stop_pressure(self, abort_evt=None):
        """停止当前测试并主动泄压到 0 点。

        不再用「3s / <5 mmHg」的粗略判定：残压会让下一轮加压与验证超差。
        回到 0 点会立即返回，只有真泄不动时才等到 deflate_timeout。
        """
        try:
            self.ensure_zero(abort_evt=abort_evt)
        except Exception:
            try: self._sdk.BPAStopTest()
            except Exception: pass

        self._finish_evt.clear()
        # 极短等待，让 SDK 内部状态收敛
        time.sleep(0.05)

    def average_pressure(self, duration=5.0, abort_evt=None,
                         min_secs=None, stable_range=None, stable_window=0.5):
        """稳压后采集实际气压，返回均值/极差/样本数/采样耗时。

        只统计稳压窗口内的采样，加压过程中的历史采样会被丢弃。
        ★ 自适应提前结束：采满 min_secs 后，若最近 stable_window 秒内的极差
          <= stable_range（说明已真正稳定），立即返回，不再等满 duration。
        abort 时返回 None。
        """
        while True:
            try:
                self._sampling_q.get_nowait()
            except queue.Empty:
                break

        samples = []   # (时间戳, 压力)
        t0 = time.time()
        while True:
            now = time.time()
            elapsed = now - t0
            if elapsed >= duration:
                break
            if min_secs is not None and stable_range is not None and elapsed >= min_secs:
                recent = [v for t, v in samples if now - t >= stable_window]
                if len(recent) >= 10 and (max(recent) - min(recent)) <= stable_range:
                    break
            if abort_evt is not None and abort_evt.is_set():
                return None
            try:
                samples.append((time.time(), self._sampling_q.get(timeout=0.05)))
            except queue.Empty:
                continue

        if not samples:
            return None
        vals = [v for _, v in samples]
        return {
            "mean": sum(vals) / len(vals),
            "min": min(vals),
            "max": max(vals),
            "range": max(vals) - min(vals),
            "count": len(vals),
            "secs": time.time() - t0,
        }