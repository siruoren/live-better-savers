# -*- coding: utf-8 -*-
"""Windows 设置窗口（tkinter）：节勾选、时长、模糊、代理、重试、立即更新。"""
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

sys_path = str(Path(__file__).resolve().parents[1])
if sys_path not in __import__("sys").path:
    __import__("sys").path.insert(0, sys_path)

from core import book, config, laws  # noqa: E402

SRC_NAMES = {"book": "人生指南", "laws": "法律法规"}


class SettingsWindow:
    def __init__(self, cfg):
        self.cfg = cfg
        self.cache = book.load_cache()
        self.laws_cache = laws.load_laws_cache()
        self.all_vars = {}   # (源, 节号) -> BooleanVar（两源各自保留，切换源不丢勾选）
        self.current_src = "book"
        self.updating = False

        self.root = tk.Tk()
        self.root.title("好好生活屏保 · 设置")
        self.root.geometry("600x680")
        self.root.minsize(540, 600)
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
        self._build()
        self._refresh_section_list()

    # ------------------------------------------------------------ UI

    def _build(self):
        pad = {"padx": 16, "pady": (8, 0)}
        f_top = ttk.Frame(self.root)
        f_top.pack(fill="x", **pad)

        self.status_var = tk.StringVar(value=self._status_text())
        ttk.Label(f_top, textvariable=self.status_var).pack(side="left")
        self.btn_update = ttk.Button(f_top, text="立即更新数据", command=self.on_update)
        self.btn_update.pack(side="right")

        ttk.Label(self.root, text="内容来源（勾选启用；下方列表编辑该源的大类，不勾选 = 全部）",
                  padding=(16, 10, 0, 0)).pack(anchor="w")
        f_src = ttk.Frame(self.root)
        f_src.pack(fill="x", padx=16)
        self.sources = self.cfg.get("sources") if isinstance(self.cfg.get("sources"), dict) else {}
        self.var_book = tk.BooleanVar(value=bool(self._src_cfg("book").get("enabled", True)))
        self.var_laws = tk.BooleanVar(value=bool(self._src_cfg("laws").get("enabled", False)))
        ttk.Checkbutton(f_src, text="人生指南", variable=self.var_book,
                        command=self.on_source_toggle).pack(side="left")
        ttk.Checkbutton(f_src, text="法律法规", variable=self.var_laws,
                        command=self.on_source_toggle).pack(side="left", padx=8)
        ttk.Label(f_src, text="编辑").pack(side="left", padx=(16, 4))
        self.cmb_src = ttk.Combobox(f_src, values=list(SRC_NAMES.values()),
                                    state="readonly", width=10)
        self.cmb_src.current(0)
        self.cmb_src.bind("<<ComboboxSelected>>", lambda e: self._switch_source())
        self.cmb_src.pack(side="left")

        ttk.Label(self.root, text="显示的大类（不勾选 = 全部显示）", padding=(16, 6, 0, 2)).pack(anchor="w")
        f_btns = ttk.Frame(self.root)
        f_btns.pack(fill="x", padx=16)
        ttk.Button(f_btns, text="全选", width=8, command=lambda: self._set_all(True)).pack(side="left")
        ttk.Button(f_btns, text="清空", width=8, command=lambda: self._set_all(False)).pack(side="left", padx=6)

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
        self.spin_duration = ttk.Spinbox(row1, from_=1, to=60, width=5,
                                         textvariable=tk.StringVar(
                                             value=str(int(self.cfg.get("duration_minutes", 10)))))
        self.spin_duration.pack(side="left", padx=4)
        ttk.Label(row1, text="分钟后随机换下一条").pack(side="left")

        row2 = ttk.Frame(box); row2.pack(fill="x", pady=3)
        ttk.Label(row2, text="背景模糊").pack(side="left")
        self.scale_blur = ttk.Scale(row2, from_=0, to=60, value=self.cfg.get("blur_radius", 24))
        self.scale_blur.pack(side="left", fill="x", expand=True, padx=8)
        self.lbl_blur = ttk.Label(row2, text=str(int(self.cfg.get("blur_radius", 24))), width=4)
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

    def _src_cfg(self, key):
        v = self.sources.get(key)
        return v if isinstance(v, dict) else {}

    def _status_text(self):
        parts = []
        for cache, label in ((self.cache, "人生指南"), (self.laws_cache, "法律")):
            if cache and cache.get("sections"):
                secs = cache.get("sections", [])
                total = sum(len(s.get("entries", [])) for s in secs)
                t = time.strftime("%m-%d %H:%M", time.localtime(cache.get("updated", 0)))
                parts.append("%s %d节/%d条（%s）" % (label, len(secs), total, t))
        if not parts:
            return "本地暂无数据，请先「立即更新数据」"
        return "已缓存 " + "；".join(parts)

    def _refresh_section_list(self):
        for w in self.inner.winfo_children():
            w.destroy()
        cache = self.laws_cache if self.current_src == "laws" else self.cache
        selected = set(self._src_cfg(self.current_src).get("sections") or [])
        for sec in (cache or {}).get("sections", []):
            no = sec.get("no")
            key = (self.current_src, no)
            if key not in self.all_vars:
                self.all_vars[key] = tk.BooleanVar(value=(no in selected) if selected else False)
            n = len(sec.get("entries", []))
            ttk.Checkbutton(self.inner, text="%s（%d 条）" % (sec.get("title", no), n),
                            variable=self.all_vars[key]).pack(anchor="w", pady=1)
        self.status_var.set(self._status_text())

    def _switch_source(self):
        self.current_src = "laws" if self.cmb_src.current() == 1 else "book"
        self._refresh_section_list()

    def on_source_toggle(self):
        # 切换启用状态后即时刷新列表（未启用的源列表置灰提示）
        self._refresh_section_list()

    def _set_all(self, on):
        for (src, _no), var in self.all_vars.items():
            if src == self.current_src:
                var.set(on)

    # ------------------------------------------------------------ 事件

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
            self.root.after(200, self._after_update)

        threading.Thread(target=work, daemon=True).start()

    def _after_update(self):
        self.updating = False
        self.btn_update.state(["!disabled"])
        if self._update_result:
            self.cache = book.load_cache()
            self.laws_cache = laws.load_laws_cache()
            self.all_vars = {}  # 节内容可能变化，重建勾选状态
            self._refresh_section_list()
        else:
            messagebox.showerror("更新失败", "所有数据源均不可用。\n"
                                 "可尝试在下方填写代理地址后再次更新。", parent=self.root)

    def on_save(self):
        try:
            duration = max(1, min(60, int(float(self.spin_duration.get()))))
        except ValueError:
            duration = 10
        self.cfg["duration_minutes"] = duration
        self.cfg["blur_radius"] = int(float(self.scale_blur.get()))
        self.cfg["proxy"] = self.entry_proxy.get().strip()
        try:
            self.cfg["retries"] = max(1, min(10, int(float(self.spin_retries.get()))))
        except ValueError:
            self.cfg["retries"] = 3
        picked = {}
        for (src, no), var in self.all_vars.items():
            if var.get():
                picked.setdefault(src, []).append(no)
        self.cfg["sources"] = {
            "book": {"enabled": bool(self.var_book.get()),
                     "sections": sorted(picked.get("book", []))},
            "laws": {"enabled": bool(self.var_laws.get()),
                     "sections": sorted(picked.get("laws", []))},
        }
        self.cfg["sections"] = sorted(picked.get("book", []))  # 兼容旧字段
        config.save(self.cfg)
        self.root.destroy()


def open_settings(cfg):
    SettingsWindow(cfg).root.mainloop()
