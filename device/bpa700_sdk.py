"""
BPA700 SDK Python 封装层
基于 WhaleTeq BPA700 SDK (BPA700.h)
使用 ctypes 调用 BPA700x64.dll
"""
import ctypes
import os
import threading
from enum import IntEnum
from typing import Callable, Optional


# ============================================================
# 枚举定义（与 BPA700.h 对应）
# ============================================================
class BPAStatus(IntEnum):
    Idle = 0
    Wait = 1
    Busy = 2
    Stable = 3
    Finish = 4


class BPAPressureUnit(IntEnum):
    MmHg = 0
    KPa = 1


class BPAValve(IntEnum):
    Port1 = 1
    Port2 = 2
    FastValve = 3
    SlowValve = 4


# ============================================================
# 结构体定义
# ============================================================
class MODEL_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ProductName", ctypes.c_char * 2),
        ("GenerationNumber", ctypes.c_ubyte),
        ("ModelNumber", ctypes.c_ubyte),
        ("Year", ctypes.c_int),
        ("SerialNumber", ctypes.c_int),
    ]


class HW_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("FWMajorVersion", ctypes.c_int),
        ("FWMinorVersion", ctypes.c_int),
        ("FWBuildVersion", ctypes.c_int),
        ("HWMajorVersion", ctypes.c_int),
        ("HWMinorVersion", ctypes.c_int),
    ]


# ============================================================
# 回调函数类型定义
# ============================================================
ConnectedCallback = ctypes.WINFUNCTYPE(None, ctypes.c_bool)
SamplingCallback = ctypes.WINFUNCTYPE(None, ctypes.c_double)
BPTestCallback = ctypes.WINFUNCTYPE(
    None, ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double
)
OverpressureTestCallback = ctypes.WINFUNCTYPE(
    None,
    ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double,
    ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
)
# DLL 要求传入有效函数地址；空回调仅满足 ABI，不读取任何回调数据。
_NOOP_OVERPRESSURE_CALLBACK = OverpressureTestCallback(lambda *_: None)


