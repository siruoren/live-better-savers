@echo off
rem 构建Windows动态壁纸应用：生成 dist\LiveBetterWallpaper.exe（无窗口后台常驻）
rem 使用：在 wallpaper 目录下双击或命令行运行 build_win.bat
cd /d %~dp0
set PYTHONIOENCODING=utf-8

where python >nul 2>nul || (echo 未找到 python，请先安装 Python 3.9+ 并加入 PATH & exit /b 1)

if not exist .venv\Scripts\python.exe (
  python -m venv .venv || exit /b 1
)
.venv\Scripts\python -m pip install --quiet --upgrade pip
.venv\Scripts\pip install --quiet -r ..\screensaver\requirements.txt pyinstaller
if errorlevel 1 .venv\Scripts\pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple -r ..\screensaver\requirements.txt pyinstaller
if errorlevel 1 exit /b 1

if exist dist\LiveBetterWallpaper.exe del dist\LiveBetterWallpaper.exe
rem 构建前准备离线种子数据（最新条目精简版 + 当日壁纸 → screensaver\data\ → 打进包内）
.venv\Scripts\python ..\screensaver\core\prepare.py
set ADD_DATA=
if exist ..\screensaver\data\entries.json set ADD_DATA=--add-data "%~dp0..\screensaver\data;data"
.venv\Scripts\pyinstaller --onefile --noconsole --paths ".;%~dp0..\screensaver" %ADD_DATA% ^
  --name LiveBetterWallpaper --distpath dist --workpath build --specpath build main.py
if errorlevel 1 exit /b 1

rem ---- WiX v4 打包 MSI（本机需先 dotnet tool install --global wix；CI 已预装）----
where wix >nul 2>nul
if errorlevel 1 (
  echo 未找到 wix 工具集，跳过 MSI 打包（CI 会先执行 dotnet tool install --global wix）
) else (
  wix extension add -g WixToolset.Util.wixext >nul 2>nul
  wix build -arch x64 -define "ExePath=%~dp0dist\LiveBetterWallpaper.exe" ^
    installer\LiveBetterWallpaper.wxs -o dist\LiveBetterWallpaper.msi
  if errorlevel 1 exit /b 1
  echo 已生成 dist\LiveBetterWallpaper.msi
)

echo.
echo 完成：dist\LiveBetterWallpaper.exe
echo 立即测试一次：dist\LiveBetterWallpaper.exe --once
echo 开机自启（推荐）：右键 install_win.bat -^> 以管理员身份运行，或直接双击
