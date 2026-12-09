# -*- coding: utf-8 -*-
"""书数据下载：按本仓库 books/savers_books.list 清单增量下载并缓存。

清单由 gitflow 每日定时任务（scripts/update_books.py，上游地址在该脚本内维护）
生成，头部记录整体更新时间。人生指南与法律的下载解析逻辑一致，统一在本模块：
  book/better-life.json → 人生指南整包（写 entries.json）
  law/部名.json         → 每部法律一个文件（合并写 laws.json）
屏保端先下载清单对比时间，有更新的文件才逐个下载；core/laws.py 只负责
法律 markdown 解析与缓存读取。
"""
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import config  # noqa: E402


# ---------------------------------------------------------------- 下载底层

def _opener(proxy: str) -> urllib.request.OpenerDirector:
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        handler = urllib.request.ProxyHandler(None)  # None = 沿用环境变量代理
    return urllib.request.build_opener(handler)


def fetch_text(urls, proxy="", retries=3, timeout=20, headers=None):
    """按 urls 顺序尝试（镜像回退），整体循环 retries 轮，指数退避。

    返回 (text, 成功的 url)；全部失败抛 RuntimeError（附最后一次错误）。
    """
    base_headers = {"User-Agent": "LiveBetter-Saver/1.0"}
    if headers:
        base_headers.update(headers)
    last_err = None
    for attempt in range(max(1, retries)):
        for url in urls:
            try:
                req = urllib.request.Request(url, headers=base_headers)
                with _opener(proxy).open(req, timeout=timeout) as resp:
                    return resp.read().decode("utf-8", "replace"), url
            except Exception as e:  # 网络/代理/404 都算失败，换下一个源
                last_err = e
        if attempt < retries - 1:
            time.sleep(min(2 ** attempt, 8))
    raise RuntimeError("%s（共 %s 轮 × %d 个源）" % (last_err, retries, len(urls)))


# ---------------------------------------------------------------- 镜像地址

# 本仓库 books/ 目录的镜像（gitflow 每日定时从上游更新后提交）：
#   savers_books.list        清单（# updated: 整体时间；每行 文件名|更新时间）
#   book/better-life.json    高性价比人生指南整包（一本书）
#   law/部名.json            每部法律一个文件（一本书）
MIRROR_REPO = "siruoren/live-better-savers"
BOOK_FILE = "book/better-life.json"
LAW_DIR = "law/"
LAW_REPO = "risshun/Chinese_Laws"  # 法律上游仓库（仅作缓存信息记录）


def manifest_urls():
    enc = "savers_books.list"
    return [
        "https://cdn.jsdelivr.net/gh/%s@main/books/%s" % (MIRROR_REPO, enc),
        "https://fastly.jsdelivr.net/gh/%s@main/books/%s" % (MIRROR_REPO, enc),
        "https://raw.githubusercontent.com/%s/main/books/%s" % (MIRROR_REPO, enc),
    ]


def file_urls(fn):
    """清单内相对 books/ 的文件名 → 多镜像候选地址（中文文件名需转义）。"""
    enc = urllib.parse.quote(fn)
    return [
        "https://cdn.jsdelivr.net/gh/%s@main/books/%s" % (MIRROR_REPO, enc),
        "https://fastly.jsdelivr.net/gh/%s@main/books/%s" % (MIRROR_REPO, enc),
        "https://raw.githubusercontent.com/%s/main/books/%s" % (MIRROR_REPO, enc),
    ]


def fetch_manifest(proxy="", retries=3):
    """下载并解析 savers_books.list → (整体更新时间, {文件名: 文件更新时间})。"""
    text, _src = fetch_text(manifest_urls(), proxy, retries)
    updated, files = 0.0, {}
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("# updated:"):
            try:
                updated = float(ln.split(":", 1)[1].strip())
            except (ValueError, IndexError):
                pass
        elif ln and not ln.startswith("#") and "|" in ln:
            fn, ts = ln.split("|", 1)
            try:
                files[fn.strip()] = float(ts.strip())
            except ValueError:
                pass
    if not files:
        raise RuntimeError("savers_books.list 内容无效")
    return (updated or time.time()), files


# ---------------------------------------------------------------- 缓存与刷新

