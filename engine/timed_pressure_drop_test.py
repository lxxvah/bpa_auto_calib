"""单点定时压降测试：超压充气后采样记录指定时长的压力变化。"""
import math
import threading
import time
from array import array
from typing import Callable, List, Optional, Tuple

import numpy as np

from engine.deflation_test_engine import GearResult, PressureGear, TestReport, WAVEFORM_MAX_POINTS


CROSS_CONFIRM_SAMPLES = 3


class TimedPressureDropTestModule:
    """通过 BPA700 超压充气与压力采样，测量定时压降。"""

    def __init__(self, sdk):
        self.sdk = sdk
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._sample_event = threading.Event()
        self._inflated_event = threading.Event()
        self._start_event = threading.Event()
        self._done_event = threading.Event()
        self._lock = threading.Lock()

        self._run_t0 = 0.0
        self._gear_t0 = 0.0
        self._recording = False
        self._sample_t = array("d")
        self._sample_p = array("d")
        self._ui_batch: List[Tuple[float, float]] = []
        self._last_pressure: Optional[float] = None
        self._peak_pressure = 0.0
        self._last_t = 0.0
        self._phase = "idle"
        self._start_pressure = 0.0
        self._arm_pressure = 0.0
        self._inflate_pressure = 0.0
        self._duration = 0.0
        self._deadline = 0.0
        self._inflate_pressure_actual = 0.0
        self._inflate_time_actual = 0.0
        self._start_time = 0.0
        self._start_pressure_actual = 0.0
        self._end_time = 0.0
        self._end_pressure_actual = 0.0
        self._start_candidate = None
        self._start_below = 0
        self._last_status_t = 0.0

        self.on_pressure_batch: Optional[Callable] = None
        self.on_gear_start: Optional[Callable] = None
        self.on_gear_complete: Optional[Callable] = None
        self.on_test_complete: Optional[Callable] = None
        self.on_status: Optional[Callable] = None

    @property
    def running(self) -> bool:
        return self._running

    @property
    def is_busy(self) -> bool:
        return self._running or (
            self._thread is not None and self._thread.is_alive()
        )

    def _emit_status(self, message: str):
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                pass

    def start_test(
        self,
        start_pressure: float,
        duration: float,
        inflate_margin: float = 10.0,
        tolerance: float = 1.0,
    ) -> bool:
        if self.is_busy or not self.sdk.is_connected():
            return False
        start_pressure = float(start_pressure)
        duration = float(duration)
        inflate_margin = float(inflate_margin)
        if (
            not math.isfinite(start_pressure)
            or not math.isfinite(duration)
            or not math.isfinite(inflate_margin)
            or start_pressure <= 0
            or duration <= 0
            or inflate_margin < 0
            or start_pressure + inflate_margin > 400
        ):
            return False

        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(
            target=self._run_test,
            args=(start_pressure, duration, inflate_margin, float(tolerance)),
            daemon=True,
        )
        self._thread.start()
        return True

    def stop_test(self):
        if not self.is_busy:
            return False
        self._stop_event.set()
        self._sample_event.set()
        self._inflated_event.set()
        self._start_event.set()
        self._done_event.set()
        try:
            return self.sdk.stop_test()
        except Exception:
            return False

    @staticmethod
    def _interp_cross(candidate, threshold: float) -> float:
        previous_p, previous_t, current_p, current_t = candidate
        pressure_span = previous_p - current_p
        if pressure_span <= 0:
            return previous_t
        fraction = (previous_p - threshold) / pressure_span
        fraction = min(max(fraction, 0.0), 1.0)
        return previous_t + (current_t - previous_t) * fraction

    @staticmethod
    def _interp_at_time(
        previous_p: float,
        previous_t: float,
        current_p: float,
        current_t: float,
        target_t: float,
    ) -> float:
        time_span = current_t - previous_t
        if time_span <= 0:
            return current_p
        fraction = (target_t - previous_t) / time_span
        fraction = min(max(fraction, 0.0), 1.0)
        return previous_p + (current_p - previous_p) * fraction

    def _on_sample(self, pressure: float):
        current_p = float(pressure)
        current_t = time.perf_counter() - self._run_t0
        batch = None
        status = None

        with self._lock:
            previous_p = self._last_pressure
            previous_t = self._last_t
            self._last_pressure = current_p
            self._peak_pressure = max(self._peak_pressure, current_p)
            self._last_t = current_t
            self._sample_event.set()

            if self._recording:
                self._sample_t.append(current_t)
                self._sample_p.append(current_p)
                self._ui_batch.append((current_t, current_p))
                if len(self._ui_batch) >= 7:
                    batch = self._ui_batch
                    self._ui_batch = []

            if self._phase == "inflating":
                if current_p >= self._arm_pressure:
                    self._phase = "waiting_start"
                    self._inflate_pressure_actual = current_p
                    self._inflate_time_actual = current_t
                    self._start_candidate = None
                    self._start_below = 0
                    self._inflated_event.set()
                    status = (
                        f"达到充气布防压力 {current_p:.1f} mmHg，"
                        f"等待下降穿越 {self._start_pressure:.0f} mmHg"
                    )
                elif current_t - self._last_status_t >= 1.0:
                    self._last_status_t = current_t
                    status = (
                        f"超压充气中：当前 {current_p:.1f} / "
                        f"目标 {self._inflate_pressure:.0f} mmHg，"
                        f"已达峰值 {self._peak_pressure:.1f} mmHg"
                    )
            elif self._phase == "waiting_start":
                if previous_p is not None and current_p < self._start_pressure:
                    if self._start_candidate is None and previous_p >= self._start_pressure:
                        self._start_candidate = (
                            previous_p, previous_t, current_p, current_t
                        )
                    if self._start_candidate is not None:
                        self._start_below += 1
                        if self._start_below >= CROSS_CONFIRM_SAMPLES:
                            crossing_t = self._interp_cross(
                                self._start_candidate, self._start_pressure
                            )
                            self._start_time = crossing_t
                            self._start_pressure_actual = self._start_pressure
                            self._deadline = crossing_t + self._duration
                            self._phase = "timing"
                            self._last_status_t = crossing_t
                            self._start_event.set()
                            status = (
                                f"从 {self._start_pressure:.0f} mmHg 开始计时，"
                                f"时长 {self._duration:.0f}s"
                            )
                else:
                    self._start_candidate = None
                    self._start_below = 0
            elif self._phase == "timing":
                if current_t >= self._deadline:
                    self._end_time = self._deadline
                    self._end_pressure_actual = self._interp_at_time(
                        previous_p if previous_p is not None else current_p,
                        previous_t,
                        current_p,
                        current_t,
                        self._deadline,
                    )
                    self._phase = "done"
                    self._done_event.set()
                    status = (
                        f"计时结束：{self._duration:.0f}s 后压力 "
                        f"{self._end_pressure_actual:.2f} mmHg"
                    )
                elif current_t - self._last_status_t >= 1.0:
                    self._last_status_t = current_t
                    remaining = max(0.0, self._deadline - current_t)
                    status = (
                        f"定时压降：剩余 {remaining:.0f}s，"
                        f"当前压力 {current_p:.1f} mmHg"
                    )

        if batch and self.on_pressure_batch:
            try:
                self.on_pressure_batch(batch)
            except Exception:
                pass
        if status:
            self._emit_status(status)

    def _flush_pressure_batch(self):
        with self._lock:
            batch = self._ui_batch
            self._ui_batch = []
        if batch and self.on_pressure_batch:
            try:
                self.on_pressure_batch(batch)
            except Exception:
                pass

    def _wait_for_event(
        self, event, timeout: Optional[float], description: str
    ) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        while not event.is_set():
            if self._stop_event.is_set():
                raise InterruptedError("已手动停止")
            if not self._running:
                return False
            if deadline is None:
                event.wait(0.2)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                event.wait(min(0.2, remaining))
        if self._stop_event.is_set():
            raise InterruptedError("已手动停止")
        return event.is_set()

    def _wait_for_residual_pressure(self, arm_pressure: float, tolerance: float):
        with self._lock:
            current_p = self._last_pressure
        if current_p is None or current_p < arm_pressure:
            return

        self._emit_status(
            f"检测到残压 {current_p:.1f} mmHg，先排空后开始测试..."
        )
        if not self.sdk.open_fast_valve():
            raise RuntimeError("打开快阀排空残压失败")

        drain_deadline = time.monotonic() + 20.0
        while time.monotonic() < drain_deadline:
            if self._stop_event.is_set():
                raise InterruptedError("已手动停止")
            with self._lock:
                current_p = self._last_pressure
            if current_p is not None and current_p <= tolerance:
                break
            self._sample_event.wait(0.1)
            self._sample_event.clear()
        else:
            raise TimeoutError("残压排空超时")

        if not self.sdk.close_fast_valve():
            raise RuntimeError("关闭快阀失败")

    def _capture_result_waveform(self, result: GearResult):
        with self._lock:
            sample_t = np.asarray(self._sample_t, dtype=np.float64)
            sample_p = np.asarray(self._sample_p, dtype=np.float64)
        if len(sample_t) == 0:
            return None

        waveform = np.column_stack((sample_t - self._gear_t0, sample_p))
        if len(waveform) > WAVEFORM_MAX_POINTS:
            stride = int(math.ceil(len(waveform) / WAVEFORM_MAX_POINTS))
            waveform = waveform[::stride]
            last_t = sample_t[-1] - self._gear_t0
            if waveform[-1, 0] < last_t:
                waveform = np.vstack((waveform, (last_t, sample_p[-1])))

        result.waveform = waveform.astype(np.float32, copy=False)
        result.waveform_t0 = self._gear_t0
        return sample_p

    def _finish_report(self, report: TestReport, result: GearResult):
        pressures = self._capture_result_waveform(result)
        if pressures is not None:
            report.sample_count = len(pressures)
            report.pressure_min = float(pressures.min())
            report.pressure_max = float(pressures.max())
            report.initial_pressure = float(pressures[0])
            report.final_pressure = float(pressures[-1])
            report.pressures = result.waveform

        report.gears.append(result)
        report.total_duration = max(0.0, time.perf_counter() - self._run_t0)
        report.success = result.passed
        if not report.success:
            report.error_msg = result.note or "定时压降测试失败"

        if self.on_gear_complete:
            try:
                self.on_gear_complete(result)
            except Exception:
                pass
        if self.on_test_complete:
            try:
                self.on_test_complete(report)
            except Exception:
                pass

    def _run_test(
        self,
        start_pressure: float,
        duration: float,
        inflate_margin: float,
        tolerance: float,
    ):
        self._run_t0 = time.perf_counter()
        target_pressure = start_pressure + inflate_margin
        arm_pressure = target_pressure - 2.0
        report = TestReport(
            mode="timed",
            timed_start=start_pressure,
            timed_target=target_pressure,
            timed_duration=duration,
        )
        gear = PressureGear(f"定时 {start_pressure:.0f}", start_pressure, 0.0)
        result = GearResult(
            gear=gear,
            mode="timed",
            target_pressure=target_pressure,
            hold_time=duration,
        )
        sampling_started = False
        overpressure_started = False

        try:
            self._emit_status("准备定时压降测试...")
            if not self.sdk.close_fast_valve():
                raise RuntimeError("关闭快阀失败")
            if not self.sdk.start_sampling(self._on_sample):
                raise RuntimeError("启动压力采样失败")
            sampling_started = True
            if not self._wait_for_event(self._sample_event, 3.0, "首个压力样本"):
                raise TimeoutError("等待设备压力采样超时")

            self._wait_for_residual_pressure(arm_pressure, tolerance)
            with self._lock:
                current_p = self._last_pressure or 0.0
                self._gear_t0 = time.perf_counter() - self._run_t0
                self._sample_t = array("d")
                self._sample_p = array("d")
                self._ui_batch = []
                self._recording = True
                self._phase = "inflating"
                self._start_pressure = start_pressure
                self._arm_pressure = arm_pressure
                self._inflate_pressure = target_pressure
                self._duration = duration
                self._deadline = 0.0
                self._inflate_pressure_actual = 0.0
                self._inflate_time_actual = 0.0
                self._peak_pressure = current_p
                self._start_time = 0.0
                self._start_pressure_actual = 0.0
                self._end_time = 0.0
                self._end_pressure_actual = 0.0
                self._start_candidate = None
                self._start_below = 0
                self._last_status_t = 0.0
                self._last_pressure = current_p
                self._last_t = self._gear_t0
                self._inflated_event.clear()
                self._start_event.clear()
                self._done_event.clear()
                gear_t0 = self._gear_t0

            if self.on_gear_start:
                try:
                    self.on_gear_start(gear_t0)
                except Exception:
                    pass

            self._emit_status(
                f"超压充气至约 {target_pressure:.0f} mmHg，"
                f"自然下降穿越 {start_pressure:.0f} mmHg 后开始计时 {duration:.0f}s"
            )
            started = False
            for _ in range(20):
                if self._stop_event.is_set():
                    raise InterruptedError("已手动停止")
                if self.sdk.run_overpressure_test(
                    pressure=target_pressure,
                    threshold1=15.0,
                    threshold2=start_pressure,
                ):
                    started = True
                    overpressure_started = True
                    break
                time.sleep(0.1)
            if not started:
                raise RuntimeError("BPA700 超压充气指令下发失败")

            if not self._wait_for_event(
                self._inflated_event, None, "达到充气压力"
            ):
                raise InterruptedError("已手动停止")
            result.p_inflate_done = self._inflate_pressure_actual
            result.t_inflate_done = self._inflate_time_actual

            crossing_timeout = max(600.0, duration)
            if not self._wait_for_event(
                self._start_event, crossing_timeout, "向下穿越起始压力"
            ):
                raise TimeoutError(
                    f"压力未在 {crossing_timeout:.0f}s 内向下穿越 "
                    f"{start_pressure:.0f} mmHg"
                )
            if not self._wait_for_event(
                self._done_event, duration + 2.0, "定时测量完成"
            ):
                raise TimeoutError("定时测量超时")

            result.t_start = self._start_time
            result.t_end = self._end_time
            result.p_start_actual = self._start_pressure_actual
            result.p_end_actual = self._end_pressure_actual
            result.duration = duration
            result.hold_time = duration
            result.rate = abs(
                result.p_start_actual - result.p_end_actual
            ) / duration
            result.passed = True
            if result.p_end_actual <= tolerance:
                result.note = "计时结束时压力已降至归零范围"
            self._emit_status(
                f"定时压降完成：{duration:.0f}s 后压力 "
                f"{result.p_end_actual:.2f} mmHg，"
                f"压降 {result.p_start_actual - result.p_end_actual:.2f} mmHg"
            )
        except InterruptedError as exc:
            result.note = str(exc)
            self._emit_status("定时压降测试已停止")
        except Exception as exc:
            result.note = str(exc)
            self._emit_status(f"定时压降测试失败：{exc}")
        finally:
            with self._lock:
                self._phase = "idle"

            if overpressure_started:
                try:
                    stopped = self.sdk.stop_test()
                    self._emit_status(
                        "已发送 BPA700 停止命令"
                        if stopped else "⚠ BPA700 停止命令未确认，继续尝试快排"
                    )
                except Exception as exc:
                    self._emit_status(f"⚠ BPA700 停止命令异常: {exc}")

                valve_open = False
                for attempt in range(5):
                    try:
                        if self.sdk.open_fast_valve():
                            valve_open = True
                            break
                    except Exception as exc:
                        self._emit_status(f"⚠ 打开快排阀异常: {exc}")
                    time.sleep(0.2)

                if not valve_open:
                    self._emit_status("❌ BPA700 快排阀打开失败，请立即检查设备")
                elif sampling_started:
                    self._emit_status("快排阀已打开，等待压力降至安全范围...")
                    vent_deadline = time.monotonic() + 20.0
                    while time.monotonic() < vent_deadline:
                        self._sample_event.clear()
                        with self._lock:
                            current_pressure = self._last_pressure
                        if current_pressure is not None and current_pressure <= tolerance:
                            self._emit_status(
                                f"快排完成，当前压力 {current_pressure:.1f} mmHg"
                            )
                            break
                        self._sample_event.wait(0.1)
                    else:
                        with self._lock:
                            current_pressure = self._last_pressure
                        self._emit_status(
                            f"⚠ 快排后压力仍为 {current_pressure:.1f} mmHg，等待超时"
                        )

            with self._lock:
                self._recording = False
            self._flush_pressure_batch()

            if sampling_started:
                try:
                    self.sdk.stop_sampling()
                except Exception:
                    pass

            self._finish_report(report, result)
            self._running = False
