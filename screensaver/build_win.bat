@echo off
rem 构建 Windows 屏保：生成 dist\LiveBetter.scr
rem 使用：在 screensaver 目录下双击或命令行运行 build_win.bat
cd /d %~dp0
set PYTHONIOENCODING=utf-8

where python >nul 2>nul || (echo 未找到 python，请先安装 Python 3.9+ 并加入 PATH & exit /b 1)

if not exist .venv\Scripts\python.exe (
  python -m venv .venv || exit /b 1
)
.venv\Scripts\python -m pip install --quiet --upgrade pip
.venv\Scripts\pip install --quiet -r requirements.txt
if errorlevel 1 .venv\Scripts\pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
if errorlevel 1 exit /b 1

if exist dist\LiveBetter.exe del dist\LiveBetter.exe
rem 构建前准备离线种子数据（最新条目精简版 + 当日壁纸 → data\ → 打进包内）
.venv\Scripts\python core\prepare.py
set ADD_DATA=
if exist data\entries.json set ADD_DATA=--add-data "%~dp0data;data"
.venv\Scripts\pyinstaller --onefile --noconsole --paths . %ADD_DATA% ^
  --name LiveBetter --distpath dist --workpath build --specpath build win\saver.py
if errorlevel 1 exit /b 1

copy /y dist\LiveBetter.exe dist\LiveBetter.scr >nul
echo.
echo 完成：dist\LiveBetter.scr
echo 安装（仅桌面屏保）：右键 LiveBetter.scr -^> 安装；或双击预览
echo 安装（锁屏也生效，需管理员）：右键 install_win_admin.bat -^> 以管理员身份运行
