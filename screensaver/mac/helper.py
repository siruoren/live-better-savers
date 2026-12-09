# -*- coding: utf-8 -*-
"""独立进程：数据更新 / 设置 / 自检（屏保放映本体为薄壳原生渲染）。

用法（由 .saver 薄壳或用户手动启动）：
  LiveBetterHelper --update    下载最新条目+壁纸并缓存到本地后退出
  LiveBetterHelper --settings  打开设置窗口
  LiveBetterHelper --test 800x500 /tmp/shot.png   自检：渲染一帧后截图退出

进程生命周期：
  - 单实例互斥（helper.lock）：新实例启动时终止旧实例，覆盖安装/反复启动不残留
  - 设置窗口关闭即退出；--update 完成即退出
  - 宿主（legacyScreenSaver 等）崩溃或屏保被删除后成为孤儿 → 自动退出
"""
import fcntl
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory,
                    NSApplicationActivationPolicyRegular, NSBackingStoreBuffered,
                    NSBitmapImageFileTypePNG, NSWindow,
                    NSWindowStyleMaskBorderless)
from Foundation import NSTimer, NSObject

from mac.slides_view import SlidesView

_LOCK_FH = None  # 实例锁文件句柄：持有期间其他实例无法获得锁


def _ensure_single_instance():
    """单实例互斥：锁文件记录当前 pid；已有实例存活时先终止它再接管锁。

    flock 随进程退出自动释放，覆盖安装（bundle 被替换）或删除屏保后，
    新实例启动会清掉引用旧 bundle 的残留进程。"""
    global _LOCK_FH
    from core import config
    lock = config.app_dir() / "helper.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    open(lock, "a").close()  # 确保文件存在
    fh = open(lock, "r+")    # 不截断：竞争时需读出旧实例 pid
    for _ in range(10):
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            try:  # 旧实例还活着 → 终止它（SIGTERM 让 AppKit 正常退出）
                fh.seek(0)
                raw = fh.read().strip()
                old = int(raw) if raw.isdigit() else 0
                if old and old != os.getpid():
                    os.kill(old, signal.SIGTERM)
            except (ValueError, ProcessLookupError, PermissionError):
                pass
            time.sleep(0.3)
    else:
        fh.close()
        sys.exit(0)  # 旧实例始终无法终止 → 本实例放弃启动
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    _LOCK_FH = fh  # 保持引用，防止 GC 关闭句柄释放锁


def _watch_parent(delegate):
    """宿主死亡自检：每 10 秒检查一次，成为孤儿（ppid 变 1）即退出。"""
    if delegate._initial_ppid == 1:
        return  # 用户直接从 Finder/终端启动，无宿主可盯
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        10.0, delegate, "watchParent:", None, True)


class AppDelegate(NSObject):
    def initWithOptions_(self, opts):
        self = objc.super(AppDelegate, self).init()
        self.opts = opts          # "update" / "settings" / "test"
        self.slides = None
        self.settings_win = None
        self._initial_ppid = os.getppid()
        return self

    def applicationDidFinishLaunching_(self, note):
        app = NSApplication.sharedApplication()
        if self.opts == "update":
            self._run_update()
        elif self.opts == "settings":
            _watch_parent(self)  # 宿主崩溃/屏保被删 → 不残留孤儿设置窗口
            app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
            self._open_settings()
        elif self.opts == "test":
            self._run_test()
        else:
            app.terminate_(None)

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return True  # 设置窗口关闭 → 进程立即退出，不残留

    def watchParent_(self, timer):
        if os.getppid() == 1 and self._initial_ppid != 1:
            NSApplication.sharedApplication().terminate_(None)

    # ------------------------------------------------ 数据更新（无 UI，完成即退出）

    def _run_update(self):
        import threading
        from core import bing, book, config

        def work():
            cfg = config.load()
            ok = False
            try:
                ok = book.refresh(cfg, force=True)  # 含法律（清单统一驱动）
            except Exception:
                pass
            try:
                bing.get_wallpaper(cfg, force=True)
            except Exception:
                pass
            cache = book.load_cache()
            n = sum(len(s.get("entries", [])) for s in (cache or {}).get("sections", []))
            if ok:
                # 记录更新成功时间：设置界面显示用
                import time
                cfg["data_updated_at"] = time.time()
                config.save(cfg)
            lcache = None
            try:
                from core import laws
                lcache = laws.load_laws_cache()
            except Exception:
                pass
            ln = sum(len(s.get("entries", [])) for s in (lcache or {}).get("sections", []))
            print("update %s: %d sections %d entries; laws %d entries"
                  % ("ok" if ok else "fail", len((cache or {}).get("sections", [])), n, ln),
                  flush=True)
            NSApplication.sharedApplication().terminate_(None)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------ 设置窗口

    def _open_settings(self):
        from core import config
        from mac import configure
        # 独立设置窗口：保存后回调 self.sheetDidClose（无放映视图则空操作）
        if self.slides is None:
            self._saver_cfg = config.load()  # configure 构建面板时读取当前配置
        win, ctrl = configure.build_sheet(self if self.slides is None else self.slides)
        self.settings_win = win
        win.center()
        win.makeKeyAndOrderFront_(None)
        app = NSApplication.sharedApplication()
        app.activateIgnoringOtherApps_(True)

    def sheetDidClose(self):
        pass  # 独立窗口模式无需刷新放映视图；slides 模式传入 SlidesView 自会刷新

    # ------------------------------------------------ 自检

    def _run_test(self):
        argv = sys.argv
        size, path = argv[argv.index("--test") + 1], argv[argv.index("--test") + 2]
        w, h = (int(v) for v in size.lower().split("x"))
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (w, h)), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        view = SlidesView.alloc().initWithFrame_isPreview_(((0, 0), (w, h)), True)
        win.setContentView_(view)
        win.makeKeyAndOrderFront_(None)
        self.slides = view
        view.start()
        self._shot_path = path
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            3.0, self, "takeShot:", path, False)

    def takeShot_(self, timer):
        path = str(timer.userInfo())  # 先取参数：invalidate 后 timer 会被 runloop 释放
        timer.invalidate()
        view = self.slides
        try:
            rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
            view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
            png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
            if png is not None and png.writeToFile_atomically_(path, True):
                print("snapshot ->", path, flush=True)
            else:
                print("snapshot FAILED", flush=True)
        finally:
            # 自检模式：直接退出，避免 terminate 与定时器回调栈纠缠
            import os
            os._exit(0)


def main():
    argv = sys.argv[1:]
    opts = "settings"
    if "--update" in argv:
        opts = "update"
    elif "--test" in argv:
        opts = "test"
    if opts != "test":  # 自检进程生命周期极短，跳过单实例清理
        _ensure_single_instance()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    delegate = AppDelegate.alloc().initWithOptions_(opts)
    app.setDelegate_(delegate)
    app.run()


if __name__ == "__main__":
    main()
