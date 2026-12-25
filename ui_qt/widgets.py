# ui_qt/widgets.py
from PySide6.QtWidgets import (QFrame, QPushButton, QGraphicsDropShadowEffect,
                              QLabel, QSizePolicy, QWidget, QHBoxLayout,
                              QCheckBox, QLineEdit)
from PySide6.QtGui import (QPainter, QPainterPath, QColor, QLinearGradient,
                           QFont, QFontMetrics, QIntValidator, QPen)
from PySide6.QtCore import Qt, QRectF


class PointRow(QWidget):
    """校准压力点行（勾选 + 数值 + 删除），单/多通道界面共用。"""
    def __init__(self, mmhg, enabled, on_delete):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.cb = QCheckBox(); self.cb.setChecked(enabled)
        self.entry = QLineEdit(str(mmhg))
        self.entry.setFixedWidth(55)
        self.entry.setAlignment(Qt.AlignCenter)
        self.entry.setValidator(QIntValidator(20, 300))
        self.entry.setStyleSheet("QLineEdit { border: 1px solid #E5E5EA; border-radius: 6px; padding: 3px; background-color: #FFFFFF; font-weight: bold; color: #1D1D1F; }")
        unit = QLabel("mmHg"); unit.setStyleSheet("color: #6E6E73; font-size: 11px;")
        self.del_btn = QPushButton("×")
        self.del_btn.setFixedSize(20, 20)
        self.del_btn.setStyleSheet("QPushButton { background: transparent; color: #AEAEB2; font-weight: bold; border: none; font-size: 16px; } QPushButton:hover { color: #FF3B30; }")
        self.del_btn.clicked.connect(lambda: on_delete(self))
        lay.addWidget(self.cb); lay.addWidget(self.entry)
        lay.addWidget(unit); lay.addWidget(self.del_btn)

    def set_enabled_state(self, state):
        self.cb.setEnabled(state)
        self.entry.setEnabled(state)
        self.del_btn.setEnabled(state)

    def get_val(self):
        try: return int(self.entry.text())
        except Exception: return 0
    def is_checked(self): return self.cb.isChecked()


