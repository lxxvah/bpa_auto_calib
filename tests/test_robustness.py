# tests/test_robustness.py
import time
import queue
import threading

from tests.mock_devices import FakeSDK, FakeDut
from device.bpa_service import BPAService, StaticPressureCallback
from engine.calibrator import Calibrator


BASE_CFG = {
    "points": [{"mmhg": 100, "enabled": True},
               {"mmhg": 200, "enabled": True}],
    "compare": {"tol_mmhg": 0.9, "retry": 2},
    "timing": {"bpa_sample_secs": 0.2, "bpa_spike_range": 2.0,
               "bpa_offset_limit": 1.5, "pressurize_max_hold": 5,
               "dut_cmd_delay": 0.05, "dut_read_timeout": 0.5,
               "dut_loop_delay": 0.05},
    "dut": {"start_cmd": "EF020765572BFE", "stop_cmd": "EF020767D6EAFE",
            "read_func": 7, "read_ctrl": 0x65},
}


def make_bpa(behavior="ok"):
    """构造一个不走 DLL 的 BPAService（用 FakeSDK 注入）。"""
    ui = queue.Queue()
    svc = BPAService.__new__(BPAService)          # 跳过 __init__，避免加载 DLL
    svc.ui_q = ui
    svc._sdk = FakeSDK(behavior)
    svc.is_connected = True
    svc._sampling_q = queue.Queue()
    svc._stable_evt = threading.Event()
    svc._finish_evt = threading.Event()
    svc.current_pressure = 0.0
    svc._sampling_active = True                    # 让 _on_sample 入队
    svc._gen = 0
    svc._gen_lock = threading.Lock()
    svc._state_lock = threading.Lock()          # 与 BPAService.__init__ 保持一致
    svc._stable_gen = -1
    svc._finish_gen = -1

    # ★ 把 SDK 的采样回调绑定到 service._on_sample，
    #   这样 FakeSDK 在加压线程里调 _sample_cb(target) 时，
    #   service.current_pressure 会正确更新。
    svc._sdk.BPAStartSampling(svc._on_sample)
    svc._static_cb = StaticPressureCallback(svc._on_static)
    return svc, ui


def collect(ui):
    msgs = []
    while True:
        try:
            msgs.append(ui.get_nowait())
        except queue.Empty:
            return msgs


# ---------------- 测试用例 ----------------

def test_all_pass():
    """基线：两点全 PASS，done 正常发出。"""
    bpa, ui = make_bpa("ok")
    dut = FakeDut(reply_delta=0.0)
    evt = threading.Event()
    Calibrator(BASE_CFG, bpa, dut, ui, evt).run()
    msgs = collect(ui)
    for m in msgs:
        print(m)
    points = [m for m in msgs if m[0] == "point"]
    assert len(points) == 2, points
    assert all(m[3]["pass"] for m in points), points
    assert any(m[0] == "done" for m in msgs)
    print("✓ test_all_pass")


def test_done_in_finally_on_exception():
    """DUT 写抛异常，done 仍必须发出（防止 UI 永久卡运行中）。"""
    class BoomDut(FakeDut):
        def write(self, data):
            raise RuntimeError("boom")
    bpa, ui = make_bpa("ok")
    dut = BoomDut()
    evt = threading.Event()
    Calibrator(BASE_CFG, bpa, dut, ui, evt).run()
    msgs = collect(ui)
    assert any(m[0] == "done" for m in msgs), "done 未发送！"
    print("✓ test_done_in_finally_on_exception")


def test_abort_interrupts_slow_stable():
    """慢升压 + 200ms 后中止：验证 abort 能穿透 start_pressurize。"""
    bpa, ui = make_bpa("slow")
    dut = FakeDut()
    evt = threading.Event()

    def trig():
        time.sleep(0.2)
        evt.set()
    threading.Thread(target=trig, daemon=True).start()

    t0 = time.time()
    Calibrator(BASE_CFG, bpa, dut, ui, evt).run()
    cost = time.time() - t0
    assert cost < 2.0, f"abort 未穿透，耗时 {cost:.2f}s"
    msgs = collect(ui)
    assert any(m[0] == "done" for m in msgs)
    print(f"✓ test_abort_interrupts_slow_stable ({cost:.2f}s)")


