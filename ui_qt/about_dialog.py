# ui_qt/about_dialog.py
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于本工具")
        self.setFixedSize(480, 450)
        self.setStyleSheet("""
            QDialog { background-color: #F5F5F7; }
            QLabel { font-family: 'Microsoft YaHei'; }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(25, 25, 25, 25)
        lay.setSpacing(15)

        # 标题
        title = QLabel("血压计压力传感器自动化校准")
        title.setFont(QFont("Microsoft YaHei", 18, QFont.Bold))
        title.setStyleSheet("color: #1D1D1F;")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)

        # 版本号
        ver = QLabel("版本 v1.5.0")
        ver.setStyleSheet("color: #6E6E73;")
        ver.setAlignment(Qt.AlignCenter)
        lay.addWidget(ver)

        # ★ 作者与诗句
        author = QLabel("作者：刘欣 「莫道桑榆晚，为霞尚满天」")
        author.setStyleSheet("color: #0071E3; font-weight: bold; font-size: 13px; margin-bottom: 5px;")
        author.setAlignment(Qt.AlignCenter)
        lay.addWidget(author)

        # 详细说明文本 (支持 HTML)
        text = QLabel("""
        <h3 style='color: #0071E3; margin-bottom: 5px;'>功能说明</h3>
        <ul style='color: #1D1D1F; margin-top: 0px; line-height: 1.4;'>
            <li><b>连接：</b>接好气路，点击【连接设备】自动扫描并进入产测。</li>
            <li><b>校准：</b>勾选档位点击【开始校准】，自动打气、标定、收敛重测，支持 80/270 压力验证，完成后退产测。</li>
            <li><b>调试：</b>菜单栏【工具 -> DUT 串口深度调试】可手动发包、控阀、看报文解析。</li>
            <li><b>半自动：</b>支持人工控压进行单点手动校准。</li>
        </ul>
        <h3 style='color: #0071E3; margin-bottom: 5px;'>常见问题</h3>
        <ul style='color: #1D1D1F; margin-top: 0px; line-height: 1.4;'>
            <li>连接失败：检查串口是否被其他软件占用。</li>
            <li>一直 FAIL：气路漏气或气压不稳。</li>
            <li>读值超时：修改 config.json 中的 <code>dut_read_timeout</code>。</li>
        </ul>
        """)
        text.setTextFormat(Qt.RichText)
        text.setWordWrap(True)
        text.setStyleSheet("background: white; border-radius: 8px; padding: 15px; border: 1px solid #E5E5EA;")
        lay.addWidget(text)

        # 确定按钮
        btn = QPushButton("确定")
        btn.setFixedSize(100, 34)
        btn.setStyleSheet("""
            QPushButton {
                background-color: #0071E3; color: white; 
                border-radius: 6px; font-weight: bold;
            }
            QPushButton:hover { background-color: #0062CC; }
        """)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.accept)
        
        # 把按钮放在居中容器里
        btn_lay = QVBoxLayout()
        btn_lay.setAlignment(Qt.AlignCenter)
        btn_lay.addWidget(btn)
        lay.addLayout(btn_lay)