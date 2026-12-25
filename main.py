# main.py
import os
import sys
import traceback
import datetime
import threading

from PySide6.QtWidgets import QApplication
from ui_qt.app_icon import generate_bpa_icon
from ui_qt.main_window import MainWindow


def _excepthook(exc_type, exc, tb):
    msg = "".join(traceback.format_exception(exc_type, exc, tb))
    fn = f"crash_{datetime.datetime.now():%Y%m%d_%H%M%S}.log"
    try:
        with open(fn, "w", encoding="utf-8") as f:
            f.write(msg)
    except Exception:
        pass
    sys.stderr.write(msg)


def _thread_excepthook(args):
    try:
        _excepthook(args.exc_type, args.exc_value, args.exc_traceback)
    except Exception:
        pass


if __name__ == "__main__":
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook

    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BP.CalibrationTool.1")

    app = QApplication(sys.argv)

    font = app.font()
    font.setFamily("Microsoft YaHei")
    app.setFont(font)

    icon = generate_bpa_icon()
    app.setWindowIcon(icon)

    win = MainWindow()
    win.setWindowIcon(icon)

    win.show()
    code = app.exec()
    # 强制结束进程：避免 SDK/串口后台线程或驱动在解释器退出阶段滞留，
    # 形成无窗口的残留进程，导致再次安装时无法自动关闭应用程序。
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)