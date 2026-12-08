@echo off
rem 安装 Windows 动态壁纸开机自启：在「启动」文件夹创建指向 exe 的快捷方式
rem 使用：先运行 build_win.bat 构建出 dist\LiveBetterWallpaper.exe，再运行本脚本
cd /d %~dp0
set PYTHONIOENCODING=utf-8

if not exist dist\LiveBetterWallpaper.exe (
  echo 未找到 dist\LiveBetterWallpaper.exe，请先运行 build_win.bat 构建
  exit /b 1
)

set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
powershell -NoProfile -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$lnk = $ws.CreateShortcut('%STARTUP%\LiveBetterWallpaper.lnk');" ^
  "$lnk.TargetPath = '%~dp0dist\LiveBetterWallpaper.exe';" ^
  "$lnk.WorkingDirectory = '%~dp0dist';" ^
  "$lnk.Description = 'LiveBetter 动态桌面壁纸';" ^
  "$lnk.Save()"
if errorlevel 1 exit /b 1

echo 已创建开机自启快捷方式：%STARTUP%\LiveBetterWallpaper.lnk
rem 立即启动一次（后台运行，无窗口）
start "" "%~dp0dist\LiveBetterWallpaper.exe"
echo 动态壁纸已在后台启动。
