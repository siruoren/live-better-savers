# -*- coding: utf-8 -*-
"""配置读写。JSON 存放在各平台的用户配置目录，双平台共用同一份字段。"""
import json
import os
import sys
import time
from pathlib import Path

DEFAULTS = {
    "sections": [],            # 旧版勾选（迁移到 sources.book.sections 后保留兼容）
    "sources": None,           # 双数据源：{book: {enabled, sections}, laws: {...}}；None = 用 DEFAULT_SOURCES
    "duration_minutes": 10,    # 每条建议停留时长（分钟，旧字段，向后兼容）
    "duration_seconds": 600,   # 每条建议停留时长（秒），最小 10 秒；优先于 duration_minutes
    "blur_radius": 12,         # 背景高斯模糊强度（默认 20% = 12px，上限 60px）
    "dim": 0.45,               # 背景压暗程度 0~1
    "shuffle": True,           # 条目显示顺序：True=随机 False=顺序
    "transition": "cover",     # 切换效果：cover=覆盖（从底部升起）fade=淡化 none=直接切换
    "data_updated_at": 0,      # 最近一次数据更新成功的时间戳（0=未更新过，显示打包时间）
    "dim": 0.45,               # 背景压暗程度 0~1
    "proxy": "",               # 代理地址，如 http://127.0.0.1:7890；空 = 使用系统环境代理
    "retries": 3,              # 下载失败重试轮数
    "last_data_check": 0,      # 上次检查数据更新的时间戳
    "last_wallpaper_date": "", # 已缓存壁纸对应的 Bing 日期（YYYYMMDD）
    "wallpaper": None,         # 动态桌面壁纸配置节 {enabled, interval_minutes, last_change_iso}
}


TRANSITION_EFFECTS = ("cover", "fade", "none")


def transition_effect(cfg: dict) -> str:
    """切换效果：cover=覆盖（从底部升起）fade=淡化 none=直接切换；非法值回退 cover。"""
    v = cfg.get("transition")
    return v if v in TRANSITION_EFFECTS else "cover"


def duration_seconds(cfg: dict) -> float:
    """每条停留时长（秒）：duration_seconds 优先，回退 duration_minutes；最小 10 秒。"""
    v = cfg.get("duration_seconds")
    if not isinstance(v, (int, float)) or v <= 0:
        v = float(cfg.get("duration_minutes", 10)) * 60.0
    return max(10.0, float(v))


def normalize_sources(cfg: dict) -> dict:
    """归一化 sources 配置；旧版（只有 sections 列表）自动迁移。

    laws.groups：按部归组 {法律短名: {enabled, sections}}，settings 界面按部
    勾选；groups 为空时沿用 laws.enabled/sections 旧逻辑，零迁移成本。
    """
    src = cfg.get("sources")
    out = {}
    for key, default in DEFAULT_SOURCES.items():
        d = {}
        if isinstance(src, dict) and isinstance(src.get(key), dict):
            d = dict(src[key])
        out[key] = {
            "enabled": bool(d.get("enabled", default["enabled"])),
            "sections": [s for s in (d.get("sections") or [])
                         if isinstance(s, int)],
        }
    groups = None
    if isinstance(src, dict) and isinstance(src.get("laws"), dict):
        groups = src["laws"].get("groups")
    norm_groups = {}
    if isinstance(groups, dict):
        for name, g in groups.items():
            if not isinstance(g, dict):
                continue
            norm_groups[str(name)] = {
                "enabled": bool(g.get("enabled", False)),
                "sections": [s for s in (g.get("sections") or [])
                             if isinstance(s, int)],
            }
    out["laws"]["groups"] = norm_groups
    if not isinstance(src, dict) or not src:
        # 旧配置迁移：顶层 sections 即 book 的勾选
        out["book"]["sections"] = [s for s in (cfg.get("sections") or [])
                                   if isinstance(s, int)]
    return out


def app_dir() -> Path:
    """用户配置/缓存目录：mac 用 Application Support，Windows 用 %APPDATA%。

    注意：屏保宿主进程（legacyScreenSaver）可能处于沙箱中，mkdir 失败也不能
    让 import 阶段抛异常——否则整个 .saver 视图会直接黑屏且没有「选项」按钮。
    """
    if sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / "LiveBetter"
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        d = Path(base) / "LiveBetter"
    else:
        d = Path.home() / ".config" / "LiveBetter"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def bundled_data_dir():
    """定位打包时内置的离线种子数据目录（data/entries.json + data/wallpaper.jpg）。

    覆盖三种布局：
    - 源码运行：screensaver/data
    - py2app .saver：Contents/Resources/data
    - PyInstaller onefile：sys._MEIPASS/data
    找不到返回 None（运行时退回在线下载路径）。
    """
    cands = []
    try:
        import sys as _sys
        meipass = getattr(_sys, "_MEIPASS", None)
        if meipass:
            cands.append(Path(meipass) / "data")
    except Exception:
        pass
    here = Path(__file__).resolve()
    for p in here.parents:
        cands.append(p / "data")
        cands.append(p / "Contents" / "Resources" / "data")
    for cand in cands:
        try:
            if (cand / "entries.json").exists() or (cand / "wallpaper.jpg").exists():
                return cand
        except Exception:
            continue
    return None


