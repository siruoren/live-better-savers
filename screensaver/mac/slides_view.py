# -*- coding: utf-8 -*-
"""共享幻灯片视图：NSView 子类，供独立 helper 进程使用。

与系统屏保宿主零耦合（不 import ScreenSaver 框架），由 helper 进程在一个
全屏无边框窗口里运行。视觉与 Windows 端一致：背景用 core.render 合成的
模糊 Bing 壁纸位图，文字用 AppKit 原生绘制，每条建议停留 duration_minutes
分钟后随机切换并淡入淡出。

健壮性：启动同步先画首帧（缓存/内置种子），所有后台下载与磁盘写入都在
try 包裹下，任何失败都不影响视图存活。
"""
import io
import queue
import random
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import objc
from AppKit import (NSAnimationContext, NSBezierPath, NSColor, NSFont,
                    NSFontAttributeName, NSForegroundColorAttributeName,
                    NSImage, NSImageScaleProportionallyUpOrDown, NSImageView,
                    NSMakePoint, NSMakeRect, NSMutableAttributedString,
                    NSMutableParagraphStyle, NSParagraphStyleAttributeName,
                    NSShadow, NSShadowAttributeName, NSTextAlignmentLeft,
                    NSTextAlignmentRight, NSTextField, NSTextView, NSView)
from Foundation import NSData, NSRange, NSTimer

from core import bing, book, config

FADE_OUT, FADE_IN = 0.9, 0.9

GRADE_COLORS = {"A": (61, 214, 140), "B": (249, 180, 78), "C": (168, 172, 180)}
RATIO_COLORS = {"极高": (61, 214, 140), "高": (168, 181, 255), "一般": (168, 172, 180)}

FONT_BOLD_CANDIDATES = ["PingFangSC-Semibold", "PingFangSC-Medium", "HiraginoSansGB-W6"]
FONT_REG_CANDIDATES = ["PingFangSC-Regular", "HiraginoSansGB-W3"]


def _font(candidates, size, fallback_bold=False):
    for name in candidates:
        f = NSFont.fontWithName_size_(name, size)
        if f is not None:
            return f
    return NSFont.boldSystemFontOfSize_(size) if fallback_bold else NSFont.systemFontOfSize_(size)


def _pil_to_nsimage(pil_img):
    buf = io.BytesIO()
    pil_img.save(buf, "PNG")
    data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    return NSImage.alloc().initWithData_(data)


def _color(rgb_a):
    r, g, b, a = rgb_a
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255.0, g / 255.0, b / 255.0, a / 255.0)


def _attr_string(parts):
    """parts: [(text, dict(font=, color=(r,g,b,a), shadow=, spacing=)), ...] → 富文本"""
    out = NSMutableAttributedString.alloc().initWithString_("".join(p[0] for p in parts))
    pos = 0
    for text, style in parts:
        rng = NSRange(pos, len(text))
        pos += len(text)
        out.addAttribute_value_range_(NSFontAttributeName, style["font"], rng)
        out.addAttribute_value_range_(NSForegroundColorAttributeName, _color(style.get("color", (255, 255, 255, 255))), rng)
        para = NSMutableParagraphStyle.alloc().init()
        para.setLineSpacing_(style.get("spacing", 0.0))
        para.setAlignment_(NSTextAlignmentLeft)
        out.addAttribute_value_range_(NSParagraphStyleAttributeName, para, rng)
        if style.get("shadow"):
            sh = NSShadow.alloc().init()
            sh.setShadowColor_(NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.55))
            sh.setShadowBlurRadius_(8)
            sh.setShadowOffset_(NSMakePoint(0, -2))
            out.addAttribute_value_range_(NSShadowAttributeName, sh, rng)
    return out


def render_fallback_entry():
    return {"no": 0, "title": "好好生活",
            "desc": "正在获取最新内容……如长时间无数据，请检查网络，"
                    "或在「屏幕保护程序选项」里配置代理后更新。",
            "grade": "-", "ratio": None, "section_title": "", "section_no": 0}


