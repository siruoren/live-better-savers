# -*- coding: utf-8 -*-
"""gitflow 每日定时任务：从原始上游源抓取最新数据，写入仓库 books/ 目录。

上游地址只在本脚本维护；屏保端（core/book.py、core/laws.py）只从本仓库
books/ 镜像下载，不直接访问上游。

输出结构（一本书一个 JSON + 清单文件 savers_books.list）：
  books/book/better-life.json  高性价比人生指南整包（上游：eternity4719/HowToLiveBetter）
  books/law/部名.json          每部法律一个文件（上游：risshun/Chinese_Laws）
  books/savers_books.list      清单：文件名|更新时间，头部 # updated: 为整体更新时间

屏保运行时先下载 savers_books.list 对比本地缓存时间，有更新的文件才逐个下载；
配置项显示的「数据更新时间」即清单内的更新时间。
用法：python scripts/update_books.py（CI 定时任务与本地手动均可用）
"""
import json
import re
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "screensaver"))

from core import book, config, laws  # noqa: E402

# ---------------------------------------------------------------- 上游地址

# 人生指南上游（markdown 按节存放于 book/ 目录，另有 GitHub Pages 产物兜底）
BOOK_UPSTREAM = "eternity4719/HowToLiveBetter"
BOOK_PAGES_URL = "https://cdyforever.github.io/how-to-live-better/index.html"

# 法律上游（按 宪法/基本法律/非基本法律 目录存放，master 分支）
LAW_UPSTREAM = "risshun/Chinese_Laws"
LAW_DIRS = ("宪法", "基本法律", "非基本法律")
# 目录列表 API 失败时的兜底清单（来自上游仓库 README，2026-12 现行版本）
LAW_FALLBACK_FILES = [
    "宪法/八二宪法（现行）.md",
    "基本法律/中华人民共和国民法典.md",
    "基本法律/民事诉讼法2021.md",
    "基本法律/国籍法.md",
    "非基本法律/中华人民共和国劳动法.md",
    "非基本法律/中华人民共和国劳动合同法.md",
    "非基本法律/中华人民共和国出境入境管理法.md",
    "非基本法律/中华人民共和国涉外民事关系法律适用法.md",
    "非基本法律/中华人民共和国反垄断法.md",
    "非基本法律/中华人民共和国企业破产法.md",
]


def up_raw_urls(repo, path, branches=("main", "master")):
    """同一文件在多个镜像上的候选地址，越靠前越优先。"""
    enc = book.urllib.parse.quote(path)
    return [
        "https://cdn.jsdelivr.net/gh/%s@%s/%s" % (repo, branches[0], enc),
        "https://fastly.jsdelivr.net/gh/%s@%s/%s" % (repo, branches[0], enc),
        *("https://raw.githubusercontent.com/%s/%s/%s" % (repo, b, enc)
          for b in branches),
    ]


# ---------------------------------------------------------------- 人生指南抓取

# 与上游 build.py L63-68 完全一致的口径
COST_W = {
    "钱": {"0": 0, "少": 1, "多": 2},
    "时间": {"少": 0, "中": 1, "多": 2},
    "毅力": {"否": 0, "些": 1, "是": 2},
}
RATIO_ORDER = {"极高": 0, "高": 1, "一般": 2}


def _gh_api_headers():
    """GitHub API 请求头：CI 环境用 GITHUB_TOKEN 提升限额。"""
    import os
    h = {"Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        h["Authorization"] = "Bearer %s" % tok
    return h


def list_book_files(proxy="", retries=3):
    """枚举上游 book/ 目录下的 markdown 文件名（如 book/01-睡眠.md）。

    jsdelivr 目录 API 有 CDN 缓存可能滞后；再并上 GitHub contents API 保证
    拿到最新文件清单（新章节不会漏）。"""
    listing_urls = [
        "https://data.jsdelivr.com/v1/packages/gh/%s@main?structure=flat" % BOOK_UPSTREAM,
    ]
    files = []
    try:
        text, _src = book.fetch_text(listing_urls, proxy, retries)
        for f in json.loads(text).get("files", []):
            name = f.get("name", "")
            if re.match(r"^/book/[0-9][0-9]-.*\.md$", name):
                files.append(name.lstrip("/"))
    except Exception:
        pass

    try:  # GitHub contents API（最新，不受 jsdelivr 缓存影响）
        text, _src = book.fetch_text(
            ["https://api.github.com/repos/%s/contents/book" % BOOK_UPSTREAM],
            proxy, retries, headers=_gh_api_headers())
        for f in json.loads(text):
            n = str(f.get("name", ""))
            if re.match(r"^[0-9][0-9]-.*\.md$", n):
                p = "book/%s" % n
                if p not in files:
                    files.append(p)
    except Exception:
        pass

    if not files:  # 两个列表源都挂：退化成逐个探测 01..40
        probe = ["book/%02d.md" % n for n in range(1, 41)]

        def ok(path):
            try:
                book.fetch_text(up_raw_urls(BOOK_UPSTREAM, path), proxy, 1, timeout=10)
                return path
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            for hit in pool.map(ok, probe):
                if hit:
                    files.append(hit)
    return sorted(files)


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


def _parse_pages(html_text):
    """从人生指南 GitHub Pages 的 index.html 解析卡片（上游 build.py 产物兜底）。"""
    sections = []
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


def fetch_book_upstream(cfg):
    """抓取人生指南上游（markdown 全量 + Pages 兜底），返回 sections 或 None。"""
    proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
    sections = []
    try:
        files = list_book_files(proxy, retries)
        print("book files listed: %d" % len(files), flush=True)
        if files:
            def grab(path):
                text, src = book.fetch_text(up_raw_urls(BOOK_UPSTREAM, path),
                                            proxy, retries)
                return text, src

            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(grab, p): p for p in files}
                got = {}
                for fut in as_completed(futures):
                    try:
                        got[futures[fut]] = fut.result()
                    except Exception as e:
                        print("book fetch fail: %s (%s)" % (futures[fut], e),
                              flush=True)
            for path in sorted(got):
                sec_title, entries = _parse_md(got[path][0])
                if not entries:
                    print("book parse empty: %s" % path, flush=True)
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
            text, _src = book.fetch_text([BOOK_PAGES_URL], proxy, retries)
            for i, sec in enumerate(_parse_pages(text), 1):
                sec["no"] = i
                sections.append(sec)
            print("book pages fallback: %d sections" % len(sections), flush=True)
        except Exception as e:
            print("book pages fallback fail: %s" % e, flush=True)
            return None

    sections.sort(key=lambda s: s.get("no", 0))
    return sections or None


