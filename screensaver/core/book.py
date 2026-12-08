# -*- coding: utf-8 -*-
"""数据下载与解析：多镜像回退 + 代理 + 指数退避重试，缓存为 entries.json。

数据源（按顺序回退）：
  1. cdn.jsdelivr.net / fastly.jsdelivr.net（gh/eternity4719/HowToLiveBetter@main）
  2. raw.githubusercontent.com（main / master）
  3. 本仓库 GitHub Pages 产物 cdyforever.github.io/how-to-live-better/index.html（兜底）

解析口径照抄仓库 build.py 的 parse()/parse_tags()/COST_W/ratio_of（L62-L129），
上游或 build.py 改动时需同步。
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

UPSTREAM = "eternity4719/HowToLiveBetter"
PAGES_URL = "https://cdyforever.github.io/how-to-live-better/index.html"

# 与 build.py L63-68 完全一致的口径
COST_W = {
    "钱": {"0": 0, "少": 1, "多": 2},
    "时间": {"少": 0, "中": 1, "多": 2},
    "毅力": {"否": 0, "些": 1, "是": 2},
}
RATIO_ORDER = {"极高": 0, "高": 1, "一般": 2}


# ---------------------------------------------------------------- 下载底层

def _opener(proxy: str) -> urllib.request.OpenerDirector:
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        handler = urllib.request.ProxyHandler(None)  # None = 沿用环境变量代理
    return urllib.request.build_opener(handler)


def fetch_text(urls, proxy="", retries=3, timeout=20):
    """按 urls 顺序尝试（镜像回退），整体循环 retries 轮，指数退避。

    返回 (text, 成功的 url)；全部失败抛 RuntimeError（附最后一次错误）。
    """
    last_err = None
    for attempt in range(max(1, retries)):
        for url in urls:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "LiveBetter-Saver/1.0"})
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


def raw_urls(path: str, branches=("main", "master")):
    """同一文件在多个镜像上的候选地址，越靠前越优先。"""
    enc = urllib.parse.quote(path)
    return [
        "https://cdn.jsdelivr.net/gh/%s@main/%s" % (UPSTREAM, enc),
        "https://fastly.jsdelivr.net/gh/%s@main/%s" % (UPSTREAM, enc),
        *("https://raw.githubusercontent.com/%s/%s/%s" % (UPSTREAM, b, enc) for b in branches),
    ]


def list_book_files(proxy="", retries=3):
    """枚举上游 book/ 目录下的 markdown 文件名（如 book/01-睡眠.md）。"""
    listing_urls = [
        "https://data.jsdelivr.com/v1/packages/gh/%s@main?structure=flat" % UPSTREAM,
    ]
    files = []
    try:
        text, _src = fetch_text(listing_urls, proxy, retries)
        for f in json.loads(text).get("files", []):
            name = f.get("name", "")
            if re.match(r"^/book/[0-9][0-9]-.*\.md$", name):
                files.append(name.lstrip("/"))
    except Exception:
        pass

    if not files:  # 列表 API 失败：退化成逐个探测 01..40
        probe = ["book/%02d.md" % n for n in range(1, 41)]

        def ok(path):
            try:
                fetch_text(raw_urls(path), proxy, 1, timeout=10)
                return path
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            for hit in pool.map(ok, probe):
                if hit:
                    files.append(hit)
    return sorted(files)


# ---------------------------------------------------------------- 解析
# 以下三个函数照抄 build.py L78-L129 的口径

def _parse_md(text):
    """解析上游单节 markdown，返回 (节标题, 条目列表)。"""
    title, entries, cur = "", [], None
    for ln in text.split("\n"):
        m = re.match(r"^#\s+(.*)$", ln)
        if m and not title:
            title = re.sub(r"^\d+\.\s*", "", m.group(1).strip())  # 「1. 不要早死」→「不要早死」
            continue
        m = re.match(r"^###\s+(\d+)\.\s*(.*)$", ln)
        if m:
            cur = {"no": int(m.group(1)), "title": m.group(2).strip(),
                   "tags_raw": None, "fields": {}, "last": None}
            entries.append(cur)
            continue
        if cur is None:
            continue
        mt = re.match(r"^<!--\s*成本标签:\s*(.*?)\s*-->", ln)
        if mt:
            cur["tags_raw"] = mt.group(1)
            continue
        mf = re.match(r"^-\s*(成本|说人话|收益|证据等级|来源|备注)：(.*)$", ln)
        if mf:
            cur["last"] = mf.group(1)
            cur["fields"][mf.group(1)] = mf.group(2).strip()
            continue
        if not ln.strip():
            cur["last"] = None
            continue
        if cur["last"]:
            cur["fields"][cur["last"]] += ln.strip()
    return title, entries


def _parse_tags(raw):
    if not raw:
        return {}
    return dict(re.findall(r"(钱|时间|毅力|收益|口径)=(\S+)", raw))


def ratio_of(t):
    try:
        cs = sum(COST_W[k][t[k]] for k in ("钱", "时间", "毅力"))
    except KeyError:
        return None
    lv = t.get("收益")
    if lv == "大":
        return "极高" if cs == 0 else ("高" if cs <= 2 else "一般")
    if lv == "中" and cs == 0:
        return "高"
    return "一般"


def _clean(s):
    """去掉 markdown 行内语法与链接，只留可读文本。"""
    s = re.sub(r"<https?://[^\s]+>", "", s or "")
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"https?://[^\s，。；）)]+", "", s)
    s = s.replace("**", "").replace("\\", "").strip()
    return s


# ---------------------------------------------------------------- Pages 兜底

def _parse_pages(html_text):
    """从本仓库 GitHub Pages 的 index.html 解析卡片（build.py render_entry 的产物）。"""
    sections = []
    # 每节是 <section id="sec-NN"> ... <h2>标题</h2>
    for sm in re.finditer(r"<section[^>]*>(.*?)</section>", html_text, re.S):
        body = sm.group(1)
        hm = re.search(r"<h2[^>]*>(.*?)</h2>", body, re.S)
        if not hm:
            continue
        sec_title = re.sub(r"<[^>]+>", "", hm.group(1)).strip()
        entries = []
        for cm in re.finditer(
                r'<article class="card"[^>]*data-grade="([^"]*)"[^>]*data-ratio="([^"]*)"[^>]*>'
                r'.*?<h3>(.*?)</h3>.*?<p class="plain">(.*?)</p>', body, re.S):
            grade, ratio, title, plain = cm.groups()
            title = _clean(re.sub(r"<[^>]+>", "", title))
            plain = _clean(re.sub(r"<[^>]+>", "", plain))
            if title:
                entries.append({"title": title, "desc": plain, "grade": grade or "?",
                                "ratio": ratio if ratio in RATIO_ORDER else None})
        if entries:
            sections.append({"title": sec_title, "entries": entries})
    return sections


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


def refresh(cfg, force=False, mirror=True):
    """下载全书并写 entries.json。成功返回 True；数据源全挂返回 False（不动旧缓存）。

    mirror=True 时优先用本仓库 books/better-life.json 整包镜像（gitflow 每日
    定时更新）；mirror=False 强制走原始上游链路（gitflow 任务自身抓取时用）。"""
    if mirror and _try_mirror(cfg, force=force):
        return True
    proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
    sections, source = [], ""

    try:
        files = list_book_files(proxy, retries)
        if files:
            def grab(path):
                text, src = fetch_text(raw_urls(path), proxy, retries)
                return path, text, src

            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(grab, p): p for p in files}
                got = {}
                for fut in as_completed(futures):
                    try:
                        p, text, src = fut.result()
                        got[p] = (text, src)
                    except Exception:
                        pass
            if got:
                first_src = next(iter(got.values()))[1]
                source = ("jsdelivr" if "jsdelivr" in first_src
                          else "github" if "githubusercontent" in first_src else first_src)
                for path in sorted(got):
                    sec_title, entries = _parse_md(got[path][0])
                    if not entries:
                        continue
                    items = []
                    for e in entries:
                        t = _parse_tags(e["tags_raw"])
                        items.append({
                            "no": e["no"],
                            "title": _clean(e["title"]),
                            "desc": _clean(e["fields"].get("说人话", ""))
                                    or _clean(e["fields"].get("收益", "")),
                            "grade": (e["fields"].get("证据等级") or "?").strip()[:1],
                            "ratio": ratio_of(t),
                        })
                    m = re.match(r"book/(\d+)-", path)
                    sections.append({"no": int(m.group(1)) if m else 0,
                                     "title": sec_title or path, "entries": items})
    except Exception:
        pass

    if not sections:  # markdown 链路全挂 → GitHub Pages 兜底
        try:
            text, src = fetch_text([PAGES_URL], proxy, retries)
            for i, sec in enumerate(_parse_pages(text), 1):
                sec["no"] = i
                sections.append(sec)
            source = "github-pages"
        except Exception:
            return False

    sections.sort(key=lambda s: s.get("no", 0))
    cache = {"updated": time.time(), "source": source, "sections": sections}
    tmp = config.CACHE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    tmp.replace(config.CACHE_PATH)
    cfg["last_data_check"] = time.time()
    config.save(cfg)
    return True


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
