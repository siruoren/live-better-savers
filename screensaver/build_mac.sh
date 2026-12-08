#!/usr/bin/env bash
# 构建 macOS 屏保包（.saver 薄壳 = 纯 Objective-C + 隔离 helper 进程）
#   ./build_mac.sh            构建并安装
#   ./build_mac.sh --no-install  只构建
#
# 结构：
#   LiveBetter.saver/Contents/MacOS/LiveBetter   clang 编译的薄壳（宿主里零 Python）
#   LiveBetter.saver/Contents/Resources/LiveBetterHelper.app  隔离放映/设置进程（py2app）
#   LiveBetter.saver/Contents/Resources/data/    离线种子（条目精简版 + 当日壁纸）
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
VENV=".venv"

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip \
  || "$VENV/bin/python" -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r requirements.txt \
  || "$VENV/bin/python" -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

PYVER=$("$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
echo "构建 Python: ${PYVER}（仅用于隔离 helper 进程；薄壳为纯原生）"

rm -rf build dist
# 构建前准备离线种子数据（最新条目精简版 + 当日壁纸 → data/ → 打进包内）
"$VENV/bin/python" core/prepare.py || true
# 隔离放映/设置进程（自带 Python 运行时）
"$VENV/bin/python" setup.py py2app

# ---- 组装 .saver 薄壳 ----
rm -rf dist/LiveBetter.saver
mkdir -p dist/LiveBetter.saver/Contents/MacOS dist/LiveBetter.saver/Contents/Resources

cat > dist/LiveBetter.saver/Contents/Info.plist <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>LiveBetter</string>
  <key>CFBundleDisplayName</key><string>好好生活屏保</string>
  <key>CFBundleIdentifier</key><string>org.howtolivebetter.saver</string>
  <key>CFBundleVersion</key><string>1.0.0</string>
  <key>CFBundleShortVersionString</key><string>1.0.0</string>
  <key>CFBundlePackageType</key><string>BNDL</string>
  <key>CFBundleExecutable</key><string>LiveBetter</string>
  <key>NSPrincipalClass</key><string>LiveBetterSaverView</string>
  <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST

echo "编译原生薄壳 native_saver.m …"
clang -bundle -fobjc-arc -fmodules -O2 \
  -framework ScreenSaver -framework AppKit -framework Foundation \
  -o dist/LiveBetter.saver/Contents/MacOS/LiveBetter mac/native_saver.m

cp -R dist/LiveBetterHelper.app dist/LiveBetter.saver/Contents/Resources/
mkdir -p dist/LiveBetter.saver/Contents/Resources/data
[ -f data/entries.json ]  && cp data/entries.json  dist/LiveBetter.saver/Contents/Resources/data/
[ -f data/laws.json ]     && cp data/laws.json     dist/LiveBetter.saver/Contents/Resources/data/
[ -f data/wallpaper.jpg ] && cp data/wallpaper.jpg dist/LiveBetter.saver/Contents/Resources/data/

codesign --force --deep -s - dist/LiveBetter.saver
# 严格校验：签名损坏的包在系统宿主里会静默拒绝加载（预览黑屏且无日志）
codesign --verify --deep --strict dist/LiveBetter.saver
echo "已生成 dist/LiveBetter.saver（薄壳 + 隔离 helper，签名校验通过）"

if [ "${1:-}" != "--no-install" ]; then
  SAVERS="$HOME/Library/Screen Savers"
  mkdir -p "$SAVERS"
  rm -rf "$SAVERS/LiveBetter.saver"
  cp -R dist/LiveBetter.saver "$SAVERS/"
  echo "已安装到 $SAVERS/LiveBetter.saver"
  echo "请到 系统设置 → 屏幕保护程序 选择「LiveBetter」"
fi
