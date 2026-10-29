# main.py
import sys
import math
import traceback
import datetime
import threading

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import (QIcon, QPixmap, QPainter, QColor, QFont, QPen,
                           QPainterPath, QLinearGradient, QBrush, QPolygonF)
from PySide6.QtCore import Qt, QPointF, QRectF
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


def generate_bpa_icon():
    """用代码实时绘制精致的仪表盘图标"""
    size = 256
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#4A90E2"))
    gradient.setColorAt(1.0, QColor("#0052D9"))
    painter.setBrush(QBrush(gradient))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(0, 0, size, size, 56, 56)

    pen = QPen(QColor("white"))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    cx, cy = size / 2, size / 2 + 20
    radius = 70

    painter.setPen(QPen(QColor("white"), 8, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(cx - 15, cy - 110, cx + 15, cy - 110)
    painter.drawLine(cx, cy - 125, cx, cy - 95)

    painter.setPen(QPen(QColor("white"), 10, Qt.SolidLine, Qt.RoundCap))
    painter.drawEllipse(QPointF(cx, cy), radius, radius)

    painter.setPen(QPen(QColor("white"), 6, Qt.SolidLine, Qt.RoundCap))
    for i in range(13):
        angle = math.radians(45 + i * 7.5)
        outer_r = radius - 2
        inner_r = radius - (12 if i % 2 == 0 else 8)
        x1 = cx + math.cos(angle) * inner_r
        y1 = cy + math.sin(angle) * inner_r
        x2 = cx + math.cos(angle) * outer_r
        y2 = cy + math.sin(angle) * outer_r
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    path = QPainterPath()
    path.moveTo(cx - 50, cy + 20)
    path.cubicTo(cx - 40, cy - 20, cx - 20, cy - 50, cx, cy - 50)
    path.lineTo(cx + 15, cy + 10)
    path.cubicTo(cx + 25, cy + 20, cx + 30, cy - 20, cx + 40, cy - 20)
    path.lineTo(cx + 50, cy + 20)

    painter.setPen(QPen(QColor("white"), 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(path)

    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("white"))
    painter.drawEllipse(QPointF(cx, cy + 10), 10, 10)

    painter.setPen(QPen(QColor("white"), 6, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(cx, cy - 95, cx, cy - 20)

    painter.end()
    return QIcon(pixmap)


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
    sys.exit(app.exec())