# -*- coding: utf-8 -*-
"""视觉合成：Bing 壁纸 → 高斯模糊 + 渐变压暗 → 现代化文字排版。

双平台共用同一份视觉逻辑：Windows 直接把整张合成图贴到 tkinter；
macOS 用 compose_background() 出背景位图、文字由 AppKit 原生绘制保证清晰度。
"""
import time

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from core import textfonts

WHITE = (255, 255, 255)
GRADE_COLORS = {"A": (61, 214, 140), "B": (249, 180, 78), "C": (168, 172, 180)}
RATIO_COLORS = {"极高": (61, 214, 140), "高": (168, 181, 255), "一般": (168, 172, 180)}


# ---------------------------------------------------------------- 背景

_BG_CACHE = {}


def fallback_background(size):
    """无壁纸兜底：深蓝黑纵向渐变 + 底部更暗。"""
    w, h = size
    top, bottom = (16, 19, 26), (26, 32, 48)
    img = Image.new("RGB", (1, h))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return img.resize((w, h), Image.BILINEAR)


def compose_background(wallpaper_path, size, blur_radius=24, dim=0.45):
    """封面式缩放 → 高斯模糊 → 整体压暗 + 底部更深的纵向渐变（结果带缓存）。"""
    key = (str(wallpaper_path), tuple(size), int(blur_radius), round(float(dim), 3))
    hit = _BG_CACHE.get(key)
    if hit is not None:
        return hit.copy()

    w, h = size
    if wallpaper_path:
        try:
            src = Image.open(wallpaper_path).convert("RGB")
            scale = max(w / src.width, h / src.height)
            src = src.resize((max(w, int(src.width * scale)), max(h, int(src.height * scale))),
                             Image.LANCZOS)
            src = src.crop(((src.width - w) // 2, (src.height - h) // 2,
                            (src.width - w) // 2 + w, (src.height - h) // 2 + h))
            src = ImageEnhance.Color(src).enhance(1.08)
            bg = src.filter(ImageFilter.GaussianBlur(blur_radius))
        except Exception:
            bg = fallback_background(size)
    else:
        bg = fallback_background(size)

    # 压暗叠层：顶部 dim*0.85，底部 dim*1.35（下深上浅，视觉重心留给文字）
    base = max(0, min(255, int(dim * 255)))
    grad = Image.new("L", (1, h))
    px = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = int(base * (0.85 + 0.5 * t))
    black = Image.new("RGB", (w, h), (5, 6, 9))
    bg = Image.composite(black, bg, grad.resize((w, h)))
    _BG_CACHE[key] = bg
    return bg.copy()


# ---------------------------------------------------------------- 文本工具

def wrap_text(text, font, max_w, draw=None):
    """按像素宽度折行（中文逐字、英文按词）。"""
    if draw is None:
        draw = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    lines, cur = [], ""
    for ch in text:
        trial = cur + ch
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = ch.lstrip() if ch == " " else ch
    if cur:
        lines.append(cur)
    return lines or [""]


# ---------------------------------------------------------------- 整帧合成

def render_slide(entry, size, cfg, wallpaper_path=None, show_clock=True, footer="",
                 draw_text=True):
    """渲染一帧完整画面（背景 + 徽章 + 标题 + 描述 + 页脚）。PIL.Image (RGB)。

    布局分区固定：标题块（徽章 + 标题）锚定在屏幕上三分线（0.333h）的底部，
    字号缩小；描述区从三分线往下到 0.885h，字号按文字量自动缩小，
    内容完整显示不截断。draw_text=False 只渲染背景（供切换动画的
    文字淡入分层使用）。"""
    w, h = size
    bg = compose_background(wallpaper_path, size,
                            cfg.get("blur_radius", 12), cfg.get("dim", 0.45)).convert("RGBA")
    if not draw_text:
        return bg.convert("RGB")

    x0 = int(w * 0.085)
    max_text_w = int(w * 0.80)
    desc_max_w = int(w * 0.72)
    top_third = int(h * 0.333)   # 上三分线：标题块底部锚定位置
    y_top = int(h * 0.030)       # 顶部安全边距
    desc_bottom = int(h * 0.885)  # 描述区底界（页脚时钟上方）

    grade = (entry.get("grade") or "?").upper()
    gcolor = GRADE_COLORS.get(grade, GRADE_COLORS["C"])
    ratio = entry.get("ratio")
    sec = entry.get("section_title", "")
    title_text = entry.get("title", "")
    desc = (entry.get("desc") or "").strip()  # 条文完整显示，不截断

    # ---- 标题块（徽章 + 标题，字号缩小）底边锚定上三分线 ----
    def tlayout(st):
        title_font = textfonts.load(max(9, int(h * 0.040 * st)), "bold")
        meta_font = textfonts.load(max(7, int(h * 0.018 * st)), "regular")
        probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        chip_h = int(h * 0.026 * st)
        block = chip_h + int(h * 0.024 * st)
        tlines = wrap_text(title_text, title_font, max_text_w, probe)
        block += len(tlines) * int(h * 0.040 * st * 1.30)
        return block, (title_font, meta_font, chip_h, tlines)

    st = 1.0
    tblock, tdata = tlayout(st)
    while tblock > top_third - y_top and st > 0.5:  # 超出上三分之一区 → 缩小
        st *= 0.92
        tblock, tdata = tlayout(st)
    title_font, meta_font, chip_h, tlines = tdata

    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    chips = []
    if sec:
        chips.append((sec, (235, 235, 245, 210), None))
    chips.append(("%s 级" % grade, gcolor + (235,), gcolor + (52,)))
    if ratio in RATIO_COLORS:
        chips.append(("性价比 " + ratio, RATIO_COLORS[ratio] + (235,), RATIO_COLORS[ratio] + (52,)))

    y = top_third - tblock  # 标题块从上往下排，底边落在三分线
    cx = x0
    for label, fg, bgc in chips:
        tw = d.textlength(label, font=meta_font)
        pad_x = int(h * 0.010 * st)
        if bgc:
            d.rounded_rectangle([cx, y, cx + tw + pad_x * 2, y + chip_h],
                                radius=chip_h // 2, fill=bgc)
        d.text((cx + (pad_x if bgc else 0), y + (chip_h - int(h * 0.016 * st)) // 2),
               label, font=meta_font, fill=fg)
        cx += tw + pad_x * 2 + int(w * 0.012 * st)
    y += chip_h + int(h * 0.024 * st)

    # 标题（缩小字号，按需换行）
    tlh = int(h * 0.040 * st * 1.30)
    for ln in tlines:
        d.text((x0, y), ln, font=title_font, fill=WHITE + (248,))
        y += tlh

    # 标题下渐隐强调线（紧贴三分线上方）
    y += int(h * 0.010 * st)
    d.rounded_rectangle([x0, y, x0 + int(w * 0.06), y + max(3, int(h * 0.004 * st))],
                        radius=2, fill=gcolor + (215,))

    # ---- 描述区：三分线下方开始，字号按文字量自适应，完整显示 ----
    desc_max_h = desc_bottom - (top_third + int(h * 0.030))

    def dlayout(sd):
        desc_font = textfonts.load(max(8, int(h * 0.030 * sd)), "regular")
        probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        dlines = wrap_text(desc, desc_font, desc_max_w, probe) if desc else []
        block = len(dlines) * int(h * 0.030 * sd * 1.66)
        return block, (desc_font, dlines)

    sd = 1.0
    dblock, ddata = dlayout(sd)
    while dblock > desc_max_h and sd > 0.38:  # 超出描述区 → 缩小字号重排
        sd *= 0.92
        dblock, ddata = dlayout(sd)
    desc_font, dlines = ddata

    y = top_third + int(h * 0.030)
    dlh = int(h * 0.030 * sd * 1.66)
    for ln in dlines:
        d.text((x0, y), ln, font=desc_font, fill=(235, 235, 245, 205))
        y += dlh

    # 页脚：左下角时钟；右下角日期（年月日 + 周几）
    small_font = textfonts.load(max(7, int(h * 0.018)), "light")
    if show_clock:
        d.text((int(w * 0.085), int(h * 0.90)), time.strftime("%H:%M"),
               font=small_font, fill=(235, 235, 245, 165))
    if footer:
        tw = d.textlength(footer, font=small_font)
        d.text((int(w * 0.915) - tw, int(h * 0.945)), footer,
               font=small_font, fill=(235, 235, 245, 120))

    # 软阴影：把文字层复制成黑色并高斯模糊，垫在文字下面
    alpha = layer.split()[3]
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda a: int(a * 0.55)))
    black_layer = Image.new("RGBA", size, (0, 0, 0, 255))
    black_layer.putalpha(shadow.split()[3])
    shadow = black_layer.filter(ImageFilter.GaussianBlur(int(h * 0.008)))

    out = Image.alpha_composite(bg, shadow).convert("RGB")
    out.paste(layer, (0, 0), layer)
    return out