# ============================================================
# SDK 主封装类
# ============================================================
class BPA700SDK:
    """BPA700 SDK 封装"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
                cls._instance._lib = None
                cls._instance._connected = False
                cls._instance._sampling = False
                cls._instance._user_sampling_cb = None
                cls._instance._lib_sampling_cb = None
                cls._instance._user_connected_cb = None
                cls._instance._lib_connected_cb = None
                cls._instance._connect_cancel = threading.Event()
                cls._instance._connect_generation = 0
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        # 连接过程串行化，避免自动连接与手动连接同时 BPAInit
        self._connect_lock = threading.Lock()
        self._freed = False
        self._device_inited = False
        self._load_library()

    # ----------------------------------------------------------
    # DLL 加载
    # ----------------------------------------------------------
    def _load_library(self):
        """加载 BPA700x64.dll"""
        dll_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sdk")
        dll_path = os.path.join(dll_dir, "BPA700x64.dll")

        if not os.path.exists(dll_path):
            raise FileNotFoundError(f"找不到 BPA700x64.dll: {dll_path}")

        try:
            os.add_dll_directory(dll_dir)
        except Exception:
            pass

        try:
            self._lib = ctypes.WinDLL(dll_path)
        except OSError as e:
            raise OSError(f"加载 DLL 失败: {e}")

        self._setup_functions()

    def _setup_functions(self):
        """设置 DLL 函数签名"""
        lib = self._lib

        # bool BPAInit(ConnectedCallback cb)
        lib.BPAInit.argtypes = [ConnectedCallback]
        lib.BPAInit.restype = ctypes.c_bool

        # bool BPAConnect(unsigned int portNumber, unsigned int msTimeout)
        lib.BPAConnect.argtypes = [ctypes.c_uint, ctypes.c_uint]
        lib.BPAConnect.restype = ctypes.c_bool

        # void BPAFree()
        lib.BPAFree.argtypes = []
        lib.BPAFree.restype = None

        # bool BPAGetDeviceInformation(MODEL_INFORMATION*)
        lib.BPAGetDeviceInformation.argtypes = [ctypes.POINTER(MODEL_INFORMATION)]
        lib.BPAGetDeviceInformation.restype = ctypes.c_bool

        # bool BPAGetHWInformation(HW_INFORMATION*)
        lib.BPAGetHWInformation.argtypes = [ctypes.POINTER(HW_INFORMATION)]
        lib.BPAGetHWInformation.restype = ctypes.c_bool

        # char* BPAGetSerialNumber()
        lib.BPAGetSerialNumber.argtypes = []
        lib.BPAGetSerialNumber.restype = ctypes.c_char_p

        # bool BPARebaseZero(bool enable)
        lib.BPARebaseZero.argtypes = [ctypes.c_bool]
        lib.BPARebaseZero.restype = ctypes.c_bool

        # bool BPAStartSampling(SamplingCallback cb)
        lib.BPAStartSampling.argtypes = [SamplingCallback]
        lib.BPAStartSampling.restype = ctypes.c_bool

        # void BPAStopSampling()
        lib.BPAStopSampling.argtypes = []
        lib.BPAStopSampling.restype = None

        # int BPAGetSampleRate()
        lib.BPAGetSampleRate.argtypes = []
        lib.BPAGetSampleRate.restype = ctypes.c_int

        # bool BPAEnableAirPort(int portNumber, bool onOff)
        lib.BPAEnableAirPort.argtypes = [ctypes.c_int, ctypes.c_bool]
        lib.BPAEnableAirPort.restype = ctypes.c_bool

        # bool BPASwitchToAdultMode(bool enable)
        lib.BPASwitchToAdultMode.argtypes = [ctypes.c_bool]
        lib.BPASwitchToAdultMode.restype = ctypes.c_bool

        # bool BPASwitchTo500mlMode(bool enable)
        lib.BPASwitchTo500mlMode.argtypes = [ctypes.c_bool]
        lib.BPASwitchTo500mlMode.restype = ctypes.c_bool

        # bool BPAIs500mlMode()
        lib.BPAIs500mlMode.argtypes = []
        lib.BPAIs500mlMode.restype = ctypes.c_bool

        # bool BPAStopTest()
        lib.BPAStopTest.argtypes = []
        lib.BPAStopTest.restype = ctypes.c_bool

        # int BPAGetWaitStableTime()
        lib.BPAGetWaitStableTime.argtypes = []
        lib.BPAGetWaitStableTime.restype = ctypes.c_int

        # bool BPASetPressureUnit(int unit)
        lib.BPASetPressureUnit.argtypes = [ctypes.c_int]
        lib.BPASetPressureUnit.restype = ctypes.c_bool

        # int BPAGetPressureUnit()
        lib.BPAGetPressureUnit.argtypes = []
        lib.BPAGetPressureUnit.restype = ctypes.c_int

        # bool BPARunOverpressureTest(bool inflation, double pressure, double threshold1, double threshold2, OverpressureTestCallback cb)
        lib.BPARunOverpressureTest.argtypes = [
            ctypes.c_bool, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            OverpressureTestCallback,
        ]
        lib.BPARunOverpressureTest.restype = ctypes.c_bool

        # bool BPAGetVersion() -> const char*
        lib.BPAGetVersion.argtypes = []
        lib.BPAGetVersion.restype = ctypes.c_char_p

    # ----------------------------------------------------------
    # 基础操作
    # ----------------------------------------------------------
    def get_version(self) -> str:
        """获取 SDK 版本"""
        ver = self._lib.BPAGetVersion()
        return ver.decode("utf-8", errors="ignore") if ver else "Unknown"

    def get_sample_rate(self) -> int:
        """获取采样率 (Hz)"""
        return self._lib.BPAGetSampleRate()

    def get_wait_stable_time(self) -> int:
        """获取等待稳定时间（秒）"""
        return self._lib.BPAGetWaitStableTime()

    def is_connected(self) -> bool:
        return self._connected

    def is_sampling(self) -> bool:
        return self._sampling

    # ----------------------------------------------------------
    # 连接管理
    # ----------------------------------------------------------
    def connect(self, port: int = -1, timeout_ms: int = 5000) -> bool:
        """
        连接设备
        :param port: 端口号，-1 自动选择
        :param timeout_ms: 超时毫秒数
        """
        if self._connected:
            return True
        if not self._connect_lock.acquire(blocking=False):
            # 已有连接流程在进行，避免重复 BPAInit
            return False
        self._connect_generation += 1
        generation = self._connect_generation
        self._connect_cancel.clear()
        try:
            def _on_connected(connected: bool):
                # 取消连接或已释放后，迟到的 DLL 回调必须丢弃
                if generation != self._connect_generation or self._freed:
                    return
                self._connected = connected
                if self._user_connected_cb:
                    try:
                        self._user_connected_cb(connected)
                    except Exception:
                        pass

            self._lib_connected_cb = ConnectedCallback(_on_connected)
            # 必须先清掉上次的连接状态，否则重连时轮询会立即拿到过期的 True
            self._connected = False
            self._freed = False
            self._device_inited = True

            if port == -1:
                ok = self._lib.BPAInit(self._lib_connected_cb)
                if not ok:
                    self._release_locked()
                    return False
                # BPAInit 是异步的；等待过程必须可被关闭流程取消
                import time
                start = time.monotonic()
                while time.monotonic() - start < timeout_ms / 1000.0:
                    if self._connect_cancel.is_set():
                        self._release_locked()
                        return False
                    if self._connected:
                        break
                    self._connect_cancel.wait(0.05)
                if self._connect_cancel.is_set():
                    self._release_locked()
                    return False
            else:
                self._connected = self._lib.BPAConnect(
                    ctypes.c_uint(port), ctypes.c_uint(timeout_ms)
                )

            if self._connect_cancel.is_set() or not self._connected:
                self._release_locked()
                return False

            # 本设备测试流程固定使用 500mL 模式，连接成功后自动下发。
            self.set_500ml_mode(True)
            return True
        finally:
            self._connect_lock.release()

    def cancel_connect(self):
        """取消正在等待的自动连接，释放由连接线程或关闭流程完成。"""
        self._connect_generation += 1
        self._connect_cancel.set()

    def set_connected_callback(self, cb: Callable[[bool], None]):
        """设置连接状态变化回调"""
        self._user_connected_cb = cb

    def _release_locked(self):
        """在持有 _connect_lock 时释放设备，调用方负责加锁。"""
        self._connected = False
        self._freed = True
        if self._sampling:
            try:
                self._lib.BPAStopSampling()
            except Exception:
                pass
            self._sampling = False
        if self._device_inited:
            try:
                self._lib.BPAFree()
            except Exception:
                pass
            self._device_inited = False

    def disconnect(self, wait: bool = False, timeout: float = 2.0) -> bool:
        """断开连接并释放资源（可重复调用）。"""
        if self._freed:
            return True
        if wait:
            acquired = self._connect_lock.acquire(timeout=max(0.0, timeout))
        else:
            acquired = self._connect_lock.acquire(blocking=False)
        if not acquired:
            return False
        try:
            if self._freed:
                return True
            self._release_locked()
            return True
        finally:
            self._connect_lock.release()

    # ----------------------------------------------------------
    # 设备信息
    # ----------------------------------------------------------
    def get_device_info(self) -> Optional[MODEL_INFORMATION]:
        info = MODEL_INFORMATION()
        if self._lib.BPAGetDeviceInformation(ctypes.byref(info)):
            return info
        return None

    def get_hw_info(self) -> Optional[HW_INFORMATION]:
        info = HW_INFORMATION()
        if self._lib.BPAGetHWInformation(ctypes.byref(info)):
            return info
        return None

    def get_serial_number(self) -> str:
        sn = self._lib.BPAGetSerialNumber()
        return sn.decode("utf-8", errors="ignore") if sn else "Unknown"

    # ----------------------------------------------------------
    # 阀门控制
    # ----------------------------------------------------------
    def set_valve(self, valve: BPAValve, on: bool) -> bool:
        """
        开启或关闭阀门
        :param valve: BPAValve.SlowValve / FastValve / Port1 / Port2
        :param on: True=开, False=关
        """
        if self._freed:
            return False
        return self._lib.BPAEnableAirPort(int(valve), on)

    def open_slow_valve(self) -> bool:
        return self.set_valve(BPAValve.SlowValve, True)

    def close_slow_valve(self) -> bool:
        return self.set_valve(BPAValve.SlowValve, False)

    def open_fast_valve(self) -> bool:
        return self.set_valve(BPAValve.FastValve, True)

    def close_fast_valve(self) -> bool:
        return self.set_valve(BPAValve.FastValve, False)

    # ----------------------------------------------------------
    # 模式配置
    # ----------------------------------------------------------
    def set_500ml_mode(self, enable: bool) -> bool:
        """切换储气罐容积"""
        return self._lib.BPASwitchTo500mlMode(enable)

    def get_500ml_mode(self) -> bool:
        return self._lib.BPAIs500mlMode()

    def set_pressure_unit(self, unit: BPAPressureUnit) -> bool:
        return self._lib.BPASetPressureUnit(int(unit))

    def get_pressure_unit(self) -> BPAPressureUnit:
        u = self._lib.BPAGetPressureUnit()
        try:
            return BPAPressureUnit(u)
        except ValueError:
            return BPAPressureUnit.MmHg

    def rebase_zero(self, enable: bool = True) -> bool:
        return self._lib.BPARebaseZero(enable)

    # ----------------------------------------------------------
    # 压力采样
    # ----------------------------------------------------------
    def start_sampling(self, cb: Callable[[float], None]) -> bool:
        """
        开始压力实时采样
        :param cb: 回调函数 callback(pressure_mmhg)
        :return: 是否成功
        """
        if self._freed or not self._connected:
            return False
        self._user_sampling_cb = cb

        def _inner(data: ctypes.c_double):
            if self._user_sampling_cb:
                try:
                    self._user_sampling_cb(float(data))
                except Exception:
                    pass

        self._lib_sampling_cb = SamplingCallback(_inner)
        ok = self._lib.BPAStartSampling(self._lib_sampling_cb)
        if ok:
            self._sampling = True
        return ok

    def stop_sampling(self):
        """停止采样（可重复调用）"""
        if self._freed:
            self._sampling = False
            return
        try:
            self._lib.BPAStopSampling()
        finally:
            self._sampling = False

    # ----------------------------------------------------------
    # 压力控制测试
    # ----------------------------------------------------------
    def run_overpressure_test(
        self,
        pressure: float,
        threshold1: float,
        threshold2: float,
    ) -> bool:
        """只接收目标压力、阈值1、阈值2；固定使用 BPA 充气，忽略设备回调。"""
        if self._freed or not self._connected:
            return False
        return bool(self._lib.BPARunOverpressureTest(
            ctypes.c_bool(True),
            ctypes.c_double(pressure),
            ctypes.c_double(threshold1),
            ctypes.c_double(threshold2),
            _NOOP_OVERPRESSURE_CALLBACK,
        ))

    def stop_test(self) -> bool:
        """停止当前测试"""
        return self._lib.BPAStopTest()


# ============================================================
# 简单的使用示例（用于独立测试）
# ============================================================
if __name__ == "__main__":
    sdk = BPA700SDK()
    print(f"SDK Version: {sdk.get_version()}")
    print(f"Sample Rate: {sdk.get_sample_rate()} Hz")
    print(f"Pressure Unit: {sdk.get_pressure_unit().name}")
    print("SDK 加载成功！等待 UI 调用...")
