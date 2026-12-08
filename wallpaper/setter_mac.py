# -*- coding: utf-8 -*-
"""macOS 设桌面壁纸：NSWorkspace 逐屏设置。

同一 URL 重复设置可能不刷新，用 a/b 双文件轮换规避；轮换状态存
wallpaper_flip.json，重启后依然交替。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))

from core import config  # noqa: E402

_FLIP_FILE = config.app_dir() / "wallpaper_flip.json"


def _next_flip():
    try:
        counter = int(json.loads(_FLIP_FILE.read_text()) .get("n", 0))
    except Exception:
        counter = 0
    counter += 1
    try:
        _FLIP_FILE.write_text(json.dumps({"n": counter % 1000}))
    except Exception:
        pass
    return counter


def _save_jpeg(img, tag: str, flip: int) -> Path:
    path = config.app_dir() / ("wallpaper_current_%s_%s.jpg" % (tag, "a" if flip % 2 else "b"))
    img.save(path, "JPEG", quality=90)
    return path


def apply(images):
    """images 按屏幕顺序；多于屏幕数时截断，少于时复用最后一张贴所有屏。"""
    from AppKit import NSWorkspace, NSScreen
    from Foundation import NSURL

    screens = NSScreen.screens()
    flip = _next_flip()
    ws = NSWorkspace.sharedWorkspace()
    for i, screen in enumerate(screens):
        img = images[min(i, len(images) - 1)]
        path = _save_jpeg(img, str(i), flip)
        url = NSURL.fileURLWithPath_(str(path))
        ok, err = ws.setDesktopImageURL_forScreen_options_error_(url, screen, None, None)
        if not ok:
            raise RuntimeError("设置屏幕 %d 壁纸失败: %s" % (i, err))
