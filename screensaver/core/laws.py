# -*- coding: utf-8 -*-
"""法律数据源：risshun/Chinese_Laws（公有领域，著作权法第五条不适用）。

仓库结构（master 分支）：
  宪法/基本法律/非基本法律 三个目录下的 *.md
解析规则：
  - `# 法律名` 为标题；`# 第X编/章` 为大类（有编用编，否则用章；无章节整部法一类）
  - `**第N条**` 起始为条目，条文延续到下一个条目/标题
节号规则：1000 + 法索引*100 + 章节索引（无章节 = 0），与人生指南的 1..31 不冲突。
缓存 laws.json：{"updated", "source", "sections": [{"no", "title", "entries": [...]}]}
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import book, config  # noqa: E402  复用 fetch_text/镜像回退

LAWS_REPO = "risshun/Chinese_Laws"
LAW_DIRS = ("宪法", "基本法律", "非基本法律")

# 目录列表 API 失败时的兜底清单（来自仓库 README，2026-12 现行版本）
FALLBACK_FILES = [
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

HEADING_RE = re.compile(r"^#{1,3}\s*第([一二三四五六七八九十百千零]+)(编|章)\s*(.*)$")
ARTICLE_RE = re.compile(r"^\*\*(第[一二三四五六七八九十百千零]+条)\*\*(.*)$")
LAW_TITLE_RE = re.compile(r"^#\s+(.+)$")
MAX_DESC = 200

# 本仓库 books/ 目录的整包镜像（gitflow 每日定时从上游更新后提交）
MIRROR_REPO = "siruoren/live-better-savers"


def mirror_urls():
    enc = "books/laws.json"
    return [
        "https://cdn.jsdelivr.net/gh/%s@main/%s" % (MIRROR_REPO, enc),
        "https://fastly.jsdelivr.net/gh/%s@main/%s" % (MIRROR_REPO, enc),
        "https://raw.githubusercontent.com/%s/main/%s" % (MIRROR_REPO, enc),
    ]


def _try_mirror(cfg, force=False):
    """优先从本仓库 books/ 镜像拉取整包法律 JSON（gitflow 时间判断是否需要更新）。

    镜像 updated/gitflow_updated = gitflow 每日定时任务时间：本地不比镜像旧 →
    跳过；镜像更新 → 直接作为本地缓存。失败返回 False（回退原抓取链路）。"""
    try:
        text, _src = book.fetch_text(mirror_urls(), cfg.get("proxy", ""),
                                     cfg.get("retries", 3), timeout=20)
        data = json.loads(text)
        secs = data.get("sections")
        if not secs:
            return False
        remote_ts = float(data.get("updated") or 0) or time.time()
        if not force:
            try:
                local = json.loads(config.LAWS_CACHE_PATH.read_text(encoding="utf-8"))
                if float(local.get("updated") or 0) >= remote_ts:
                    return True  # 本地已是最新，无需更新
            except Exception:
                pass
        cache = {"updated": remote_ts,
                 "gitflow_updated": float(data.get("gitflow_updated") or remote_ts),
                 "source": "repo-mirror", "repo": data.get("repo", LAWS_REPO),
                 "laws": data.get("laws", 0), "sections": secs}
        tmp = config.LAWS_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(config.LAWS_CACHE_PATH)
        return True
    except Exception:
        return False


def raw_law_urls(path: str):
    enc = book.urllib.parse.quote(path)
    return [
        "https://cdn.jsdelivr.net/gh/%s@master/%s" % (LAWS_REPO, enc),
        "https://fastly.jsdelivr.net/gh/%s@master/%s" % (LAWS_REPO, enc),
        "https://raw.githubusercontent.com/%s/master/%s" % (LAWS_REPO, enc),
    ]


def list_law_files(proxy="", retries=3):
    """枚举三个目录下的现行法律 markdown 文件（跳过「已失效」的历史版本）。"""
    urls = ["https://data.jsdelivr.com/v1/packages/gh/%s@master?structure=flat" % LAWS_REPO]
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
        # 退化：GitHub API 逐目录列出
        for d in LAW_DIRS:
            try:
                url = ("https://api.github.com/repos/%s/contents/%s"
                       % (LAWS_REPO, book.urllib.parse.quote(d)))
                text, _ = book.fetch_text([url], proxy, 1, timeout=15)
                for f in json.loads(text):
                    n = str(f.get("name", ""))
                    if n.endswith(".md") and "已失效" not in n:
                        files.append("%s/%s" % (d, n))
            except Exception:
                continue
    if not files:
        files = list(FALLBACK_FILES)
    return sorted(f for f in files if "已失效" not in f)


def _short_law(title: str) -> str:
    s = re.sub(r"^中华人民共和国", "", title or "").strip()
    return s.replace("中国人民共和国", "中华人民共和国")  # 上游个别文件的错别字


def _clean(s: str) -> str:
    s = (s or "").replace("**", "").replace("`", "").strip()
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s)


def parse_law(text: str, law_index: int = 0):
    """解析单部法律 → (法律全名, [(章节标题|None, [entry])])。

    节号 = 1000 + law_index*100 + 章节索引（law_index 由调用方按法律顺序传入）。
    """
    law_title = ""
    headings = []          # (line_no, 编或章, 标题文本)
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        m = LAW_TITLE_RE.match(ln)
        if m and not law_title and not HEADING_RE.match(ln):
            law_title = m.group(1).strip()
            continue
        m = HEADING_RE.match(ln)
        if m:
            head = ("第%s%s %s" % (m.group(1), m.group(2), m.group(3).strip())).strip()
            headings.append((i, m.group(2), head))

    # 有编用编，否则用章
    use_kind = "编" if any(k == "编" for _, k, _ in headings) else "章"
    bounds = [(i, h) for i, k, h in headings if k == use_kind]
    short = _short_law(law_title)

    def section_title(head):
        return "%s · %s" % (short, head) if head else short

    def chapter_of(line_no):
        cur = -1
        for j, (i, _h) in enumerate(bounds):
            if i < line_no:
                cur = j
        return cur

    entries = []           # (line_no, 条号, [内容行])
    cur = None
    for i, ln in enumerate(lines):
        if ln.startswith(">") or ln.startswith("- ["):  # 元信息/目录链接
            continue
        m = ARTICLE_RE.match(ln)
        if m:
            cur = [i, m.group(1), [m.group(2).strip()]]
            entries.append(cur)
            continue
        if HEADING_RE.match(ln) or LAW_TITLE_RE.match(ln):
            cur = None
            continue
        if cur is not None and ln.strip():
            cur[2].append(ln.strip())

    n_ch = len(bounds)
    if n_ch == 0:
        groups = [[1000, section_title(""), entries]]
    else:
        groups = [[1000 + j, section_title(h),
                   [e for e in entries if chapter_of(e[0]) == j]]
                  for j, (i, h) in enumerate(bounds)]
        orphans = [e for e in entries if chapter_of(e[0]) == -1]
        if orphans:
            groups[0][2] = groups[0][2] + orphans

    base = 1000 + law_index * 100
    sections = []
    for no, title, items in groups:
        es = []
        for line_no, art_no, parts in items:
            desc = _clean(" ".join(parts))
            if len(desc) > MAX_DESC:
                desc = desc[:MAX_DESC].rstrip() + "……"
            if desc:
                es.append({"title": "%s %s" % (short, art_no), "desc": desc})
        if es:
            sections.append({"no": base + (no - 1000), "title": title, "entries": es})
    return law_title, sections


def refresh(cfg, force=False, mirror=True):
    """抓取并解析全部法律，写 laws.json。全部失败返回 False（不动旧缓存）。

    mirror=True 时优先用本仓库 books/laws.json 整包镜像（gitflow 每日更新）；
    mirror=False 强制走原始上游链路（gitflow 任务自身抓取时用）。"""
    if mirror and _try_mirror(cfg, force=force):
        return True
    proxy, retries = cfg.get("proxy", ""), cfg.get("retries", 3)
    files = list_law_files(proxy, retries)
    if not files:
        return False

    def grab(path):
        text, src = book.fetch_text(raw_law_urls(path), proxy, retries)
        return path, text, src

    all_sections, source, n_laws = [], "", 0
    # 节号必须跨刷新稳定：法律索引按文件路径顺序确定分配
    order = {p: i for i, p in enumerate(sorted(files))}
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(grab, p): p for p in files}
        for fut in as_completed(futures):
            path = futures[fut]
            try:
                _path, text, src = fut.result()
            except Exception:
                continue
            source = source or ("jsdelivr" if "jsdelivr" in src
                                else "github" if "githubusercontent" in src else src)
            try:
                law_title, secs = parse_law(text, law_index=order[path])
            except Exception:
                continue
            if not secs:
                continue
            n_laws += 1
            all_sections.extend(secs)

    if not all_sections:
        return False
    all_sections.sort(key=lambda s: s.get("no", 0))
    cache = {"updated": time.time(), "source": source or "github",
             "repo": LAWS_REPO, "sections": all_sections, "laws": n_laws}
    tmp = config.LAWS_CACHE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    tmp.replace(config.LAWS_CACHE_PATH)
    return True


def load_laws_cache():
    try:
        return json.loads(config.LAWS_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    bundled = config.bundled_data_dir()
    if bundled:
        try:
            return json.loads((bundled / "laws.json").read_text(encoding="utf-8"))
        except Exception:
            pass
    return None


def main():
    import argparse
    ap = argparse.ArgumentParser(description="法律数据源自检")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--proxy", default="")
    args = ap.parse_args()
    cfg = config.load()
    if args.proxy:
        cfg["proxy"] = args.proxy
    t0 = time.time()
    ok = refresh(cfg, force=True)
    cache = load_laws_cache()
    if not ok or not cache:
        print("FAIL：法律数据源不可用，耗时 %.1fs" % (time.time() - t0))
        sys.exit(1)
    secs = cache.get("sections", [])
    total = sum(len(s.get("entries", [])) for s in secs)
    print("OK：法律=%d  节=%d  条目=%d  耗时=%.1fs  缓存=%s"
          % (cache.get("laws"), len(secs), total, time.time() - t0,
             config.LAWS_CACHE_PATH))
    for s in secs[:8]:
        print("  %d %-30s %d 条" % (s["no"], s["title"][:30], len(s["entries"])))


if __name__ == "__main__":
    main()
