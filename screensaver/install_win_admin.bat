@echo off
rem 管理员安装：把屏保装进 System32 并启用，锁屏（安全桌面）下也能生效。
rem 用法：右键本文件 -^> 以管理员身份运行
cd /d %~dp0

net session >nul 2>nul
if errorlevel 1 (
  echo 请右键本文件，选择"以管理员身份运行"。
  pause
  exit /b 1
)

if not exist dist\LiveBetter.scr (
  echo 未找到 dist\LiveBetter.scr，请先运行 build_win.bat 构建。
  pause
  exit /b 1
)

rem System32 里的 .scr 安全桌面（SYSTEM 账户）才能执行；用户目录下的包锁屏后不会启动
copy /y dist\LiveBetter.scr %SystemRoot%\System32\LiveBetter.scr >nul
if errorlevel 1 (
  echo 复制到 System32 失败，请确认以管理员身份运行。
  pause
  exit /b 1
)

rem 启用屏保并指向 System32 里的包（与系统设置里的选择一致）
reg add "HKCU\Control Panel\Desktop" /v SCRNSAVE.EXE /t REG_SZ /d "%SystemRoot%\System32\LiveBetter.scr" /f >nul
reg add "HKCU\Control Panel\Desktop" /v ScreenSaveActive /t REG_SZ /d "1" /f >nul
reg add "HKCU\Control Panel\Desktop" /v ScreenSaveTimeOut /t REG_SZ /d "600" /f >nul

echo.
echo 完成：屏保已安装到 %SystemRoot%\System32\LiveBetter.scr 并启用（等待 600 秒）。
echo 锁屏后超过等待时间也会照常播放。可在"个性化-屏幕保护程序设置"里调整等待时间。
pause