def refresh(cfg, force=False):
    """按 savers_books.list 清单增量更新全部书缓存（人生指南 + 法律）。

    清单由 gitflow 每日定时任务生成并提交到本仓库。流程：下载清单 → 与本地
    记录的各文件更新时间对比 → 只下载有更新的文件 → 分别写人生指南缓存
    （entries.json）与法律缓存（laws.json）。缓存 updated = 清单整体更新时间
    （配置界面显示的「数据更新时间」即此值）。清单不可达 → 返回 False。
    """
    return _try_mirror(cfg, force=force)


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _sync_book(cfg, mts, files, force=False):
    """人生指南：better-life.json 整包，文件时间不比清单旧 → 跳过。"""
    ts = files.get(BOOK_FILE)
    if not ts:
        return False
    old_files = (_read_json(config.CACHE_PATH).get("files") or {})
    if not force and old_files.get(BOOK_FILE, 0) >= ts:
        return True
    try:
        text, _src = fetch_text(file_urls(BOOK_FILE), cfg.get("proxy", ""),
                                cfg.get("retries", 3))
        secs = json.loads(text).get("sections")
        if not secs:
            return False
        _write_json(config.CACHE_PATH,
                    {"updated": mts, "gitflow_updated": mts,
                     "source": "repo-mirror", "sections": secs,
                     "files": {BOOK_FILE: ts}})
        return True
    except Exception:
        return False


def _sync_laws(cfg, mts, files, force=False):
    """法律：law/ 目录下每部法律一个 JSON，逐文件对比清单时间增量下载。

    有更新的文件并行下载（多镜像重试在各文件内部完成）；单个文件失败时保留
    该法律旧节数据，且其清单时间戳不写入缓存 → 下一轮自动重试，不会卡死。
    部分失败时缓存 updated 沿用旧值，界面「数据更新时间」不虚报。
    全部失败且无旧数据 → False。
    """
    law_files = {fn: ts for fn, ts in files.items() if fn.startswith(LAW_DIR)}
    if not law_files:
        return False
    proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
    old = _read_json(config.LAWS_CACHE_PATH)
    old_secs = old.get("sections") or []
    old_files = old.get("files") or {}
    todo = sorted(fn for fn, ts in law_files.items()
                  if force or old_files.get(fn, 0) < ts)
    gone = sorted(fn for fn in old_files
                  if fn.startswith(LAW_DIR) and fn not in law_files)
    if not todo and not gone:  # 本地已是最新（按清单时间对比）
        if old and float(old.get("updated") or 0) != mts:
            old.update(updated=mts, gitflow_updated=mts, files=law_files)
            _write_json(config.LAWS_CACHE_PATH, old)
        return True
    # 旧整包缓存（无 file 标记）的节由 law/*.json 全量替代，直接丢弃，避免重复；
    # 带文件标记的旧节按增量保留（todo 中的由下载结果/旧数据回退补回）
    secs = [s for s in old_secs
            if s.get("file") and s.get("file") not in todo and s.get("file") not in gone]

    # 并行下载有更新的法律文件（清单驱动：内容未变的文件清单时间不变，天然跳过）
    results, failed = {}, 0
    if todo:
        def grab(fn):
            text, _src = fetch_text(file_urls(fn), proxy, retries, timeout=20)
            got = json.loads(text).get("sections") or []
            if not got:
                raise RuntimeError("空文件")
            return [dict(s, file=fn) for s in got]

        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(grab, fn): fn for fn in todo}
            for fut in as_completed(futs):
                fn = futs[fut]
                try:
                    results[fn] = fut.result()
                except Exception:
                    failed += 1

    for fn in todo:  # 按 todo 顺序合并，保证缓存结构稳定
        if fn in results:
            secs.extend(results[fn])
        else:
            secs.extend(s for s in old_secs if s.get("file") == fn)
    if failed and not any(s.get("file") in todo for s in secs):
        return False  # 全部下载失败且无旧数据可回退
    secs.sort(key=lambda s: s.get("no", 0))
    # 失败文件的清单时间戳记 0：下一轮对比仍命中，自动重试；成功/未变的照常记录
    store_files = {fn: (0 if fn in todo and fn not in results else ts)
                   for fn, ts in law_files.items()}
    _write_json(config.LAWS_CACHE_PATH,
                {"updated": (float(old.get("updated") or 0) if failed else mts),
                 "gitflow_updated": mts, "source": "repo-mirror",
                 "repo": LAW_REPO, "laws": len(law_files),
                 "sections": secs, "files": store_files})
    return True


def _try_mirror(cfg, force=False):
    """清单驱动的统一增量更新；清单不可达 → False，否则尽力同步两类书。"""
    try:
        proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
        mts, files = fetch_manifest(proxy, retries)
    except Exception:
        return False
    book_ok = _sync_book(cfg, mts, files, force=force)
    law_ok = _sync_laws(cfg, mts, files, force=force)
    if book_ok or law_ok:
        cfg["last_data_check"] = time.time()
        config.save(cfg)
    return book_ok or law_ok


