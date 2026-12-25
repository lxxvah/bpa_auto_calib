# engine/static_pressure_engine.py
"""静态压测试引擎（静压重复性）。

流程：每一档「SDK 静态压充气 → 稳定 → 产测模式读样机传感器 N 次 → 泄压回 0」，
逐档升压、按循环重复；统计按「循环次数 = 标准测量次数」计算，
每个循环取 N 次读数的均值参与极差与标准差。
"""

import threading
import time
from dataclasses import dataclass, field

from .staircase_pressure import StaticStepSequencer

# 极差法系数 d2（n = 测量次数），用于旧标准重复性 S = R / d2
D2_TABLE = {
    2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704,
    8: 2.847, 9: 2.970, 10: 3.078, 11: 3.173, 12: 3.258,
    13: 3.336, 14: 3.407, 15: 3.472, 16: 3.532, 17: 3.588,
    18: 3.640, 19: 3.689, 20: 3.735,
}

OLD_LIMIT = 5.0    # JJG 692-2010：重复性 S ≤ 5 mmHg
NEW_LIMIT = 2.0    # YY 9706.230-2023：标准差 s ≤ 2.0 mmHg
READS_PER_POINT = 3


def d2_value(n):
    """返回极差法系数，超出表范围返回 None。"""
    try:
        return D2_TABLE.get(int(n))
    except Exception:
        return None


@dataclass
class PointResult:
    """单个循环、单个压力档的读数记录。"""
    cycle: int
    target: float
    actual: float = None       # 读数期间 BPA 气压均值；无采样（被中止）时为 None
    reads: list = field(default_factory=list)
    note: str = ""

    @property
    def valid_reads(self):
        return [v for v in self.reads if v is not None]

    @property
    def mean(self):
        vals = self.valid_reads
        return sum(vals) / len(vals) if vals else None


