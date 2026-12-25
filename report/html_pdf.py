# report/html_pdf.py
"""HTML 报告转 PDF：调用本机 Chrome / Edge 无头打印，保证中文渲染正常。"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def find_chromium():
    """查找可用的 Chrome / Edge 可执行文件。"""
    candidates = [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     r"Google\Chrome\Application\chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     r"Google\Chrome\Application\chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     r"Google\Chrome\Application\chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     r"Microsoft\Edge\Application\msedge.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def html_to_pdf(html: str, path: str):
    """把 HTML 字符串打印为 PDF；失败时抛出 RuntimeError。"""
    exe = find_chromium()
    if not exe:
        raise RuntimeError(
            "未找到 Chrome 或 Edge，无法生成 PDF。\n"
            "请安装 Chrome/Edge，或改为生成 HTML 报告后手动打印为 PDF。"
        )

    tmp_dir = tempfile.mkdtemp(prefix="bpa_report_")
    try:
        html_path = os.path.join(tmp_dir, "report.html")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)

        profile_dir = os.path.join(tmp_dir, "profile")
        cmd = [
            exe,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={os.path.abspath(path)}",
            Path(html_path).as_uri(),
        ]
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(
            cmd, capture_output=True, timeout=90, creationflags=flags
        )
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            err = (proc.stderr or b"").decode("utf-8", "ignore").strip()
            raise RuntimeError(f"PDF 生成失败。\n{err[:500]}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
