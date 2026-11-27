# ui_qt/widgets.py
from PySide6.QtWidgets import (QFrame, QPushButton, QGraphicsDropShadowEffect,
                              QLabel, QSizePolicy, QWidget, QHBoxLayout,
                              QCheckBox, QLineEdit)
from PySide6.QtGui import (QPainter, QPainterPath, QColor, QLinearGradient,
                           QFont, QFontMetrics, QIntValidator)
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