# -*- coding: utf-8 -*-
"""Windows 屏保入口（PyInstaller 打包后重命名为 .scr）。

Windows 屏保约定参数：
    /s        全屏放映（缺省行为）
    /c        打开设置窗口
    /p hwnd   显示属性里的预览小窗（嵌入到给定父窗口句柄）
    /a hwnd   更改密码（本项目不使用，直接退出）
"""
import ctypes
import ctypes.wintypes
import random
import re
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import bing, book, config, render  # noqa: E402

FOOTER = "高性价比人生指南 · 每日更新"
FADE_FRAMES, FADE_INTERVAL_MS = 24, 40


def ensure_entries(cfg, wait_seconds=25):
    """取条目列表；无缓存时同步等首次下载（限时），失败返回空列表。"""
    entries = book.pick(cfg)
    if entries:
        book.refresh_if_stale(cfg)  # 后台惰性更新，不打断放映
        return entries

    def download():
        book.refresh(cfg)
        try:
            from core import laws
            laws.refresh(cfg)
        except Exception:
            pass

    t = threading.Thread(target=download, daemon=True)
    t.start()
    t.join(wait_seconds)
    return book.pick(cfg)


def placeholder_entry():
    """完全无数据时的占位画面。"""
    return {"no": 0, "title": "好好生活", "desc": "暂时没有取到内容：请检查网络，"
            "或在设置里配置代理后点「立即更新数据」。", "grade": "-", "ratio": None,
            "section_title": "", "section_no": 0}


def _render_at(entry, size, cfg, wp):
    try:
        return render.render_slide(entry, size, cfg, wp.get("path") if wp else None,
                                   show_clock=True, footer=FOOTER)
    except Exception:
        return render.fallback_background(size)


# ---------------------------------------------------------------- 全屏放映

def run_screensaver(cfg):
    from PIL import Image, ImageTk

    entries = ensure_entries(cfg)
    if not entries:
        entries = [placeholder_entry()]
    wp = bing.get_wallpaper(cfg)  # 失败返回 None，渲染层自动兜底

    root = tk.Tk()
    w, h = root.winfo_screenwidth(), root.winfo_screenheight()
    root.overrideredirect(True)
    root.geometry("%dx%d+0+0" % (w, h))
    root.attributes("-topmost", True)
    root.configure(cursor="none", bg="black")

    state = {
        "entries": entries,
        # 显示顺序：默认随机起始，顺序模式从第一条开始
        "index": random.randrange(len(entries)) if cfg.get("shuffle", True) else 0,
        "slide": None,        # 当前 PIL 图
        "photo": None,        # 当前 PhotoImage
        "next_index": None,
        "next_slide": None,   # 后台预渲染的下一帧
        "fading": False,
        "shown_since": time.time(),
        "clock_minute": None,
        "last_mouse": None,
    }
    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bg="black",
                       cursor="none")
    canvas.pack(fill="both", expand=True)
    img_item = canvas.create_image(0, 0, anchor="nw")

    def show(pil_img):
        state["photo"] = ImageTk.PhotoImage(pil_img)
        canvas.itemconfigure(img_item, image=state["photo"])

    def pick_next_index():
        n = len(state["entries"])
        if n <= 1:
            return 0
        # 显示顺序：shuffle=随机换（避免重复），否则顺序轮播
        if cfg.get("shuffle", True):
            return (state["index"] + 1 + random.randrange(n - 1)) % n
        return (state["index"] + 1) % n

    def pre_render_next():
        state["next_index"] = pick_next_index()
        state["next_slide"] = _render_at(state["entries"][state["next_index"]], (w, h), cfg, wp)

    def start_next_slide():
        state["index"] = state["next_index"]
        state["slide"] = state["next_slide"]
        state["next_slide"] = None
        state["clock_minute"] = None
        show(state["slide"])
        state["shown_since"] = time.time()
        threading.Thread(target=pre_render_next, daemon=True).start()

    def start_fade():
        frm, to = state["slide"], state.get("next_slide")
        if to is None:
            pre_render_next()
            to = state["next_slide"]
            if to is None:
                return
        state["fading"] = True
        for i in range(1, FADE_FRAMES + 1):
            def frame(a, f=frm, t=to):
                try:
                    show(Image.blend(f, t, a))
                except Exception:
                    pass
            root.after(i * FADE_INTERVAL_MS, frame, i / FADE_FRAMES)
        root.after(FADE_FRAMES * FADE_INTERVAL_MS + FADE_INTERVAL_MS, finish_fade)

    def finish_fade():
        state["fading"] = False
        state["shown_since"] = time.time()
        start_next_slide()

    def on_tick():
        if not state["fading"]:
            # 到点换下一条
            if time.time() - state["shown_since"] >= cfg.get("duration_minutes", 10) * 60:
                if state.get("next_slide") is None:
                    pre_render_next()
                start_fade()
            # 时钟变化则整帧重绘（背景带缓存，开销很小）
            minute = time.strftime("%H:%M")
            if minute != state["clock_minute"] and state["slide"] is not None:
                state["clock_minute"] = minute
                state["slide"] = _render_at(state["entries"][state["index"]], (w, h), cfg, wp)
                show(state["slide"])
        root.after(1000, on_tick)

    # 首帧：先同步渲染（几秒内完成），同时后台预渲染下一帧
    state["slide"] = _render_at(state["entries"][state["index"]], (w, h), cfg, wp)
    state["clock_minute"] = time.strftime("%H:%M")
    show(state["slide"])
    threading.Thread(target=pre_render_next, daemon=True).start()
    root.after(1000, on_tick)

    def quit_any(_evt=None):
        try:
            root.destroy()
        except Exception:
            pass

    def on_move(evt):
        cur = (evt.x_root, evt.y_root)
        last = state["last_mouse"]
        state["last_mouse"] = cur
        if last and abs(cur[0] - last[0]) + abs(cur[1] - last[1]) > 10:
            quit_any()

    root.bind("<Any-KeyPress>", quit_any)
    root.bind("<Any-ButtonPress>", quit_any)
    root.bind("<Motion>", on_move)
    root.focus_force()
    root.mainloop()


