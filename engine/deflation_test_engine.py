"""
放气速率测试引擎 v6 (BPA700 超压模式 + 采样级精确计时)
逐挡位独立测试：超压充气到「起始压力+余量」→ 自然放气 → 测穿越时刻 → 计算速率
"""
import time
import threading
from array import array
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Callable

import numpy as np

from device.bpa700_sdk import BPA700SDK


# 穿越确认所需的连续采样帧数（过滤压力毛刺）
CROSS_CONFIRM_SAMPLES = 3

# 报告/回看波形上限：120s × 200Hz = 24000 点，保留全部采样供游标精确取点；
# 更长测试按比例抽稀，单挡内存仍只有约 240KB
WAVEFORM_MAX_POINTS = 30_000
GLOBAL_CURVE_MAX_POINTS = 20_000


@dataclass(slots=True)
class PressureGear:
    label: str
    p_start: float
    p_end: float


@dataclass(slots=True)
class CursorReading:
    """波形游标读数，时间相对本挡波形起点。"""
    t1: float
    p1: float
    t2: float
    p2: float


@dataclass(slots=True)
class GearResult:
    gear: PressureGear
    mode: str = "rate"                 # rate | timed
    rate: float = 0.0
    duration: float = 0.0
    t_start: float = 0.0
    t_end: float = 0.0
    p_start_actual: float = 0.0
    p_end_actual: float = 0.0
    passed: bool = False
    note: str = ""
    # 停止充气那一刻（充气结束/开始计时）的压力与时刻，用于核查
    p_inflate_done: float = 0.0
    t_inflate_done: float = 0.0
    # 定时模式：充气目标压力和设定计时时长
    target_pressure: float = 0.0
    hold_time: float = 0.0
    # 本挡位波形 (相对本挡开始的时间, 压力)，降采样后的只读数组，供报告使用
    waveform: Optional[np.ndarray] = None
    waveform_t0: float = 0.0
    # 用户示波器游标读数（未拖动游标时保持 None）
    cursor: Optional[CursorReading] = None


@dataclass(slots=True)
class TestReport:
    timestamp: float = field(default_factory=time.time)
    mode: str = "rate"                 # rate | timed
    gears: List[GearResult] = field(default_factory=list)
    # 全流程降采样曲线（调试/回溯用），不再是 200Hz 全量数据
    pressures: Optional[np.ndarray] = None
    sample_count: int = 0
    pressure_min: float = 0.0
    pressure_max: float = 0.0
    total_duration: float = 0.0
    initial_pressure: float = 0.0
    final_pressure: float = 0.0
    success: bool = False
    error_msg: str = ""
    # 定时模式参数
    timed_start: float = 0.0
    timed_target: float = 0.0
    timed_duration: float = 0.0


DEFAULT_GEARS = [
    PressureGear("60→20", 60, 20),
    PressureGear("100→60", 100, 60),
    PressureGear("200→100", 200, 100),
    PressureGear("250→200", 250, 200),
    PressureGear("280→200", 280, 200),
    PressureGear("280→20", 280, 20),
]


