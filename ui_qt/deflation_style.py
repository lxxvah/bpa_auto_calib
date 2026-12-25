"""
现代科技风 QSS 样式表
玻璃拟态 + 渐变 + 大号圆角 + 发光强调
"""

# ============================================================
# 全局颜色常量 - 现代配色
# ============================================================
COLORS = {
    # 背景系（与主界面统一）
    "bg_window": "#F2F6FA",
    "bg_card": "#FFFFFF",
    "bg_header": "#FFFFFF",
    "bg_group": "#F8F9FB",
    "bg_table_alt": "#FAFAFC",

    # 文字系
    "text_primary": "#1D1D1F",
    "text_secondary": "#6E6E73",
    "text_tertiary": "#AEAEB2",

    # 主色系（沿用主界面蓝）
    "accent_blue": "#0071E3",
    "accent_blue_dark": "#0062CC",
    "accent_blue_light": "#5AA6F0",
    "accent_indigo": "#0071E3",

    # 功能色
    "accent_green": "#34C759",
    "accent_red": "#FF3B30",
    "accent_orange": "#FF9500",
    "accent_purple": "#AF52DE",

    # 边框/阴影
    "border_light": "#E5E5EA",
    "border_medium": "#D1D1D6",
    "border_strong": "#AEAEB2",

    # 状态灯
    "online_green": "#34C759",
    "offline_red": "#FF3B30",
}