class NavButton(QPushButton):
    """侧边栏功能导航按钮：左侧线性图标 + 文字，支持悬停/选中态。"""

    def __init__(self, text, icon_kind="home", active=False, parent=None):
        super().__init__(parent)
        self._text = text
        self._icon_kind = icon_kind
        self._active = active
        self._hover = False
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_active(self, active):
        if self._active != active:
            self._active = active
            self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect())
        bg = QColor("#FFFFFF")
        if self._active:
            bg = QColor("#E8F1FD")
        elif self.isDown():
            bg = QColor("#E8F1FD")
        elif self._hover:
            bg = QColor("#F5F5F7")
        if bg != QColor("#FFFFFF"):
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(rect, 8, 8)

        fg = QColor("#0071E3") if self._active else QColor("#6E6E73")
        icon_rect = QRectF(12, (self.height() - 16) / 2, 16, 16)
        self._paint_icon(p, icon_rect, fg, bg)

        font = QFont("Microsoft YaHei")
        font.setPixelSize(13)
        font.setBold(self._active)
        p.setFont(font)
        p.setPen(QColor("#0071E3") if self._active else QColor("#1D1D1F"))
        p.drawText(QRectF(38, 0, self.width() - 46, self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self._text)
        p.end()

    def _paint_icon(self, p, r, color, bg):
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        x, y, w, h = r.x(), r.y(), r.width(), r.height()
        if self._icon_kind == "home":
            path = QPainterPath()
            path.moveTo(x + w * 0.5, y + h * 0.12)
            path.lineTo(x + w * 0.08, y + h * 0.48)
            path.moveTo(x + w * 0.5, y + h * 0.12)
            path.lineTo(x + w * 0.92, y + h * 0.48)
            path.moveTo(x + w * 0.22, y + h * 0.44)
            path.lineTo(x + w * 0.22, y + h * 0.88)
            path.lineTo(x + w * 0.78, y + h * 0.88)
            path.lineTo(x + w * 0.78, y + h * 0.44)
            p.drawPath(path)
        elif self._icon_kind == "semi":
            for cy, kx in ((0.22, 0.35), (0.5, 0.68), (0.78, 0.45)):
                yy = y + h * cy
                p.drawLine(int(x + w * 0.1), int(yy), int(x + w * 0.9), int(yy))
                p.setBrush(bg)
                p.drawEllipse(QRectF(x + w * kx - 2, yy - 2, 4, 4))
                p.setBrush(Qt.NoBrush)
        elif self._icon_kind == "multi":
            for gx in (0.1, 0.54):
                for gy in (0.1, 0.54):
                    p.drawRoundedRect(QRectF(x + w * gx, y + h * gy,
                                             w * 0.36, h * 0.36), 1.5, 1.5)
        elif self._icon_kind == "debug":
            p.drawRoundedRect(QRectF(x + w * 0.08, y + h * 0.14,
                                     w * 0.84, h * 0.72), 2.5, 2.5)
            path = QPainterPath()
            path.moveTo(x + w * 0.28, y + h * 0.36)
            path.lineTo(x + w * 0.46, y + h * 0.5)
            path.lineTo(x + w * 0.28, y + h * 0.64)
            p.drawPath(path)
            p.drawLine(int(x + w * 0.54), int(y + h * 0.64),
                       int(x + w * 0.74), int(y + h * 0.64))
        elif self._icon_kind == "firmware":
            # 固件升级：向上箭头 + 底座
            path = QPainterPath()
            path.moveTo(x + w * 0.5, y + h * 0.82)
            path.lineTo(x + w * 0.5, y + h * 0.22)
            path.moveTo(x + w * 0.28, y + h * 0.44)
            path.lineTo(x + w * 0.5, y + h * 0.22)
            path.lineTo(x + w * 0.72, y + h * 0.44)
            p.drawPath(path)
            p.drawLine(int(x + w * 0.18), int(y + h * 0.88),
                       int(x + w * 0.82), int(y + h * 0.88))
        elif self._icon_kind == "chip":
            # 芯片烧录：芯片主体 + 四周引脚
            p.drawRoundedRect(QRectF(x + w * 0.28, y + h * 0.28,
                                     w * 0.44, h * 0.44), 2, 2)
            for k in (0.4, 0.6):
                p.drawLine(int(x + w * k), int(y + h * 0.08),
                           int(x + w * k), int(y + h * 0.28))
                p.drawLine(int(x + w * k), int(y + h * 0.72),
                           int(x + w * k), int(y + h * 0.92))
                p.drawLine(int(x + w * 0.08), int(y + h * k),
                           int(x + w * 0.28), int(y + h * k))
                p.drawLine(int(x + w * 0.72), int(y + h * k),
                           int(x + w * 0.92), int(y + h * k))
        elif self._icon_kind == "about":
            # 关于：信息圆圈 + i
            p.drawEllipse(QRectF(x + w * 0.08, y + h * 0.08, w * 0.84, h * 0.84))
            p.drawLine(int(x + w * 0.5), int(y + h * 0.44),
                       int(x + w * 0.5), int(y + h * 0.72))
            p.setBrush(color)
            p.drawEllipse(QRectF(x + w * 0.5 - 1.5, y + h * 0.26, 3, 3))
            p.setBrush(Qt.NoBrush)
        elif self._icon_kind == "static":
            # 静态压测试：压力表盘 + 指针 + 刻度
            p.drawEllipse(QRectF(x + w * 0.08, y + h * 0.08, w * 0.84, h * 0.84))
            path = QPainterPath()
            path.moveTo(x + w * 0.5, y + h * 0.5)
            path.lineTo(x + w * 0.74, y + h * 0.3)
            p.drawPath(path)
            p.setBrush(color)
            p.drawEllipse(QRectF(x + w * 0.5 - 1.5, y + h * 0.5 - 1.5, 3, 3))
            p.setBrush(Qt.NoBrush)
            for k in (0.3, 0.5, 0.7):
                p.drawLine(int(x + w * k), int(y + h * 0.16),
                           int(x + w * k), int(y + h * 0.22))
        else:
            # 慢气阀测试：压力下降曲线
            path = QPainterPath()
            path.moveTo(x + w * 0.1, y + h * 0.28)
            path.lineTo(x + w * 0.48, y + h * 0.28)
            path.lineTo(x + w * 0.66, y + h * 0.46)
            path.lineTo(x + w * 0.8, y + h * 0.76)
            path.lineTo(x + w * 0.92, y + h * 0.76)
            p.drawPath(path)
            p.drawLine(int(x + w * 0.1), int(y + h * 0.88),
                       int(x + w * 0.92), int(y + h * 0.88))


class ShrinkLabel(QLabel):
    """单行文本标签：宽度不足时自动缩小字号，缩到最小仍放不下则右侧省略。"""

    def __init__(self, text="", size=12, min_size=8, color="#6E6E73",
                 family="Microsoft YaHei", parent=None):
        super().__init__(parent)
        self._base_size = size
        self._min_size = min_size
        self._color = color
        self._family = family
        self._full_text = text or ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(24)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._apply()

    def setText(self, text):
        self._full_text = "" if text is None else str(text)
        self._apply()

    def text(self):
        return self._full_text

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self):
        avail = max(0, self.width() - 2)
        size = self._base_size
        # 从基准字号开始，逐级缩小直到放得下
        while size > self._min_size:
            fm = QFontMetrics(self._font(size))
            if fm.horizontalAdvance(self._full_text) <= avail:
                break
            size -= 1

        font = self._font(size)
        fm = QFontMetrics(font)
        self.setStyleSheet(
            f"color: {self._color}; background: transparent; border: none;"
            f"font-family: '{self._family}'; font-size: {size}px;"
        )
        if avail > 0 and fm.horizontalAdvance(self._full_text) > avail:
            super().setText(fm.elidedText(self._full_text, Qt.ElideRight, avail))
            self.setToolTip(self._full_text)
        else:
            super().setText(self._full_text)
            self.setToolTip("")

    def _font(self, size):
        f = QFont(self._family)
        f.setPixelSize(size)
        return f


