#!/bin/bash
# Builds ~/Applications/Wingman.app: a menu-bar launcher for `wingman live` that owns the macOS permissions.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Applications/Wingman.app"

rm -rf "$APP"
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

cat > "$APP/Contents/MacOS/wingman" <<LAUNCH
#!/bin/bash
mkdir -p "\$HOME/.wingman/logs"
cd "$REPO"
export PYTHONPATH="$REPO/src"
exec "$REPO/.venv/bin/python" -m wingman live >> "\$HOME/.wingman/logs/app.out" 2>&1
LAUNCH
chmod +x "$APP/Contents/MacOS/wingman"

codesign --force --deep -s - "$APP"

echo "Made $APP (repo: $REPO)"
echo "Ad hoc signed: macOS may ask for permissions again after each rebuild; a stable self-signed identity would fix that (needs a Keychain change, ask Khang)."
