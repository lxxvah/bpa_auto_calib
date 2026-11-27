"""批量校准报告中文乱码修复的回归测试。

背景：save_multi_report 曾在调用 _ensure_fonts() 之前就用 _px() 构建 Paragraph，
而 ParagraphStyle 在创建时就把字体名固化为当时的默认值 Helvetica。
Helvetica 无中文字形，导致批量报告正文全部渲染为方块（乱码）。
修复方式：构建 story 前先调用 _ensure_fonts()。

运行：python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import report.report_manager as rm

pytestmark = pytest.mark.skipif(not rm._HAS_REPORTLAB,
                                reason="未安装 reportlab，跳过报告渲染测试")

DEFAULT_FONT = "Helvetica"

CHANNELS = [
    {
        "slot": 0,
        "meta": {"mac": "0C:5A:7A:4E:E8:D6", "dut_ver": 86,
                 "dut_extra": "V0.1.0.TOR.P264404", "dut_port": "COM33"},
        "results": [{"target": 100, "bpa": 99.9, "dut": 100.0, "pass": True},
                    {"target": 150, "bpa": 149.9, "dut": 150.0, "pass": True}],
        "verify": [{"target": 80, "bpa": 80.1, "dut": 80.4, "pass": True}],
    },
    {
        "slot": 1,
        "meta": {"mac": "0C:5A:7A:AA:68:C7", "dut_ver": 86,
                 "dut_extra": "V0.1.0.TOR.P264504", "dut_port": "COM10"},
        "results": [{"target": 200, "bpa": 199.8, "dut": 200.0, "pass": True}],
        "verify": [],
    },
]

BATCH_META = {"tol_mmhg": 0.3, "start_time": "2026-11-25 13:25:14",
              "end_time": "2026-11-25 13:27:37", "do_verify": True}


def _reset_fonts():
    """把字体状态复位到“尚未注册”的初始状态，用于复现冷启动场景。"""
    rm._fonts_ready = False
    rm._FONT_REG = DEFAULT_FONT
    rm._FONT_BOLD = DEFAULT_FONT


def _cjk_font_available():
    """当前环境能否注册到中文字体（缺字体时本机也会乱码，无法做断言）。"""
    _reset_fonts()
    rm._ensure_fonts()
    return rm._FONT_REG != DEFAULT_FONT


requires_cjk = pytest.mark.skipif(not _cjk_font_available(),
                                  reason="系统中未找到可用中文字体")


@pytest.fixture
def report_dir(tmp_path, monkeypatch):
    """把报告输出目录重定向到临时目录，避免污染用户数据目录。"""
    monkeypatch.setattr(rm, "AUTO_DIR", str(tmp_path))
    monkeypatch.setattr(rm, "SEMI_DIR", str(tmp_path))
    return tmp_path


def test_ensure_fonts_registers_cjk_font():
    """_ensure_fonts 应把正文字体从 Helvetica 换成中文字体。"""
    if not _cjk_font_available():
        pytest.skip("系统中未找到可用中文字体")
    assert rm._FONT_REG != DEFAULT_FONT
    assert rm._FONT_BOLD != DEFAULT_FONT


@requires_cjk
def test_multi_report_builds_story_with_cjk_font(report_dir, monkeypatch):
    """核心回归：构建 story 时字体必须已就绪，不能是 Helvetica。

    这里拦截 _px，记录每一次创建 Paragraph 时的 _FONT_REG。
    如果 save_multi_report 忘了先调用 _ensure_fonts()，
    就会捕获到 Helvetica，测试失败。
    """
    _reset_fonts()
    used_fonts = []
    real_px = rm._px

    def spy_px(*args, **kwargs):
        used_fonts.append(rm._FONT_REG)
        return real_px(*args, **kwargs)

    monkeypatch.setattr(rm, "_px", spy_px)

    info = rm.save_multi_report(BATCH_META, CHANNELS)

    assert used_fonts, "报告未构建任何段落，测试数据或实现异常"
    assert DEFAULT_FONT not in used_fonts, (
        "构建 story 时字体仍为 Helvetica，中文会渲染乱码；"
        "save_multi_report 必须在构建 story 前调用 _ensure_fonts()")
    assert info["pdf"] and os.path.exists(info["pdf"])


@requires_cjk
def test_multi_report_pdf_chinese_text_not_garbled(report_dir):
    """生成的 PDF 文本层应包含正常中文，且没有方块乱码字符。"""
    pypdf = pytest.importorskip("pypdf", reason="未安装 pypdf，跳过 PDF 文本校验")

    _reset_fonts()
    info = rm.save_multi_report(BATCH_META, CHANNELS)
    assert info["pdf"] and os.path.exists(info["pdf"])

    reader = pypdf.PdfReader(info["pdf"])
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert "多产品批量校准报告" in text
    assert "批次信息" in text
    assert "各设备校准结果" in text
    assert "目标压力" in text
    assert "\u25a0" not in text, "报告文本层出现方块乱码，字体未正确嵌入"


@requires_cjk
def test_multi_report_embeds_cjk_font(report_dir):
    """PDF 应嵌入中文字体，而不是仅使用内置 Helvetica。"""
    _reset_fonts()
    info = rm.save_multi_report(BATCH_META, CHANNELS)
    with open(info["pdf"], "rb") as f:
        raw = f.read()

    assert b"MicrosoftYaHei" in raw or b"STSong" in raw, \
        "PDF 未嵌入中文字体，中文将显示为乱码"


@requires_cjk
def test_multi_report_contains_all_slots(report_dir):
    """每台设备的 MAC 与槽位都应出现在报告中（验证内容未因字体改动丢失）。"""
    pypdf = pytest.importorskip("pypdf", reason="未安装 pypdf，跳过 PDF 文本校验")

    _reset_fonts()
    info = rm.save_multi_report(BATCH_META, CHANNELS)
    reader = pypdf.PdfReader(info["pdf"])
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert "0C:5A:7A:4E:E8:D6" in text
    assert "0C:5A:7A:AA:68:C7" in text
    assert "槽位1" in text
    assert "槽位2" in text
