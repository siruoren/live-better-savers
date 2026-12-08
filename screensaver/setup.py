# -*- coding: utf-8 -*-
"""py2app 构建脚本：产出独立放映/设置进程 dist/LiveBetterHelper.app。

用法（在 screensaver/ 目录下）：
    python3 setup.py py2app

.saver 薄壳本体是纯 Objective-C（mac/native_saver.m，由 build_mac.sh 用
clang 编译），宿主进程不运行任何 Python；Python 侧（core/ + 本 helper）
全部在隔离的 helper 进程里跑。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from setuptools import setup  # noqa: E402

APP = ["mac/helper.py"]

OPTIONS = {
    "py2app": {
        "plist": {
            "CFBundleName": "LiveBetterHelper",
            "CFBundleDisplayName": "好好生活屏保",
            "CFBundleIdentifier": "org.howtolivebetter.helper",
            "CFBundleVersion": "1.0.0",
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,
        },
        "packages": ["core", "mac"],
        "excludes": ["win", "tkinter", "pyinstaller"],
    },
}

setup(name="LiveBetterHelper", app=APP, options=OPTIONS,
      setup_requires=["py2app"])
