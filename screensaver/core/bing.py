# -*- coding: utf-8 -*-
"""Bing 每日壁纸下载，按日期缓存；失败沿用旧图，最终兜底返回 None（用纯色渐变底）。"""
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import config  # noqa: E402
from core.book import fetch_text  # noqa: E402

APIS = [
    "https://cn.bing.com/HPImageArchive.aspx?format=js&idx=0&n=1&mkt=zh-CN",
    "https://www.bing.com/HPImageArchive.aspx?format=js&idx=0&n=1&mkt=zh-CN",
]


def _today():
    import time
    return time.strftime("%Y%m%d")


def cached_wallpaper():
    """返回最新可用壁纸：优先用户缓存目录，其次打包内置的离线种子。"""
    try:
        files = sorted(config.app_dir().glob("wallpaper_*.jpg"))
    except Exception:
        files = []
    if not files:
        bundled = config.bundled_data_dir()
        if bundled and (bundled / "wallpaper.jpg").exists():
            return {"path": bundled / "wallpaper.jpg", "date": "",
                    "copyright": "", "title": ""}
        return None
    path = files[-1]
    m = re.match(r"wallpaper_(\d{8})", path.name)
    return {"path": path, "date": m.group(1) if m else "", "copyright": "", "title": ""}


def get_wallpaper(cfg, force=False):
    """获取当日 Bing 壁纸。

    返回 {"path", "date", "copyright", "title"}；完全失败时退回最近一次缓存，
    从未缓存成功过则返回 None（渲染层自动用深色渐变底）。
    """
    today = _today()
    if not force and cfg.get("last_wallpaper_date") == today:
        for p in config.app_dir().glob("wallpaper_%s*.jpg" % today):
            return {"path": p, "date": today, "copyright": "", "title": ""}

    meta = None
    try:
        text, _src = fetch_text(APIS, cfg.get("proxy", ""), cfg.get("retries", 3), timeout=15)
        img = json.loads(text)["images"][0]
        url = img["url"]
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = "https://cn.bing.com" + url
        meta = {"date": img.get("startdate", today), "copyright": img.get("copyright", ""),
                "title": img.get("title", ""), "url": url}
    except Exception:
        meta = None

    if meta:
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(
                    {"http": cfg["proxy"], "https": cfg["proxy"]} if cfg.get("proxy") else None))
            # 优先 Bing 原生 UHD 原图（3840×2160）：id 参数内 _1920x1080.jpg → _UHD.jpg，
            # 失败回退 API 默认的 1920×1080 版
            uhd_url = re.sub(r"(id=[^&]*?)_\d+x\d+\.jpg", r"\1_UHD.jpg", meta["url"])
            data = None
            for u in (uhd_url, meta["url"]):
                try:
                    req = urllib.request.Request(u, headers={"User-Agent": "LiveBetter-Saver/1.0"})
                    got = opener.open(req, timeout=30).read()
                    if got[:3] == b"\xff\xd8\xff" or got[:10].startswith(b"\x89PNG"):
                        data = got
                        break
                except Exception:
                    pass
            if data:
                path = config.app_dir() / ("wallpaper_%s.jpg" % meta["date"])
                path.write_bytes(data)
                cfg["last_wallpaper_date"] = meta["date"]
                config.save(cfg)
                return {"path": path, "date": meta["date"],
                        "copyright": meta["copyright"], "title": meta["title"]}
        except Exception:
            pass

    return cached_wallpaper()