def device_identity_text(ident):
    """把 MAC / 版本拼成一行，供各界面统一显示。"""
    ident = ident or {}
    mac = ident.get("mac") or "未知"
    ver = ident.get("dut_ver") or "未知"
    extra = ident.get("dut_extra") or ""
    text = f"MAC: {mac}    版本: {ver}"
    if extra:
        text += f" ({extra})"
    return text


class GlassCard(QFrame):
    """带柔和阴影的高级圆角卡片"""
    def __init__(self, radius=16, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.setAttribute(Qt.WA_TranslucentBackground)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(35)            # 模糊范围加大，产生柔和的虚化
        shadow.setOffset(0, 10)             # 阴影下移，产生真正的悬浮感
        shadow.setColor(QColor(0, 0, 0, 12))# 极淡的透明黑
        self.setGraphicsEffect(shadow)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), self.radius, self.radius)
        
        # 卡片背景纯白
        painter.fillPath(path, QColor("#FFFFFF"))
        
        # 边框极其轻微
        painter.strokePath(path, QColor("#EBEBF0"))

class MacButton(QPushButton):
    """苹果风按钮，支持平滑悬停、按下反馈与锁定按下状态"""
    def __init__(self, text, kind="primary", parent=None):
        super().__init__(text, parent)
        self.kind = kind
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(32)
        self._bg_color = self._get_color(False, False)
        self._apply_style()
        self.keep_pressed = False

    def _get_color(self, hover, pressed):
        if self.kind == "primary":
            if pressed: return "#004A99"
            return "#0062CC" if hover else "#0071E3"
        elif self.kind == "danger":
            if pressed: return "#A82018"
            return "#D93025" if hover else "#FF3B30"
        else:
            if pressed: return "#AEAEB2"
            return "#D1D1D6" if hover else "#E9E9EE"

    def _apply_style(self):
        fg = "#FFFFFF" if self.kind in ("primary", "danger") else "#1D1D1F"
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {self._bg_color};
                color: {fg};
                border: none;
                border-radius: 8px;
                padding: 0 16px;
                font-family: 'Microsoft YaHei';
                font-weight: bold;
                font-size: 13px;
            }}
            QPushButton:disabled {{
                background-color: #E5E5EA;
                color: #AEAEB2;
            }}
        """)

    def set_keep_pressed(self, pressed: bool):
        self.keep_pressed = pressed
        if pressed:
            self._bg_color = self._get_color(False, True)
        else:
            self._bg_color = self._get_color(False, False)
        self._apply_style()

    def enterEvent(self, event):
        if not self.keep_pressed:
            self._bg_color = self._get_color(True, False)
            self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.keep_pressed:
            self._bg_color = self._get_color(False, False)
            self._apply_style()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if not self.keep_pressed:
            self._bg_color = self._get_color(False, True)
            self._apply_style()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self.keep_pressed:
            self._bg_color = self._get_color(True, False)
            self._apply_style()
        super().mouseReleaseEvent(event)