# -*- coding: utf-8 -*-
"""跨平台字体选择：mac 用 PingFang SC，Windows 用微软雅黑，其余回退 Noto/默认。

PIL 的 ImageFont 与字号绑定，这里按 (粗细, 字号) 缓存实例；ttc 集合在运行时
扫描子字体名挑出合适的字重（PingFang Semibold / Regular / Light）。
"""
import sys
from pathlib import Path

from PIL import ImageFont

_CACHE = {}

_MAC_PATHS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
]
_WIN_BOLD = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"]
_WIN_REG = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhl.ttc", "C:/Windows/Fonts/simhei.ttf"]
_LINUX_PATHS = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
]


def _pick_face(path, want_names, size):
    """在 ttc 中逐个子字体扫描，按 want_names 的子串优先匹配。"""
    for want in want_names:
        for i in range(24):
            try:
                f = ImageFont.truetype(path, size, index=i)
            except Exception:
                break
            name = " ".join(f.getname())
            if want.lower() in name.lower():
                return f
    return ImageFont.truetype(path, size, index=0)


def _mac_font(size, weight):
    for path in _MAC_PATHS:
        if Path(path).exists():
            wants = {"bold": ["SC Semibold", "SC Medium", "W6", "Semibold", "Medium", "Bold"],
                     "regular": ["SC Regular", "W3", "Regular"],
                     "light": ["SC Light", "Light", "W3", "Regular"]}[weight]
            try:
                return _pick_face(path, wants, size)
            except Exception:
                break
    try:
        return ImageFont.load_default(size)
    except TypeError:  # 旧版 Pillow 不支持可变字号默认字体
        return ImageFont.load_default()


def _win_font(size, weight):
    paths = _WIN_BOLD if weight == "bold" else _WIN_REG
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def _linux_font(size, weight):
    for p in _LINUX_PATHS:
        if "Bold" in p and weight != "bold":
            continue
        if "Bold" not in p and weight == "bold":
            continue
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def load(size, weight="regular"):
    """weight: bold / regular / light。返回该字号下的 ImageFont。"""
    key = (weight, size)
    if key not in _CACHE:
        if sys.platform == "darwin":
            _CACHE[key] = _mac_font(size, weight)
        elif sys.platform == "win32":
            _CACHE[key] = _win_font(size, weight)
        else:
            _CACHE[key] = _linux_font(size, weight)
    return _CACHE[key]
