# -*- coding: utf-8 -*-
"""常驻调度循环：到点换壁纸，异常只记日志，进程不死。

每轮 tick（20 秒）：
1. 重读 config.json（屏保设置窗口改了条目/勾选/模糊等立即热生效）
2. wallpaper.enabled 为 False 时不动作
3. 距 last_change_iso 达 interval_minutes（或首次运行 / 分辨率变化）才执行更换
"""
import datetime
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))

from core import bing, config  # noqa: E402
from wallpaper import entry_pool, render_wallpaper, screen_size, setter  # noqa: E402

TICK_SECONDS = 20
_LOG = config.app_dir() / "wallpaper.log"


def log(msg: str) -> None:
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _parse_iso(s: str) -> float:
    try:
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def _pick_entry(entries, state):
    """随机/顺序选条目：随机时避免重复，顺序时递增轮播。"""
    n = len(entries)
    if n <= 1:
        return 0
    cfg = state["cfg"]
    if cfg.get("shuffle", True):
        return (state["index"] + 1 + random.randrange(n - 1)) % n
    return (state["index"] + 1) % n


def change_now(cfg=None) -> None:
    """立即执行一次：取壁纸 → 取条目 → 渲染 → 设桌面壁纸 → 记录时间。"""
    if cfg is None:
        cfg = config.load()
    state = {"cfg": cfg, "index": -1}

    sizes = screen_size.screen_sizes(cfg)
    wp = bing.get_wallpaper(cfg)
    entries = entry_pool.ensure_entries(cfg)
    if not entries:
        entries = [entry_pool.placeholder_entry()]

    # 每个屏幕渲染一张（Windows 为单图铺所有屏）
    state["index"] = random.randrange(len(entries)) if cfg.get("shuffle", True) else 0
    idx = state["index"]
    paths = []
    for size in sizes:
        img = render_wallpaper.render_wallpaper(entries[idx], size, cfg,
                                                wp.get("path") if wp else None)
        paths.append(setter.save_rendered(img))
    setter.set_wallpaper(paths)

    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    config.set_wallpaper_settings(cfg, {"last_change_iso": stamp})
    config.save(cfg)
    log("壁纸已更换: entry=%s size=%s" % (entries[idx].get("title", "?"),
                                          sizes[0] if sizes else "?"))


def run_forever() -> None:
    log("动态壁纸常驻进程启动 (pid=%d)" % os.getpid())
    state = {"cfg": None, "index": -1, "last_sizes": None}

    while True:
        try:
            cfg = config.load()
            state["cfg"] = cfg
            wp_cfg = config.wallpaper_settings(cfg)
            if not wp_cfg["enabled"]:
                time.sleep(TICK_SECONDS)
                continue

            due = False
            last_ts = _parse_iso(wp_cfg.get("last_change_iso") or "")
            if last_ts <= 0:
                due = True  # 首次运行
            elif time.time() - last_ts >= wp_cfg["interval_minutes"] * 60:
                due = True

            sizes = screen_size.screen_sizes(cfg)
            if state["last_sizes"] is not None and sizes != state["last_sizes"]:
                due = True  # 分辨率 / 屏幕数量变化
            state["last_sizes"] = sizes

            if due:
                entries = entry_pool.ensure_entries(cfg)
                if entries:
                    idx = _pick_entry(entries, state)
                    state["index"] = idx
                    wp = bing.get_wallpaper(cfg)
                    paths = []
                    for size in sizes:
                        img = render_wallpaper.render_wallpaper(
                            entries[idx], size, cfg,
                            wp.get("path") if wp else None)
                        paths.append(setter.save_rendered(img))
                    setter.set_wallpaper(paths)
                    stamp = datetime.datetime.now().isoformat(timespec="seconds")
                    config.set_wallpaper_settings(cfg, {"last_change_iso": stamp})
                    config.save(cfg)
                    log("壁纸已更换: %s" % entries[idx].get("title", "?"))
                else:
                    log("无可用条目，本轮跳过")
        except Exception as exc:
            try:
                log("tick 异常: %r" % (exc,))
            except Exception:
                pass
        time.sleep(TICK_SECONDS)
