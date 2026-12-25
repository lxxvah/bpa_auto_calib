# report/report_paths.py
"""统一的报告目录：文档\\BPA700测试报告\\<功能>\\<YYYY-MM-DD>。

所有功能页与 report_manager 都从这里取目录，避免各页面各自拼路径。
"""

import datetime
import os

ROOT_NAME = "BPA700测试报告"

# 功能键 → 报告子目录名（新增功能只需在这里登记）
FEATURES = {
    "auto": "自动化校准",
    "semi": "半自动校准",
    "multi": "多产品批量校准",
    "static": "静态压测试",
    "deflation": "慢气阀测试",
}


def _documents_dir():
    """用户文档目录；取不到时退回用户主目录。"""
    home = os.path.expanduser("~")
    for name in ("Documents", "文档"):
        path = os.path.join(home, name)
        if os.path.isdir(path):
            return path
    return home


def report_root():
    return os.path.join(_documents_dir(), ROOT_NAME)


def feature_root(feature):
    return os.path.join(report_root(), FEATURES.get(feature, "其他"))


def dir_for(feature, when=None):
    """返回该功能当天的报告目录（不存在则创建）。

    文档目录不可写时回退到 LOCALAPPDATA，保证安装到 Program Files 后仍能出报告。
    """
    day = (when or datetime.datetime.now()).strftime("%Y-%m-%d")
    folder = os.path.join(feature_root(feature), day)
    try:
        os.makedirs(folder, exist_ok=True)
        return folder
    except OSError:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        folder = os.path.join(base, "BPA_AutoCalibration", ROOT_NAME,
                              FEATURES.get(feature, "其他"), day)
        os.makedirs(folder, exist_ok=True)
        return folder


def open_dir(feature):
    """打开功能目录下当天的日期目录（供「打开报告目录」按钮使用）。"""
    folder = dir_for(feature)
    try:
        os.startfile(folder)
    except Exception:
        pass
    return folder