# ============================================================
# QSS 样式表
# ============================================================
MODERN_QSS = f"""
/* ========== 全局基础 ========== */
* {{
    font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    color: {COLORS['text_primary']};
}}

QMainWindow, QDialog {{
    background-color: {COLORS['bg_window']};
    border: none;
}}

/* ========== 标题栏（玻璃拟态渐变） ========== */
#TitleBar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #F8FAFC, stop:1 #EFF6FF);
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    border-bottom: 1px solid {COLORS['border_light']};
}}

#TitleBarTitle {{
    color: {COLORS['text_primary']};
    font-size: 14px;
    font-weight: 700;
    padding-left: 4px;
    letter-spacing: 0.3px;
}}

/* 红黄绿按钮由 TrafficLightButton 自绘，无需 QSS */

/* ========== 分组卡片（现代阴影 + 大圆角） ========== */
QGroupBox {{
    background-color: {COLORS['bg_card']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 14px;
    margin-top: 16px;
    padding: 16px 16px 14px 16px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 16px;
    top: -2px;
    padding: 4px 12px;
    color: {COLORS['text_primary']};
    font-size: 13px;
    font-weight: 700;
    background: {COLORS['bg_card']};
}}

/* ========== 按钮 ========== */
QPushButton {{
    background-color: {COLORS['bg_card']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 10px;
    padding: 8px 20px;
    color: {COLORS['text_primary']};
    font-weight: 500;
    min-height: 28px;
}}

QPushButton:hover {{
    background-color: #F1F5F9;
    border: 1px solid {COLORS['border_medium']};
}}

QPushButton:pressed {{
    background-color: #E2E8F0;
}}

QPushButton:disabled {{
    background-color: {COLORS['bg_group']};
    color: {COLORS['text_tertiary']};
    border: 1px dashed {COLORS['border_light']};
}}

/* 主操作按钮 - 渐变发光 */
QPushButton#PrimaryButton {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {COLORS['accent_blue']}, stop:1 {COLORS['accent_indigo']});
    border: none;
    color: white;
    font-weight: 700;
    border-radius: 10px;
}}

QPushButton#PrimaryButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {COLORS['accent_blue_dark']}, stop:1 #4F46E5);
}}

QPushButton#PrimaryButton:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1D4ED8, stop:1 #4338CA);
}}

/* 危险按钮 */
QPushButton#DangerButton {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {COLORS['accent_red']}, stop:1 #DC2626);
    border: none;
    color: white;
    font-weight: 700;
    border-radius: 10px;
}}

QPushButton#DangerButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #DC2626, stop:1 #B91C1C);
}}

/* 成功按钮 */
QPushButton#SuccessButton {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {COLORS['accent_green']}, stop:1 #059669);
    border: none;
    color: white;
    font-weight: 700;
    border-radius: 10px;
}}

/* ========== 下拉选择框 ========== */
QComboBox {{
    background-color: {COLORS['bg_group']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 8px;
    padding: 5px 12px;
    min-height: 28px;
    color: {COLORS['text_primary']};
}}

QComboBox:hover {{
    border-color: {COLORS['accent_blue']};
    background-color: {COLORS['bg_card']};
}}

QComboBox:focus {{
    border-color: {COLORS['accent_blue']};
    background-color: {COLORS['bg_card']};
}}

QComboBox::drop-down {{
    border: none;
    width: 26px;
}}

QComboBox::down-arrow {{
    image: none;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid {COLORS['text_secondary']};
    margin-right: 8px;
}}

QComboBox QAbstractItemView {{
    background-color: {COLORS['bg_card']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 8px;
    selection-background-color: {COLORS['accent_blue']};
    selection-color: white;
    outline: none;
    padding: 4px;
}}

/* ========== 复选框 ========== */
QCheckBox {{
    spacing: 10px;
    padding: 4px 0px;
    color: {COLORS['text_primary']};
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1.5px solid {COLORS['border_medium']};
    background-color: {COLORS['bg_card']};
}}

QCheckBox::indicator:hover {{
    border-color: {COLORS['accent_blue']};
}}

QCheckBox::indicator:checked {{
    background-color: {COLORS['accent_blue']};
    border-color: {COLORS['accent_blue']};
    image: none;
}}

/* ========== 表格 ========== */
QTableWidget {{
    background-color: {COLORS['bg_card']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 12px;
    gridline-color: #EEF2F7;
    selection-background-color: #EFF6FF;
    selection-color: {COLORS['text_primary']};
    alternate-background-color: {COLORS['bg_table_alt']};
    font-size: 13px;
    outline: none;
}}

QTableWidget::item {{
    padding: 10px 12px;
    border-bottom: 1px solid #F1F5F9;
}}

QTableWidget::item:selected {{
    background-color: #EFF6FF;
    color: {COLORS['text_primary']};
}}

QHeaderView::section {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #F8FAFC, stop:1 #F1F5F9);
    border: none;
    border-right: 1px solid {COLORS['border_light']};
    border-bottom: 2px solid {COLORS['accent_blue']};
    padding: 10px 12px;
    font-weight: 700;
    color: {COLORS['text_primary']};
    font-size: 12px;
    letter-spacing: 0.3px;
}}

QHeaderView::section:first {{
    border-top-left-radius: 12px;
}}

QHeaderView::section:last {{
    border-right: none;
    border-top-right-radius: 12px;
}}

/* ========== 标签 ========== */
QLabel {{
    color: {COLORS['text_primary']};
}}

QLabel#StatusLabel {{
    font-size: 12px;
    color: {COLORS['text_secondary']};
}}

QLabel#DeviceStatusConnected {{
    color: {COLORS['accent_green']};
    font-weight: 700;
}}

QLabel#DeviceStatusDisconnected {{
    color: {COLORS['accent_red']};
    font-weight: 700;
}}

QLabel#GearLabel {{
    color: {COLORS['text_secondary']};
    font-size: 12px;
}}

/* ========== 状态栏 ========== */
QStatusBar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #F8FAFC, stop:1 #EFF6FF);
    border-top: 1px solid {COLORS['border_light']};
    border-bottom-left-radius: 12px;
    border-bottom-right-radius: 12px;
    color: {COLORS['text_secondary']};
    font-size: 12px;
}}

QStatusBar::item {{
    border: none;
}}

/* ========== 滚动条 ========== */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: #CBD5E1;
    border-radius: 5px;
    min-height: 30px;
}}

QScrollBar::handle:vertical:hover {{
    background: #94A3B8;
}}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}

QScrollBar::handle:horizontal {{
    background: #CBD5E1;
    border-radius: 5px;
    min-width: 30px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #94A3B8;
}}

QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

/* ========== 进度条 ========== */
QProgressBar {{
    border: none;
    border-radius: 6px;
    background-color: {COLORS['bg_group']};
    height: 10px;
    text-align: center;
    color: transparent;
}}

QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {COLORS['accent_blue']}, stop:1 {COLORS['accent_indigo']});
    border-radius: 6px;
}}

/* ========== SpinBox / LineEdit ========== */
QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {COLORS['bg_group']};
    border: 1px solid {COLORS['border_light']};
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 26px;
    color: {COLORS['text_primary']};
    selection-background-color: {COLORS['accent_blue']};
    selection-color: white;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {COLORS['accent_blue']};
    background-color: {COLORS['bg_card']};
}}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: 16px;
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover {{
    background: #E2E8F0;
    border-top-right-radius: 6px;
}}

QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: #E2E8F0;
    border-bottom-right-radius: 6px;
}}

/* ========== 分隔线 ========== */
QFrame[frameShape="4"] {{  /* HLine */
    color: {COLORS['border_light']};
    max-height: 1px;
}}

/* ========== 主窗口容器圆角 ========== */
QFrame#RootFrame {{
    background-color: {COLORS['bg_window']};
    border-radius: 12px;
    border: 1px solid {COLORS['border_light']};
}}
"""
