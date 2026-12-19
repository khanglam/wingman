#!/bin/bash
# Builds ~/Applications/Wingman.app: a menu-bar launcher for `wingman live` that owns the macOS permissions.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Applications/Wingman.app"
mkdir -p "$HOME/Applications"
BUILD="$(mktemp -d "$HOME/Applications/.wingman-build.XXXXXXXX")"
trap 'rm -rf "$BUILD"' EXIT
APP="$BUILD/Wingman.app"
mkdir -p "$APP/Contents/MacOS"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.khang.wingman</string>
  <key>CFBundleName</key><string>Wingman</string>
  <key>CFBundleExecutable</key><string>wingman</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Wingman listens while you hold the talk key.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Wingman listens while you hold the talk key.</string>
</dict>
</plist>
PLIST

PYTHON="$REPO/.venv/bin/python"
INCLUDE="$("$PYTHON" -c 'import sysconfig; print(sysconfig.get_path("include"))')"
LIBRARY="$("$PYTHON" -c 'import os, sysconfig as s; print(os.path.join(s.get_config_var("LIBDIR"), s.get_config_var("LDLIBRARY")))')"
clang -Wall "-DWINGMAN_REPO=\"$REPO\"" -I"$INCLUDE" "$REPO/scripts/launcher.c" "$LIBRARY" -o "$APP/Contents/MacOS/wingman"
codesign --force -s - "$APP"
codesign --verify --strict "$APP"

# Build and sign before touching the installed copy. Keep the previous launcher if replacement fails.
if [[ -e "$DEST" ]]; then
    if [[ -L "$DEST" || "$(plutil -extract CFBundleIdentifier raw "$DEST/Contents/Info.plist")" != local.khang.wingman ]]; then
        echo "Unexpected app at $DEST. Leaving it alone." >&2
        exit 1
    fi
    mv "$DEST" "$BUILD/previous.app"
fi
if ! mv "$APP" "$DEST"; then
    if [[ -d "$BUILD/previous.app" ]]; then mv "$BUILD/previous.app" "$DEST"; fi
    exit 1
fi
echo "Made $DEST (repo $REPO)"
echo "This ad hoc signed build may require granting macOS permissions again."
