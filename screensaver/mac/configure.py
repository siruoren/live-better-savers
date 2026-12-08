# -*- coding: utf-8 -*-
"""macOS 屏保设置面板（configureSheet 的原生 AppKit 实现）。

包含：条目编辑（人生指南 / 每部法律并列为顶层条目，点名称展开章节勾选，
每个条目章节区有全选/全不选勾选框）、每条时长、背景模糊、代理地址、重试
次数、立即更新（按钮显示最新一次数据更新时间）。
保存后回调 view.sheetDidClose() 让屏保重新加载配置与数据。
布局统一使用「距内容区顶部的距离 y_top」定位（窗口高 620）。
"""
import threading
import time

from AppKit import (NSApp, NSBackingStoreBuffered, NSBezelStyleRounded, NSButton,
                    NSButtonTypeMomentaryPushIn, NSButtonTypeRadio,
                    NSButtonTypeSwitch, NSColor, NSFont,
                    NSOffState, NSOnState, NSPopUpButton, NSSlider, NSScrollView,
                    NSTextAlignmentLeft, NSTextField, NSTitledWindowMask, NSView,
                    NSWindow)
from Foundation import NSObject

import objc  # noqa: E402

from core import book, config, laws

DURATIONS = [10, 30, 60, 120, 300, 600, 1200, 1800, 3600]  # 秒
SHEET_W, SHEET_H = 480, 620
ROW_H = 24