class StaticPressureEngine:
    """静态压测试执行器（在后台线程运行，结果通过回调抛给界面）。"""

    READ_INTERVAL = 0.25      # 每次读数之间的间隔
    READ_TIMEOUT = 1.5        # 单次读数等待回帧时间
    ZERO_LIMIT = 2.0          # 判断“还有残压”的阈值（mmHg）
    ZERO_TIMEOUT_SEC = 10.0   # 普通泄压（快泄阀 + 归零）最长等待
    SELF_ZERO_LIMIT = 2       # 每次测试最多走几次 BPA 自归零（防止气路堵死时空等）
    STABLE_TOLERANCE_MMHG = 30.0  # 稳定压力与设定档位的最大允许偏差，超出即判定读数异常
    RECONNECT_LIMIT = 2       # 采样停摆时自动重连 BPA 的最大次数

    def __init__(self, bpa, dut, dut_cfg):
        self.bpa = bpa
        self.dut = dut
        self.cfg = dut_cfg or {}
        # 逐档充气：直接调用 SDK 静态压 API 的独立执行器
        self._stepper = StaticStepSequencer(bpa)

        self.on_log = None
        self.on_stage = None
        self.on_point = None
        self.on_summary = None
        self.on_finished = None

        self.results = []
        self.curves = []          # 每个循环的压力波形 + 传感器读数标记点
        self._curve_points = []   # 当前循环的读数标记点
        self._stalled = False
        self._fail_note = ""
        self._thread = None
        self._stop = threading.Event()
        self._self_zero_left = self.SELF_ZERO_LIMIT
        self.zero_threshold = None      # 泄气阈值（mmHg），None 表示沿用 BPA 服务默认值
        self.auto_reconnect = True      # 采样停摆时是否自动重连 BPA
        self._reconnect_left = self.RECONNECT_LIMIT

    # ==================== 状态 ====================
    @property
    def is_busy(self):
        return self._thread is not None and self._thread.is_alive()

    def stop(self):
        self._stop.set()

    def wait_stopped(self, timeout=6.0):
        """等待后台线程退出（供页面收尾时调用），返回是否已停止。"""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        return not self.is_busy

    # ==================== 启动 ====================
    def start(self, points, hold_sec, cycles, reads=READS_PER_POINT):
        if self.is_busy:
            return False
        points = sorted(float(p) for p in points)
        if not points:
            return False
        self._stop.clear()
        self.results = []
        self.curves = []
        self._stalled = False
        self._fail_note = ""
        self._curve_points = []
        self._self_zero_left = self.SELF_ZERO_LIMIT
        self._reconnect_left = self.RECONNECT_LIMIT
        # 泄气阈值可配置：直接改 BPA 服务的判 0 阈值，泄压/归零判断立即生效
        if self.zero_threshold is not None:
            try:
                self.bpa.zero_threshold = max(0.1, float(self.zero_threshold))
            except Exception:
                pass
        self._thread = threading.Thread(
            target=self._run,
            args=(points, float(hold_sec), max(1, int(cycles)), max(1, int(reads))),
            daemon=True,
        )
        self._thread.start()
        return True

    # ==================== 内部工具 ====================
    def _emit(self, name, *args):
        cb = getattr(self, name, None)
        if cb is None:
            return
        try:
            cb(*args)
        except Exception:
            pass

    # ==================== 主流程 ====================
    def _run(self, order, hold_sec, cycles, reads):
        self._emit(
            "on_log",
            f"开始测试：静压重复｜压力档 {', '.join(f'{p:.0f}' for p in order)} mmHg"
            f"｜稳压 {hold_sec:.0f}s｜循环 {cycles} 次｜每点读 {reads} 次",
        )
        ok_all = True
        try:
            # 开测前先做一次 BPA700 自动校准：常压下把压力归零，
            # 否则残压会让 SDK 拒绝下发，测出来的数也全部偏移
            if not self._auto_calibrate():
                ok_all = False
                return
            for cycle in range(1, cycles + 1):
                if self._stop.is_set():
                    ok_all = False
                    break
                self._emit("on_log", f"—— 第 {cycle}/{cycles} 循环 ——")
                self._curve_points = []
                try:
                    self.bpa.start_trace()
                except Exception:
                    pass
                try:
                    cycle_ok = self._cycle(order, hold_sec, cycle, reads)
                finally:
                    self._save_curve(cycle)
                if not cycle_ok:
                    ok_all = False
                    break
        except Exception as e:
            ok_all = False
            self._emit("on_log", f"测试异常: {e}")
        finally:
            self._safe_zero()
            self._emit("on_summary", [float(p) for p in order])
            self._emit("on_finished", bool(ok_all) and not self._stop.is_set())

    def _sampling_break(self):
        """检测 BPA700 实时采样是否停摆（压力读数冻结）。

        实测故障：SDK 采样回调停止后 current_pressure 会一直停在最后一个值
        （例如泄压途中的 1.3 mmHg），据此判定残压/归零会永久失败，
        必须尽快终止并提示重新连接设备。
        """
        checker = getattr(self.bpa, "sampling_alive", None)
        try:
            alive = checker() if callable(checker) else True
        except Exception:
            alive = True
        if alive:
            return False
        if not self._stalled:
            age_fn = getattr(self.bpa, "sample_age", None)
            try:
                age = age_fn() if callable(age_fn) else 0.0
            except Exception:
                age = 0.0
            tail = ("将尝试自动重连 BPA700"
                    if (self.auto_reconnect and self._reconnect_left > 0)
                    else "请断开并重新连接 BPA700（或断电重启）后再试")
            self._emit(
                "on_log",
                f"✗ BPA700 实时采样已停摆（{age:.1f}s 无新数据），压力读数已冻结；{tail}",
            )
        self._stalled = True
        self._fail_note = "BPA 采样停摆"
        return True

    def _recover_stall(self):
        """采样停摆后自动重连 BPA700（close → connect → 重启采样）。"""
        if not self.auto_reconnect or self._reconnect_left <= 0:
            return False
        reconnector = getattr(self.bpa, "reconnect", None)
        if not callable(reconnector):
            return False
        self._reconnect_left -= 1
        self._emit(
            "on_log",
            f"↻ 正在自动重连 BPA700 并重启实时采样"
            f"（剩余 {self._reconnect_left} 次机会）...",
        )
        try:
            ok = bool(reconnector())
        except Exception as e:
            ok = False
            self._emit("on_log", f"⚠ 自动重连异常: {e}")
        if not ok:
            self._emit(
                "on_log",
                "✗ 自动重连失败，请手动断开并重新连接 BPA700（或断电重启）后重新测试",
            )
            return False
        self._stalled = False
        self._fail_note = ""
        self._self_zero_left = self.SELF_ZERO_LIMIT
        self._emit("on_log", "✓ BPA700 重连成功，实时采样已恢复")
        # 重连时 BPA 服务会无条件重建零点，而此刻残压未知，
        # 必须先泄压并确认回到 0 点，否则后续读数会整体偏移
        self._emit("on_log", "  重连后先确认 0 点，再继续测试...")
        if not self._zero(allow_recover=False):
            self._emit(
                "on_log",
                "✗ 重连后无法确认 0 点，本次测试终止；请检查气路是否泄净后重新测试",
            )
            self._fail_note = "重连后归零失败"
            return False
        return True

    def _auto_calibrate(self):
        """开测前的 BPA700 自动校准：常压下泄压并重建零点。

        与自动化校准使用同一套流程（物理泄压 → 关闭/打开归零使能 → 复核压力），
        避免把真实残压用软件零点“藏”起来。
        """
        self._emit("on_stage", "BPA700 自动校准（常压归零）...")
        self._emit("on_log", "▶ 开始前执行 BPA700 自动校准：常压下压力归零...")
        if self._sampling_break() and not self._recover_stall():
            return False
        try:
            ok, pressure = self.bpa.zero_before_calibration(abort_evt=self._stop)
        except Exception as e:
            self._emit("on_log", f"✗ BPA700 自动校准异常: {e}")
            return False
        if self._stop.is_set():
            return False
        if not ok:
            self._emit(
                "on_log",
                f"✗ BPA700 自动校准失败（{pressure:.1f} mmHg），本次测试未开始；"
                f"请按面板 Null 键手动归零并检查气路后再试",
            )
            return False
        self._emit("on_log", f"✓ BPA700 自动校准完成，常压零点 {pressure:.3f} mmHg")
        return True

    def _cycle(self, order, hold_sec, cycle, reads):
        """一个循环：逐档充气并读数，每档结束泄压到 0 再进入下一档。"""
        for target in order:
            if self._stop.is_set():
                return False
            pressure = None
            for attempt in (1, 2):
                self._emit("on_stage", f"第 {cycle} 循环 · 充气至 {target:.0f} mmHg")
                pressure = self._press_point(cycle, target, hold_sec)
                if pressure is not None:
                    break
                if self._stop.is_set():
                    return False
                # 采样停摆：自动重连成功后重新下发本档，重连失败才终止
                if attempt == 1 and self._fail_note == "BPA 采样停摆" and self._recover_stall():
                    continue
                break
            if pressure is None:
                self._record_fail(cycle, target, self._fail_note or "静态压测试失败")
                self._fail_note = ""
                return False
            self._emit("on_log", f"  稳定压力 {pressure:.1f} mmHg（档位 {target:.0f} mmHg）")
            row = self._read_point(cycle, target, reads)
            if row is not None and row.note:
                return False
            # SDK 已在下发 Finish 时泄压，这里确认回到 0 点并重新归零；
            # 残压会让下一档被 SDK 直接拒绝，所以泄不干净就终止本轮测试
            if not self._zero():
                self._emit(
                    "on_log",
                    f"✗ 泄压未回到 0 点（{self.bpa.current_pressure:.1f} mmHg），"
                    f"残压会使后续压力档全部失败，本轮测试终止",
                )
                self._record_fail(cycle, target, "泄压未回到 0 点")
                return False
        return True

    def _press_point(self, cycle, target, hold_sec):
        """下发一档静态压测试；失败时先真正泄压到 0 再重试一次。

        实测：上一档残压 >0 时 SDK 会拒绝 BPARunStaticPressure（返回 False），
        只调 BPAStopTest 并不能清掉残压，必须重新走一遍泄压。
        """
        if self._sampling_break():
            return None
        for attempt in (1, 2):
            pressure = self._stepper.run_step(target, hold_sec, abort_evt=self._stop)
            if pressure is not None:
                if self._sampling_break():
                    return None
                # 稳定压力必须与档位相符，否则说明 BPA 读数异常（采样冻结/串压），
                # 继续读数会把错误基准写进报告
                if abs(pressure - target) > self.STABLE_TOLERANCE_MMHG:
                    self._emit(
                        "on_log",
                        f"✗ 稳定压力 {pressure:.1f} mmHg 与档位 {target:.0f} mmHg 相差 "
                        f"{abs(pressure - target):.0f} mmHg，BPA 读数异常，本档作废",
                    )
                    self._fail_note = "BPA 读数异常"
                    return None
                return pressure
            if self._stop.is_set() or attempt == 2:
                return None
            self._emit(
                "on_log",
                f"⚠ 第 {cycle} 循环充气至 {target:.0f} mmHg 失败，泄压后重试...",
            )
            self._zero()
            time.sleep(1.5)    # 给 SDK 复位留出窗口，避免紧接着下发又被拒
        return None

    # ==================== 波形记录 ====================
    def _save_curve(self, cycle):

        """结束本循环波形记录，把时间戳换算成相对秒并存档。"""
        samples = []
        stopper = getattr(self.bpa, "stop_trace", None)
        try:
            raw = stopper() if callable(stopper) else []
        except Exception:
            raw = []
        raw = list(raw or [])
        if raw:
            t0 = raw[0][0]
            samples = [(round(float(t) - t0, 3), round(float(p), 2)) for t, p in raw]
            # 抽稀到约 3000 点：报告出图用不到更高密度，避免长时间测试占内存
            if len(samples) > 3000:
                samples = samples[::len(samples) // 3000]
            points = []
            for item in self._curve_points:
                reads = [
                    (round(float(t) - t0, 3), None if v is None else round(float(v), 1))
                    for t, v in item["reads"]
                ]
                points.append({
                    "target": item["target"],
                    "actual": item["actual"],
                    "reads": reads,
                })
        else:
            points = []
        self.curves.append({
            "cycle": int(cycle),
            "samples": samples,
            "points": points,
        })
        self._curve_points = []

    # ==================== 单步动作 ====================
    def _read_point(self, cycle, target, reads):
        """在当前稳压状态下连续读取样机传感器，记录本次读数行。"""
        if self._sampling_break():
            row = PointResult(
                cycle=cycle, target=float(target), actual=None,
                reads=[None] * reads, note="BPA 采样停摆",
            )
            self.results.append(row)
            self._emit("on_point", row)
            return row
        self._emit("on_stage", f"读取样机传感器 · {target:.0f} mmHg")
        func = int(self.cfg.get("read_func", 7))
        ctrl = int(self.cfg.get("read_ctrl", 0x65))
        start_cmd = self.cfg.get("start_cmd", "")

        values = []
        pressures = []
        marks = []      # (时间戳, 读数) —— 报告曲线上的传感器读数标记点
        for i in range(reads):
            if self._stop.is_set():
                break
            pressures.append(float(self.bpa.current_pressure))
            try:
                value, _skipped = self.dut.read_pressure(
                    start_cmd, func, ctrl,
                    timeout=self.READ_TIMEOUT,
                    abort_evt=self._stop,
                    retries=1,
                )
            except Exception as e:
                self._emit("on_log", f"  第 {i + 1} 次读数异常: {e}")
                value = None
            marks.append((time.time(), None if value is None else float(value)))
            if value is None:
                values.append(None)
                self._emit("on_log", f"  第 {i + 1} 次读数：无有效回帧")
            else:
                values.append(float(value))
                self._emit("on_log", f"  第 {i + 1} 次读数：{value:.1f} mmHg")
            if i + 1 < reads:
                time.sleep(self.READ_INTERVAL)

        actual = sum(pressures) / len(pressures) if pressures else None
        note = "" if any(v is not None for v in values) else "读数失败"
        self._curve_points.append({
            "target": float(target), "actual": actual, "reads": marks,
        })
        row = PointResult(
            cycle=cycle, target=float(target), actual=actual,
            reads=values, note=note,
        )
        self.results.append(row)
        self._emit("on_point", row)
        return row

    def _record_fail(self, cycle, target, note):
        row = PointResult(
            cycle=cycle, target=float(target),
            actual=float(self.bpa.current_pressure), reads=[], note=note,
        )
        self.results.append(row)
        self._emit("on_point", row)
        self._emit("on_log", f"✗ 第 {cycle} 循环 {target:.0f} mmHg：{note}")

    def _zero(self, allow_recover=True):
        """泄压到 0 点：普通泄压不干净时，走自动化校准同款「BPA 自泄压 + 自归零」。

        allow_recover=False 用于重连后的归零确认，避免与自动重连互相递归。
        """
        for _ in range(2):      # 采样停摆重连成功后，允许再确认一次残压
            if self._sampling_break():
                if not (allow_recover and self._recover_stall()):
                    return False
            self._emit("on_stage", "泄压回 0 ...")
            try:
                ok, residual = self.bpa.ensure_zero(
                    abort_evt=self._stop, timeout=self.ZERO_TIMEOUT_SEC)
            except Exception as e:
                self._emit("on_log", f"⚠ 泄压异常: {e}")
                ok, residual = False, float(self.bpa.current_pressure)
            if ok:
                return True
            # 采样停摆时压力值不再更新，先尝试自动重连，再重新确认残压
            if self._sampling_break():
                self._emit("on_log", "⚠ 泄压期间采样停摆，残压无法确认")
                if not (allow_recover and self._recover_stall()):
                    return False
                continue
            break

        if self._self_zero_left <= 0:
            self._emit(
                "on_log",
                f"⚠ 本次测试已多次自动归零失败，不再重试（残压 {residual:.1f} mmHg）",
            )
            return False
        self._self_zero_left -= 1
        self._emit(
            "on_log",
            f"⚠ 泄压 {self.ZERO_TIMEOUT_SEC:.0f}s 后残压 {residual:.1f} mmHg，"
            f"执行 BPA700 自泄压 + 自归零（与自动化校准同一套流程）...",
        )
        try:
            ok, residual = self.bpa.zero_before_calibration(abort_evt=self._stop)
        except Exception as e:
            self._emit("on_log", f"⚠ BPA 自动归零异常: {e}")
            return False
        if ok:
            # 自归零成功说明气路正常，额度恢复，下次高压档卡住还能再救
            self._self_zero_left = self.SELF_ZERO_LIMIT
            self._emit("on_log", f"  BPA700 已自归零（{residual:.1f} mmHg）")
            return True
        self._emit(
            "on_log",
            f"⚠ BPA700 自归零后仍为 {residual:.1f} mmHg，"
            f"请按面板 Null 键手动归零，并检查气路与阀门是否泄净",
        )
        return False

    def _safe_zero(self):
        """结束兜底：压力已接近 0（或采样停摆）时不再重复下发泄压。"""
        try:
            if self._stalled or float(self.bpa.current_pressure) <= self.ZERO_LIMIT:
                return
            self._zero()
        except Exception:
            pass

    # ==================== 统计 ====================
