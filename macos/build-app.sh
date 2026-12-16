#!/usr/bin/env bash
# Buduje JMR.app (natywna aplikacja macOS) z tego pakietu Swift.
#   ./build-app.sh             -> macos/dist/JMR.app
#   ./build-app.sh --install   -> dodatkowo kopiuje do ~/Applications (albo /Applications z --system)
#   ./build-app.sh --portable  -> nie zapisuje ścieżki do repozytorium w Info.plist (np. na CI)
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
REPO="$(cd .. && pwd)"
INSTALL=""
EMBED_PATH=1
for a in "$@"; do
  case "$a" in
    --install) INSTALL="$HOME/Applications" ;;
    --system) INSTALL="/Applications" ;;
    --portable) EMBED_PATH=0 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Nieznana opcja: $a" >&2; exit 2 ;;
  esac
done

if ! command -v swift >/dev/null 2>&1; then
  echo "Brak kompilatora Swift. Zainstaluj Xcode albo: xcode-select --install" >&2
  exit 1
fi

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$REPO/jmr/__init__.py")"
VERSION="${VERSION:-0.0.0}"

echo "▶ swift build -c release"
swift build -c release
BIN="$(swift build -c release --show-bin-path)/JMR"

APP="$HERE/dist/JMR.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/JMR"

ENGINE_KEY=""
if [ "$EMBED_PATH" = 1 ]; then
  ENGINE_KEY="  <key>JMREnginePath</key><string>$REPO/jmr.sh</string>"
fi

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>JMR</string>
  <key>CFBundleDisplayName</key><string>JMR</string>
  <key>CFBundleIdentifier</key><string>pl.meksula.jmr</string>
  <key>CFBundleExecutable</key><string>JMR</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSSupportsAutomaticTermination</key><false/>
$ENGINE_KEY
</dict>
</plist>
PLIST

if command -v iconutil >/dev/null 2>&1 && command -v sips >/dev/null 2>&1 && [ -f "$HERE/Resources/AppIcon.png" ]; then
  SET="$(mktemp -d)/AppIcon.iconset"
  mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$HERE/Resources/AppIcon.png" --out "$SET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$HERE/Resources/AppIcon.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$SET" -o "$APP/Contents/Resources/AppIcon.icns"
fi

if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || echo "⚠ codesign ad-hoc nie powiódł się (aplikacja i tak powinna działać lokalnie)" >&2
fi

touch "$APP"
echo "✓ Zbudowano $APP"
if [ -n "$INSTALL" ]; then
  mkdir -p "$INSTALL"
  rm -rf "$INSTALL/JMR.app"
  cp -R "$APP" "$INSTALL/JMR.app"
  echo "✓ Zainstalowano w $INSTALL/JMR.app"
fi