def _dur_title(secs):
    """时长选项标题：不足 1 分钟显示秒，否则显示分钟。"""
    return "%d 秒" % secs if secs < 60 else "%d 分钟" % (secs // 60)


class FlippedDocView(NSView):
    """条目树文档视图：翻转坐标系，滚动区初始位置 = 列表顶部。"""

    def isFlipped(self):
        return True


def _place(parent, view, x, y_top, w, h):
    """按「距父视图顶部的距离 y_top」放置控件（父视图翻转时 y_top 直接可用）。"""
    parent.addSubview_(view)
    if parent.isFlipped():
        view.setFrame_(((x, y_top), (w, h)))
    else:
        view.setFrame_(((x, parent.frame().size.height - y_top - h), (w, h)))
    return view


def _label(parent, text, x, y_top, w, h=20, size=13, gray=False):
    lbl = NSTextField.labelWithString_(text)
    lbl.setFont_(NSFont.systemFontOfSize_(size))
    if gray:
        lbl.setTextColor_(NSColor.grayColor())
    return _place(parent, lbl, x, y_top, w, h)


def _button(parent, title, action, target, x, y_top, w, h, kind="push"):
    """kind: push=圆角按钮 / link=无边框文字按钮 / checkbox=勾选框 / radio=单选框"""
    btn = NSButton.alloc().initWithFrame_(((0, 0), (w, h)))
    btn.setTitle_(title)
    btn.setTarget_(target)
    btn.setAction_(action)
    if kind == "push":
        btn.setBezelStyle_(NSBezelStyleRounded)
    else:
        btn.setBordered_(False)
    btn.setButtonType_(NSButtonTypeSwitch if kind == "checkbox"
                       else NSButtonTypeRadio if kind == "radio"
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
        self.laws_cache = laws.load_laws_cache()
        # 树形条目状态：key = "book" 或法律短名（勾选状态存 Python 侧，
        # 展开/收起重建控件时不丢失未保存的编辑）
        self.expanded = set()
        self.entry_state = {}       # key → 条目启用 bool
        self.master_state = {}      # key → 全选框 bool（默认不勾）
        self.child_state = {}       # key → {节号: 章节 bool}
        # 当前可见控件引用（仅用于事件回调定位，不承载状态）
        self.entry_keys = {}        # 条目名按钮 → key
        self.entry_btn_keys = {}    # 条目勾选框 → key
        self.master_keys = {}       # 全选按钮 → key
        self.child_btn_keys = {}    # 章节 NSButton → (key, 节号)
        self._init_tree_state()
        self.updating = False
        self.window_ref = None
        return self

    def _init_tree_state(self):
        src = self.cfg.get("sources") if isinstance(self.cfg.get("sources"), dict) else {}
        book_src = src.get("book") if isinstance(src.get("book"), dict) else {}
        laws_src = src.get("laws") if isinstance(src.get("laws"), dict) else {}
        legacy_secs = [s for s in (laws_src.get("sections") or []) if isinstance(s, int)]
        for key, _name, secs in self._entries_model():
            if key == "book":
                enabled = bool(book_src.get("enabled", True))
            else:
                g = (laws_src.get("groups") or {}).get(key)
                enabled = bool(g.get("enabled", False)) if isinstance(g, dict) else False
            self.entry_state[key] = enabled
            self.master_state[key] = False  # 全选框默认未勾选
            saved_secs = self._saved_sections_for(
                key, book_src if key == "book" else laws_src, legacy_secs)
            self.child_state[key] = {sec.get("no"): (sec.get("no") in saved_secs)
                                     for sec in secs}

    # ---- 构建 UI ----

    def build_ui(self, content):
        self.content = content

        self.status = _label(content, self._status_text(), 20, 14, 330, size=12, gray=True)
        self.btn_update = _button(content, self._update_btn_title(), "updateData:", self,
                                  350, 12, 110, 28, kind="push")

        _label(content, "内容条目（勾选启用；点击名称展开章节，不勾选章节 = 全部显示）",
               20, 54, 340)

        # 条目树（滚动区）：y_top 82 → 470
        self.scroll = NSScrollView.alloc().initWithFrame_(((0, 0), (440, 388)))
        _place(content, self.scroll, 20, 82, 440, 388)
        self.scroll.setHasVerticalScroller_(True)
        self._rebuild_list()

        # 每条时长（y_top 480，秒制，最小 10 秒）
        _label(content, "每条显示", 20, 480, 70)
        self.dur_popup = NSPopUpButton.alloc().initWithFrame_(((0, 0), (110, 26)))
        _place(content, self.dur_popup, 90, 478, 110, 26)
        durations = list(DURATIONS)
        cur = int(config.duration_seconds(self.cfg))
        if cur not in durations:
            durations.append(cur)
            durations.sort()
        self.dur_popup.addItemsWithTitles_([_dur_title(d) for d in durations])
        self.dur_popup.selectItemAtIndex_(durations.index(cur))
        self._durations = durations

        # 显示顺序 + 切换效果下拉框
        self.order_popup = NSPopUpButton.alloc().initWithFrame_(((0, 0), (66, 26)))
        _place(content, self.order_popup, 244, 478, 66, 26)
        self.order_popup.addItemsWithTitles_(["随机", "顺序"])
        self.order_popup.selectItemAtIndex_(0 if self.cfg.get("shuffle", True) else 1)
        _label(content, "切换效果", 318, 482, 60, size=12, gray=True)
        self.trans_popup = NSPopUpButton.alloc().initWithFrame_(((0, 0), (80, 26)))
        _place(content, self.trans_popup, 380, 478, 80, 26)
        self.trans_popup.addItemsWithTitles_(["覆盖", "淡化", "直接"])
        t = self.cfg.get("transition", "cover")
        self.trans_popup.selectItemAtIndex_({"fade": 1, "none": 2}.get(t, 0))

        # 背景模糊（y_top 516）
        _label(content, "背景模糊", 20, 516, 70)
        self.blur_slider = NSSlider.alloc().initWithFrame_(((0, 0), (240, 24)))
        _place(content, self.blur_slider, 90, 514, 240, 24)
        self.blur_slider.setMinValue_(0)
        self.blur_slider.setMaxValue_(60)
        self.blur_slider.setIntValue_(int(self.cfg.get("blur_radius", 12)))
        self.blur_slider.setTarget_(self)
        self.blur_slider.setAction_("blurChanged:")
        self.blur_label = _label(content, str(int(self.cfg.get("blur_radius", 12))), 340, 516, 40)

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

    def _latest_updated(self):
        """数据更新时间：首次打包种子时间或最近一次更新成功时间；无记录返回 None。"""
        t = config.data_updated_at(self.cfg)
        return t or None

    def _update_btn_title(self):
        t = self._latest_updated()
        if t:
            return "立即更新数据（%s）" % time.strftime("%m-%d %H:%M", time.localtime(t))
        return "立即更新数据"

    def _status_text(self):
        parts = []
        for cache, label in ((self.cache, "人生指南"), (self.laws_cache, "法律")):
            secs = (cache or {}).get("sections", [])
            if secs:
                total = sum(len(s.get("entries", [])) for s in secs)
                parts.append("%s %d节/%d条" % (label, len(secs), total))
        if not parts:
            return "本地暂无数据，请先「立即更新数据」"
        t = self._latest_updated()
        if t:
            return "%s（%s）" % ("；".join(parts),
                                time.strftime("%m-%d %H:%M", time.localtime(t)))
        return "；".join(parts)

    def _entries_model(self):
        """顶层条目模型：[(key, 名称, 节列表)]，key = "book" 或法律短名。"""
        model = [("book", "人生指南", (self.cache or {}).get("sections", []))]
        grouped = {}
        for sec in (self.laws_cache or {}).get("sections", []):
            name = book.law_group_of(sec.get("title", "")) or "未命名"
            grouped.setdefault(name, []).append(sec)
        for name, secs in grouped.items():
            model.append((name, name, secs))
        return model

    def _saved_sections_for(self, key, src_cfg, legacy_secs):
        """条目 key 对应的已保存章节集合：groups 里有配置用配置，否则用旧扁平列表。"""
        if key == "book":
            return set(src_cfg.get("sections") or [])
        g = (src_cfg.get("groups") or {}).get(key)
        if g is not None:
            return set(g.get("sections") or [])
        return set(legacy_secs)  # 旧扁平配置按节号精确对应到各部

    def _rebuild_list(self):
        # 保持滚动位置：展开/收起只在条目下方增删行，上方内容不变
        old_origin = self.scroll.contentView().bounds().origin
        doc = self.scroll.documentView()
        if doc is not None:
            doc.removeFromSuperview()
        model = self._entries_model()
        n_rows = len(model) + sum(len(secs) + 1 for key, _n, secs in model
                                  if key in self.expanded)
        doc = FlippedDocView.alloc().initWithFrame_(((0, 0), (400, max(1, n_rows) * ROW_H + 8)))

        self.entry_keys, self.entry_btn_keys = {}, {}
        self.master_keys, self.child_btn_keys = {}, {}

        y_top = 6
        for key, name, secs in model:
            count = sum(len(s.get("entries", [])) for s in secs)
            # 条目行：勾选框（启用开关，与章节勾选相互独立）+ 名称按钮（展开/收起）
            cb = _button(doc, "", "entryToggle:", self, 6, y_top, 20, ROW_H, kind="checkbox")
            cb.setState_(NSOnState if self.entry_state.get(key) else NSOffState)
            self.entry_btn_keys[cb] = key
            arrow = "▾" if key in self.expanded else "▸"
            nb = _button(doc, "%s %s（%d 条）" % (arrow, name, count),
                         "toggleEntry:", self, 30, y_top, 360, ROW_H, kind="link")
            nb.setAlignment_(NSTextAlignmentLeft)
            self.entry_keys[nb] = key
            y_top += ROW_H
            if key not in self.expanded:
                continue
            # 章节区：全选/全不选勾选框（勾上 = 全选，取消 = 全不选）
            mb = _button(doc, "全选", "masterToggle:", self, 30, y_top, 360, ROW_H,
                         kind="checkbox")
            mb.setState_(NSOnState if self.master_state.get(key) else NSOffState)
            self.master_keys[mb] = key
            y_top += ROW_H
            for sec in secs:
                no = sec.get("no")
                title = "%s（%d 条）" % (sec.get("title", no), len(sec.get("entries", [])))
                ccb = _button(doc, title, "childToggle:", self, 50, y_top, 340, ROW_H,
                              kind="checkbox")
                ccb.setState_(NSOnState if self.child_state[key].get(no) else NSOffState)
                self.child_btn_keys[ccb] = (key, no)
                y_top += ROW_H
        self.scroll.setDocumentView_(doc)
        max_y = max(0, doc.frame().size.height - self.scroll.contentSize().height)
        self.scroll.contentView().scrollToPoint_(
            (0, min(max(0.0, old_origin.y), max_y)))  # 恢复滚动位置

    # ---- 动作 ----

    def entryToggle_(self, sender):
        """条目勾选框：仅切换启用状态，不影响章节勾选（其状态原样保留）。"""
        key = self.entry_btn_keys.get(sender)
        if key is not None:
            self.entry_state[key] = sender.state() == NSOnState
            self._save_sources_now()  # 勾选状态实时保存

    def toggleEntry_(self, sender):
        """点击条目名称：展开/收起该条目的章节编辑区（勾选状态原样保留）。"""
        key = self.entry_keys.get(sender)
        if key is None:
            return
        if key in self.expanded:
            self.expanded.discard(key)
        else:
            self.expanded.add(key)
        self._rebuild_list()

    def masterToggle_(self, sender):
        """条目章节区的全选/全不选勾选框：勾上 = 全选，取消 = 全不选。"""
        key = self.master_keys.get(sender)
        if key is None:
            return
        on = sender.state() == NSOnState
        self.master_state[key] = on
        state = self.child_state.setdefault(key, {})
        for no in state:
            state[no] = on
        for btn, (k, _no) in self.child_btn_keys.items():
            if k == key:
                btn.setState_(NSOnState if on else NSOffState)
        self._save_sources_now()  # 勾选状态实时保存

    def childToggle_(self, sender):
        """章节勾选框：记录状态（展开/收起重建后不丢失）。"""
        kn = self.child_btn_keys.get(sender)
        if kn is not None:
            self.child_state.setdefault(kn[0], {})[kn[1]] = sender.state() == NSOnState
            self._save_sources_now()  # 勾选状态实时保存

    def noopRadio_(self, sender):
        pass  # 单选框互斥由 AppKit 处理，保存时读取状态

    def _sources_from_state(self):
        """从条目树状态生成 sources 配置（保存与实时保存共用）。"""
        book_secs = sorted(no for no, on in self.child_state.get("book", {}).items()
                           if on)
        groups = {}
        for key, children in self.child_state.items():
            if key == "book":
                continue
            groups[key] = {
                "enabled": bool(self.entry_state.get(key)),
                "sections": sorted(no for no, on in children.items() if on),
            }
        return {
            "book": {"enabled": bool(self.entry_state.get("book")),
                     "sections": book_secs},
            "laws": {"enabled": any(g["enabled"] for g in groups.values()),
                     "sections": [], "groups": groups},
        }

    def _save_sources_now(self):
        """勾选状态实时保存：只写 sources，不影响面板上其余未保存的设置。"""
        disk = config.load()
        disk["sources"] = self._sources_from_state()
        disk["sections"] = disk["sources"]["book"]["sections"]  # 兼容旧字段
        config.save(disk)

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
        try:
            laws.refresh(cfg_snapshot)
        except Exception:
            pass
        if ok:
            # 记录更新成功时间：设置界面显示用
            import time as _time
            cfg_snapshot["data_updated_at"] = _time.time()
            config.save(cfg_snapshot)
        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "updateDone:", bool(ok), False)

    def _sync_tree_state(self):
        """数据更新后同步树形状态：新章节默认不勾，已有章节保留勾选状态。"""
        for key, _name, secs in self._entries_model():
            if key not in self.entry_state:
                self.entry_state[key] = (key == "book")
                self.master_state[key] = False
            old = self.child_state.get(key, {})
            self.child_state[key] = {sec.get("no"): old.get(sec.get("no"), False)
                                     for sec in secs}

    def updateDone_(self, ok):
        self.updating = False
        self.btn_update.setEnabled_(True)
        if ok:
            self.cache = book.load_cache()
            self.laws_cache = laws.load_laws_cache()
            self._sync_tree_state()
            self._rebuild_list()
            self.status.setStringValue_(self._status_text())
            self.btn_update.setTitle_(self._update_btn_title())
        else:
            self.status.setStringValue_("更新失败：所有数据源均不可用，可填写代理后重试")

    def save_(self, sender):
        secs = self._durations[self.dur_popup.indexOfSelectedItem()]
        self.cfg["duration_seconds"] = secs
        self.cfg["duration_minutes"] = max(1, round(secs / 60))  # 兼容旧字段
        self.cfg["blur_radius"] = int(self.blur_slider.intValue())
        self.cfg["proxy"] = str(self.proxy_field.stringValue()).strip()
        self.cfg["retries"] = self.retry_popup.indexOfSelectedItem() + 1
        self.cfg["shuffle"] = self.order_popup.indexOfSelectedItem() == 0
        self.cfg["transition"] = ("cover", "fade", "none")[self.trans_popup.indexOfSelectedItem()]
        self.cfg["sources"] = self._sources_from_state()
        self.cfg["sections"] = self.cfg["sources"]["book"]["sections"]  # 兼容旧字段
        config.save(self.cfg)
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
