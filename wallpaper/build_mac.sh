#!/usr/bin/env bash
# 构建 macOS 动态壁纸应用（无窗口后台 .app + LaunchAgent 开机自启）
#   ./build_mac.sh            构建、安装并启动
#   ./build_mac.sh --no-install  只构建
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
VENV=".venv"

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip \
  || "$VENV/bin/python" -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r ../screensaver/requirements.txt \
  || "$VENV/bin/python" -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple \
       -r ../screensaver/requirements.txt

rm -rf build dist
# 构建前准备离线种子数据（最新条目精简版 + 当日壁纸 → screensaver/data/ → 打进包内）
"$VENV/bin/python" ../screensaver/core/prepare.py || true
# 后台壁纸应用（自带 Python 运行时）
"$VENV/bin/python" setup.py py2app

codesign --force --deep -s - dist/LiveBetterWallpaper.app
codesign --verify --deep --strict dist/LiveBetterWallpaper.app

# 打进离线种子数据（bundled_data_dir 会找 Contents/Resources/data）
mkdir -p dist/LiveBetterWallpaper.app/Contents/Resources/data
[ -f ../screensaver/data/entries.json ]  && cp ../screensaver/data/entries.json  dist/LiveBetterWallpaper.app/Contents/Resources/data/
[ -f ../screensaver/data/laws.json ]     && cp ../screensaver/data/laws.json     dist/LiveBetterWallpaper.app/Contents/Resources/data/
[ -f ../screensaver/data/wallpaper.jpg ] && cp ../screensaver/data/wallpaper.jpg dist/LiveBetterWallpaper.app/Contents/Resources/data/

# data 变动后需重签
codesign --force --deep -s - dist/LiveBetterWallpaper.app
codesign --verify --deep --strict dist/LiveBetterWallpaper.app
echo "已生成 dist/LiveBetterWallpaper.app（签名校验通过）"

# ---- 打包 DMG（拖拽安装布局：app + /Applications 快捷方式）----
rm -rf dist/dmg-staging dist/LiveBetterWallpaper.dmg
mkdir -p dist/dmg-staging
cp -R dist/LiveBetterWallpaper.app dist/dmg-staging/
ln -s /Applications dist/dmg-staging/Applications
hdiutil create -volname "LiveBetterWallpaper" \
  -srcfolder dist/dmg-staging -ov -format UDZO \
  dist/LiveBetterWallpaper.dmg
rm -rf dist/dmg-staging
echo "已生成 dist/LiveBetterWallpaper.dmg"

if [ "${1:-}" != "--no-install" ]; then
  APPS="/Applications"
  rm -rf "$APPS/LiveBetterWallpaper.app"
  cp -R dist/LiveBetterWallpaper.app "$APPS/"
  echo "已安装到 $APPS/LiveBetterWallpaper.app"

  # LaunchAgent：登录自启 + 崩溃自动拉起
  PLIST="$HOME/Library/LaunchAgents/org.howtolivebetter.wallpaper.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$PLIST" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>org.howtolivebetter.wallpaper</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Applications/LiveBetterWallpaper.app/Contents/MacOS/LiveBetterWallpaper</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
PLIST
  UID_N=$(id -u)
  launchctl bootout "gui/$UID_N" "$PLIST" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_N" "$PLIST"
  echo "已加载 LaunchAgent：org.howtolivebetter.wallpaper（登录自启，常驻后台）"
fi
