# -*- coding: utf-8 -*-
"""条目池：加载屏保同一套数据源（人生指南 + 法律）。

复用 screensaver/win/saver.py 的 ensure_entries 逻辑，但无 GUI：
有缓存直接用 + 后台惰性刷新；无缓存时限时等待首次下载。
"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))

from core import book  # noqa: E402


def placeholder_entry():
    """完全无数据时的占位内容。"""
    return {"no": 0, "title": "好好生活", "desc": "暂时没有取到内容：请检查网络，"
            "或在屏保设置里配置代理后点「立即更新数据」。", "grade": "-", "ratio": None,
            "section_title": "", "section_no": 0}


def ensure_entries(cfg, wait_seconds=25):
    """取条目列表；无缓存时同步等首次下载（限时），失败返回空列表。"""
    entries = book.pick(cfg)
    if entries:
        book.refresh_if_stale(cfg)  # 后台惰性更新，不打断壁纸更换
        return entries

    def download():
        try:
            book.refresh(cfg)
        except Exception:
            pass
        try:
            from core import laws
            laws.refresh(cfg)
        except Exception:
            pass

    t = threading.Thread(target=download, daemon=True)
    t.start()
    t.join(wait_seconds)
    return book.pick(cfg)