def test_never_stable_returns_false():
    """单点充气永不稳定：验证在 max_hold+5 内返回 FAIL，不无限挂起。"""
    bpa, ui = make_bpa("never_stable")
    # ★ 只跑 1 个点，max_hold=1（单点最坏 1+5=6s 超时 + 0.3s stop_pressure）
    cfg = {
        "points": [{"mmhg": 100, "enabled": True}],
        "compare": {"tol_mmhg": 0.9, "retry": 2},
        "timing": {"bpa_sample_secs": 0.2, "bpa_spike_range": 2.0,
                   "bpa_offset_limit": 1.5, "pressurize_max_hold": 1,
                   "dut_cmd_delay": 0.05, "dut_read_timeout": 0.5,
                   "dut_loop_delay": 0.05},
        "dut": {"start_cmd": "EF020765572BFE", "stop_cmd": "EF020767D6EAFE",
                "read_func": 7, "read_ctrl": 0x65},
    }
    dut = FakeDut()
    evt = threading.Event()
    t0 = time.time()
    Calibrator(cfg, bpa, dut, ui, evt).run()
    cost = time.time() - t0
    msgs = collect(ui)
    pts = [m for m in msgs if m[0] == "point"]
    assert len(pts) == 1, pts
    assert not pts[0][3]["pass"], pts
    # max_hold=1 → start_pressurize 最多等 6s；stop_pressure 约 0.3s；
    # 给 8s 上限，留 1.7s 余量
    assert cost < 8.0, f"单点未稳定耗时 {cost:.2f}s，超预期"
    assert any(m[0] == "done" for m in msgs)
    print(f"✓ test_never_stable_returns_false ({cost:.2f}s)")


def test_dut_timeout_fails_gracefully():
    """DUT 永不回帧：两点全 FAIL，但流程正常结束、done 发出。"""
    bpa, ui = make_bpa("ok")
    dut = FakeDut(timeout=True)
    evt = threading.Event()
    Calibrator(BASE_CFG, bpa, dut, ui, evt).run()
    msgs = collect(ui)
    pts = [m for m in msgs if m[0] == "point"]
    assert all(not m[3]["pass"] for m in pts), pts
    assert any(m[0] == "done" for m in msgs)
    print("✓ test_dut_timeout_fails_gracefully")


def test_pressure_guard_rejects_bad_reference():
    """稳压窗口内气压震荡/偏离目标时，放弃该点且绝不向 DUT 写标定帧。"""
    bpa, ui = make_bpa("ok")

    def spiky(duration, abort_evt=None):
        return {"mean": 500.0, "min": 0.0, "max": 500.0,
                "range": 500.0, "count": 3}

    bpa.average_pressure = spiky
    dut = FakeDut()
    evt = threading.Event()
    cfg = {
        "points": [{"mmhg": 100, "enabled": True}],
        "compare": {"tol_mmhg": 0.9, "retry": 1},
        "timing": {"bpa_sample_secs": 0.1, "bpa_spike_range": 2.0,
                   "bpa_offset_limit": 1.5, "pressurize_max_hold": 1,
                   "dut_cmd_delay": 0.05, "dut_read_timeout": 0.5,
                   "dut_loop_delay": 0.05},
        "dut": {"start_cmd": "EF020765572BFE", "stop_cmd": "EF020767D6EAFE",
                "read_func": 7, "read_ctrl": 0x65},
    }
    Calibrator(cfg, bpa, dut, ui, evt).run()
    msgs = collect(ui)
    pts = [m for m in msgs if m[0] == "point"]
    assert len(pts) == 1 and not pts[0][3]["pass"], pts
    assert not any(len(w) >= 4 and w[2] == 0x07 and w[3] == 0x66
                   for w in dut.writes), f"震荡气压被写进 DUT: {dut.writes}"
    assert any(m[0] == "done" for m in msgs)
    print("✓ test_pressure_guard_rejects_bad_reference")


def test_generation_ignores_stale_callback():
    """上一代 Finish 迟到，不能污染新一代 Stable 判定。"""
    bpa, ui = make_bpa("ok")
    # 手动模拟：旧代 gen=5 的 Stable 信号还挂在事件上
    with bpa._gen_lock:
        bpa._gen = 5
    bpa._stable_gen = 5
    bpa._stable_evt.set()

    # 新一代 never_stable，start_pressurize 内部 gen 变 6，
    # 必须忽略 gen=5 的 stable 信号，最终返回 False
    bpa._sdk.behavior = "never_stable"
    ok = bpa.start_pressurize(100, max_hold_sec=1)
    assert ok is False
    print("✓ test_generation_ignores_stale_callback")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS")