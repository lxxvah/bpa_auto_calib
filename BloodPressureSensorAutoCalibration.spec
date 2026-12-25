# -*- mode: python ; coding: utf-8 -*-
# 精简打包配置：通过环境变量 BPA_BUILD_MODE 控制 onefile / onedir
import os

APP_NAME = "BloodPressureSensorAutoCalibration"
MODE = os.environ.get("BPA_BUILD_MODE", "onedir").strip().lower()
IS_ONEFILE = MODE == "onefile"
IS_CONSOLE = os.environ.get("BPA_CONSOLE", "0") == "1"

datas = []
for _src in ("sdk", "config", "vendor/freqchip"):
    if os.path.isdir(_src):
        datas.append((_src, _src))

# 排除未使用的 Qt 模块与大型可选依赖，压缩包体
excludes = [
    "PySide6.QtNetwork",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtQmlModels",
    "PySide6.QtTest",
    "PySide6.QtDataVisualization",
    "matplotlib",
    "pandas",
    "lxml",
    "scipy",
    "pytest",
    "py",
    "chardet",
    "jinja2",
    "dateutil",
    "tzdata",
    "pygments",
    "pyqtgraph.examples",
    "pyqtgraph.opengl",
    "pyqtgraph.widgets.MatplotlibWidget",
    "PIL._avif",
    "PIL._webp",
    "PIL._imagingcms",
    "PIL._imagingtk",
    "PIL.ImageQt",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# 二次过滤：移除 PySide6 钩子自动带入但本项目用不到的大文件
_DROP_BINARY_PREFIXES = (
    "qt6quick", "qt6qml", "qt6opengl", "qt6network", "qt6svg", "qt6virtualkeyboard",
    "qtquick", "qtqml", "qtopengl", "qtnetwork", "qtsvg",
)
_DROP_BINARY_NAMES = {
    "opengl32sw.dll",
    "_imagingcms.cp312-win_amd64.pyd",
    "_imagingtk.cp312-win_amd64.pyd",
}


def _keep_binary(entry):
    base = entry[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base in _DROP_BINARY_NAMES:
        return False
    if base.startswith("_avif.") or base.startswith("_webp."):
        return False
    if any(base.startswith(prefix) for prefix in _DROP_BINARY_PREFIXES):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b)]

_DROP_PLUGIN_NAMES = {
    "qdirect2d.dll", "qminimal.dll", "qtvirtualkeyboardplugin.dll", "qsvgicon.dll",
    "qtiff.dll", "qjpeg.dll", "qwebp.dll", "qicns.dll", "qgif.dll", "qtga.dll", "qwbmp.dll",
}
_DROP_PLUGIN_DIRS = ("/tls/", "/networkinformation/", "/generic/", "/platforminputcontexts/")


def _keep_data(entry):
    dest = entry[0].replace("\\", "/").lower()
    # Qt 翻译只保留简体中文
    if "/translations/" in dest:
        return dest.endswith("qtbase_zh_cn.qm")
    # 只保留必要的 Qt 插件
    if "/plugins/" in dest:
        if any(seg in dest for seg in _DROP_PLUGIN_DIRS):
            return False
        base = dest.rsplit("/", 1)[-1]
        if base in _DROP_PLUGIN_NAMES:
            return False
    # 去掉第三方包元数据
    if ".dist-info/" in dest:
        return False
    return True


a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure)

if IS_ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=IS_CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=["app.ico"],
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        console=IS_CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=["app.ico"],
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name=APP_NAME,
    )
