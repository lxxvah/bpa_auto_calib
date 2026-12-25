# build.py
import os
import sys
import shutil
import subprocess
import time

from version import APP_VERSION

APP_NAME = "BloodPressureSensorAutoCalibration"
SPEC_FILE = "BloodPressureSensorAutoCalibration.spec"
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


def run_pyinstaller(mode):
    mode_label = "单文件" if mode == "onefile" else "多文件目录"
    if not os.path.exists(SPEC_FILE):
        print(f"\n❌ 找不到打包配置 {SPEC_FILE}，请确认该文件位于项目根目录后重试。")
        sys.exit(1)
    print(f"\n🚀 开始构建 {mode_label} 版本 EXE...")

    env = os.environ.copy()
    env["BPA_BUILD_MODE"] = mode
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--distpath", "dist",
        SPEC_FILE,
    ]
    try:
        subprocess.run(cmd, check=True, env=env)
        print(f"✅ {mode_label} 版本编译成功！")
    except subprocess.CalledProcessError as e:
        print(f"❌ {mode_label} 版本编译失败: {e}")
        sys.exit(1)


def create_inno_setup():
    print("\n📦 开始执行 Inno Setup 打包安装程序...")
    if not os.path.exists(INNO_SETUP_PATH):
        print(f"⚠️ 找不到 Inno Setup 编译器: {INNO_SETUP_PATH}")
        return
    try:
        subprocess.run([INNO_SETUP_PATH, f"/DAppVersion={APP_VERSION}", ISS_FILE], check=True)
        print(f"✅ 安装包生成成功！版本 v{APP_VERSION} (在 dist 目录下)")
    except subprocess.CalledProcessError as e:
        print(f"❌ 安装包生成失败: {e}")


def _size_mb(path):
    if os.path.isfile(path):
        return os.path.getsize(path) / 1048576
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            total += os.path.getsize(os.path.join(root, name))
    return total / 1048576


def print_outputs():
    print("\n📦 产物大小：")
    for name in sorted(os.listdir("dist")):
        path = os.path.join("dist", name)
        print(f"   {name}  ({_size_mb(path):.1f} MB)")


def build_single():
    clean_build_folders()
    run_pyinstaller("onefile")
    src = os.path.join("dist", f"{APP_NAME}.exe")
    dst = os.path.join("dist", f"{APP_NAME}_SingleFile.exe")
    if os.path.exists(src):
        shutil.move(src, dst)


def build_dir():
    clean_build_folders()
    run_pyinstaller("onedir")
    create_inno_setup()


def build_all():
    # 1. 构建单文件版并暂存
    clean_build_folders()
    run_pyinstaller("onefile")
    os.makedirs("dist_single", exist_ok=True)
    single_exe_path = os.path.join("dist", f"{APP_NAME}.exe")
    if os.path.exists(single_exe_path):
        shutil.move(single_exe_path, os.path.join("dist_single", f"{APP_NAME}_SingleFile.exe"))

    # 2. 构建多文件版
    clean_build_folders(keep_single=True)
    run_pyinstaller("onedir")

    # 3. 生成安装包
    create_inno_setup()

    # 4. 把单文件版移回 dist
    single_tmp = os.path.join("dist_single", f"{APP_NAME}_SingleFile.exe")
    if os.path.exists(single_tmp):
        shutil.move(single_tmp, os.path.join("dist", f"{APP_NAME}_SingleFile.exe"))
        shutil.rmtree("dist_single")


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else "all").strip().lower()
    if mode in ("single", "onefile", "exe"):
        mode = "single"
    elif mode in ("dir", "onedir", "folder"):
        mode = "dir"
    elif mode != "all":
        print("用法: python build.py [single|dir|all]")
        print("  single  仅生成精简单文件 EXE（体积最小，推荐分发）")
        print("  dir     仅生成目录版 EXE 并打安装包")
        print("  all     生成单文件 + 目录版 + 安装包")
        sys.exit(1)

    print(f"🔖 软件版本: v{APP_VERSION}")
    start_time = time.time()
    if mode == "single":
        build_single()
    elif mode == "dir":
        build_dir()
    else:
        build_all()

    print_outputs()
    print(f"\n🎉 全部任务完成！总耗时: {time.time() - start_time:.1f} 秒")
    print("📂 打包结果已在 [dist] 目录中。")


if __name__ == "__main__":
    main()
