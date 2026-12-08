# -*- coding: utf-8 -*-
"""动态桌面壁纸入口（macOS / Windows 双平台）。

用法：
    python main.py --once   # 渲染一次并立即设置桌面壁纸后退出
    python main.py          # 常驻后台：按配置间隔定时更换壁纸
"""
import argparse
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))          # wallpaper 自身模块
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))  # 复用 core

from core import config  # noqa: E402
import runner  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="LiveBetter 动态桌面壁纸")
    parser.add_argument("--once", action="store_true",
                        help="渲染并立即设置一次桌面壁纸后退出")
    args = parser.parse_args()

    if args.once:
        cfg = config.load()
        try:
            runner.change_now(cfg)
            print("壁纸已更新")
        except Exception:
            traceback.print_exc()
            sys.exit(1)
        return

    runner.run_forever()


if __name__ == "__main__":
    main()
