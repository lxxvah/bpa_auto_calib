# engine/multi_calibrator.py
"""多通道批量校准引擎 —— 与单通道 Calibrator 解耦。

仅通过继承复用 Calibrator 的 BPA 压力编排能力
（归零 / 加压 / 稳压采样 / 泄压 / 中止穿透），
DUT 交互部分按通道并发执行：BPA 打一次压，
所有通道在同一个稳压窗口内并发完成各自的 预检 → 0x66 标定 → 复读，
全部通道结束后（barrier）才进入下一压力档。

每台设备的预检、回读、判定完全独立：
单台异常只判定该台失败，不影响其他台。
"""
import threading
import traceback

from engine.calibrator import Calibrator
from device import protocol as P

VERIFY_POINTS = (80, 270)


class MultiCalibrator(Calibrator):
    def __init__(self, cfg, bpa_srv, channels, ui_q, abort_evt, do_verify=False):
        # dut_srv 传 None：多通道不使用父类的单 DUT 交互路径
        super().__init__(cfg, bpa_srv, None, ui_q, abort_evt, do_verify=do_verify)
        self.channels = list(channels)

    # ---------------- 通道日志：统一加槽位前缀 ----------------
    def _clog(self, ch, msg):
        self._u("progress", f"[槽位{ch.slot + 1}] {msg}")

    def _fail_point(self, target):
        return {"target": target, "bpa": None, "dut": None, "d2": None, "pass": False}

    def _live_channels(self):
        return [ch for ch in self.channels if ch.srv.ser is not None]

    # ---------------- 单通道在一个压力点上的完整交互 ----------------
    def _channel_point(self, ch, target, calib_cmd_bytes, bpa_actual):
        """pre-check → 0x66 → 复读收敛；只操作本通道串口，不碰 BPA。"""
        start_cmd = self.cfg["dut"]["start_cmd"]
        stop_cmd = self.cfg["dut"]["stop_cmd"]
        final_dut_reply = None
        passed = False

        try:
            for attempt in range(1, self.max_attempts + 1):
                if self.abort.is_set():
                    break

                self._clog(ch, f"  ⏳ 第 {attempt}/{self.max_attempts} 遍校准交互...")

                # ① 校准前：启动传感器并读当前压力，确认该台真的处在目标压力
                pre, skipped = ch.srv.read_pressure(
                    start_cmd, self.read_func, self.read_ctrl,
                    timeout=self.read_timeout, abort_evt=self.abort, retries=1)
                for val, data_hex in skipped:
                    self._clog(ch, f"  ⚠ 已丢弃无效帧: {data_hex}（解析={val}）")

                if pre is None:
                    self._clog(ch, "  ❌ 校准前读取失败：未收到有效压力帧")
                    self._stop_dut_sensor(ch.srv, stop_cmd)
                    if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                        break
                    continue

                self._clog(ch, f"  校准前 DUT 读数: {pre:.1f} mmHg")
                pre_offset = abs(pre - target)
                if pre_offset > self.precheck_tol:
                    self._clog(ch,
                               f"  ❌ 校准前读数与目标相差 {pre_offset:.1f} > "
                               f"{self.precheck_tol:.1f} mmHg，跳过本次校准")
                    self._stop_dut_sensor(ch.srv, stop_cmd)
                    if attempt < self.max_attempts and not self._sleep(self.loop_delay):
                        break
                    continue

                # ② 下发校准，等待 ACK（DATA=00 表示接受）
                ch.srv.clear_rx()
                ch.srv.write(calib_cmd_bytes)
                ack = ch.srv.wait_frame(0x07, self.calib_ctrl,
                                        timeout=self.calib_ack_timeout,
                                        abort_evt=self.abort)
                if ack is None:
                    self._clog(ch, "  ⚠ 0x66 标定 ACK 超时（设备未回应）")
                else:
                    ack_data = ack.get("data", b"")
                    if ack_data == b"\x00":
                        self._clog(ch, "  ✅ 0x66 标定已写入（ACK=00）")
                    else:
                        self._clog(ch, f"  ❌ 0x66 标定被设备拒绝（ACK DATA={ack_data.hex(' ').upper()}）")

                if self.calib_restart_sensor:
                    self._stop_dut_sensor(ch.srv, stop_cmd)
                    if not self._sleep(self.calib_delay):
                        break

                if not self._sleep(self.calib_delay):
                    break

                # ③ 校准后复读，只接受有效帧
                dut_reply, skipped2 = ch.srv.read_pressure(
                    start_cmd, self.read_func, self.read_ctrl,
                    timeout=self.read_timeout, abort_evt=self.abort, retries=1)
                for val, data_hex in skipped2:
                    self._clog(ch, f"  ⚠ 已丢弃无效帧: {data_hex}（解析={val}）")

                if dut_reply is not None:
                    final_dut_reply = dut_reply
                    d_target = abs(target - dut_reply)
                    d_bpa = abs(bpa_actual - dut_reply)
                    if d_target <= self.tol and d_bpa <= self.tol:
                        passed = True
                        self._clog(ch, f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} mmHg (✓ 合格，结束收敛)")
                        break
                    else:
                        self._clog(ch, f"  └─ 第 {attempt} 遍回读: {dut_reply:.1f} mmHg (✗ 超差，继续下一遍...)")
                else:
                    self._clog(ch, f"  └─ 第 {attempt} 遍回读失败：未收到有效压力帧")

                if attempt < self.max_attempts:
                    if not self._sleep(self.loop_delay):
                        break
        except Exception as e:
            self._clog(ch, f"❌ 通道异常: {e}")

        if final_dut_reply is None:
            return {"target": target, "bpa": bpa_actual, "dut": None, "d2": None, "pass": False}
        return {"target": target, "bpa": bpa_actual, "dut": final_dut_reply,
                "d2": abs(bpa_actual - final_dut_reply), "pass": passed}

    @staticmethod
    def _stop_dut_sensor(srv, stop_cmd):
        try:
            srv.write(bytes.fromhex(stop_cmd))
        except Exception:
            pass

    # ---------------- 所有通道并发执行同一个压力点（barrier 同步） ----------------
    def _run_point_all_channels(self, target, calib_cmd_bytes, bpa_actual, idx, total_points):
        live = self._live_channels()
        if not live:
            return
        results = {}
        threads = []
        for ch in live:
            t = threading.Thread(
                target=lambda c=ch: results.__setitem__(
                    c.slot, self._channel_point(c, target, calib_cmd_bytes, bpa_actual)),
                daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        for ch in live:
            r = results.get(ch.slot) or self._fail_point(target)
            r["bpa"] = bpa_actual
            self._u("point", ch.slot, idx, total_points, r)

    # ---------------- 边界验证（80/270）：同压并发回读，不写标定帧 ----------------
    def _run_verify_all_channels(self, target, total_steps, step_idx):
        self._u("progress", f"▶ 正在验证压力点 {target} mmHg...")
        if not self.bpa.start_pressurize(target, max_hold_sec=self.max_hold,
                                         abort_evt=self.abort):
            self._u("progress", f"❌ 验证环节 {target} 加压失败")
            for ch in self._live_channels():
                self._u("point", ch.slot, 1000 + target, 2,
                        {"target": target, "bpa": None, "dut": None, "pass": False, "is_verify": True})
            return False

        m = self.bpa.average_pressure(self.sample_secs, abort_evt=self.abort,
                                      min_secs=self.stable_min,
                                      stable_range=self.stable_range,
                                      stable_window=self.stable_window)
        if not m or m.get("count", 0) <= 0:
            self._u("progress", f"❌ 验证环节 {target} 稳压后采样失败，跳过对比")
            self._stop_bpa()
            for ch in self._live_channels():
                self._u("point", ch.slot, 1000 + target, 2,
                        {"target": target, "bpa": None, "dut": None, "pass": False, "is_verify": True})
            return False

        bpa_actual = m["mean"]
        if abs(bpa_actual - target) > self.offset_limit:
            self._u("progress",
                    f"❌ 验证环节 {target} 未稳压到位（均值 {bpa_actual:.1f}），跳过对比")
            self._stop_bpa()
            for ch in self._live_channels():
                self._u("point", ch.slot, 1000 + target, 2,
                        {"target": target, "bpa": bpa_actual, "dut": None, "pass": False, "is_verify": True})
            return False

        tol = self.tol + 0.5
        start_cmd = self.cfg["dut"]["start_cmd"]
        results = {}

        def _verify_one(ch):
            try:
                val, skipped = ch.srv.read_pressure(
                    start_cmd, self.read_func, self.read_ctrl,
                    timeout=2.0, abort_evt=self.abort, retries=1)
                for v, data_hex in skipped:
                    self._clog(ch, f"  ⚠ 已丢弃无效帧: {data_hex}（解析={v}）")
                results[ch.slot] = val
            except Exception as e:
                self._clog(ch, f"❌ 验证通讯异常: {e}")
                results[ch.slot] = None

        live = self._live_channels()
        threads = [threading.Thread(target=_verify_one, args=(ch,), daemon=True) for ch in live]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self._stop_bpa()

        all_pass = True
        for ch in live:
            dut_reply = results.get(ch.slot)
            if dut_reply is None:
                self._clog(ch, f"❌ 验证环节 {target} 读取超时或失败")
                r = {"target": target, "bpa": bpa_actual, "dut": None, "pass": False, "is_verify": True}
                all_pass = False
            else:
                diff = abs(bpa_actual - dut_reply)
                passed = diff <= tol
                if not passed:
                    all_pass = False
                self._clog(ch,
                           f"  验证回读: DUT={dut_reply:.1f} / BPA={bpa_actual:.1f}，偏差 "
                           f"{diff:.1f} -> {'✓ 合格' if passed else '✗ 超差'}")
                r = {"target": target, "bpa": bpa_actual, "dut": dut_reply,
                     "pass": passed, "is_verify": True}
            self._u("point", ch.slot, 1000 + target, 2, r)
        return all_pass

    # ---------------- 主流程 ----------------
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
            points.sort(key=lambda x: x["mmhg"])

            total_steps = len(points) + (2 if self.do_verify else 0)
            self.sig.progress_bar.emit(0, total_steps, "初始化完成，准备加压")
            names = ", ".join(f"槽位{ch.slot + 1}" for ch in self._live_channels())
            self._u("progress",
                    f"开始多通道校准：{len(self._live_channels())} 台设备（{names}），"
                    f"{len(points)} 个启用档位（{[p['mmhg'] for p in points]}）")

            # ★ 共享 BPA：整个批次只归零一次
            if not self.abort.is_set():
                try:
                    ok_zero, p_zero = self.bpa.zero_before_calibration(abort_evt=self.abort)
                except Exception as e:
                    ok_zero, p_zero = False, self.bpa.current_pressure
                    self._u("progress", f"❌ BPA 归零流程异常: {e}")
                if not ok_zero:
                    self._u("progress",
                            f"❌ BPA 未能归零（{p_zero:.1f} mmHg），已中止本次批量校准")
                    return

                # ★ 零点标定：固件需要"0mmHg + 目标mmHg"两个参考点来计算映射
                # 由UI复选框控制，勾选后才执行
                # 固件要求：必须先启动传感器(0x65)才能接受0x66标定，否则返回DATA=FF
                if self.do_zero_cal and not self.abort.is_set():
                    self._u("progress", "▶ 发送 0 mmHg 零点标定参考（所有通道并发）...")
                    zero_cmd_bytes = P.pkt_pack(self.calib_func, self.calib_ctrl, b"\x00\x00")
                    if zero_cmd_bytes:
                        for ch in self._live_channels():
                            try:
                                # 先启动传感器（0x65），固件要求 0x66 必须在 0x65 之后
                                ch.srv.write(bytes.fromhex(self.cfg["dut"]["start_cmd"]))
                                self._sleep(0.5)
                                ch.srv.clear_rx()
                                ch.srv.write(zero_cmd_bytes)
                                ack = ch.srv.wait_frame(0x07, self.calib_ctrl,
                                                        timeout=self.calib_ack_timeout,
                                                        abort_evt=self.abort)
                                if ack and ack.get("data", b"") == b"\x00":
                                    self._clog(ch, "  ✅ 零点标定已写入（ACK=00）")
                                elif ack is None:
                                    self._clog(ch, "  ⚠ 零点标定 ACK 超时")
                                else:
                                    self._clog(ch, f"  ❌ 零点标定被拒绝（DATA={ack.get('data',b'').hex(' ').upper()}）")
                            except Exception as e:
                                self._clog(ch, f"  ❌ 零点标定发送异常: {e}")
                            # 标定完停掉传感器
                            self._stop_dut_sensor(ch.srv, self.cfg["dut"]["stop_cmd"])
                            self._sleep(0.5)

            for i, p in enumerate(points, 1):
                if self.abort.is_set():
                    break
                target = p["mmhg"]
                self.sig.progress_bar.emit(i - 1, total_steps,
                                           f"正在校准 {target} mmHg...")
                self._u("progress", f"▶ 第 {target} mmHg 校准点开始（所有通道并发）")

                bpa_actual = self._acquire_reference(target)
                if bpa_actual is None:
                    # 参考压力拿不到：该点所有通道判失败
                    for ch in self._live_channels():
                        self._u("point", ch.slot, i, len(points), self._fail_point(target))
                else:
                    try:
                        calib_cmd_bytes = bytes.fromhex(p["calib_cmd"])
                    except (ValueError, TypeError):
                        self._u("progress", f"❌ calib_cmd 非法: {p['calib_cmd']}")
                        calib_cmd_bytes = P.pkt_pack(
                            self.calib_func, self.calib_ctrl, P.mmhg_to_le_bytes(target))
                    try:
                        self._run_point_all_channels(
                            target, calib_cmd_bytes, bpa_actual, i, len(points))
                    finally:
                        # BPA 是共享资源：泄压/停压只由编排者执行，通道线程不碰
                        self._stop_bpa()

                self.sig.progress_bar.emit(i, total_steps, f"档位 {target} 校准完成")

                if i < len(points):
                    if not self._wait_depressurized():
                        break
                    self._u("progress", f"⤵ 进入下一档位 {points[i]['mmhg']} mmHg")

            self._u("progress", "🏁 所有压力档位校准完毕。")

            # ---- 边界验证：同样所有通道并发 ----
            if self.do_verify and not self.abort.is_set():
                self._u("progress", "\n==== 开始 80/270 压力验证（多通道） ====")
                verify_ok = True
                for vi, target in enumerate(VERIFY_POINTS):
                    if self.abort.is_set():
                        break
                    step_idx = len(points) + vi + 1
                    if not self._run_verify_all_channels(target, total_steps, step_idx):
                        verify_ok = False
                    self.sig.progress_bar.emit(step_idx, total_steps, f"验证 {target} 完成")
                    self._wait_depressurized()
                if not self.abort.is_set():
                    self._u("progress",
                            f"==== 压力验证结束: {'✅ 全部通过' if verify_ok else '❌ 存在失败'} ====\n")

        except Exception as e:
            self._u("progress", f"❌ 运行异常: {e}\n{traceback.format_exc()}")
        finally:
            self._stop_bpa()
            # ★ 与单通道一致：中止时保留连接；正常结束逐台停传感器 + 退产测
            if self.abort.is_set():
                self._u("progress", "已中止，保留各 DUT 连接。")
            else:
                stop_cmd = self.cfg["dut"]["stop_cmd"]
                for ch in self.channels:
                    if ch.srv.ser is None:
                        continue
                    try:
                        self._clog(ch, "发送停止压力传感器命令 (0x67)，退出产测...")
                        ch.srv.write(bytes.fromhex(stop_cmd))
                        self._sleep(self.cmd_delay)
                        ch.srv.exit_factory(close_port=True)
                    except Exception as e:
                        self._clog(ch, f"收尾异常: {e}")
                    self._u("channel_exit", ch.slot)
            self._u("done", self.abort.is_set())