# ---------------------------------------------------------------- 法律抓取

def law_raw_urls(path: str):
    enc = book.urllib.parse.quote(path)
    return [
        "https://cdn.jsdelivr.net/gh/%s@master/%s" % (LAW_UPSTREAM, enc),
        "https://fastly.jsdelivr.net/gh/%s@master/%s" % (LAW_UPSTREAM, enc),
        "https://raw.githubusercontent.com/%s/master/%s" % (LAW_UPSTREAM, enc),
    ]


def list_law_files(proxy="", retries=3):
    """枚举三个目录下的现行法律 markdown 文件（跳过「已失效」的历史版本）。"""
    urls = ["https://data.jsdelivr.com/v1/packages/gh/%s@master?structure=flat"
            % LAW_UPSTREAM]
    files = []
    try:
        text, _ = book.fetch_text(urls, proxy, retries, timeout=20)
        for f in json.loads(text).get("files", []):
            name = f.get("name", "")
            if (name.endswith(".md") and "已失效" not in name
                    and any("/%s/" % d in name for d in LAW_DIRS)):
                files.append(name.lstrip("/"))
    except Exception:
        pass
    if not files:
        # 退化：GitHub API 逐目录列出（GITHUB_TOKEN 可提升限额）
        for d in LAW_DIRS:
            try:
                url = ("https://api.github.com/repos/%s/contents/%s"
                       % (LAW_UPSTREAM, book.urllib.parse.quote(d)))
                text, _ = book.fetch_text([url], proxy, 1, timeout=15,
                                          headers=_gh_api_headers())
                for f in json.loads(text):
                    n = str(f.get("name", ""))
                    if n.endswith(".md") and "已失效" not in n:
                        files.append("%s/%s" % (d, n))
            except Exception:
                continue
    if not files:
        files = list(LAW_FALLBACK_FILES)
    return sorted(f for f in files if "已失效" not in f)


def fetch_laws_upstream(cfg):
    """抓取法律上游全部 markdown 并解析，返回 (sections, n_laws) 或 None。"""
    proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
    try:
        files = list_law_files(proxy, retries)
    except Exception:
        files = []
    if not files:
        return None

    all_sections, n_laws = [], 0
    # 节号必须跨刷新稳定：法律索引按文件路径顺序确定分配
    order = {p: i for i, p in enumerate(sorted(files))}

    def grab(p):
        text, _src = book.fetch_text(law_raw_urls(p), proxy, retries)
        return p, text

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(grab, p): p for p in files}
        for fut in as_completed(futures):
            path = futures[fut]
            try:
                _path, text = fut.result()
            except Exception as e:
                print("law fetch fail: %s (%s)" % (path, e), flush=True)
                continue
            try:
                _law_title, secs = laws.parse_law(text, law_index=order[path])
            except Exception as e:
                print("law parse fail: %s (%s)" % (path, e), flush=True)
                traceback.print_exc()
                continue
            if not secs:
                print("law parse empty: %s" % path, flush=True)
                continue
            n_laws += 1
            all_sections.extend(secs)

    if not all_sections:
        return None
    all_sections.sort(key=lambda s: s.get("no", 0))
    return all_sections, n_laws


# ---------------------------------------------------------------- 主流程

