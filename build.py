# build.py
import os
import sys
import shutil
import subprocess
import time

# ★ 纯英文编译名（彻底替换为专业英文）
APP_NAME = "BloodPressureSensorAutoCalibration"
ENTRY_SCRIPT = "main.py"
ICON_FILE = "app.ico"
INNO_SETUP_PATH = r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
ISS_FILE = "app.iss"

def safe_rmtree(folder):
    if os.path.exists(folder):
        try:
            shutil.rmtree(folder)
        except PermissionError:
            print(f"\n❌ 错误：无法删除 [{folder}] 文件夹！")
            print("👉 原因：你正在运行里面的程序，或者杀毒软件正在扫描它。")
            print("👉 解决：请关闭正在运行的软件，或在任务管理器里结束该进程，然后重新运行 build.bat。")
            sys.exit(1)
        except Exception as e:
            print(f"❌ 删除 {folder} 时发生未知错误: {e}")
            sys.exit(1)

def clean_build_folders(keep_single=False):
    print("🧹 清理历史构建残留...")
    safe_rmtree("build")
    safe_rmtree("dist")
    if not keep_single:
        safe_rmtree("dist_single")
    if os.path.exists(f"{APP_NAME}.spec"):
        try: os.remove(f"{APP_NAME}.spec")
        except Exception: pass

def run_pyinstaller(is_onefile):
    mode = "单文件" if is_onefile else "多文件目录"
    print(f"\n🚀 开始构建 {mode} 版本 EXE...")
    
    cmd = [
        "pyinstaller", "--noconfirm", "--clean", "--windowed",
        f"--name={APP_NAME}"
    ]
    
    if is_onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    if os.path.exists(ICON_FILE):
        cmd.append(f"--icon={ICON_FILE}")

    if os.path.exists("sdk"):
        cmd.append("--add-data=sdk;sdk")
    if os.path.exists("config"):
        cmd.append("--add-data=config;config")
    
    cmd.append(ENTRY_SCRIPT)

    try:
        subprocess.run(cmd, check=True)
        print(f"✅ {mode} 版本编译成功！")
    except subprocess.CalledProcessError as e:
        print(f"❌ {mode} 版本编译失败: {e}")
        sys.exit(1)

def create_inno_setup():
    print("\n📦 开始执行 Inno Setup 打包安装程序...")
    if not os.path.exists(INNO_SETUP_PATH):
        print(f"⚠️ 找不到 Inno Setup 编译器: {INNO_SETUP_PATH}")
        return
    try:
        subprocess.run([INNO_SETUP_PATH, ISS_FILE], check=True)
        print("✅ 安装包生成成功！(在 dist 目录下)")
    except subprocess.CalledProcessError as e:
        print(f"❌ 安装包生成失败: {e}")

if __name__ == "__main__":
    start_time = time.time()
    clean_build_folders()

    # 1. 构建单文件版
    run_pyinstaller(is_onefile=True)
    os.makedirs("dist_single", exist_ok=True)
    single_exe_path = os.path.join("dist", f"{APP_NAME}.exe")
    if os.path.exists(single_exe_path):
        shutil.copy(single_exe_path, os.path.join("dist_single", f"{APP_NAME}_SingleFile.exe"))

    # 2. 构建多文件版
    clean_build_folders(keep_single=True)
    run_pyinstaller(is_onefile=False)

    # 3. 生成安装包
    create_inno_setup()

    # 4. 把单文件版移回 dist
    if os.path.exists("dist_single") and os.path.exists(os.path.join("dist_single", f"{APP_NAME}_SingleFile.exe")):
        shutil.move(os.path.join("dist_single", f"{APP_NAME}_SingleFile.exe"), os.path.join("dist", f"{APP_NAME}_SingleFile.exe"))
        shutil.rmtree("dist_single")

    print(f"\n🎉 全部任务完成！总耗时: {time.time() - start_time:.1f} 秒")
    print(f"📂 打包结果已在 [dist] 目录中。")