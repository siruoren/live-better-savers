# -*- coding: utf-8 -*-
"""macOS 屏保设置面板（configureSheet 的原生 AppKit 实现）。

包含：大类勾选、每条时长、背景模糊、代理地址、重试次数、立即更新。
保存后回调 view.sheetDidClose() 让屏保重新加载配置与数据。
布局统一使用「距内容区顶部的距离 y_top」定位（窗口高 620）。
"""
import threading
import time

from AppKit import (NSApp, NSBackingStoreBuffered, NSBezelStyleRounded, NSButton,
                    NSButtonTypeMomentaryPushIn, NSButtonTypeSwitch, NSColor, NSFont,
                    NSOnState, NSOffState, NSPopUpButton, NSSlider, NSScrollView,
                    NSTextField, NSTitledWindowMask, NSView, NSWindow)
from Foundation import NSObject

import objc  # noqa: E402

from core import book, config

DURATIONS = [1, 5, 10, 15, 20, 30, 45, 60]
SHEET_W, SHEET_H = 480, 620


def _place(parent, view, x, y_top, w, h):
    """按「距父视图顶部的距离 y_top」放置控件。"""
    parent.addSubview_(view)
    view.setFrame_(((x, parent.frame().size.height - y_top - h), (w, h)))
    return view


def _label(parent, text, x, y_top, w, h=20, size=13, gray=False):
    lbl = NSTextField.labelWithString_(text)
    lbl.setFont_(NSFont.systemFontOfSize_(size))
    if gray:
        lbl.setTextColor_(NSColor.grayColor())
    return _place(parent, lbl, x, y_top, w, h)


def _button(parent, title, action, target, x, y_top, w, h, kind="push"):
    """kind: push=圆角按钮 / link=无边框文字按钮 / checkbox=勾选框"""
    btn = NSButton.alloc().initWithFrame_(((0, 0), (w, h)))
    btn.setTitle_(title)
    btn.setTarget_(target)
    btn.setAction_(action)
    if kind == "push":
        btn.setBezelStyle_(NSBezelStyleRounded)
    else:
        btn.setBordered_(False)
    btn.setButtonType_(NSButtonTypeSwitch if kind == "checkbox"
                       else NSButtonTypeMomentaryPushIn)
    return _place(parent, btn, x, y_top, w, h)


