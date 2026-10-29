# ui_qt/widgets.py
from PySide6.QtWidgets import QFrame, QPushButton, QGraphicsDropShadowEffect, QLabel
from PySide6.QtGui import QPainter, QPainterPath, QColor, QLinearGradient
from PySide6.QtCore import Qt, QRectF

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