class SlidesView(NSView):
    """幻灯片视图。属性统一 _saver_ 前缀。is_preview 由创建方传入。"""

    def initWithFrame_isPreview_(self, frame, is_preview):
        self = objc.super(SlidesView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._saver_cfg = config.load()
        self._saver_is_preview = bool(is_preview)
        self._saver_entries = None
        self._saver_wp = None
        self._saver_index = 0
        self._saver_shown_since = 0.0
        self._saver_built = False
        self._saver_fading = False
        self._saver_clock_minute = None
        self._saver_queue = queue.Queue()
        self._saver_timer = None
        self._saver_booted = False
        return self

    # ------------------------------------------------------------ 生命周期

    def start(self):
        """启动放映（等价于屏保的 startAnimation）。"""
        self._saver_boot()
        if self._saver_timer is None:
            self._saver_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0, self, "saverTick:", None, True)
        threading.Thread(target=self._saver_load_data, daemon=True).start()

    def stop(self):
        if self._saver_timer is not None:
            self._saver_timer.invalidate()
            self._saver_timer = None

    def reloadConfig(self):
        self._saver_cfg = config.load()
        self._saver_entries = None
        threading.Thread(target=self._saver_load_data, daemon=True).start()

    # ------------------------------------------------------------ 启动首帧

    def _saver_boot(self):
        if self._saver_booted:
            return
        self._saver_booted = True
        try:
            wp = bing.cached_wallpaper()  # 只查本地文件，不发网络请求
            if wp:
                self._saver_wp = wp
        except Exception:
            self._saver_wp = None
        try:
            self._saver_build_views()
        except Exception:
            import traceback
            traceback.print_exc()
            return
        try:
            entries = book.pick(self._saver_cfg)
            self._saver_entries = entries or None
        except Exception:
            self._saver_entries = None
        self._saver_pick_first()

    # ------------------------------------------------------------ 数据装载

    def _saver_load_data(self):
        cfg = self._saver_cfg
        entries, wp = None, None
        try:
            entries = book.pick(cfg)
            if not entries:
                book.refresh(cfg)
                entries = book.pick(cfg)
            else:
                book.refresh_if_stale(cfg)
            entries = entries or None
        except Exception:
            entries = None
        try:
            wp = bing.get_wallpaper(cfg)
        except Exception:
            wp = None
        self._saver_queue.put(("data", entries, wp))

    def saverTick_(self, _timer):
        try:
            while True:
                kind, entries, wp = self._saver_queue.get_nowait()
                if kind == "data":
                    self._saver_apply_data(entries, wp)
        except queue.Empty:
            pass

        if not self._saver_built or self._saver_fading:
            return

        try:
            duration = config.duration_seconds(self._saver_cfg)
            if self._saver_is_preview:
                duration = min(duration, 10.0)
            if self._saver_entries and time.time() - self._saver_shown_since >= duration:
                self._saver_show_next(fade=True)
            elif self._saver_entries:
                minute = time.strftime("%H:%M")
                if minute != self._saver_clock_minute:
                    self._saver_clock_minute = minute
                    self._saver_clock.setStringValue_(minute)
                    self._saver_credit.setStringValue_(config.date_text())  # 跨天刷新
        except Exception:
            pass

    def _saver_apply_data(self, entries, wp):
        try:
            if entries:
                self._saver_entries = entries
                if self._saver_index >= len(entries):
                    self._saver_index = 0
            if wp and wp.get("path"):
                self._saver_wp = wp
            if not self._saver_built:
                self._saver_build_views()
            f = self.bounds()
            w, h = f.size.width, f.size.height
            try:
                from core import render
                pil = render.compose_background(
                    self._saver_wp.get("path") if self._saver_wp else None,
                    (int(w), int(h)),
                    self._saver_cfg.get("blur_radius", 12),
                    self._saver_cfg.get("dim", 0.45))
                self._saver_bg.setImage_(_pil_to_nsimage(pil))
            except Exception:
                pass
            if self._saver_wp and self._saver_wp.get("copyright"):
                self._saver_credit.setStringValue_(config.date_text())
            if self._saver_entries:
                self._saver_show_entry(self._saver_entries[self._saver_index])
            else:
                self._saver_show_entry(render_fallback_entry())
        except Exception:
            import traceback
            traceback.print_exc()

    # ------------------------------------------------------------ 视图构建

    def _saver_build_views(self):
        if self._saver_built:
            return
        f = self.bounds()
        w, h = f.size.width, f.size.height
        container = NSView.alloc().initWithFrame_(f)
        container.setWantsLayer_(True)
        self.addSubview_(container)
        self._saver_container = container

        bg = NSImageView.alloc().initWithFrame_(f)
        bg.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        try:
            from core import render
            pil = render.compose_background(
                self._saver_wp.get("path") if self._saver_wp else None,
                (int(w), int(h)),
                self._saver_cfg.get("blur_radius", 12),
                self._saver_cfg.get("dim", 0.45))
            bg.setImage_(_pil_to_nsimage(pil))
        except Exception:
            pass
        container.addSubview_(bg)
        self._saver_bg = bg

        # 单文字视图（原版混排样式）：徽章 → 大标题 → 描述，从 0.28h 起
        text_w = w * 0.72
        text = NSTextView.alloc().initWithFrame_(NSMakeRect(w * 0.085, h * 0.10, text_w, h * 0.6))
        text.setEditable_(False)
        text.setSelectable_(False)
        text.setDrawsBackground_(False)
        text.setTextContainerInset_(NSMakePoint(0, 0))
        tc = text.textContainer()
        tc.setContainerSize_((text_w, 1e6))
        tc.setWidthTracksTextView_(False)
        container.addSubview_(text)
        self._saver_text = text
        self._saver_texts = [text]  # cover 切换时文字整体淡入

        small = max(11, int(h * 0.018))
        clock = NSTextField.labelWithString_(time.strftime("%H:%M"))
        clock.setFont_(_font(FONT_REG_CANDIDATES, small))
        clock.setTextColor_(_color((235, 235, 245, 160)))
        clock.setFrame_(NSMakeRect(w * 0.085, h * 0.075, w * 0.3, small * 1.8))
        container.addSubview_(clock)
        self._saver_clock = clock

        credit_text = config.date_text()  # 右下角：年月日 + 周几
        credit = NSTextField.labelWithString_(credit_text)
        credit.setFont_(_font(FONT_REG_CANDIDATES, small))
        credit.setTextColor_(_color((235, 235, 245, 115)))
        credit.setAlignment_(NSTextAlignmentRight)
        credit.setFrame_(NSMakeRect(w * 0.085, h * 0.042, w * 0.83, small * 1.8))
        container.addSubview_(credit)
        self._saver_credit = credit

        self._saver_built = True

    def drawRect_(self, rect):
        NSColor.blackColor().setFill()
        NSBezierPath.bezierPathWithRect_(rect).fill()

    # ------------------------------------------------------------ 内容切换

    def _saver_pick_first(self):
        if self._saver_entries:
            # 显示顺序：默认随机起始，顺序模式从第一条开始
            if not self._saver_cfg.get("shuffle", True):
                self._saver_index = 0
            else:
                self._saver_index = random.randrange(len(self._saver_entries))
            self._saver_show_entry(self._saver_entries[self._saver_index])
        else:
            self._saver_show_entry(render_fallback_entry())

    def _saver_show_next(self, fade=False):
        entries = self._saver_entries
        if not entries:
            return
        n = len(entries)
        # 显示顺序：shuffle=随机换（避免重复），否则顺序轮播
        if self._saver_cfg.get("shuffle", True):
            self._saver_index = (self._saver_index + 1 + random.randrange(max(1, n - 1))) % n
        else:
            self._saver_index = (self._saver_index + 1) % n
        entry = entries[self._saver_index]
        # 切换效果：cover=覆盖（从底部升起+文字淡入）fade=淡化 none=直接切换
        effect = config.transition_effect(self._saver_cfg) if fade else "none"
        if effect == "none":
            self._saver_show_entry(entry)
            return
        self._saver_fading = True
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(FADE_OUT)
        self._saver_container.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            FADE_OUT + 0.05, self, "saverSwap:", {"entry": entry, "effect": effect}, False)

    def saverSwap_(self, timer):
        timer.invalidate()
        info = timer.userInfo()
        entry, effect = info["entry"], info["effect"]
        self._saver_show_entry(entry)
        c = self._saver_container
        if effect == "cover":
            # PPT 覆盖动画：新画面从屏幕底部升起覆盖旧画面（不透明）
            f = self.bounds()
            h = f.size.height
            final = c.frame()
            c.setFrame_(NSMakeRect(final.origin.x, final.origin.y - h,
                                   final.size.width, final.size.height))
            c.setAlphaValue_(1.0)
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(0.6)
            c.animator().setFrame_(final)
            NSAnimationContext.endGrouping()
            # 文字淡入：覆盖进行时文字保持透明，随后 0.5s 淡入
            for t in self._saver_texts:
                t.setAlphaValue_(0.0)
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                0.45, self, "saverTextFadeIn:", None, False)
        else:  # fade：原位淡化
            c.setAlphaValue_(0.0)
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(FADE_IN)
            c.animator().setAlphaValue_(1.0)
            NSAnimationContext.endGrouping()
        self._saver_fading = False

    def saverTextFadeIn_(self, timer):
        timer.invalidate()
        for t in self._saver_texts:
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(0.5)
            t.animator().setAlphaValue_(1.0)
            NSAnimationContext.endGrouping()

    def _saver_show_entry(self, entry):
        if not self._saver_built:
            return
        try:
            f = self.bounds()
            w, h = f.size.width, f.size.height

            grade = (entry.get("grade") or "-").upper()
            gcolor = GRADE_COLORS.get(grade, GRADE_COLORS["C"])
            rcolor = RATIO_COLORS.get(entry.get("ratio"), (168, 172, 180))
            sec = entry.get("section_title") or ""
            desc = (entry.get("desc") or "").strip()  # 条文完整显示，不截断

            text = self._saver_text
            lm = text.layoutManager()
            # 原版样式：文字块从 0.28h 起连续排版；描述过多时整体字号缩小，
            # 保证块高不超过固定区域（0.28h → 0.885h，页脚上方）。
            top = h * 0.28
            max_block = h * 0.58
            scale = 1.0
            while True:
                title_size = int(h * 0.056 * scale)
                desc_size = int(h * 0.030 * scale)
                meta_size = int(h * 0.020 * scale)
                title_font = _font(FONT_BOLD_CANDIDATES, title_size, fallback_bold=True)
                desc_font = _font(FONT_REG_CANDIDATES, desc_size)
                meta_font = _font(FONT_REG_CANDIDATES, meta_size)

                # 标题单行显示：超宽时单独缩小字号（下限 0.022h），不换行不截断
                tmin = max(10, int(h * 0.022))
                while title_size > tmin:
                    tstr = _attr_string([(entry.get("title", ""),
                                          {"font": title_font, "color": (255, 255, 255, 248),
                                           "shadow": True, "spacing": title_size * 0.30})])
                    if tstr.size().width <= w * 0.72:
                        break
                    title_size = max(tmin, int(title_size * 0.92))
                    title_font = _font(FONT_BOLD_CANDIDATES, title_size, fallback_bold=True)

                parts = []
                if sec:
                    parts.append((sec + "   ", {"font": meta_font, "color": (235, 235, 245, 190)}))
                if grade != "-":
                    parts.append(("%s 级" % grade, {"font": meta_font, "color": gcolor + (235,)}))
                if entry.get("ratio"):
                    parts.append(("   性价比 %s" % entry["ratio"],
                                  {"font": meta_font, "color": rcolor + (235,)}))
                parts.append(("\n\n", {"font": meta_font, "color": (255, 255, 255, 0)}))
                parts.append((entry.get("title", ""),
                              {"font": title_font, "color": (255, 255, 255, 248),
                               "shadow": True, "spacing": title_size * 0.30}))
                parts.append(("\n\n", {"font": title_font, "color": (255, 255, 255, 0)}))
                if desc:
                    parts.append((desc,
                                  {"font": desc_font, "color": (235, 235, 245, 205),
                                   "spacing": desc_size * 0.66}))

                text.textStorage().setAttributedString_(_attr_string(parts))
                lm.ensureLayoutForTextContainer_(text.textContainer())
                used = lm.usedRectForTextContainer_(text.textContainer())
                if used.size.height <= max_block or scale <= 0.38:
                    break
                scale *= 0.92

            text.setFrame_(NSMakeRect(w * 0.085, h - top - used.size.height,
                                      text.textContainer().containerSize().width,
                                      used.size.height + 8))
            self._saver_shown_since = time.time()
            self._saver_clock_minute = time.strftime("%H:%M")
            self._saver_clock.setStringValue_(self._saver_clock_minute)
        except Exception:
            import traceback
            traceback.print_exc()
