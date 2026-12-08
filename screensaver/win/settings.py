# -*- coding: utf-8 -*-
"""Windows 设置窗口（tkinter）：条目树编辑（人生指南 / 每部法律）、时长、模糊、
代理、重试、立即更新（按钮显示最新一次数据更新时间）。"""
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

sys_path = str(Path(__file__).resolve().parents[1])
if sys_path not in __import__("sys").path:
    __import__("sys").path.insert(0, sys_path)

from core import book, config, laws  # noqa: E402

BOOK_KEY = "book"


class SettingsWindow:
    def __init__(self, cfg):
        self.cfg = cfg
        self.cache = book.load_cache()
        self.laws_cache = laws.load_laws_cache()
        # 条目树状态：key = "book" 或法律短名
        self.expanded = set()          # 展开的条目 key
        self.updating = False

        self.root = tk.Tk()
        self.root.title("好好生活屏保 · 设置")
        self.root.geometry("600x680")
        self.root.minsize(540, 600)
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
        style = ttk.Style(self.root)
        style.configure("Link.TButton", borderwidth=0, relief="flat", padding=0,
                        foreground="#1a64d8")
        self._init_tree_state()
        self._build()
        self._refresh_section_list()

    def _init_tree_state(self):
        """初始化树形勾选状态（BooleanVar 与控件无关，展开/收起重建时不丢失）。"""
        self.entry_vars = {}           # key → 条目启用 BooleanVar
        self.master_vars = {}          # key → 全选/全不选 BooleanVar（默认不勾）
        self.child_vars = {}           # key → {节号: 章节 BooleanVar}

        src = self.cfg.get("sources") if isinstance(self.cfg.get("sources"), dict) else {}
        book_src = src.get("book") if isinstance(src.get("book"), dict) else {}
        laws_src = src.get("laws") if isinstance(src.get("laws"), dict) else {}
        legacy_secs = [s for s in (laws_src.get("sections") or []) if isinstance(s, int)]

        for key, _name, secs in self._entries_model():
            if key == BOOK_KEY:
                enabled = bool(book_src.get("enabled", True))
            else:
                g = (laws_src.get("groups") or {}).get(key)
                enabled = bool(g.get("enabled", False)) if isinstance(g, dict) else False
            self.entry_vars[key] = tk.BooleanVar(value=enabled)
            self.master_vars[key] = tk.BooleanVar(value=False)  # 全选框默认未勾选
            saved_secs = self._saved_sections_for(
                key, book_src if key == BOOK_KEY else laws_src, legacy_secs)
            self.child_vars[key] = {sec.get("no"): tk.BooleanVar(value=(sec.get("no") in saved_secs))
                                    for sec in secs}

    # ------------------------------------------------------------ UI

    def _build(self):
        pad = {"padx": 16, "pady": (8, 0)}
        f_top = ttk.Frame(self.root)
        f_top.pack(fill="x", **pad)

        self.status_var = tk.StringVar(value=self._status_text())
        ttk.Label(f_top, textvariable=self.status_var).pack(side="left")
        self.btn_update = ttk.Button(f_top, text=self._update_btn_title(),
                                     command=self.on_update)
        self.btn_update.pack(side="right")

        ttk.Label(self.root, text="内容条目（勾选启用；点击名称展开章节，不勾选章节 = 全部显示）",
                  padding=(16, 10, 0, 0)).pack(anchor="w")

        wrap = ttk.Frame(self.root)
        wrap.pack(fill="both", expand=True, padx=16, pady=6)
        self.canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 * (e.delta // 120 or 1), "units"))

        box = ttk.LabelFrame(self.root, text="放映与下载", padding=10)
        box.pack(fill="x", padx=16, pady=10)

        row1 = ttk.Frame(box); row1.pack(fill="x", pady=3)
        ttk.Label(row1, text="每条显示").pack(side="left")
        try:
            dur_secs = int(config.duration_seconds(self.cfg))
        except Exception:
            dur_secs = 600
        self.spin_duration = ttk.Spinbox(row1, from_=10, to=3600, increment=10, width=6,
                                         textvariable=tk.StringVar(value=str(dur_secs)))
        self.spin_duration.pack(side="left", padx=4)
        ttk.Label(row1, text="秒后换下一条（最小 10 秒）").pack(side="left")
        ttk.Label(row1, text="    显示顺序").pack(side="left")
        self.cmb_order = ttk.Combobox(row1, values=("随机", "顺序"), width=5,
                                      state="readonly")
        self.cmb_order.current(0 if self.cfg.get("shuffle", True) else 1)
        self.cmb_order.pack(side="left", padx=4)
        ttk.Label(row1, text="切换效果").pack(side="left")
        self.cmb_transition = ttk.Combobox(row1, values=("覆盖", "淡化", "直接"),
                                           width=5, state="readonly")
        self.cmb_transition.current({"fade": 1, "none": 2}.get(self.cfg.get("transition"), 0))
        self.cmb_transition.pack(side="left", padx=4)

        row2 = ttk.Frame(box); row2.pack(fill="x", pady=3)
        ttk.Label(row2, text="背景模糊").pack(side="left")
        self.scale_blur = ttk.Scale(row2, from_=0, to=60, value=self.cfg.get("blur_radius", 12))
        self.scale_blur.pack(side="left", fill="x", expand=True, padx=8)
        self.lbl_blur = ttk.Label(row2, text=str(int(self.cfg.get("blur_radius", 12))), width=4)
        self.lbl_blur.pack(side="left")
        self.scale_blur.configure(command=lambda v: self.lbl_blur.configure(text=str(int(float(v)))))

        row3 = ttk.Frame(box); row3.pack(fill="x", pady=3)
        ttk.Label(row3, text="代理地址").pack(side="left")
        self.entry_proxy = ttk.Entry(row3)
        self.entry_proxy.insert(0, self.cfg.get("proxy", ""))
        self.entry_proxy.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Label(row3, text="重试").pack(side="left")
        self.spin_retries = ttk.Spinbox(row3, from_=1, to=10, width=4,
                                        textvariable=tk.StringVar(
                                            value=str(int(self.cfg.get("retries", 3)))))
        self.spin_retries.pack(side="left", padx=4)
        ttk.Label(row3, text="次").pack(side="left")

        f_bot = ttk.Frame(self.root)
        f_bot.pack(fill="x", padx=16, pady=12)
        ttk.Button(f_bot, text="保存", command=self.on_save).pack(side="right")
        ttk.Button(f_bot, text="取消", command=self.root.destroy).pack(side="right", padx=8)
        ttk.Label(f_bot, text="代理示例：http://127.0.0.1:7890（留空使用系统代理）",
                  foreground="#888").pack(side="left")

    # ------------------------------------------------------------ 数据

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
        model = [(BOOK_KEY, "人生指南", (self.cache or {}).get("sections", []))]
        grouped = {}
        for sec in (self.laws_cache or {}).get("sections", []):
            name = book.law_group_of(sec.get("title", "")) or "未命名"
            grouped.setdefault(name, []).append(sec)
        for name, secs in grouped.items():
            model.append((name, name, secs))
        return model

    def _saved_sections_for(self, key, src_cfg, legacy_secs):
        """条目 key 对应的已保存章节集合：groups 里有配置用配置，否则用旧扁平列表。"""
        if key == BOOK_KEY:
            return set(src_cfg.get("sections") or [])
        g = (src_cfg.get("groups") or {}).get(key)
        if g is not None:
            return set(g.get("sections") or [])
        return set(legacy_secs)  # 旧扁平配置按节号精确对应到各部

    def _refresh_section_list(self):
        # 保持滚动位置：展开/收起只在条目下方增删行，上方内容不变
        top_px = self.canvas.canvasy(0)
        for w in self.inner.winfo_children():
            w.destroy()
        for key, name, secs in self._entries_model():
            count = sum(len(s.get("entries", [])) for s in secs)
            # 条目行：启用勾选框 + 名称按钮（点击展开/收起章节编辑区）
            row = ttk.Frame(self.inner)
            row.pack(fill="x", pady=(4, 0))
            ttk.Checkbutton(row, variable=self.entry_vars[key], width=3,
                            command=lambda k=key: self.on_entry_toggle(k)).pack(side="left")
            ttk.Button(row, text="%s %s（%d 条）" % ("▾" if key in self.expanded else "▸",
                                                    name, count),
                       style="Link.TButton",
                       command=lambda k=key: self.on_toggle_entry(k)).pack(side="left")
            if key not in self.expanded:
                continue
            # 章节编辑区：全选/全不选勾选框（默认未勾选）+ 章节勾选行（缩进）
            box = ttk.Frame(self.inner)
            box.pack(fill="x", padx=(36, 0))
            ttk.Checkbutton(box, text="全选", variable=self.master_vars[key],
                            command=lambda k=key: self.on_master_toggle(k)).pack(anchor="w")
            for sec in secs:
                no = sec.get("no")
                ttk.Checkbutton(box, text="%s（%d 条）" % (sec.get("title", no),
                                                         len(sec.get("entries", []))),
                                variable=self.child_vars[key][no],
                                command=lambda k=key, n=no: self.on_child_toggle(k, n)
                                ).pack(anchor="w", padx=(16, 0), pady=1)
        self.canvas.after_idle(lambda: self.canvas.yview_moveto(
            min(1.0, top_px / max(1.0, (self.canvas.bbox("all") or (0, 0, 0, 1))[3]))))
        self.status_var.set(self._status_text())

    # ------------------------------------------------------------ 事件

    def on_toggle_entry(self, key):
        """点击条目名称：展开/收起章节编辑区（勾选状态原样保留）。"""
        if key in self.expanded:
            self.expanded.discard(key)
        else:
            self.expanded.add(key)
        self._refresh_section_list()

    def on_entry_toggle(self, key):
        """条目启用勾选：实时保存。"""
        self._save_sources_now()

    def on_child_toggle(self, key, no):
        """章节勾选：实时保存。"""
        self._save_sources_now()

    def on_master_toggle(self, key):
        """条目章节区的全选/全不选勾选框：勾上 = 全选，取消 = 全不选。"""
        on = bool(self.master_vars[key].get())
        for var in self.child_vars.get(key, {}).values():
            var.set(on)
        self._save_sources_now()

    def _sources_from_state(self):
        """从条目树状态生成 sources 配置（保存与实时保存共用）。"""
        book_secs = sorted(no for no, var in self.child_vars.get(BOOK_KEY, {}).items()
                           if var.get())
        groups = {}
        for key, children in self.child_vars.items():
            if key == BOOK_KEY:
                continue
            groups[key] = {
                "enabled": bool(self.entry_vars[key].get()),
                "sections": sorted(no for no, var in children.items() if var.get()),
            }
        return {
            "book": {"enabled": bool(self.entry_vars[BOOK_KEY].get()),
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

    def _sync_tree_state(self):
        """数据更新后同步树形状态：新章节默认不勾，已有章节保留勾选状态。"""
        for key, _name, secs in self._entries_model():
            if key not in self.entry_vars:
                self.entry_vars[key] = tk.BooleanVar(value=(key == BOOK_KEY))
                self.master_vars[key] = tk.BooleanVar(value=False)
            old = self.child_vars.get(key, {})
            self.child_vars[key] = {sec.get("no"): old.get(sec.get("no"), tk.BooleanVar(value=False))
                                    for sec in secs}

    def on_update(self):
        if self.updating:
            return
        self.updating = True
        self.btn_update.state(["disabled"])
        self.status_var.set("正在下载最新数据……")

        def work():
            self._update_result = book.refresh(self.cfg)
            try:
                laws.refresh(self.cfg)
            except Exception:
                pass
            if self._update_result:
                # 记录更新成功时间：设置界面显示用
                self.cfg["data_updated_at"] = time.time()
                config.save(self.cfg)
            self.root.after(200, self._after_update)

        threading.Thread(target=work, daemon=True).start()

    def _after_update(self):
        self.updating = False
        self.btn_update.state(["!disabled"])
        if self._update_result:
            self.cache = book.load_cache()
            self.laws_cache = laws.load_laws_cache()
            self._sync_tree_state()
            self.btn_update.configure(text=self._update_btn_title())
            self._refresh_section_list()
        else:
            messagebox.showerror("更新失败", "所有数据源均不可用。\n"
                                 "可尝试在下方填写代理地址后再次更新。", parent=self.root)

    def on_save(self):
        try:
            secs = max(10, min(3600, int(float(self.spin_duration.get()))))
        except ValueError:
            secs = 600
        self.cfg["duration_seconds"] = secs
        self.cfg["duration_minutes"] = max(1, round(secs / 60))  # 兼容旧字段
        self.cfg["blur_radius"] = int(float(self.scale_blur.get()))
        self.cfg["proxy"] = self.entry_proxy.get().strip()
        try:
            self.cfg["retries"] = max(1, min(10, int(float(self.spin_retries.get()))))
        except ValueError:
            self.cfg["retries"] = 3
        self.cfg["shuffle"] = self.cmb_order.current() == 0
        self.cfg["transition"] = ("cover", "fade", "none")[self.cmb_transition.current()]
        self.cfg["sources"] = self._sources_from_state()
        self.cfg["sections"] = self.cfg["sources"]["book"]["sections"]  # 兼容旧字段
        config.save(self.cfg)
        self.root.destroy()


def open_settings(cfg):
    SettingsWindow(cfg).root.mainloop()