def refresh_if_stale(cfg, max_age_seconds=86400):
    """惰性自动更新：超过 max_age 才在后台线程刷新（书 + 法律）；失败静默。"""
    if not config.data_is_stale(cfg, max_age_seconds):
        return False

    def work():
        try:
            refresh(cfg)  # 清单驱动，人生指南 + 法律一次完成
        except Exception:
            pass

    threading.Thread(target=work, daemon=True).start()
    return True


def load_cache():
    """读取本地缓存；无缓存或损坏时回退到打包内置的离线种子数据。"""
    try:
        return json.loads(config.CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    bundled = config.bundled_data_dir()
    if bundled:
        try:
            return json.loads((bundled / "entries.json").read_text(encoding="utf-8"))
        except Exception:
            pass
    return None


def load_all_caches():
    """(书缓存, 法律缓存)；法律缓存可为 None（未启用/未下载）。"""
    laws_cache = None
    try:
        from core import laws
        laws_cache = laws.load_laws_cache()
    except Exception:
        pass
    return load_cache(), laws_cache


def pick(cfg=None, cache=None, laws_cache=None):
    """便捷入口：按配置从启用的数据源取条目列表。"""
    if cache is None:
        cache, laws_cache = load_all_caches()
    return pick_entries(cache, cfg, laws_cache)


def law_group_of(title: str) -> str:
    """法律节标题 → 部名（组名）：「民法典 · 第一编 总则」→「民法典」。

    无「·」的标题（无编/章的法律）整个标题即组名。
    """
    return (title or "").split("·")[0].strip()


def pick_entries(cache, cfg, laws_cache=None):
    """按配置勾选的节过滤条目；未勾选（空）则取该源全部。

    数据源开关与勾选来自 cfg["sources"]：
      {book: {enabled, sections},
       laws: {enabled, sections, groups: {法律短名: {enabled, sections}}}}
    laws.groups 非空时按部过滤（组内 sections 为空 = 该部全部显示）；
    groups 为空沿用旧的扁平 sections 逻辑（旧配置零迁移成本）。
    旧配置（只有顶层 sections）由 config.normalize_sources 迁移。
    """
    sources = config.normalize_sources(cfg or {})
    out = []

    def take(cache_data, src_key, sections_key="sections"):
        src = sources.get(src_key, {})
        groups = src.get("groups") or {}
        if src_key == "laws" and groups:
            for sec in (cache_data or {}).get(sections_key, []):
                g = groups.get(law_group_of(sec.get("title", "")))
                if not (g and g.get("enabled")):
                    continue
                wanted = set(g.get("sections") or [])
                no = sec.get("no")
                if wanted and no not in wanted:
                    continue
                for e in sec.get("entries", []):
                    out.append(dict(e, section_no=no,
                                    section_title=sec.get("title", ""),
                                    source=src_key))
            return
        if not src.get("enabled"):
            return
        wanted = set(src.get("sections") or [])
        for sec in (cache_data or {}).get(sections_key, []):
            no = sec.get("no")
            if wanted and no not in wanted:
                continue
            for e in sec.get("entries", []):
                out.append(dict(e, section_no=no,
                                section_title=sec.get("title", ""),
                                source=src_key))

    take(cache, "book")
    take(laws_cache, "laws")
    return out


# ---------------------------------------------------------------- 自检 CLI

def main():
    import argparse
    ap = argparse.ArgumentParser(description="数据链路自检")
    ap.add_argument("--check", action="store_true", help="强制刷新并打印统计")
    ap.add_argument("--proxy", default="", help="临时代理，如 http://127.0.0.1:7890")
    args = ap.parse_args()

    cfg = config.load()
    if args.proxy:
        cfg["proxy"] = args.proxy
    t0 = time.time()
    ok = refresh(cfg, force=True)
    cache = load_cache()
    laws_cache = None
    try:
        from core import laws
        laws_cache = laws.load_laws_cache()
    except Exception:
        pass
    if not ok or not cache:
        print("FAIL：所有数据源均不可用，耗时 %.1fs" % (time.time() - t0))
        sys.exit(1)
    secs = cache.get("sections", [])
    total = sum(len(s.get("entries", [])) for s in secs)
    lsecs = (laws_cache or {}).get("sections", [])
    ltotal = sum(len(s.get("entries", [])) for s in lsecs)
    print("OK：命中源=%s  节=%d  条目=%d  法律=%d节/%d条  耗时=%.1fs"
          % (cache.get("source"), len(secs), total, len(lsecs), ltotal,
             time.time() - t0))
    for s in secs[:5]:
        print("  %02d %-20s %d 条" % (s["no"], s["title"][:20], len(s["entries"])))


if __name__ == "__main__":
    main()