class SheetController(NSObject):
    """设置面板控制器：持有控件引用，负责读/写配置。"""

    def initWithView_(self, saver_view):
        self = objc.super(SheetController, self).init()
        if self is None:
            return None
        self.saver_view = saver_view
        self.cfg = dict(saver_view._saver_cfg)
        self.cache = book.load_cache()
        self.check_vars = {}   # NSButton → 节号
        self.updating = False
        self.window_ref = None
        return self

    # ---- 构建 UI ----

    def build_ui(self, content):
        self.content = content

        self.status = _label(content, self._status_text(), 20, 14, 330, size=12, gray=True)
        self.btn_update = _button(content, "立即更新数据", "updateData:", self,
                                  350, 12, 110, 28, kind="push")

        _label(content, "显示的大类（不勾选 = 全部显示）", 20, 54, 280)
        _button(content, "全选", "selectAll:", self, 306, 54, 60, 20, kind="link")
        _button(content, "清空", "selectNone:", self, 366, 54, 60, 20, kind="link")

        # 节勾选列表（滚动区）：y_top 82 → 470
        self.scroll = NSScrollView.alloc().initWithFrame_(((0, 0), (440, 388)))
        _place(content, self.scroll, 20, 82, 440, 388)
        self.scroll.setHasVerticalScroller_(True)
        self._rebuild_list()

        # 每条时长（y_top 480）
        _label(content, "每条显示", 20, 480, 70)
        self.dur_popup = NSPopUpButton.alloc().initWithFrame_(((0, 0), (90, 26)))
        _place(content, self.dur_popup, 90, 478, 90, 26)
        durations = list(DURATIONS)
        cur = int(self.cfg.get("duration_minutes", 10))
        if cur not in durations:
            durations.append(cur)
            durations.sort()
        self.dur_popup.addItemsWithTitles_(["%d 分钟" % d for d in durations])
        self.dur_popup.selectItemAtIndex_(durations.index(cur))
        self._durations = durations
        _label(content, "分钟后随机换下一条", 190, 482, 220, size=12, gray=True)

        # 背景模糊（y_top 516）
        _label(content, "背景模糊", 20, 516, 70)
        self.blur_slider = NSSlider.alloc().initWithFrame_(((0, 0), (240, 24)))
        _place(content, self.blur_slider, 90, 514, 240, 24)
        self.blur_slider.setMinValue_(0)
        self.blur_slider.setMaxValue_(60)
        self.blur_slider.setIntValue_(int(self.cfg.get("blur_radius", 24)))
        self.blur_slider.setTarget_(self)
        self.blur_slider.setAction_("blurChanged:")
        self.blur_label = _label(content, str(int(self.cfg.get("blur_radius", 24))), 340, 516, 40)

        # 代理与重试（y_top 552）
        _label(content, "代理地址", 20, 552, 70)
        self.proxy_field = NSTextField.alloc().initWithFrame_(((0, 0), (280, 24)))
        _place(content, self.proxy_field, 90, 550, 280, 24)
        self.proxy_field.setStringValue_(self.cfg.get("proxy", ""))
        self.proxy_field.setPlaceholderString_("http://127.0.0.1:7890，留空用系统代理")
        _label(content, "重试", 380, 552, 40)
        self.retry_popup = NSPopUpButton.alloc().initWithFrame_(((0, 0), (60, 26)))
        _place(content, self.retry_popup, 415, 550, 60, 26)
        self.retry_popup.addItemsWithTitles_([str(i) for i in range(1, 11)])
        self.retry_popup.selectItemAtIndex_(int(self.cfg.get("retries", 3)) - 1)

        # 底部按钮（y_top 584）
        btn_save = _button(content, "保存", "save:", self, 388, 584, 72, 30, kind="push")
        btn_save.setKeyEquivalent_("\r")
        _button(content, "取消", "cancel:", self, 312, 584, 70, 30, kind="push")

    # ---- 工具 ----

    def _status_text(self):
        if not self.cache:
            return "本地暂无数据，请先「立即更新数据」"
        secs = self.cache.get("sections", [])
        total = sum(len(s.get("entries", [])) for s in secs)
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.cache.get("updated", 0)))
        return "已缓存 %d 节 / %d 条（%s）" % (len(secs), total, t)

    def _rebuild_list(self):
        doc = self.scroll.documentView()
        if doc is not None:
            doc.removeFromSuperview()
        secs = (self.cache or {}).get("sections", [])
        line_h = 24
        doc = NSView.alloc().initWithFrame_(((0, 0), (400, max(1, len(secs)) * line_h + 8)))
        selected = set(self.cfg.get("sections") or [])
        y_top = 6
        for sec in secs:
            no = sec.get("no")
            title = "%s（%d 条）" % (sec.get("title", no), len(sec.get("entries", [])))
            btn = _button(doc, title, "noop:", self, 6, y_top, 380, line_h, kind="checkbox")
            btn.setState_(NSOnState if no in selected else NSOffState)
            self.check_vars[btn] = no
            y_top += line_h
        self.scroll.setDocumentView_(doc)

    # ---- 动作 ----

    def noop_(self, sender):
        pass

    def selectAll_(self, sender):
        for btn in self.check_vars:
            btn.setState_(NSOnState)

    def selectNone_(self, sender):
        for btn in self.check_vars:
            btn.setState_(NSOffState)

    def blurChanged_(self, sender):
        self.blur_label.setStringValue_(str(int(sender.intValue())))

    def updateData_(self, sender):
        if self.updating:
            return
        self.updating = True
        self.btn_update.setEnabled_(False)
        self.status.setStringValue_("正在下载最新数据……")
        # 先把面板上的代理/重试读进 cfg，刷新立即生效
        self.cfg["proxy"] = str(self.proxy_field.stringValue()).strip()
        self.cfg["retries"] = self.retry_popup.indexOfSelectedItem() + 1
        cfg_snapshot = dict(self.cfg)
        threading.Thread(target=self._update_work, args=(cfg_snapshot,), daemon=True).start()

    def _update_work(self, cfg_snapshot):
        ok = False
        try:
            ok = book.refresh(cfg_snapshot)
        except Exception:
            pass
        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "updateDone:", bool(ok), False)

    def updateDone_(self, ok):
        self.updating = False
        self.btn_update.setEnabled_(True)
        if ok:
            self.cache = book.load_cache()
            self._rebuild_list()
            self.status.setStringValue_(self._status_text())
        else:
            self.status.setStringValue_("更新失败：所有数据源均不可用，可填写代理后重试")

    def save_(self, sender):
        self.cfg["duration_minutes"] = self._durations[self.dur_popup.indexOfSelectedItem()]
        self.cfg["blur_radius"] = int(self.blur_slider.intValue())
        self.cfg["proxy"] = str(self.proxy_field.stringValue()).strip()
        self.cfg["retries"] = self.retry_popup.indexOfSelectedItem() + 1
        picked = sorted(no for btn, no in self.check_vars.items()
                        if btn.state() == NSOnState)
        self.cfg["sections"] = picked  # 空列表 = 全部
        config.save(self.cfg)
        self._close()
        self.saver_view.sheetDidClose()

    def cancel_(self, sender):
        self._close()

    def _close(self):
        NSApp.endSheet_(self.window_ref)
        self.window_ref.orderOut_(None)


def build_sheet(saver_view):
    """构建设置 sheet，返回 (NSWindow, SheetController)。"""
    ctrl = SheetController.alloc().initWithView_(saver_view)
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (SHEET_W, SHEET_H)), NSTitledWindowMask, NSBackingStoreBuffered, False)
    win.setTitle_("好好生活屏保 · 设置")
    ctrl.window_ref = win
    ctrl.build_ui(win.contentView())
    return win, ctrl