class DeflationRateTestEngine:
    """
    逐挡位独立测试引擎（BPA700 原生超压测试 + 采样级精确计时）

    每个挡位:
      A. BPARunOverpressureTest 按目标压力、阈值2、阈值1执行原生超压流程
      B. 常通慢气阀让压力持续自然泄降
      C. ★ 采样回调里检测压力向下穿越:
           p_start → 插值记 t_start
           p_end   → 插值记 t_end (设备同时结束测试并快阀泄压)
         穿越需连续 CROSS_CONFIRM_SAMPLES 帧确认, 避免毛刺误判
      D. Δt = t_end - t_start, rate = ΔP/Δt
    """

    def __init__(self, sdk: BPA700SDK):
        self.sdk = sdk
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        # 全局采样：两列紧凑 double 数组，约 16 字节/帧；
        # 相对“列表套元组”每帧上百字节，可显著降低长时间测试内存
        self._sample_t = array("d")
        self._sample_p = array("d")
        self._t0 = 0.0
        self._last_p = 0.0
        self._last_t = 0.0

        # 当前挡位穿越检测状态 (回调线程安全访问)
        self._gear_phase = "idle"     # idle | inflating | waiting_start | waiting_end | done
        self._gear_p_start = 0.0
        self._gear_p_end = 0.0
        self._gear_arm_p = 0.0        # 达到该压力即开始计时
        self._gear_arm_p_actual = 0.0
        self._gear_arm_t_actual = 0.0
        self._gear_last_p = 0.0       # 上一帧压力
        self._gear_last_t = 0.0       # 上一帧时刻
        self._gear_t_start = None
        self._gear_t_end = None
        self._gear_p_start_actual = None
        self._gear_p_end_actual = None
        self._gear_start_cand = None  # 起点穿越候选 (prev_p, prev_t, cur_p, cur_t)
        self._gear_end_cand = None
        self._gear_start_below = 0    # 连续低于起点阈值的帧数
        self._gear_end_below = 0
        self._gear_armed_event = threading.Event()  # 压力达到目标值/开始计时信号
        self._gear_done_event = threading.Event()   # 穿越完成/计时结束信号

        # 回调
        self.on_pressure_update: Optional[Callable[[float, float], None]] = None
        self.on_pressure_batch: Optional[Callable[[List[Tuple[float, float]]], None]] = None
        self.on_gear_start: Optional[Callable[[float], None]] = None
        self.on_gear_complete: Optional[Callable[[GearResult], None]] = None
        self.on_test_complete: Optional[Callable[[TestReport], None]] = None
        self.on_status: Optional[Callable[[str], None]] = None

        # UI 批量推送缓存（约 30Hz，避免 200Hz 逐点刷新拖慢界面）
        self._ui_batch: List[Tuple[float, float]] = []
        self._ui_last_emit = 0.0

    @property
    def running(self) -> bool:
        return self._running

    @property
    def is_busy(self) -> bool:
        """测试进行中或线程仍在收尾"""
        return self._running or (self._thread is not None and self._thread.is_alive())

    def _emit_status(self, msg: str):
        if self.on_status:
            try:
                self.on_status(msg)
            except Exception:
                pass

    def start_test(
        self,
        gears: List[PressureGear],
        tolerance: float = 1.0,
        inflate_margin: float = 5.0,
        inflate_timeout_per_gear: float = 60.0,
        deflate_timeout_per_gear: float = 600.0,
    ) -> bool:
        if not gears:
            return False
        # 上一轮线程可能还在收尾（放气/指令重试），拒绝并发启动
        if self.is_busy:
            return False
        self._prepare_run(
            tolerance, inflate_margin, inflate_timeout_per_gear,
            deflate_timeout_per_gear,
        )
        self._thread = threading.Thread(
            target=self._run_test, args=(gears,), daemon=True
        )
        self._thread.start()
        return True

    def _prepare_run(
        self,
        tolerance: float,
        inflate_margin: float,
        inflate_timeout: float,
        deflate_timeout: float,
    ):
        self._running = True

        self._release_samples()
        # 上一轮的全局时钟必须归零：否则 gear_t0 会沿用上次结束时刻，
        # UI 波形横轴被减成负数，第二次测试看不到任何曲线
        self._last_p = 0.0
        self._last_t = 0.0
        self._tolerance = tolerance
        self._inflate_margin = max(0.0, float(inflate_margin))
        self._inflate_timeout = inflate_timeout
        self._deflate_timeout = deflate_timeout
        self._gear_phase = "idle"
        self._gear_start_cand = None
        self._gear_end_cand = None
        self._gear_start_below = 0
        self._gear_end_below = 0
        self._ui_batch = []
        self._ui_last_emit = 0.0

    def stop_test(self):
        """请求停止：只置标志唤醒等待，设备操作统一由引擎线程收尾。"""
        if not self._running:
            return
        self._running = False
        self._gear_armed_event.set()   # 唤醒充气等待
        self._gear_done_event.set()    # 唤醒穿越等待

    # ---------- 采样缓存 ----------
    def _release_samples(self):
        """释放上一轮原始采样缓冲（报告只保留降采样曲线）。"""
        self._sample_t = array("d")
        self._sample_p = array("d")

    def _decimate_samples(self, start: int, end: int,
                          max_points: int, t_offset: float = 0.0) -> Optional[np.ndarray]:
        """按步长抽取 [start, end) 区间，返回 float32 (N, 2) 数组。"""
        n = end - start
        if n <= 0:
            return None
        step = max(1, -(-n // max_points))
        count = (n + step - 1) // step
        include_last = (n - 1) % step != 0
        out = np.empty((count + int(include_last), 2), dtype=np.float32)
        j = 0
        for i in range(start, end, step):
            out[j, 0] = float(self._sample_t[i]) - t_offset
            out[j, 1] = self._sample_p[i]
            j += 1
        if include_last:
            out[j, 0] = float(self._sample_t[end - 1]) - t_offset
            out[j, 1] = self._sample_p[end - 1]
        return out

    def _finalize_report(self, report: TestReport):
        """把原始采样压缩成摘要和降采样曲线，避免长期持有全量数据。"""
        n = min(len(self._sample_t), len(self._sample_p))
        report.sample_count = n
        if n <= 0:
            return
        report.initial_pressure = float(self._sample_p[0])
        report.final_pressure = float(self._sample_p[n - 1])
        report.total_duration = float(self._sample_t[n - 1])
        report.pressure_min = min(self._sample_p)
        report.pressure_max = max(self._sample_p)
        report.pressures = self._decimate_samples(0, n, GLOBAL_CURVE_MAX_POINTS)

    def _begin_sampling(self):
        """启动放气速率测试的全局采样和穿越检测。"""
        self._t0 = time.perf_counter()

        def _global_sampling_cb(pressure: float):
            # 1. 记录 (UI 用)
            rel_t = time.perf_counter() - self._t0
            self._sample_t.append(rel_t)
            self._sample_p.append(pressure)
            self._last_p = pressure
            self._last_t = rel_t
            if self.on_pressure_update:
                try:
                    self.on_pressure_update(rel_t, pressure)
                except Exception:
                    pass

            # 1.1 批量推送 UI（约 30Hz）：界面绘制本身限频 30Hz，
            # 推得更快只会增加 Qt 队列与 numpy 转换开销，画面上看不出差别
            if self.on_pressure_batch:
                self._ui_batch.append((rel_t, pressure))
                now = time.perf_counter()
                if now - self._ui_last_emit >= 0.033:
                    batch = self._ui_batch
                    self._ui_batch = []
                    self._ui_last_emit = now
                    try:
                        self.on_pressure_batch(batch)
                    except Exception:
                        pass

            # 2. 穿越/计时检测 (回调线程, 采样级精度)
            self._check_crossing(pressure, rel_t)

        if not self.sdk.start_sampling(_global_sampling_cb):
            raise RuntimeError("启动采样失败")
        self._emit_status("采样启动 (200Hz)...")
        time.sleep(0.5)

    # ---------- 主循环 ----------
    def _run_test(self, gears: List[PressureGear]):
        report = TestReport(mode="rate")

        try:
            self._emit_status("准备测试...")
            if not self.sdk.close_fast_valve():
                report.error_msg = "关闭快阀失败，测试中止"
                self._emit_status(f"⚠ {report.error_msg}")
                return

            self._begin_sampling()

            for i, gear in enumerate(gears):
                if not self._running:
                    break
                self._emit_status(f"── 挡位 {i+1}/{len(gears)}: {gear.label} ──")
                result = self._run_single_gear(gear)
                report.gears.append(result)
                if self.on_gear_complete:
                    try:
                        self.on_gear_complete(result)
                    except Exception:
                        pass

            self.sdk.stop_sampling()

            executed = len(report.gears)
            passed = sum(1 for g in report.gears if g.passed)
            failed = [g.gear.label for g in report.gears if not g.passed]
            report.success = (
                executed == len(gears) and executed > 0 and not failed
            )
            if report.success:
                self._emit_status("全部挡位测试完成！")
            elif not report.gears:
                report.error_msg = (
                    "未执行任何挡位" if self._running else "测试已手动停止"
                )
                self._emit_status(f"测试结束: {report.error_msg}")
            elif not self._running:
                report.error_msg = (
                    f"测试已手动停止（完成 {passed}/{len(gears)} 个挡位）"
                )
                self._emit_status(f"⚠ {report.error_msg}")
            elif failed:
                head = ", ".join(failed[:3]) + ("..." if len(failed) > 3 else "")
                report.error_msg = f"{len(failed)} 个挡位失败: {head}"
                self._emit_status(f"测试结束: {report.error_msg}")
            else:
                report.error_msg = f"测试已中止（执行 {executed}/{len(gears)} 个挡位）"
                self._emit_status(f"⚠ {report.error_msg}")

        except Exception as e:
            import traceback
            report.success = False
            report.error_msg = f"{e}\n{traceback.format_exc()}"
            self._emit_status(f"测试失败: {e}")

        finally:
            self._running = False
            # 异常路径也要停采样，否则设备保持 200Hz 输出且回调继续写缓冲
            try:
                self.sdk.stop_sampling()
            except Exception:
                pass
            # 先压缩成报告用的轻量数据，再释放全量采样缓冲
            try:
                self._finalize_report(report)
            except Exception as e:
                if not report.error_msg:
                    report.error_msg = f"报告数据整理失败: {e}"
            finally:
                self._release_samples()
            # 把最后一批采样推给 UI
            if self.on_pressure_batch and self._ui_batch:
                batch = self._ui_batch
                self._ui_batch = []
                try:
                    self.on_pressure_batch(batch)
                except Exception:
                    pass
            if self.on_test_complete:
                try:
                    self.on_test_complete(report)
                except Exception:
                    pass

    # ---------- ★ 采样回调里的穿越检测 ★ ----------
    @staticmethod
    def _interp_cross(cand: Tuple[float, float, float, float],
                      threshold: float) -> float:
        """
        用穿越前后两帧做线性插值，返回压力恰好等于 threshold 的时刻。
        cand = (prev_p, prev_t, cur_p, cur_t)
        """
        prev_p, prev_t, cur_p, cur_t = cand
        span = prev_p - cur_p
        if span > 0:
            ratio = (prev_p - threshold) / span
            ratio = min(max(ratio, 0.0), 1.0)
            return prev_t + (cur_t - prev_t) * ratio
        return prev_t

    def _check_crossing(self, cur_p: float, cur_t: float):
        """
        每次 SDK 采样都会进这里。
        穿越判定：压力连续 CROSS_CONFIRM_SAMPLES 帧低于阈值才确认，
        再对「首次跌破」的前后两帧插值，得到精确穿越时刻。
        """
        with self._lock:
            phase = self._gear_phase
            prev_p, prev_t = self._gear_last_p, self._gear_last_t
            self._gear_last_p, self._gear_last_t = cur_p, cur_t

            if phase == "idle":
                return

            if phase == "inflating":
                # 压力到达目标压力 → 停止充气，开始监测向下穿越起始压力
                if cur_p >= self._gear_arm_p:
                    self._gear_phase = "waiting_start"
                    self._gear_arm_p_actual = cur_p
                    self._gear_arm_t_actual = cur_t
                    self._gear_start_cand = None
                    self._gear_start_below = 0
                    self._gear_armed_event.set()
                    self._emit_status(
                        f"  ● 到达目标 {cur_p:.1f} mmHg @ t={cur_t:.3f}s, 等待压力下降"
                    )
                return

            if phase == "waiting_start":
                if self._gear_t_start is None and cur_p < self._gear_p_start:
                    if self._gear_start_cand is None:
                        self._gear_start_cand = (prev_p, prev_t, cur_p, cur_t)
                    self._gear_start_below += 1
                    if self._gear_start_below >= CROSS_CONFIRM_SAMPLES:
                        t_cross = self._interp_cross(
                            self._gear_start_cand, self._gear_p_start
                        )
                        self._gear_t_start = t_cross
                        self._gear_p_start_actual = self._gear_p_start
                        self._gear_start_cand = None
                        self._gear_start_below = 0
                        self._gear_phase = "waiting_end"
                        self._emit_status(
                            f"  ★ 起点 {self._gear_p_start:.0f} mmHg "
                            f"@ t={t_cross:.3f}s"
                        )
                else:
                    self._gear_start_cand = None
                    self._gear_start_below = 0

            elif phase == "waiting_end" and self._gear_t_start is not None:
                if self._gear_t_end is None and cur_p < self._gear_p_end:
                    if self._gear_end_cand is None:
                        self._gear_end_cand = (prev_p, prev_t, cur_p, cur_t)
                    self._gear_end_below += 1
                    if self._gear_end_below >= CROSS_CONFIRM_SAMPLES:
                        t_cross = self._interp_cross(
                            self._gear_end_cand, self._gear_p_end
                        )
                        self._gear_t_end = t_cross
                        self._gear_p_end_actual = self._gear_p_end
                        self._gear_phase = "done"
                        self._gear_end_cand = None
                        self._gear_end_below = 0
                        self._emit_status(
                            f"  ★ 终点 {self._gear_p_end:.0f} mmHg @ t={t_cross:.3f}s"
                        )
                        # 唤醒 _run_single_gear 的等待
                        self._gear_done_event.set()
                else:
                    self._gear_end_cand = None
                    self._gear_end_below = 0

    # ---------- 单挡位 ----------
    def _run_single_gear(self, gear: PressureGear) -> GearResult:
        result = GearResult(gear=gear)
        if not self._running:
            result.note = "已手动停止"
            return result

        # 记录本挡位波形的起点（用于报告按挡位存档）
        gear_t0 = self._last_t
        sample_start = len(self._sample_t)

        def _capture_waveform():
            result.waveform_t0 = gear_t0
            end = min(len(self._sample_t), len(self._sample_p))
            result.waveform = self._decimate_samples(
                sample_start, end, WAVEFORM_MAX_POINTS, gear_t0
            )

        # 通知 UI：新挡位开始，波形横轴从 0 重新计时
        if self.on_gear_start:
            try:
                self.on_gear_start(gear_t0)
            except Exception:
                pass

        # ---- Phase A: 原生超压模式 ----
        # 目标压力=起始压力+余量，阈值2=起始压力，阈值1=结束压力；不控制被测慢阀。
        target = gear.p_start + self._inflate_margin
        arm_p = target - 2.0

        # 上一挡位排空超时可能残留高于本挡布防阈值的压力，
        # 那样第一帧采样就会被判成「已到目标」，计时点直接错位。先补一次排空。
        if self._last_p >= arm_p:
            self._emit_status(
                f"⚠ 残压 {self._last_p:.1f} mmHg ≥ 布防阈值 {arm_p:.0f} mmHg, 先排空..."
            )
            self._drain_to_zero()
            if self._last_p >= arm_p:
                result.passed = False
                result.note = "残压过高，无法充气到目标压力"
                self._emit_status(f"⚠ {gear.label} 残压过高，跳过")
                _capture_waveform()
                return result

        self._emit_status(
            f"充气到 {target:.0f} mmHg "
            f"(测 {gear.p_start:.0f}→{gear.p_end:.0f}) ..."
        )

        # 充气前就装好检测：压力到达目标附近后开始向下穿越检测
        with self._lock:
            # 必须在同一把锁内清事件再布防，避免采样回调在清事件前 set 后被丢掉
            self._gear_armed_event.clear()
            self._gear_done_event.clear()
            self._gear_p_start = gear.p_start
            self._gear_p_end = gear.p_end
            self._gear_arm_p = arm_p
            self._gear_arm_p_actual = 0.0
            self._gear_arm_t_actual = 0.0
            self._gear_last_p = self._last_p
            self._gear_last_t = self._last_t
            self._gear_t_start = None
            self._gear_t_end = None
            self._gear_p_start_actual = None
            self._gear_p_end_actual = None
            self._gear_start_cand = None
            self._gear_end_cand = None
            self._gear_start_below = 0
            self._gear_end_below = 0
            self._gear_phase = "inflating"

        # 原生回调不参与流程；布防、起止压力和 Δt 全部来自200Hz采样。

        # 充气前关快阀；被测慢阀不由软件控制
        if not self.sdk.close_fast_valve():
            with self._lock:
                self._gear_phase = "idle"
            result.note = "关闭快阀失败"
            self._emit_status(f"⚠ {gear.label} 关闭快阀失败")
            _capture_waveform()
            return result

        # 指令可能因设备还处于上一次测试收尾状态而返回失败，短重试而不是报错
        started = False
        for attempt in range(20):
            if not self._running:
                break
            started = self.sdk.run_overpressure_test(
                pressure=target,
                threshold1=gear.p_end,
                threshold2=gear.p_start,
            )
            if started:
                break
            time.sleep(0.1)

        if not self._running:
            with self._lock:
                self._gear_phase = "idle"
            result.note = "已手动停止"
            self._drain_to_zero()
            _capture_waveform()
            return result

        if not started:
            with self._lock:
                self._gear_phase = "idle"
            result.passed = False
            result.note = "原生超压指令下发失败"
            self._emit_status(f"⚠ {gear.label} 指令下发失败")
            self._drain_to_zero()
            _capture_waveform()
            return result

        # 等压力升到峰值附近（这一刻 = 充气结束 / 开始计时）
        # 轮询 running，停止请求不必等到充气超时才退出
        wait_deadline = time.time() + self._inflate_timeout
        while self._running and not self._gear_armed_event.is_set():
            remaining = wait_deadline - time.time()
            if remaining <= 0:
                break
            self._gear_armed_event.wait(min(0.2, remaining))

        if not self._running:
            with self._lock:
                self._gear_phase = "idle"
            result.note = "已手动停止"
            self._drain_to_zero()
            _capture_waveform()
            return result

        if not self._gear_armed_event.is_set():
            with self._lock:
                self._gear_phase = "idle"
            result.passed = False
            result.note = "充气超时"
            self._emit_status(f"⚠ 充气超时，跳过 {gear.label}")
            self._drain_to_zero()
            _capture_waveform()
            return result

        # ---- Phase B: 已开始计时, 等待压力穿过起始/结束压力 ----
        with self._lock:
            stop_p = self._gear_arm_p_actual
            stop_t = self._gear_arm_t_actual
        result.p_inflate_done = stop_p
        result.t_inflate_done = stop_t
        self._emit_status(
            f"达到目标 {stop_p:.1f} mmHg (t={stop_t:.3f}s), 等待压力自然下降..."
        )

        # 等待穿越完成（由采样回调 set 事件）；压力若一直不下降则尽早失败
        finished = False
        no_deflate = False
        wait_begin = time.time()
        while self._running:
            if self._gear_done_event.wait(0.2):
                finished = True
                break
            elapsed = time.time() - wait_begin
            if elapsed > 15.0 and (stop_p - self._last_p) < 1.0:
                no_deflate = True
                break
            if elapsed >= self._deflate_timeout:
                break

        # 取回结果
        with self._lock:
            t_start = self._gear_t_start
            t_end = self._gear_t_end
            p_start_a = self._gear_p_start_actual
            p_end_a = self._gear_p_end_actual
            self._gear_phase = "idle"  # 复位
            self._gear_start_cand = None
            self._gear_end_cand = None
            self._gear_start_below = 0
            self._gear_end_below = 0

        # ---- Phase C: 计算 ----
        result.p_start_actual = p_start_a if t_start is not None else gear.p_start
        result.p_end_actual = p_end_a if t_end is not None else gear.p_end

        if t_start is not None and t_end is not None and finished:
            result.t_start = t_start
            result.t_end = t_end
            dt = t_end - t_start
            dp = abs(p_start_a - p_end_a)
            if dt > 0 and dp > 0:
                result.duration = dt
                result.rate = dp / dt
                result.passed = True
                self._emit_status(
                    f"✅ {gear.label}: rate={result.rate:.2f} mmHg/s  "
                    f"Δt={dt:.3f}s  ΔP={dp:.0f}mmHg"
                )
            else:
                result.passed = False
                result.note = "Δt 或 ΔP 为 0"
        else:
            result.passed = False
            if not self._running:
                result.note = "已手动停止"
            elif no_deflate:
                result.note = "泄气异常，压力未下降"
            elif t_start is None:
                result.note = "压力未穿越起始压力 (充气不足?)"
            elif t_end is None:
                result.note = f"超时未穿越结束压力 {gear.p_end:.0f}"
            else:
                result.note = "未知错误"
            self._emit_status(f"⚠ {gear.label} 失败: {result.note}")

        # 正常完成由原生超压自动快泄；失败/手动停止必须主动停止并排残压
        try:
            self._drain_to_zero(stop_test=not result.passed)
            _capture_waveform()
        except Exception as e:
            self._emit_status(f"⚠ {gear.label} 归零/存档异常: {e}")
        return result

    # ---------- 快阀排空 ----------
    def _drain_to_zero(self, stop_test: bool = True):
        """正常路径等待原生超压自动快泄；手动/异常路径主动停止并排残压。"""
        if stop_test:
            # 即使压力已经接近零也要停止设备测试状态并打开快泄阀，
            # 避免设备测试状态或残压影响后续挡位。
            self._emit_status("停止测试，BPA700 自动泄气归零...")
            try:
                stopped = self.sdk.stop_test()
                vented = self.sdk.open_fast_valve()
                if not (stopped or vented):
                    self._emit_status("⚠ 停止测试/快泄指令均未成功")
            except Exception as e:
                self._emit_status(f"⚠ 主动停止失败: {e}")
        else:
            self._emit_status("等待原生超压自动快泄归零...")
        if self._last_p <= self._tolerance:
            return
        wait_start = time.time()
        while self._running and time.time() - wait_start < 20.0:
            if self._last_p <= self._tolerance:
                break
            time.sleep(0.05)
        if self._last_p <= self._tolerance:
            self._emit_status(f"已归零 ({self._last_p:.1f} mmHg)")
        else:
            self._emit_status(f"⚠ 归零超时 ({self._last_p:.1f} mmHg)")
