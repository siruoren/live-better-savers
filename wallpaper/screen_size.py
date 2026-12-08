# -*- coding: utf-8 -*-
"""屏幕尺寸查询：mac 逐屏（含 Retina 像素分辨率），win 主屏。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))


def screen_sizes(cfg=None):
    """返回待渲染尺寸列表 [(w, h), ...]，按屏幕顺序。失败回退 1920x1080。"""
    try:
        if sys.platform == "darwin":
            return _mac_sizes()
        if sys.platform.startswith("win") or sys.platform == "nt":
            return _win_sizes()
    except Exception:
        pass
    return [(1920, 1080)]


def _mac_sizes():
    """macOS：NSScreen 逐屏 frame × backingScaleFactor = 实际像素尺寸。"""
    from AppKit import NSScreen
    out = []
    for s in NSScreen.screens():
        f = s.frame()
        scale = s.backingScaleFactor() or 1.0
        out.append((max(1, int(f.size.width * scale)),
                    max(1, int(f.size.height * scale))))
    return out or [(1920, 1080)]


def _win_sizes():
    """Windows：DPI 感知后取主屏像素尺寸（v1 单图铺所有屏）。"""
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
    u32 = ctypes.windll.user32
    w, h = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
    return [(max(1, w), max(1, h))]
