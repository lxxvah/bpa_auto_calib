"""用代码生成多尺寸 app.ico（与运行时窗口图标共用同一绘制代码）。

用法: python tools/make_icon.py
"""
import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from ui_qt.app_icon import ICON_SIZES, render_icon_pixmap

ICO_SIZES = tuple(s for s in ICON_SIZES if s in (16, 24, 32, 48, 64, 128, 256))


def _png_bytes(size):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    render_icon_pixmap(size).save(buffer, "PNG")
    return bytes(buffer.data())


def build_ico(path):
    images = [(size, _png_bytes(size)) for size in ICO_SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)
    with open(path, "wb") as f:
        f.write(header)
        f.write(entries)
        for _, data in images:
            f.write(data)
    print(f"已生成 {path}：{', '.join(f'{s}x{s}' for s, _ in images)}")


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    build_ico(os.path.join(root, "app.ico"))