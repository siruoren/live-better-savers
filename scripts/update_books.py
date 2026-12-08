# -*- coding: utf-8 -*-
"""gitflow 每日定时任务：从原始上游源抓取最新数据，写入仓库 books/ 目录。

输出（与屏保缓存相同的 JSON 结构，另加 gitflow_updated 时间戳）：
  books/better-life.json  人生指南（上游：eternity4719/HowToLiveBetter）
  books/laws.json         法律（上游：risshun/Chinese_Laws）

屏保运行时优先从本仓库镜像下载这两份 JSON，并用其中的 updated/
gitflow_updated 时间判断本地缓存是否需要更新。
用法：python scripts/update_books.py（CI 定时任务与本地手动均可用）
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "screensaver"))

from core import book, config, laws  # noqa: E402


def main():
    books_dir = ROOT / "books"
    books_dir.mkdir(exist_ok=True)
    now = int(time.time())
    ok = True
    cfg = config.load()

    # mirror=False：gitflow 任务必须抓原始上游，否则会抓到仓库自身的旧镜像
    if book.refresh(cfg, force=True, mirror=False):
        cache = book.load_cache() or {}
        cache["gitflow_updated"] = now
        (books_dir / "better-life.json").write_text(
            json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        n = sum(len(s.get("entries", [])) for s in cache.get("sections", []))
        print("better-life.json: %d sections / %d entries"
              % (len(cache.get("sections", [])), n))
    else:
        ok = False
        print("better-life refresh FAILED")

    if laws.refresh(cfg, force=True, mirror=False):
        lcache = laws.load_laws_cache() or {}
        lcache["gitflow_updated"] = now
        (books_dir / "laws.json").write_text(
            json.dumps(lcache, ensure_ascii=False, indent=1), encoding="utf-8")
        ln = sum(len(s.get("entries", [])) for s in lcache.get("sections", []))
        print("laws.json: %d sections / %d entries"
              % (len(lcache.get("sections", [])), ln))
    else:
        ok = False
        print("laws refresh FAILED")

    if not ok:
        print("update_books: FAILED (cache untouched)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
