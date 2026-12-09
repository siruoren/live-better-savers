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

    布局与样式沿用原版：文字块从 0.28h 起（徽章 → 大标题 → 强调线 → 描述）。
    描述内容过多时整体字号按比例缩小，保证在固定区域（0.28h~0.885h）内
    完整显示不截断。draw_text=False 只渲染背景（供切换动画的文字淡入
    分层使用）。"""
    w, h = size
    bg = compose_background(wallpaper_path, size,
                            cfg.get("blur_radius", 12), cfg.get("dim", 0.45)).convert("RGBA")
    if not draw_text:
        return bg.convert("RGB")

    x0 = int(w * 0.085)
    max_text_w = int(w * 0.80)
    desc_max_w = int(w * 0.72)
    y0 = int(h * 0.28)
    avail = int(h * 0.885) - y0  # 固定显示区域高度（页脚时钟上方收尾）

    grade = (entry.get("grade") or "?").upper()
    gcolor = GRADE_COLORS.get(grade, GRADE_COLORS["C"])
    ratio = entry.get("ratio")
    sec = entry.get("section_title", "")
    title_text = entry.get("title", "")
    desc = (entry.get("desc") or "").strip()  # 条文完整显示，不截断

    def layout(scale):
        """按 scale 计算字号/换行与文字块总高，返回 (总高, 布局数据)。"""
        probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        # 标题单行显示：超宽时单独缩小字号（下限 0.022h），不换行不截断
        title_size = int(h * 0.056 * scale)
        title_font = textfonts.load(max(9, title_size), "bold")
        tmin = max(10, int(h * 0.022))
        while title_size > tmin and probe.textlength(title_text, font=title_font) > max_text_w:
            title_size = max(tmin, int(title_size * 0.92))
            title_font = textfonts.load(max(9, title_size), "bold")
        title_lh = int(title_size * 1.30)
        desc_font = textfonts.load(max(8, int(h * 0.030 * scale)), "regular")
        meta_font = textfonts.load(max(7, int(h * 0.020 * scale)), "regular")
        fonts = (title_font, desc_font, meta_font)
        chip_h = int(h * 0.032 * scale)
        y = chip_h + int(h * 0.030 * scale)
        tlines = [title_text]  # 单行（字号已自适应）
        y += title_lh
        y += int(h * 0.012 * scale) + max(3, int(h * 0.004 * scale)) + int(h * 0.030 * scale)
        dlines = wrap_text(desc, desc_font, desc_max_w, probe) if desc else []
        y += len(dlines) * int(h * 0.030 * scale * 1.66)
        return y, (fonts, chip_h, tlines, dlines, title_lh)

    scale = 1.0
    total, laid = layout(scale)
    while total > avail and scale > 0.38:  # 超出固定区域 → 整体缩小字号重排
        scale *= 0.92
        total, laid = layout(scale)
    (title_font, desc_font, meta_font), chip_h, tlines, dlines, title_lh = laid

    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    # 徽章行：节名 · 证据等级 · 性价比
    chips = []
    if sec:
        chips.append((sec, (235, 235, 245, 210), None))
    chips.append(("%s 级" % grade, gcolor + (235,), gcolor + (52,)))
    if ratio in RATIO_COLORS:
        chips.append(("性价比 " + ratio, RATIO_COLORS[ratio] + (235,), RATIO_COLORS[ratio] + (52,)))

    cx = x0
    y = y0
    for label, fg, bgc in chips:
        tw = d.textlength(label, font=meta_font)
        pad_x = int(h * 0.012 * scale)
        if bgc:
            d.rounded_rectangle([cx, y, cx + tw + pad_x * 2, y + chip_h],
                                radius=chip_h // 2, fill=bgc)
        d.text((cx + (pad_x if bgc else 0), y + (chip_h - int(h * 0.020 * scale)) // 2 - int(h * 0.004)),
               label, font=meta_font, fill=fg)
        cx += tw + pad_x * 2 + int(w * 0.012 * scale)
    y += chip_h + int(h * 0.030 * scale)

    # 加粗大标题（单行，字号已自适应）
    for ln in tlines:
        d.text((x0, y), ln, font=title_font, fill=WHITE + (248,))
        y += title_lh

    # 标题下渐隐强调线
    y += int(h * 0.012 * scale)
    d.rounded_rectangle([x0, y, x0 + int(w * 0.06), y + max(3, int(h * 0.004 * scale))],
                        radius=2, fill=gcolor + (215,))
    y += max(3, int(h * 0.004 * scale)) + int(h * 0.030 * scale)

    # 描述（完整显示，不截断）
    dlh = int(h * 0.030 * scale * 1.66)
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
