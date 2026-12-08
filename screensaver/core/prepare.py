# -*- coding: utf-8 -*-
"""构建前的离线种子准备（build_mac.sh / build_win.bat 会自动调用）。

从最新数据源拉取人生指南 + 法律（Chinese_Laws）与当日 Bing 壁纸，写入 screensaver/data/：
  - entries.json  人生指南精简结构：只含条目标题和描述
  - laws.json     法律精简结构：编/章为大类，条为条目（只含标题和描述）
  - wallpaper.jpg 当日壁纸
打包进 .saver / .scr 后，安装即可离线使用；运行后后台异步更新并缓存到
用户目录，再用最新在线资源热替换。全部失败时跳过（不阻塞构建）。
"""
import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import bing, book, config, laws  # noqa: E402


def main():
    data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    cfg = config.load()
    try:
        book.refresh(cfg, force=True)
    except Exception as e:
        print("refresh skip:", e)

    cache = book.load_cache()
    if cache and cache.get("sections"):
        slim = {"updated": int(time.time()),  # 打包时间：首次安装显示的更新时间
                "sections": [
            {"no": sec.get("no", i),
             "title": sec.get("title", ""),
             "entries": [{"title": e.get("title", ""), "desc": e.get("desc", "")}
                         for e in sec.get("entries", [])]}
            for i, sec in enumerate(cache["sections"], 1)]}
        (data_dir / "entries.json").write_text(
            json.dumps(slim, ensure_ascii=False), encoding="utf-8")
        n = sum(len(s["entries"]) for s in slim["sections"])
        # 注意：Windows CI 控制台是 cp1252，这里只能打印 ASCII
        print("seed entries: %d sections / %d items" % (len(slim["sections"]), n))
    else:
        print("no entries cache, skip entries.json")

    try:
        laws.refresh(cfg, force=True)
    except Exception as e:
        print("laws refresh skip:", e)
    lcache = laws.load_laws_cache()
    if lcache and lcache.get("sections"):
        lslim = {"updated": int(time.time()),  # 打包时间：首次安装显示的更新时间
                 "sections": [
            {"no": sec.get("no"),
             "title": sec.get("title", ""),
             "entries": [{"title": e.get("title", ""), "desc": e.get("desc", "")}
                         for e in sec.get("entries", [])]}
            for sec in lcache["sections"]]}
        (data_dir / "laws.json").write_text(
            json.dumps(lslim, ensure_ascii=False), encoding="utf-8")
        ln = sum(len(s["entries"]) for s in lslim["sections"])
        print("seed laws: %d sections / %d items" % (len(lslim["sections"]), ln))
    else:
        print("no laws cache, skip laws.json")

    try:
        wp = bing.get_wallpaper(cfg, force=True)
        if wp:
            shutil.copy(wp["path"], data_dir / "wallpaper.jpg")
            print("seed wallpaper:", wp["path"].name)
        else:
            print("no wallpaper, skip wallpaper.jpg")
    except Exception as e:
        print("wallpaper skip:", e)


if __name__ == "__main__":
    main()
