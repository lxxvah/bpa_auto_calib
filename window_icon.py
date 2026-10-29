# window_icon.py
import os
import sys
from PySide6.QtGui import QIcon

def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)

def get_app_icon():
    # 优先找 png，找不到找 ico
    for name in ["bpa_icon.png", "bpa_icon.ico"]:
        path = resource_path(name)
        if os.path.exists(path):
            return QIcon(path)
    return QIcon()

def set_windows_taskbar_icon():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BPA700.CalibrationTool.1")
        except Exception:
            pass