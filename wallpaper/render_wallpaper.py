# -*- coding: utf-8 -*-
"""壁纸渲染：复用屏保渲染管线，去掉时钟与页脚。

桌面长期可见，压暗程度乘 0.6 系数，避免整体过暗影响观感。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))

from core import render  # noqa: E402

WALLPAPER_DIM_FACTOR = 0.6


def render_wallpaper(entry, size, cfg, wallpaper_path=None):
    """渲染一张桌面壁纸（PIL.Image RGB）。失败回退纯渐变底。"""
    try:
        scoped = dict(cfg)
        try:
            scoped["dim"] = min(1.0, float(cfg.get("dim", 0.45)) * WALLPAPER_DIM_FACTOR)
        except (TypeError, ValueError):
            pass
        return render.render_slide(entry, size, scoped, wallpaper_path,
                                   show_clock=False, footer="")
    except Exception:
        return render.fallback_background(size)
