#!/usr/bin/env bash
# Builds "JMAK HF.app" — a double-clickable macOS application bundle that
# launches the project with its own Dock icon and window.
#
#   bash tools/make_mac_app.sh
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/JMAK HF.app"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>JMAK HF</string>
  <key>CFBundleDisplayName</key><string>JMAK HF</string>
  <key>CFBundleIdentifier</key><string>com.jmak.jmakhf</string>
  <key>CFBundleVersion</key><string>1.0.0</string>
  <key>CFBundleShortVersionString</key><string>1.0.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>JMAKHF</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>10.13</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSRequiresAquaSystemAppearance</key><false/>
</dict>
</plist>
PLIST

cat > "$APP/Contents/MacOS/JMAKHF" <<LAUNCH
#!/usr/bin/env bash
cd "$ROOT" || exit 1
PY="$ROOT/.venv/bin/python"
if [ ! -x "\$PY" ]; then
  PY="\$(command -v python3)"
fi
exec "\$PY" "$ROOT/run.py" >> "$ROOT/.build/jmak-hf-app.log" 2>&1
LAUNCH
chmod +x "$APP/Contents/MacOS/JMAKHF"

# icon (generated with Quartz via system python if available)
if [ -f "$ROOT/tools/make_icon.py" ]; then
  PYICON="$ROOT/.venv/bin/python"; [ -x "$PYICON" ] || PYICON="python3"
  "$PYICON" "$ROOT/tools/make_icon.py" "$APP/Contents/Resources" || true
fi

echo "Built: $APP"
