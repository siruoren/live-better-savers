# -*- coding: utf-8 -*-
"""py2app 构建脚本：产出无 Dock 图标的后台应用 dist/LiveBetterWallpaper.app。

用法（在 wallpaper/ 目录下）：
    python3 setup.py py2app

复用 screensaver/core 渲染管线：core 包（位于 ../screensaver）整体打进包内。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "screensaver"))

from setuptools import setup  # noqa: E402

APP = ["main.py"]

OPTIONS = {
    "py2app": {
        "plist": {
            "CFBundleName": "LiveBetterWallpaper",
            "CFBundleDisplayName": "好好生活壁纸",
            "CFBundleIdentifier": "org.howtolivebetter.wallpaper",
            "CFBundleVersion": "1.0.0",
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,   # 无 Dock 图标、无窗口，纯后台
        },
        "packages": ["core"],
        "excludes": ["win", "tkinter", "pyinstaller"],
    },
}

setup(name="LiveBetterWallpaper", app=APP, options=OPTIONS,
      setup_requires=["py2app"])
