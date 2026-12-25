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
        # ★ 稳压采样自适应提前结束参数（采满 min 秒后，最近 window 秒极差达标即结束）
        self.stable_min = float(self.cfg["timing"].get("bpa_stable_min_secs", 2.0))
        self.stable_range = float(self.cfg["timing"].get("bpa_stable_range", 0.15))
        self.stable_window = float(self.cfg["timing"].get("bpa_stable_window", 0.5))
        self.max_attempts = int(self.cfg.get("compare", {}).get("retry", 2)) + 1
        # ★ 泄压回 0 点：自适应等待，回到 0 点立即继续，不再固定等/粗判 5 mmHg
        self.zero_limit = float(self.cfg["timing"].get("bpa_zero_mmhg", 1.0))
        self.deflate_timeout = float(self.cfg["timing"].get("bpa_deflate_timeout_secs", 5.0))
        try:
            self.bpa.configure_timing(self.cfg.get("timing", {}))
        except Exception:
            pass
        self.calib_func = int(self.cfg["dut"].get("calib_func", 7))
        self.calib_ctrl = int(self.cfg["dut"].get("calib_ctrl", 102))
        self.read_func = int(self.cfg["dut"].get("read_func", 7))
        self.read_ctrl = int(self.cfg["dut"].get("read_ctrl", 0x65))
        # ★ 校准前预检：DUT 读数与目标差超过该值则不写校准，避免错误零点
        self.precheck_tol = float(self.cfg["dut"].get("dut_precheck_tol", 5.0))
        # ★ 0x66 下发后到复读之间的等待
        self.calib_delay = float(self.cfg["dut"].get("dut_calib_delay", 0.4))
        # ★ 0x66 下发后等待 ACK 的超时；ACK DATA=00 表示接受，非 0 表示固件拒绝
        self.calib_ack_timeout = float(self.cfg["dut"].get("dut_calib_ack_timeout", 0.8))
        # ★ 部分固件标定后必须停止/重启传感器(0x67->0x65)新参数才生效（默认开启）
        self.calib_restart_sensor = bool(self.cfg["dut"].get("dut_calib_restart_sensor", True))
        # ★ 是否在0mmHg时先发零点参考标定（由UI复选框控制）
        self.do_zero_cal = False

    def _u(self, *msg):
        self.ui_q.put(msg)

    def _sleep(self, sec, step=0.1):
        t0 = time.time()
        while time.time() - t0 < sec:
            if self.abort.is_set():
                return False
            time.sleep(min(step, sec - (time.time() - t0)))
        return True

    def _wait_depressurized(self, max_sec=None):
        """主动泄压并确认回到 0 点；已到 0 点立即返回，超时也不阻塞流程。"""
        if self.abort.is_set():
            return False
        if max_sec is None:
            max_sec = self.deflate_timeout
        try:
            if self.bpa.current_pressure <= self.zero_limit:
                return True
            ok, p = self.bpa.ensure_zero(abort_evt=self.abort, timeout=max_sec)
        except Exception:
            return True
        if ok:
            self._u("progress", f"⤵ 泄气完成，已回到 0 点（{p:.1f} mmHg）")
            return True
        self._u("progress", f"⚠ 泄气 {max_sec:.0f}s 后仍有残压 {p:.1f} mmHg")
        return not self.abort.is_set()

    def _stop_bpa(self):
        try:
            self.bpa.stop_pressure(abort_evt=self.abort)
        except Exception:
            try: self.bpa.stop_pressure()
            except Exception: pass

    def _stop_dut_sensor(self, stop_cmd):
        try:
            self.dut.write(bytes.fromhex(stop_cmd))
        except Exception:
            pass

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

            m = self.bpa.average_pressure(self.sample_secs, abort_evt=self.abort,
                                          min_secs=self.stable_min,
                                          stable_range=self.stable_range,
                                          stable_window=self.stable_window)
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
                    f"（极差 {m['range']:.2f}，样本 {m['count']}，采样 {m.get('secs', 0):.1f}s），"
                    f"开始校准收敛...")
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
            start_cmd = self.cfg["dut"]["start_cmd"]
            stop_cmd = self.cfg["dut"]["stop_cmd"]
            for attempt in range(1, self.max_attempts + 1):
                if self.abort.is_set():
                    break

                self._u("progress", f"  ⏳ 第 {attempt}/{self.max_attempts} 遍校准交互...")

                # ① 校准前：启动传感器并读当前压力，确认 DUT 真的处在目标压力
                pre, skipped = self.dut.read_pressure(
                    start_cmd, self.read_func, self.read_ctrl,
                    timeout=self.read_timeout, abort_evt=self.abort, retries=1)
                for val, data_hex in skipped:
                    self._u("progress", f"  ⚠ 已丢弃无效帧: {data_hex}（解析={val}）")

                if pre is None:
                    self._u("progress", "  ❌ 校准前读取失败：未收到有效压力帧")
                    self._stop_dut_sensor(stop_cmd)
                    if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                        break
                    continue

                self._u("progress", f"  校准前 DUT 读数: {pre:.1f} mmHg")
                pre_offset = abs(pre - target)
                if pre_offset > self.precheck_tol:
                    self._u("progress",
                            f"  ❌ 校准前读数与目标相差 {pre_offset:.1f} > "
                            f"{self.precheck_tol:.1f} mmHg，跳过本次校准"
                            f"（请确认已加压到 {target} mmHg）")
                    self._stop_dut_sensor(stop_cmd)
                    if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                        break
                    continue

                # ② 下发校准，等待 ACK（DATA=00 表示接受）
                self.dut.clear_rx()
                self.dut.write(calib_cmd_bytes)
                ack = self.dut.wait_frame(0x07, self.calib_ctrl,
                                          timeout=self.calib_ack_timeout,
                                          abort_evt=self.abort)
                if ack is None:
                    self._u("progress", "  ⚠ 0x66 标定 ACK 超时（设备未回应）")
                else:
                    ack_data = ack.get("data", b"")
                    ack_hex = ack_data.hex(" ").upper()
                    if ack_data == b"\x00":
                        self._u("progress", "  ✅ 0x66 标定已写入（ACK=00）")
                    else:
                        self._u("progress",
                                f"  ❌ 0x66 标定被设备拒绝（ACK DATA={ack_hex}）")

                # 可选：重启传感器让新标定参数生效
                if self.calib_restart_sensor:
                    self._stop_dut_sensor(stop_cmd)
                    if not self._sleep(self.calib_delay):
                        break

                if not self._sleep(self.calib_delay):
                    break

                # ③ 校准后复读，只接受有效帧
                dut_reply, skipped2 = self.dut.read_pressure(
                    start_cmd, self.read_func, self.read_ctrl,
                    timeout=self.read_timeout, abort_evt=self.abort, retries=1)
                for val, data_hex in skipped2:
                    self._u("progress", f"  ⚠ 已丢弃无效帧: {data_hex}（解析={val}）")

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
                    self._u("progress", f"  └─ 第 {attempt} 遍回读失败：未收到有效压力帧")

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

            # ★ 自动校准前先让 BPA 归零：不为 0 时循环「打开一次使能 + 判断一次压力」
            if not self.abort.is_set():
                try:
                    ok_zero, p_zero = self.bpa.zero_before_calibration(abort_evt=self.abort)
                except Exception as e:
                    ok_zero, p_zero = False, self.bpa.current_pressure
                    self._u("progress", f"❌ BPA 归零流程异常: {e}")
                if not ok_zero:
                    self._u("progress",
                            f"❌ BPA 未能归零（{p_zero:.1f} mmHg），已中止本次自动校准")
                    return

                # ★ 零点标定：固件需要"0mmHg + 目标mmHg"两个参考点来计算映射
                # 由UI复选框控制，勾选后才执行
                # 固件要求：必须先启动传感器(0x65)才能接受0x66标定，否则返回DATA=FF
                if self.do_zero_cal and not self.abort.is_set():
                    self._u("progress", "▶ 发送 0 mmHg 零点标定参考...")
                    zero_cmd = P.pkt_pack(self.calib_func, self.calib_ctrl, b"\x00\x00")
                    if zero_cmd:
                        try:
                            # 先启动传感器（手动测试证实：0x65 必须在 0x66 之前）
                            self._u("progress", "  ⏳ 启动压力传感器后再标定零点...")
                            self.dut.write(bytes.fromhex(self.cfg["dut"]["start_cmd"]))
                            self._sleep(0.5)

                            self.dut.clear_rx()
                            self.dut.write(zero_cmd)
                            ack = self.dut.wait_frame(0x07, self.calib_ctrl,
                                                      timeout=self.calib_ack_timeout,
                                                      abort_evt=self.abort)
                            if ack and ack.get("data", b"") == b"\x00":
                                self._u("progress", "  ✅ 零点标定已写入（ACK=00）")
                            elif ack is None:
                                self._u("progress", "  ⚠ 零点标定 ACK 超时")
                            else:
                                self._u("progress", f"  ❌ 零点标定被拒绝（DATA={ack.get('data',b'').hex(' ').upper()}）")
                        except Exception as e:
                            self._u("progress", f"  ❌ 零点标定发送异常: {e}")
                        # 标定完停掉传感器，让后续校准点重新启动
                        self._stop_dut_sensor(self.cfg["dut"]["stop_cmd"])
                        self._sleep(0.5)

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
                
                # ★ 不再固定等待 10s：确认泄气回到 0 点就立刻进入下一档位
                if i < len(points):
                    if not self._wait_depressurized():
                        break
                    self._u("progress", f"⤵ 进入下一档位 {points[i]['mmhg']} mmHg")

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