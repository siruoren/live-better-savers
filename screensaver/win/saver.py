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
FADE_FRAMES, FADE_INTERVAL_MS = 18, 33  # 兼容旧名（覆盖动画帧参数）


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


def _render_at(entry, size, cfg, wp, draw_text=True):
    try:
        return render.render_slide(entry, size, cfg, wp.get("path") if wp else None,
                                   show_clock=True, footer=FOOTER, draw_text=draw_text)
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
        # 无文字底图：覆盖动画时新图先滑入，文字再淡入
        state["next_base"] = _render_at(state["entries"][state["next_index"]], (w, h),
                                        cfg, wp, draw_text=False)

    COVER_FRAMES, COVER_INTERVAL_MS = 18, 33
    TEXT_FADE_FRAMES, TEXT_FADE_INTERVAL_MS = 8, 50

    def start_next_slide():
        state["index"] = state["next_index"]
        state["slide"] = state["next_slide"]
        state["next_slide"] = None
        state["clock_minute"] = None
        show(state["slide"])
        state["shown_since"] = time.time()
        threading.Thread(target=pre_render_next, daemon=True).start()

    def start_fade():
        """淡化切换：整帧交叉混合。"""
        frm, to = state["slide"], state.get("next_slide")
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
        start_next_slide()

    def start_cover():
        """PPT 覆盖动画：新画面从屏幕底部升起覆盖旧画面，随后文字淡入。"""
        to = state.get("next_slide")
        base = state.get("next_base")
        if to is None:
            pre_render_next()
            to = state.get("next_slide")
            base = state.get("next_base")
            if to is None:
                return
        state["covering"] = True
        new_photo = ImageTk.PhotoImage(to)
        base_photo = ImageTk.PhotoImage(base) if base is not None else new_photo
        old_photo = state["photo"]
        item_new = canvas.create_image(0, h, anchor="nw", image=base_photo)
        state["cover_photo"] = base_photo  # 防止被 GC

        def cover_step(k, item=new_photo, bphoto=base_photo, iphoto=item_new):
            try:
                y = h * (1.0 - k / COVER_FRAMES)
                canvas.coords(iphoto, 0, y)
                if k >= COVER_FRAMES:
                    # 覆盖完成：文字淡入（无文字底图 → 完整画面逐帧混合）
                    canvas.itemconfigure(iphoto, image=bphoto)
                    for j in range(1, TEXT_FADE_FRAMES + 1):
                        def tfade(a, item2=iphoto, b2=bphoto, f2=new_photo):
                            try:
                                mixed = Image.blend(b2, f2, a)
                                photo2 = ImageTk.PhotoImage(mixed)
                                state["cover_photo"] = photo2
                                canvas.itemconfigure(item2, image=photo2)
                            except Exception:
                                pass
                        root.after(j * TEXT_FADE_INTERVAL_MS, tfade, j / TEXT_FADE_FRAMES)
            except Exception:
                pass

        for k in range(1, COVER_FRAMES + 1):
            root.after(k * COVER_INTERVAL_MS, cover_step, k)
        root.after(COVER_FRAMES * COVER_INTERVAL_MS + TEXT_FADE_FRAMES * TEXT_FADE_INTERVAL_MS
                   + 100, finish_cover, item_new)

    def finish_cover(item_new):
        state["covering"] = False
        state["next_base"] = None
        start_next_slide()  # 先把底层帧换成新画面
        try:
            canvas.delete(item_new)  # 再删除覆盖层，避免闪回旧帧
        except Exception:
            pass

    def on_tick():
        if not (state.get("covering") or state.get("fading")):
            # 到点换下一条
            if time.time() - state["shown_since"] >= config.duration_seconds(cfg):
                if state.get("next_slide") is None:
                    pre_render_next()
                effect = config.transition_effect(cfg)
                if effect == "cover":
                    start_cover()
                elif effect == "fade":
                    start_fade()
                else:
                    start_next_slide()  # 直接切换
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

def _embed_into_hwnd(root, hwnd, w, h):
    """把 tk 根窗口真正嵌入屏保宿主窗口（/p 预览），全程后台执行。

    此前直接对 root.winfo_id() SetParent，而带标题栏的真正顶层窗口
    （winfo_id 的父窗口）仍留在桌面 → 桌面上出现一个独立小弹窗。
    这里在窗口隐藏状态下找到顶层 HWND、去掉标题栏边框后挂进宿主窗口，
    调用方随后才 deiconify 显示——窗口从不落桌面。"""
    u32 = ctypes.windll.user32
    root.overrideredirect(True)
    root.update_idletasks()
    top = u32.GetParent(root.winfo_id()) or root.winfo_id()
    GWL_STYLE = -16
    style = u32.GetWindowLongW(top, GWL_STYLE)
    style &= ~(0x00C00000 | 0x00040000)  # WS_CAPTION | WS_THICKFRAME
    u32.SetWindowLongW(top, GWL_STYLE, style)
    u32.SetParent(top, hwnd)
    # SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW，尺寸对齐预览区
    u32.SetWindowPos(top, 0, 0, 0, w, h, 0x4 | 0x20 | 0x40)