def _safe_name(title):
    """节标题 → 安全文件名片段（去空白与非法字符，限长）。"""
    return re.sub(r"[\s/\\:*?\"<>|]+", "", title or "")[:24] or "untitled"


def _prev_manifest_ts(books_dir):
    """上一轮 savers_books.list 的 {文件名: 更新时间}，供内容未变时沿用。"""
    ts = {}
    try:
        text = (books_dir / "savers_books.list").read_text(encoding="utf-8")
    except Exception:
        return ts
    for ln in text.splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "|" in ln:
            fn, t = ln.split("|", 1)
            try:
                ts[fn.strip()] = float(t.strip())
            except ValueError:
                pass
    return ts


def _secs_hash(secs):
    """sections 的内容指纹：与缓存内部 updated 等元数据无关，只看条目内容。"""
    import hashlib
    body = json.dumps(secs or [], ensure_ascii=False, sort_keys=True)
    return hashlib.md5(body.encode("utf-8")).hexdigest()


def _emit_file(books_dir, fn, payload_sections, wrap, now, prev_ts):
    """按文件名逻辑生成/保留一本书 JSON。

    内容未变（sections 指纹一致）→ 保留旧文件与旧时间戳，客户端当轮即可跳过；
    有变化 → 写入新文件（内部 updated 与清单时间戳均为 now）。
    返回清单时间戳。
    """
    path = books_dir / fn
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = book._read_json(path)
    if prev and _secs_hash(prev.get("sections")) == _secs_hash(payload_sections):
        return prev_ts.get(fn) or float(prev.get("updated") or 0) or now
    wrap["updated"] = now
    path.write_text(json.dumps(wrap, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return now


def main():
    books_dir = ROOT / "books"
    books_dir.mkdir(exist_ok=True)
    now = int(time.time())
    prev_ts = _prev_manifest_ts(books_dir)  # 上一轮清单时间戳（增量沿用）
    ok = True
    cfg = config.load()
    manifest = {}  # 相对 books/ 的文件名 → 更新时间

    result = fetch_book_upstream(cfg)
    if result:
        # 高性价比人生指南 = 一本书 = 一个整包 JSON（放在 book/ 子目录）
        (books_dir / "book").mkdir(exist_ok=True)
        ts = _emit_file(books_dir, "book/better-life.json", result,
                        {"source": "upstream", "gitflow_updated": now,
                         "sections": result}, now, prev_ts)
        manifest["book/better-life.json"] = ts
        n = sum(len(s.get("entries") or []) for s in result)
        print("book/better-life.json: %d sections / %d entries%s"
              % (len(result), n, "" if ts == now else " (unchanged)"))
    else:
        ok = False
        print("better-life refresh FAILED")

    lres = fetch_laws_upstream(cfg)
    if lres:
        all_sections, n_laws = lres
        # 每部法律 = 一本书 = 一个 JSON（按部名分组，即设置界面的条目）
        law_dir = books_dir / "law"
        law_dir.mkdir(exist_ok=True)
        old_laws = books_dir / "laws.json"
        if old_laws.exists():
            old_laws.unlink()
        old_root = books_dir / "better-life.json"  # 旧位置（books/ 根目录）清理
        if old_root.exists():
            old_root.unlink()
        groups = {}
        for sec in all_sections:
            groups.setdefault(book.law_group_of(sec.get("title", "")), []).append(sec)
        used = set()
        for gname, secs in sorted(groups.items()):
            secs.sort(key=lambda s: s.get("no", 0))
            # 文件名冲突去重：截断撞名时追加序号，避免后一部覆盖前一部
            fn = "law/%s.json" % _safe_name(gname)
            base = fn[:-5]
            i = 2
            while fn in used:
                fn = "law/%s%d.json" % (base, i)
                i += 1
            used.add(fn)
            ts = _emit_file(books_dir, fn, secs,
                            {"law": gname, "laws": len(secs), "sections": secs},
                            now, prev_ts)
            manifest[fn] = ts
        # 清理本轮不再存在的法律文件（旧版部名变更后残留）
        for p in law_dir.glob("*.json"):
            if ("law/%s" % p.name) not in manifest:
                p.unlink()
        changed = sum(1 for fn, ts in manifest.items()
                      if fn.startswith("law/") and ts == now)
        print("law/: %d 部法律 / %d 节（本轮变更 %d 个文件）"
              % (len(groups), len(all_sections), changed))
    else:
        ok = False
        print("laws refresh FAILED")

    if ok:
        # savers_books.list：头部 # updated: 为整体更新时间（= 最新内容变更时间）；
        # 每行 文件名|更新时间，内容未变的文件沿用旧时间戳，客户端增量下载
        lines = ["# LiveBetter books manifest",
                 "# updated: %d" % (max(manifest.values()) if manifest else now)]
        for fn, ts in sorted(manifest.items()):
            lines.append("%s|%d" % (fn, int(ts)))
        (books_dir / "savers_books.list").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        print("savers_books.list: %d 个文件" % len(manifest))
    else:
        print("update_books: FAILED (books/ 保留上一轮清单)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