# ---------------------------------------------------------------- 预览小窗（/p）

def run_preview(cfg, hwnd):
    from PIL import ImageTk

    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = max(1, rect.right - rect.left), max(1, rect.bottom - rect.top)

    entries = ensure_entries(cfg, wait_seconds=10) or [placeholder_entry()]
    wp = bing.get_wallpaper(cfg)
    img = _render_at(random.choice(entries), (w, h), cfg, wp)

    root = tk.Tk()
    root.title("LiveBetter Preview")
    root.geometry("%dx%d+0+0" % (w, h))
    photo = ImageTk.PhotoImage(img)
    tk.Label(root, image=photo, borderwidth=0, bg="black").pack()
    try:
        ctypes.windll.user32.SetParent(root.winfo_id(), hwnd)
    except Exception:
        pass
    root.mainloop()


def main():
    argv = sys.argv[1:]
    cfg = config.load()

    # 提取开关与 /p 的窗口句柄（支持 "/p 123"、"/p123" 两种写法）
    flags = set()
    hwnd = 0
    for a in argv:
        m = re.match(r"^[-/][sScaCApP]", a)
        if not m:
            continue
        ch = a[1].lower()
        flags.add(ch)
        if ch == "p":
            rest = a[2:] if len(a) > 2 else ""
            if not rest:
                i = argv.index(a)
                if i + 1 < len(argv) and argv[i + 1].isdigit():
                    rest = argv[i + 1]
            try:
                hwnd = int(rest)
            except ValueError:
                hwnd = 0

    if "c" in flags:
        from win import settings
        settings.open_settings(cfg)
    elif "p" in flags and hwnd:
        run_preview(cfg, hwnd)
    elif "a" in flags:
        return
    else:
        run_screensaver(cfg)


if __name__ == "__main__":
    main()
