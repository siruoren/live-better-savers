# -*- coding: utf-8 -*-
"""Windows 设桌面壁纸：注册表 WallpaperStyle=10（填充）+ SPI_SETDESKWALLPAPER。

SPI 用固定路径 wallpaper_current.jpg（每次覆盖写内容），路径不变可避免
系统壁纸缓存不刷新；v1 主屏分辨率单图铺所有屏。
"""
import ctypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "screensaver"))  # noqa: E402

from core import config  # noqa: E402

SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

_CURRENT = config.app_dir() / "wallpaper_current.jpg"


def _set_style():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop",
                             0, winreg.KEY_SET_VALUE)
        with key:
            winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, "10")
            winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, "0")
    except Exception:
        pass


def apply(images):
    """单图铺所有屏：用第一张（主屏）渲染结果覆盖写固定路径后广播生效。"""
    img = images[0]
    img.save(_CURRENT, "JPEG", quality=90)
    _set_style()
    ok = ctypes.windll.user32.SystemParametersInfoW(
        SPI_SETDESKWALLPAPER, 0, str(_CURRENT),
        SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    if not ok:
        raise RuntimeError("SystemParametersInfoW 设置壁纸失败")