def run_preview(cfg, hwnd):
    """显示属性里的预览小窗：与 mac 预览行为对齐——10 秒换一条（覆盖动画 +
    文字淡入）、随机/顺序跟随配置、时钟每分钟刷新。"""
    from PIL import Image, ImageTk

    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = max(1, rect.right - rect.left), max(1, rect.bottom - rect.top)

    entries = ensure_entries(cfg, wait_seconds=10) or [placeholder_entry()]
    wp = bing.get_wallpaper(cfg)

    root = tk.Tk()
    root.title("LiveBetter Preview")
    root.geometry("%dx%d+0+0" % (w, h))
    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bg="black")
    canvas.pack(fill="both", expand=True)
    item = canvas.create_image(0, 0, anchor="nw")

    state = {
        # 显示顺序：默认随机起始，顺序模式从第一条开始
        "index": random.randrange(len(entries)) if cfg.get("shuffle", True) else 0,
        "slide": None,          # 当前完整帧
        "photo": None,          # 当前 PhotoImage
        "covering": False,
        "shown_since": time.time(),
        "clock_minute": None,
        "next_index": None,
        "next_full": None,      # 下一帧完整画面
        "next_base": None,      # 下一帧无文字底图（文字淡入用）
    }

    def show(img):
        state["photo"] = ImageTk.PhotoImage(img)
        canvas.itemconfigure(item, image=state["photo"])

    def pick_next_index():
        n = len(entries)
        if n <= 1:
            return 0
        # 显示顺序：shuffle=随机换（避免重复），否则顺序轮播
        if cfg.get("shuffle", True):
            return (state["index"] + 1 + random.randrange(n - 1)) % n
        return (state["index"] + 1) % n

    def pre_render_next():
        e = entries[state["next_index"]]
        state["next_full"] = _render_at(e, (w, h), cfg, wp)
        state["next_base"] = _render_at(e, (w, h), cfg, wp, draw_text=False)

    COVER_FRAMES, COVER_IV = 10, 40        # 覆盖动画（小窗帧数少一点）
    TEXT_FRAMES, TEXT_IV = 6, 80           # 文字淡入
    FADE_P_FRAMES, FADE_P_IV = 10, 60      # 淡化切换（预览）
    PREVIEW_SECS = 10                      # 预览固定 10 秒换一条

    def start_cover():
        if state.get("covering") or state.get("next_full") is None:
            return
        state["covering"] = True
        to, base = state["next_full"], state["next_base"]
        new_photo = ImageTk.PhotoImage(to)
        base_photo = ImageTk.PhotoImage(base) if base is not None else new_photo
        state["photo"] = new_photo   # 防 GC
        state["base_photo"] = base_photo
        item_new = canvas.create_image(0, h, anchor="nw", image=base_photo)

        def step(k):
            try:
                if k <= COVER_FRAMES:
                    # 覆盖：新画面从底部升起
                    canvas.coords(item_new, 0, h * (1.0 - k / COVER_FRAMES))
                elif k <= COVER_FRAMES + TEXT_FRAMES:
                    # 文字淡入：无文字底图 → 完整画面逐帧混合
                    a = (k - COVER_FRAMES) / TEXT_FRAMES
                    mixed = ImageTk.PhotoImage(Image.blend(base, to, a))
                    state["base_photo"] = mixed
                    canvas.itemconfigure(item_new, image=mixed)
                else:
                    canvas.delete(item_new)
                    finish_cover()
                    return
                root.after(TEXT_IV, step, k + 1)
            except Exception:
                finish_cover()

        root.after(COVER_IV, step, 1)

    def start_fade_preview():
        """预览小窗的淡化切换：整帧交叉混合。"""
        frm, to = state["slide"], state.get("next_full")
        if to is None:
            return
        state["covering"] = True
        for k in range(1, FADE_P_FRAMES + 1):
            def f(a, f2=frm, t2=to):
                try:
                    show(Image.blend(f2, t2, a))
                except Exception:
                    pass
            root.after(k * FADE_P_IV, f, k / FADE_P_FRAMES)
        root.after(FADE_P_FRAMES * FADE_P_IV + 40, finish_cover)

    def finish_cover():
        state["covering"] = False
        state["index"] = state["next_index"]
        state["slide"] = state["next_full"]
        state["next_index"] = state["next_full"] = state["next_base"] = None
        state["clock_minute"] = time.strftime("%H:%M")
        state["shown_since"] = time.time()
        show(state["slide"])  # 底层帧换成新画面，避免删除覆盖层时闪回旧帧
        threading.Thread(target=pre_render_next, daemon=True).start()

    def on_tick():
        try:
            if not state["covering"]:
                if time.time() - state["shown_since"] >= PREVIEW_SECS:
                    if state.get("next_full") is None:
                        state["next_index"] = pick_next_index()
                        pre_render_next()
                    effect = config.transition_effect(cfg)
                    if effect == "cover":
                        start_cover()
                    elif effect == "fade":
                        start_fade_preview()
                    else:
                        finish_cover()  # 直接切换（finish_cover 内部完成换帧）
                # 时钟变化则整帧重绘（小窗渲染开销很小）
                minute = time.strftime("%H:%M")
                if (minute != state["clock_minute"] and state["slide"] is not None
                        and not state["covering"]):
                    state["clock_minute"] = minute
                    state["slide"] = _render_at(entries[state["index"]], (w, h), cfg, wp)
                    show(state["slide"])
        except Exception:
            pass
        root.after(500, on_tick)

    # 首帧同步渲染，后台预渲染下一帧
    state["slide"] = _render_at(entries[state["index"]], (w, h), cfg, wp)
    state["clock_minute"] = time.strftime("%H:%M")
    show(state["slide"])
    state["next_index"] = pick_next_index()
    threading.Thread(target=pre_render_next, daemon=True).start()
    root.after(500, on_tick)

    def _embed_then_show():
        # 先嵌入宿主预览窗口再显示：窗口创建即隐藏，全程不在桌面露面
        try:
            _embed_into_hwnd(root, hwnd, w, h)
        except Exception:
            pass
        try:
            root.deiconify()
        except Exception:
            pass

    root.withdraw()  # 创建即隐藏：SetParent 之前绝不映射到桌面
    root.after(10, _embed_then_show)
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
