# rename_app.py
import os
import sys

# 需要修改的文件及对应的替换规则 (旧内容 -> 新内容)
# 注意：只替换界面标题和显示名称，保留底层的 exe 文件名和通讯标识不变，防止功能异常
REPLACE_RULES = {
    # 1. 主窗口标题
    "ui_qt/main_window.py": [
        ('self.setWindowTitle("BPA700 自动校准工具")', 'self.setWindowTitle("血压计压力传感器自动化校准")'),
    ],
    # 2. 关于窗口标题
    "ui_qt/about_dialog.py": [
        ('title = QLabel("BPA700 自动校准工具")', 'title = QLabel("血压计压力传感器自动化校准")'),
    ],
    # 3. 半自动窗口标题
    "ui_qt/semi_auto_window.py": [
        ('self.setWindowTitle("半自动化压力校准")', 'self.setWindowTitle("血压计压力传感器半自动化校准")'),
    ],
    # 4. 顶部任务栏应用ID（保持英文英文防乱码，只换标识防冲突）
    "main.py": [
        ('"BPA700.CalibrationTool.1"', '"BP.CalibrationTool.1"'),
    ],
    # 5. Inno Setup 安装包配置
    "app.iss": [
        ('AppName=BPA700 自动校准工具', 'AppName=血压计压力传感器自动化校准'),
        ('DefaultGroupName=BPA700 自动校准工具', 'DefaultGroupName=血压计压力传感器自动化校准'),
        ('OutputBaseFilename=BPA700_自动校准工具_安装包_v1.0.0', 'OutputBaseFilename=血压计压力传感器自动化校准_安装包_v1.0.0'),
        ('Name: "{group}\\BPA700 自动校准工具"', 'Name: "{group}\\血压计压力传感器自动化校准"'),
        ('Name: "{autodesktop}\\BPA700 自动校准工具"', 'Name: "{autodesktop}\\血压计压力传感器自动化校准"'),
        ('Description: "{cm:LaunchProgram,BPA700 自动校准工具}"', 'Description: "{cm:LaunchProgram,血压计压力传感器自动化校准}"'),
    ]
}

def update_files():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    success_count = 0
    modified_files = 0

    print("🚀 开始自动替换项目名称（强制 UTF-8 无乱码）...\n")

    for rel_path, rules in REPLACE_RULES.items():
        file_path = os.path.join(base_dir, rel_path)
        
        if not os.path.exists(file_path):
            print(f"⚠️ 找不到文件: {rel_path}，已跳过")
            continue

        # 强制使用 UTF-8 读取
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
        except UnicodeDecodeError:
            print(f"❌ 读取失败，非 UTF-8 编码: {rel_path}")
            continue

        original_content = content
        replaced_in_file = 0

        for old_str, new_str in rules:
            if old_str in content:
                content = content.replace(old_str, new_str)
                replaced_in_file += 1

        if content != original_content:
            # 强制使用 UTF-8 写入（保证中文不乱码）
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)
            print(f"✅ 已修改: {rel_path} (替换了 {replaced_in_file} 处)")
            modified_files += 1
        else:
            print(f"⏭️ 无需修改: {rel_path} (未找到匹配的旧名称，可能已经改过)")

    print(f"\n🎉 处理完成！共修改了 {modified_files} 个文件。")
    print("👉 接下来，请双击运行 build.bat 重新打包你的 exe 和安装包。")

if __name__ == "__main__":
    update_files()