#!/bin/sh
set -eu

cd "$(dirname "$0")"
PYTHON="${PYTHON:-.venv/bin/python}"
APP_VERSION="$(cat VERSION)"

if [ "$(uname -m)" != "arm64" ]; then
  echo "This build script requires an Apple Silicon Mac (arm64)." >&2
  exit 1
fi

"$PYTHON" tools/make_icon.py
iconutil -c icns assets/NeonObservatory.iconset -o assets/NeonObservatory.icns
"$PYTHON" -m PyInstaller \
  --noconfirm --clean --windowed \
  --name NeonObservatory \
  --icon assets/NeonObservatory.icns \
  --osx-bundle-identifier com.rlvphotoart.neonobservatory \
  --collect-all customtkinter \
  --hidden-import openpyxl \
  --hidden-import xlrd \
  neon_observatory_macos.py

release_dir="$(mktemp -d -t neon-observatory-release)"
trap 'rm -rf "$release_dir"' EXIT
ditto --norsrc --noqtn dist/NeonObservatory.app "$release_dir/NeonObservatory.app"
xattr -cr "$release_dir/NeonObservatory.app"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$release_dir/NeonObservatory.app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $APP_VERSION" "$release_dir/NeonObservatory.app/Contents/Info.plist"
codesign --force --deep --sign - "$release_dir/NeonObservatory.app"
codesign --verify --deep --strict "$release_dir/NeonObservatory.app"
ditto -c -k --keepParent "$release_dir/NeonObservatory.app" dist/NeonObservatory-macOS-arm64.zip

echo "Built: dist/NeonObservatory-macOS-arm64.zip"
