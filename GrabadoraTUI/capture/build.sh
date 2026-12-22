#!/bin/sh
# Compila capture/build/ReunionCapture.app (firma ad-hoc).
set -eu
cd "$(dirname "$0")"
app=build/ReunionCapture.app
mkdir -p "$app/Contents/MacOS"
swiftc -O -swift-version 5 main.swift -o "$app/Contents/MacOS/capture"
cat > "$app/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>local.reunion.capture</string>
  <key>CFBundleName</key><string>ReunionCapture</string>
  <key>CFBundleExecutable</key><string>capture</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.2</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Graba tu voz durante las reuniones que inicies.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Graba el audio de las reuniones que inicies.</string>
</dict></plist>
EOF
codesign --force --sign - "$app"
echo "OK: $PWD/$app"