CONFIG_PATH = app_dir() / "config.json"
CACHE_PATH = app_dir() / "entries.json"
LAWS_CACHE_PATH = app_dir() / "laws.json"


def _win_mirror_dir() -> "Path | None":
    """Windows 镜像目录（%PROGRAMDATA%/LiveBetter）。

    锁屏时屏保运行在安全桌面、以 SYSTEM 账户执行，此时 %APPDATA% 指向
    SYSTEM 自己的 profile，读不到用户配置；ProgramData 对 SYSTEM 和普通
    用户都可见，作为配置镜像让锁屏后的屏保也能应用用户的选择。"""
    if os.name != "nt":
        return None
    base = os.environ.get("PROGRAMDATA") or "C:\\ProgramData"
    d = Path(base) / "LiveBetter"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        return None
    return d

DEFAULT_SOURCES = {
    "book": {"enabled": True, "sections": []},   # 高性价比人生指南（31 节）
    "laws": {"enabled": False, "sections": [],   # 中国法律（按部归组 groups）
             "groups": {}},  # {法律短名: {enabled, sections}}；空 sections = 该部全部
}


def data_updated_at(cfg: dict) -> float:
    """数据更新时间：首次打包种子数据的时间，或最近一次更新成功的时间。

    取 用户缓存 updated / 打包种子 updated / 配置记录 data_updated_at 的最大值，
    保证首次安装（尚未更新过）也能显示打包时间。"""
    stamps = [float(cfg.get("data_updated_at") or 0)]
    for p in (CACHE_PATH, LAWS_CACHE_PATH):
        try:
            stamps.append(float(json.loads(p.read_text(encoding="utf-8")).get("updated") or 0))
        except Exception:
            pass
    b = bundled_data_dir()
    if b:
        for name in ("entries.json", "laws.json"):
            try:
                stamps.append(float(json.loads((b / name).read_text(
                    encoding="utf-8")).get("updated") or 0))
            except Exception:
                pass
    return max(stamps)


def _config_candidates() -> list:
    """配置候选路径：真实主目录 + macOS 屏保宿主容器（沙箱里保存会落到后者）
    + Windows ProgramData 镜像（锁屏安全桌面读取）。"""
    paths = [CONFIG_PATH]
    if sys.platform == "darwin":
        c = (Path.home() / "Library/Containers/com.apple.ScreenSaver.Engine."
                          "legacyScreenSaver/Data/Library/Application Support/"
                          "LiveBetter/config.json")
        paths.append(c)
    if os.name == "nt":
        m = _win_mirror_dir()
        if m:
            paths.append(m / "config.json")
    return paths


def load() -> dict:
    """读取配置；存在多份时取修改时间最新的一份。"""
    cfg = dict(DEFAULTS)
    latest, latest_mtime = None, 0.0
    for p in _config_candidates():
        try:
            m = p.stat().st_mtime
            if m > latest_mtime:
                latest, latest_mtime = p, m
        except OSError:
            continue
    if latest is not None:
        try:
            data = json.loads(latest.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
        except Exception:
            pass
    cfg["sources"] = normalize_sources(cfg)
    return cfg


def save(cfg: dict) -> None:
    payload = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
    payload["sources"] = normalize_sources(cfg)
    try:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_PATH)
    except Exception:
        pass
    if os.name == "nt":
        # 镜像到 ProgramData：锁屏安全桌面（SYSTEM 账户）从这里读用户配置
        try:
            m = _win_mirror_dir()
            if m:
                tmp = m / "config.json.tmp"
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                               encoding="utf-8")
                tmp.replace(m / "config.json")
        except Exception:
            pass


def data_is_stale(cfg: dict, max_age_seconds: int = 86400) -> bool:
    """距上次检查超过 max_age（默认 24h）就需要刷新。"""
    return time.time() - cfg.get("last_data_check", 0) > max_age_seconds


WALLPAPER_DEFAULTS = {
    "enabled": True,          # 动态壁纸开关
    "interval_minutes": 30,   # 壁纸更换间隔（分钟），下限 1
    "last_change_iso": "",    # 最近一次更换成功的时间（ISO 格式）
}


def wallpaper_settings(cfg: dict) -> dict:
    """动态壁纸配置：合并用户配置与默认值，间隔下限 clamp 到 1 分钟。"""
    user = cfg.get("wallpaper")
    out = dict(WALLPAPER_DEFAULTS)
    if isinstance(user, dict):
        for k in WALLPAPER_DEFAULTS:
            if k in user and user[k] is not None:
                out[k] = user[k]
    try:
        out["interval_minutes"] = max(1, int(out["interval_minutes"]))
    except (TypeError, ValueError):
        out["interval_minutes"] = WALLPAPER_DEFAULTS["interval_minutes"]
    out["enabled"] = bool(out["enabled"])
    return out


def set_wallpaper_settings(cfg: dict, wp: dict) -> dict:
    """把动态壁纸配置写回 cfg（供 save 持久化 last_change_iso 等）。"""
    merged = wallpaper_settings(cfg)
    merged.update(wp)
    cfg["wallpaper"] = merged
    return cfg
