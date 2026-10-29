# ui_qt/progress_widget.py
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar
from PySide6.QtCore import Qt, QTimer

class CalibrationProgressWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        # 顶部文字区：左侧显示当前步骤，右侧显示百分比
        hbox = QHBoxLayout()
        hbox.setContentsMargins(0, 0, 0, 0)
        
        self.lbl_status = QLabel("等待开始...")
        self.lbl_status.setStyleSheet("color: #6E6E73; font-size: 13px; font-weight: bold;")
        hbox.addWidget(self.lbl_status)
        
        hbox.addStretch()
        
        self.lbl_percent = QLabel("0%")
        self.lbl_percent.setStyleSheet("color: #0071E3; font-size: 13px; font-weight: bold;")
        hbox.addWidget(self.lbl_percent)
        
        lay.addLayout(hbox)

        # 进度条本体
        self.bar = QProgressBar()
        self.bar.setFixedHeight(12)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet("""
            QProgressBar {
                border: none;
                border-radius: 6px;
                background-color: #E5E5EA;
            }
            QProgressBar::chunk {
                border-radius: 6px;
                background-color: #0071E3;
            }
        """)
        lay.addWidget(self.bar)

    def reset(self):
        """重置为初始状态"""
        self.bar.setValue(0)
        self.lbl_status.setText("等待开始...")
        self.lbl_status.setStyleSheet("color: #6E6E73; font-size: 13px; font-weight: bold;")
        self.lbl_percent.setText("0%")
        self.bar.setStyleSheet("""
            QProgressBar { border: none; border-radius: 6px; background-color: #E5E5EA; }
            QProgressBar::chunk { border-radius: 6px; background-color: #0071E3; }
        """)

    def set_progress(self, current: int, total: int, text: str = ""):
        """动态更新进度（传入当前步骤数和总步骤数）"""
        if total <= 0:
            total = 1
        self.bar.setMaximum(total)
        self.bar.setValue(current)
        
        percent = int((current / total) * 100)
        self.lbl_percent.setText(f"{percent}%")
        
        if text:
            self.lbl_status.setText(text)
            
        if current >= total:
            self.lbl_status.setStyleSheet("color: #34C759; font-size: 13px; font-weight: bold;")
            self.bar.setStyleSheet("""
                QProgressBar { border: none; border-radius: 6px; background-color: #E5E5EA; }
                QProgressBar::chunk { border-radius: 6px; background-color: #34C759; }
            """)

    def set_aborted(self):
        """中止或出错时调用，进度条变红"""
        self.lbl_status.setText("流程已中止")
        self.lbl_status.setStyleSheet("color: #FF3B30; font-size: 13px; font-weight: bold;")
        self.bar.setStyleSheet("""
            QProgressBar { border: none; border-radius: 6px; background-color: #E5E5EA; }
            QProgressBar::chunk { border-radius: 6px; background-color: #FF3B30; }
        """)