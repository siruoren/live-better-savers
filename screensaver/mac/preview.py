# -*- coding: utf-8 -*-
"""开发预览入口：直接复用独立 helper 进程的放映逻辑（源码模式运行）。

用法（在 screensaver/ 目录下）：
    .venv/bin/python mac/preview.py               # 全屏放映，任意键鼠退出
    .venv/bin/python mac/preview.py --settings    # 只打开设置窗口
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if __name__ == "__main__":
    from mac import helper
    helper.main()
