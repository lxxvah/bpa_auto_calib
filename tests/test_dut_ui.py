# test_icon.py
import sys
import os
from PySide6.QtWidgets import QApplication, QMainWindow, QLabel, QVBoxLayout, QWidget
from PySide6.QtGui import QIcon

def test_icon():
    print("="*50)
    print("🔍 图标加载深度诊断")
    print("="*50)

    # 1. 检查文件绝对路径
    base_dir = os.path.dirname(os.path.abspath(__file__))
    print(f"当前脚本目录: {base_dir}")
    
    # 尝试寻找 png 和 ico
    icon_path = ""
    for name in ["bpa_icon.png", "bpa_icon.ico", "logo.png"]:
        temp_path = os.path.join(base_dir, name)
        if os.path.exists(temp_path):
            icon_path = temp_path
            print(f"✅ 找到图标文件: {icon_path}")
            print(f"   文件大小: {os.path.getsize(icon_path)} 字节")
            break
            
    if not icon_path:
        print("❌ 严重错误: 在脚本同级目录下没有找到 'bpa_icon.png' 或 'bpa_icon.ico'！")
        print("   请确认图片确实放在该目录下，且后缀名正确。")
        return

    # 2. 测试 PySide6 能否读取这个图片
    app = QApplication(sys.argv)
    icon = QIcon(icon_path)
    
    if icon.isNull():
        print("❌ 严重错误: QIcon 是空的！这说明图片格式损坏，或者后缀名是假的（比如实际上是 jpg 却改成了 png）。")
        print("   建议：用 Windows 画图工具重新另存为真正的 PNG，或者用在线工具转成 ICO。")
        return
    else:
        print("✅ QIcon 成功加载，图片格式没有问题！")

    # 3. 解决 Windows 任务栏图标问题
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TestIcon.App.1")
            print("✅ Windows 任务栏 AppID 设置成功")
        except Exception as e:
            print(f"⚠️ 任务栏 AppID 设置失败: {e}")

    # 4. 弹出一个测试窗口
    win = QMainWindow()
    win.setWindowTitle("测试窗口：看左上角是否有图标")
    win.resize(400, 200)
    
    # 设置图标（全局和窗口双重保险）
    app.setWindowIcon(icon)
    win.setWindowIcon(icon)

    # 界面里也放一个图片显示，测试 Qt 能不能渲染它
    central = QWidget()
    layout = QVBoxLayout(central)
    
    lbl = QLabel("如果你能在左上角和任务栏看到你的图标，说明代码没问题！\n\n下面的区域显示的是图片本身：")
    layout.addWidget(lbl)
    
    img_label = QLabel()
    pixmap = icon.pixmap(64, 64) # 提取 64x64 的图标
    if not pixmap.isNull():
        img_label.setPixmap(pixmap)
        print("✅ 成功从 QIcon 提取出像素图！")
    else:
        img_label.setText("❌ 无法提取像素图")
        print("❌ 无法从 QIcon 提取像素图")
    
    layout.addWidget(img_label)
    win.setCentralWidget(central)
    
    win.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    test_icon()