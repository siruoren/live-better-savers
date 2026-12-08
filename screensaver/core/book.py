# -*- coding: utf-8 -*-
"""人生指南数据下载：只从本仓库 books/better-life.json 整包镜像下载并缓存。

镜像由 gitflow 每日定时任务（scripts/update_books.py，上游地址在该脚本内维护）
从原始上游抓取后提交；屏保端用 updated/gitflow_updated 判断本地缓存是否需要更新。
"""
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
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

# 本仓库 books/ 目录的整包镜像（gitflow 每日定时从上游更新后提交）
MIRROR_REPO = "siruoren/live-better-savers"


# ---------------------------------------------------------------- 缓存与刷新

def _try_mirror(cfg, force=False):
    """优先从本仓库 books/ 镜像拉取整包 JSON（一次请求代替全书逐文件抓取）。

    镜像里的 updated/gitflow_updated 是 gitflow 每日定时任务的更新时间：
    本地缓存不比镜像旧 → 无需更新，跳过；镜像更新 → 直接作为本地缓存。
    失败返回 False（回退到原抓取链路）。"""
    try:
        text, _src = fetch_text(mirror_urls(), cfg.get("proxy", ""), cfg.get("retries", 3))
        data = json.loads(text)
        secs = data.get("sections")
        if not secs:
            return False
        remote_ts = float(data.get("updated") or 0) or time.time()
        if not force:
            try:
                local = json.loads(config.CACHE_PATH.read_text(encoding="utf-8"))
                if float(local.get("updated") or 0) >= remote_ts:
                    return True  # 本地已是最新（gitflow 时间判断），无需更新
            except Exception:
                pass
        cache = {"updated": remote_ts,
                 "gitflow_updated": float(data.get("gitflow_updated") or remote_ts),
                 "source": "repo-mirror", "sections": secs}
        tmp = config.CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(config.CACHE_PATH)
        cfg["last_data_check"] = time.time()
        config.save(cfg)
        return True
    except Exception:
        return False


def mirror_urls():
    enc = "books/better-life.json"
    return [
        "https://cdn.jsdelivr.net/gh/%s@main/%s" % (MIRROR_REPO, enc),
        "https://fastly.jsdelivr.net/gh/%s@main/%s" % (MIRROR_REPO, enc),
        "https://raw.githubusercontent.com/%s/main/%s" % (MIRROR_REPO, enc),
    ]


def refresh(cfg, force=False):
    """从本仓库 books/better-life.json 镜像下载人生指南并写 entries.json。

    镜像由 gitflow 每日定时任务从上游更新后提交（上游地址在 scripts/update_books.py）。
    本地缓存不比镜像旧 → 跳过；镜像不可用 → 返回 False（保留旧缓存）。"""
    return _try_mirror(cfg, force=force)


def refresh_if_stale(cfg, max_age_seconds=86400):
    """惰性自动更新：超过 max_age 才在后台线程刷新（书 + 法律）；失败静默。"""
    if not config.data_is_stale(cfg, max_age_seconds):
        return False

    def work():
        try:
            refresh(cfg)
        except Exception:
            pass
        try:
            from core import laws
            laws.refresh(cfg)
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
        laws.refresh(cfg, force=True)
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
