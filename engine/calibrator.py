# engine/calibrator.py
import time
import traceback
from PySide6.QtCore import QObject, Signal
from device import protocol as P


class CalibratorSignals(QObject):
    """专用于跨线程安全更新的信号"""
    progress_bar = Signal(int, int, str)


class Calibrator:
    def __init__(self, cfg, bpa_srv, dut_srv, ui_q, abort_evt, do_verify=False):
        self.cfg = cfg
        self.bpa = bpa_srv
        self.dut = dut_srv
        self.ui_q = ui_q
        self.abort = abort_evt
        self.do_verify = do_verify
        
        # 实例化信号
        self.sig = CalibratorSignals()

        self.tol = self.cfg["compare"]["tol_mmhg"]
        self.max_hold = self.cfg["timing"]["pressurize_max_hold"]
        self.cmd_delay = self.cfg["timing"]["dut_cmd_delay"]
        self.read_timeout = self.cfg["timing"]["dut_read_timeout"]
        self.sample_secs = float(self.cfg["timing"].get("bpa_sample_secs", 5.0))
        self.spike_range = float(self.cfg["timing"].get("bpa_spike_range", 2.0))
        self.offset_limit = float(self.cfg["timing"].get("bpa_offset_limit", 1.5))
        self.loop_delay = self.cfg["timing"].get("dut_loop_delay", 1.0)
        self.max_attempts = int(self.cfg.get("compare", {}).get("retry", 2)) + 1
        self.calib_func = int(self.cfg["dut"].get("calib_func", 7))
        self.calib_ctrl = int(self.cfg["dut"].get("calib_ctrl", 102))
        self.read_func = int(self.cfg["dut"].get("read_func", 7))
        self.read_ctrl = int(self.cfg["dut"].get("read_ctrl", 0x65))

    def _u(self, *msg):
        self.ui_q.put(msg)

    def _sleep(self, sec, step=0.1):
        t0 = time.time()
        while time.time() - t0 < sec:
            if self.abort.is_set():
                return False
            time.sleep(min(step, sec - (time.time() - t0)))
        return True

    def _stop_bpa(self):
        try:
            self.bpa.stop_pressure(abort_evt=self.abort)
        except Exception:
            try: self.bpa.stop_pressure()
            except Exception: pass

    def _fail_point(self, target):
        return {"target": target, "bpa": None, "dut": None, "d2": None, "pass": False}

    def _acquire_reference(self, target):
        """加压并在稳压窗口采样；震荡或未咬合时泄压重试，始终拿不到可信气压则返回 None。"""
        for attempt in range(1, self.max_attempts + 1):
            if self.abort.is_set():
                return None

            self._u("progress", f"BPA 正在充气到 {target} mmHg... (第 {attempt}/{self.max_attempts} 次)")
            try:
                if not self.bpa.start_pressurize(target, max_hold_sec=self.max_hold, abort_evt=self.abort):
                    self._u("progress", f"❌ {target} 加压失败")
                    return None
            except Exception as e:
                self._u("progress", f"❌ 充气异常: {e}")
                self._stop_bpa()
                return None

            m = self.bpa.average_pressure(self.sample_secs, abort_evt=self.abort)
            if self.abort.is_set():
                return None
            if not m or m.get("count", 0) <= 0:
                self._u("progress", "❌ 稳压后采样失败，未取得有效气压")
                self._stop_bpa()
                return None

            if m["range"] > self.spike_range:
                self._u("progress",
                        f"❌ 气压震荡（极差 {m['range']:.2f} > {self.spike_range}），泄压重试")
                self._stop_bpa()
                if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                    return None
                continue

            offset = abs(m["mean"] - target)
            if offset > self.offset_limit:
                self._u("progress",
                        f"❌ 未咬合/压力偏离（均值 {m['mean']:.2f}，偏离 {offset:.2f} > "
                        f"{self.offset_limit}），泄压重试")
                self._stop_bpa()
                if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                    return None
                continue

            self._u("progress",
                    f"✅ 稳压达标！均值 {m['mean']:.2f} mmHg"
                    f"（极差 {m['range']:.2f}，样本 {m['count']}），开始校准收敛...")
            return m["mean"]

        self._u("progress", f"❌ {target} 稳压/采样多次失败，放弃该点")
        return None

    def _run_point(self, target, calib_cmd):
        if self.abort.is_set():
            return self._fail_point(target)

        self._u("progress", f"▶ 第 {target} mmHg 校准点开始")

        bpa_actual = self._acquire_reference(target)
        if bpa_actual is None:
            return self._fail_point(target)

        final_dut_reply = None
        passed = False

        if calib_cmd:
            try:
                calib_cmd_bytes = bytes.fromhex(calib_cmd)
            except (ValueError, TypeError):
                self._u("progress", f"❌ calib_cmd 非法: {calib_cmd}")
                self._stop_bpa()
                return self._fail_point(target)
        else:
            packed = P.pkt_pack(self.calib_func, self.calib_ctrl, P.mmhg_to_le_bytes(target))
            if packed is None:
                self._u("progress", f"❌ 无法构造 calib 帧 (target={target})")
                self._stop_bpa()
                return self._fail_point(target)
            calib_cmd_bytes = packed

        try:
            for attempt in range(1, self.max_attempts + 1):
                if self.abort.is_set():
                    break

                self._u("progress", f"  ⏳ 第 {attempt}/{self.max_attempts} 遍校准交互...")
                self.dut.clear_rx()
                self.dut.write(bytes.fromhex(self.cfg["dut"]["start_cmd"]))
                if not self._sleep(self.cmd_delay):
                    break

                self.dut.write(calib_cmd_bytes)
                if not self._sleep(self.cmd_delay):
                    break

                self.dut.clear_rx()
                self.dut.write(bytes.fromhex(self.cfg["dut"]["start_cmd"]))

                fr = self.dut.wait_frame(self.read_func, self.read_ctrl, self.read_timeout, abort_evt=self.abort)
                dut_reply = P.parse_read_pressure(fr)

                if dut_reply is not None:
                    final_dut_reply = dut_reply
                    d_target = abs(target - dut_reply)
                    d_bpa = abs(bpa_actual - dut_reply)
                    if d_target <= self.tol and d_bpa <= self.tol:
                        passed = True
                        self._u("progress", f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} mmHg (✓ 合格，结束收敛)")
                        break
                    else:
                        self._u("progress", f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} mmHg (✗ 超差，继续下一遍...)")
                else:
                    self._u("progress", f"  └─ 第 {attempt} 遍回读超时")

                if attempt < self.max_attempts:
                    if not self._sleep(self.loop_delay):
                        break
        finally:
            self._stop_bpa()

        if final_dut_reply is None:
            self._u("progress", "❌ 全部标定尝试均无回读值")
            return {"target": target, "bpa": bpa_actual, "dut": None, "d2": None, "pass": False}

        if passed:
            self._u("progress", f"✅ 最终判定通过: 目标({target}) vs 回读({final_dut_reply:.1f})")
        else:
            self._u("progress", f"✗ 最终判定超差: 目标({target}) vs 回读({final_dut_reply:.1f})")

        return {"target": target, "bpa": bpa_actual, "dut": final_dut_reply,
                "d2": abs(bpa_actual - final_dut_reply), "pass": passed}

    def run(self):
        try:
            points = []
            for p in self.cfg["points"]:
                if p.get("enabled", False):
                    cmd = p.get("calib_cmd") or P.pkt_pack(
                        self.calib_func, self.calib_ctrl, P.mmhg_to_le_bytes(p["mmhg"]))
                    if isinstance(cmd, bytes):
                        cmd_hex = cmd.hex().upper()
                    elif cmd:
                        cmd_hex = str(cmd)
                    else:
                        cmd_hex = ""
                    points.append({"mmhg": p["mmhg"], "calib_cmd": cmd_hex})

            # 按压力值从小到大排序
            points.sort(key=lambda x: x["mmhg"])

            # 总步数 = 勾选点数量 + 验证点(2个)
            total_steps = len(points) + (2 if self.do_verify else 0)
            
            # ★ 发送信号推进进度条
            self.sig.progress_bar.emit(0, total_steps, "初始化完成，准备加压")

            self._u("progress", f"开始执行, 找到 {len(points)} 个启用档位 (已排序: {[p['mmhg'] for p in points]})")

            for i, p in enumerate(points, 1):
                if self.abort.is_set():
                    break
                
                self.sig.progress_bar.emit(i - 1, total_steps, f"正在校准 {p['mmhg']} mmHg...")
                
                try:
                    r = self._run_point(p["mmhg"], p["calib_cmd"])
                except Exception as e:
                    self._u("progress", f"❌ 点执行异常: {e}\n{traceback.format_exc()}")
                    r = self._fail_point(p["mmhg"])

                self._u("point", i, len(points), r)
                
                # 校准完成，进度推一步
                self.sig.progress_bar.emit(i, total_steps, f"档位 {p['mmhg']} 校准完成")
                
                wait = self.bpa.get_wait_stable_time()
                if wait > 0:
                    self._u("progress", f"准备进入下一档位，等待 {wait}s...")
                    if not self._sleep(wait):
                        break

            self._u("progress", "🏁 所有压力档位校准完毕。")

        except Exception as e:
            self._u("progress", f"❌ 运行异常: {e}\n{traceback.format_exc()}")
        finally:
            self._stop_bpa()

            try:
                if not self.abort.is_set() and not self.do_verify and self.dut.ser:
                    self._u("progress", "发送停止压力传感器命令 (0x67)...")
                    self.dut.write(bytes.fromhex(self.cfg["dut"]["stop_cmd"]))
                    self._sleep(self.cmd_delay)
                    self._u("progress", "流程结束，正在自动退出产测...")
                    self.dut.exit_factory(close_port=True)
                    self._u("dut_disconnected")
                else:
                    self._u("progress", "校准流程结束，保留 DUT 连接以准备验证...")
            except Exception as e:
                self._u("progress", f"收尾异常: {e}")

            self._u("done", self.abort.is_set())