#!/bin/sh
set -eu

cd "$(dirname "$0")"
PYTHON="${PYTHON:-.venv/bin/python}"
APP_VERSION="$(cat VERSION)"

if [ "$(uname -m)" != "arm64" ]; then
  echo "This build script requires an Apple Silicon Mac (arm64)." >&2
  exit 1
fi

# Optional: the Blood helper speeds up large Debug sheets. Without it the app uses Python.
BLOOD="${BLOOD:-$HOME/.blood/bin/blood}"
helper="$PWD/native/neon-xlsx-append"
set --
if [ -x "$BLOOD" ]; then
  (cd native/xlsx_append && BLOOD_CPU=generic "$BLOOD" build -o "$helper")
  set -- --add-binary "$helper:native"
else
  echo "Blood not found: building without the Debug sheet accelerator." >&2
fi

"$PYTHON" tools/make_icon.py
iconutil -c icns assets/NeonObservatory.iconset -o assets/NeonObservatory.icns
"$PYTHON" -m PyInstaller \
  --noconfirm --clean --windowed \
  --name NeonObservatory \
  --icon "$PWD/assets/NeonObservatory.icns" \
  --osx-bundle-identifier com.rlvphotoart.neonobservatory \
  --collect-all customtkinter \
  --add-data "$PWD/design/directions/tokens_*.json:design/directions" \
  --add-data "$PWD/assets/ui/*.png:assets/ui" \
  --specpath build/macos-spec \
  --hidden-import openpyxl \
  --hidden-import xlrd \
  "$@" \
  neon_observatory_macos.py

release_dir="$(mktemp -d -t neon-observatory-release)"
trap 'rm -rf "$release_dir"' EXIT
ditto --norsrc --noqtn dist/NeonObservatory.app "$release_dir/NeonObservatory.app"
xattr -cr "$release_dir/NeonObservatory.app"
plist="$release_dir/NeonObservatory.app/Contents/Info.plist"
for key in CFBundleShortVersionString CFBundleVersion; do
  if /usr/libexec/PlistBuddy -c "Print :$key" "$plist" >/dev/null 2>&1; then
    /usr/libexec/PlistBuddy -c "Set :$key $APP_VERSION" "$plist"
  else
    /usr/libexec/PlistBuddy -c "Add :$key string $APP_VERSION" "$plist"
  fi
done
codesign --force --deep --sign - "$release_dir/NeonObservatory.app"
codesign --verify --deep --strict "$release_dir/NeonObservatory.app"
ditto -c -k --keepParent "$release_dir/NeonObservatory.app" dist/NeonObservatory-macOS-arm64.zip

echo "Built: dist/NeonObservatory-macOS-arm64.zip"
