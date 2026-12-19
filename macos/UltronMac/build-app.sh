#!/bin/bash
# Build Ultron.app (menu-bar app) from this Swift package.
#   ./build-app.sh            -> build/Ultron.app
#   ./build-app.sh --install  -> also copy it to /Applications
set -euo pipefail
cd "$(dirname "$0")"
swift build -c release
APP=build/Ultron.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$(swift build -c release --show-bin-path)/UltronMac" "$APP/Contents/MacOS/Ultron"
cp Info.plist "$APP/Contents/Info.plist"
# Ad-hoc signature: enough for this Mac (personal use, not notarised).
codesign --force --sign - "$APP"
echo "Built $APP"
if [[ "${1:-}" == "--install" ]]; then
    osascript -e 'quit app id "com.codeiain.ultron"' 2>/dev/null || true
    rm -rf /Applications/Ultron.app
    cp -R "$APP" /Applications/
    echo "Installed /Applications/Ultron.app"
fi
