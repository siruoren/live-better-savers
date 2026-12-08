# -*- coding: utf-8 -*-
"""设桌面壁纸的平台分发器：apply(images) 按屏幕顺序应用渲染图。"""
import sys


def apply(images):
    """把渲染好的壁纸图（PIL.Image 列表，按屏幕顺序）设为桌面壁纸。"""
    if sys.platform == "darwin":
        from wallpaper import setter_mac
        return setter_mac.apply(images)
    if sys.platform.startswith("win") or sys.platform == "nt":
        from wallpaper import setter_win
        return setter_win.apply(images)
    raise OSError("不支持的平台: %s" % sys.platform)
