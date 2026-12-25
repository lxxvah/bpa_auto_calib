"""应用图标绘制：窗口图标与 app.ico 共用同一份代码。"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

_WHITE = QColor(255, 255, 255)


def _draw_app_icon(painter, size):
    s = float(size)
    small = s < 32
    tiny = s < 20

    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 圆角渐变底
    radius = 0.225 * s
    bg = QLinearGradient(0, 0, s, s)
    bg.setColorAt(0.0, QColor("#3E86F7"))
    bg.setColorAt(0.55, QColor("#1B5BD6"))
    bg.setColorAt(1.0, QColor("#0A2A62"))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(bg))
    painter.drawRoundedRect(0.0, 0.0, s, s, radius, radius)

    glow = QRadialGradient(0.30 * s, 0.14 * s, 0.85 * s)
    glow.setColorAt(0.0, QColor(255, 255, 255, 48))
    glow.setColorAt(0.62, QColor(255, 255, 255, 0))
    painter.setBrush(QBrush(glow))
    painter.drawRoundedRect(0.0, 0.0, s, s, radius, radius)

    if not tiny:
        inset = 0.012 * s
        painter.setPen(QPen(QColor(255, 255, 255, 56), max(0.006 * s, 0.8)))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(inset, inset, s - 2 * inset, s - 2 * inset,
                                radius - inset, radius - inset)

    # 表盘圆弧（底部留缺口）
    cx, cy = 0.5 * s, 0.545 * s
    r = 0.315 * s
    painter.setPen(QPen(_WHITE, max(0.062 * s, 1.5), Qt.SolidLine, Qt.RoundCap))
    painter.setBrush(Qt.NoBrush)
    painter.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r),
                    int(-40 * 16), int(260 * 16))

    # 刻度
    if not small:
        for i in range(13):
            angle = math.radians(-30 + i * 20)
            major = i % 2 == 0
            outer = r - 0.050 * s
            inner = outer - (0.060 if major else 0.038) * s
            width = max((0.020 if major else 0.016) * s, 1.2)
            color = QColor(255, 255, 255, 235 if major else 170)
            painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            painter.drawLine(QPointF(cx + cos_a * inner, cy - sin_a * inner),
                             QPointF(cx + cos_a * outer, cy - sin_a * outer))

    # 脉搏波形
    if not small:
        pulse = QPainterPath(QPointF(0.345 * s, 0.705 * s))
        for x, y in ((0.432, 0.705), (0.462, 0.632), (0.494, 0.758),
                     (0.524, 0.705), (0.655, 0.705)):
            pulse.lineTo(x * s, y * s)
        painter.setPen(QPen(QColor(255, 255, 255, 235),
                            max(0.022 * s, 1.4), Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(pulse)

    # 指针
    needle = math.radians(64)
    tip_r = 0.78 * r
    painter.setPen(QPen(_WHITE, max(0.030 * s, 1.5), Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(QPointF(cx, cy),
                     QPointF(cx + math.cos(needle) * tip_r,
                             cy - math.sin(needle) * tip_r))

    # 中心轴
    painter.setPen(Qt.NoPen)
    painter.setBrush(_WHITE)
    hub = max(0.052 * s, 1.8)
    painter.drawEllipse(QPointF(cx, cy), hub, hub)
    if not small:
        painter.setBrush(QColor("#1B5BD6"))
        painter.drawEllipse(QPointF(cx, cy), 0.020 * s, 0.020 * s)


def render_icon_pixmap(size):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    try:
        _draw_app_icon(painter, size)
    finally:
        painter.end()
    return pixmap


def generate_bpa_icon():
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(render_icon_pixmap(size))
    return icon