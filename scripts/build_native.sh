#!/usr/bin/env bash
# Gera dist/afterZERO.app (Python + ExifTool embutidos) e dist/afterZERO-<versão>.dmg.
# Uso: scripts/build_native.sh [--install]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="3.0.0"
BUILD="$ROOT/build"; DIST="$ROOT/dist"
APP="$DIST/afterZERO.app"; RES="$APP/Contents/Resources"
mkdir -p "$BUILD" "$DIST"

# 1) Python embutido (python-build-standalone, CPython 3.12, arm64)
if [ ! -x "$BUILD/python/bin/python3" ]; then
  echo "==> Baixando python-build-standalone (CPython 3.12 arm64)"
  URL=$(curl -fsSL https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest |
    python3 -c "import sys,json;print(next(a['browser_download_url'] for a in json.load(sys.stdin)['assets'] if 'cpython-3.12' in a['name'] and a['name'].endswith('aarch64-apple-darwin-install_only.tar.gz')))")
  curl -fL "$URL" -o "$BUILD/python.tar.gz"
  rm -rf "$BUILD/python"; tar -xzf "$BUILD/python.tar.gz" -C "$BUILD"
fi
echo "==> Instalando dependências de runtime"
"$BUILD/python/bin/python3" -m pip install --no-cache-dir -q -r "$ROOT/requirements-runtime.txt"

# 2) ExifTool (Perl puro) — copiado do Homebrew (exiftool.org agora distribui pelo SourceForge)
if [ ! -x "$BUILD/exiftool/exiftool" ]; then
  LIBEXEC=$(ls -d /opt/homebrew/Cellar/exiftool/*/libexec 2>/dev/null | tail -1)
  [ -n "$LIBEXEC" ] || { echo "ExifTool não encontrado: brew install exiftool"; exit 1; }
  echo "==> Copiando ExifTool de $LIBEXEC"
  rm -rf "$BUILD/exiftool"; mkdir -p "$BUILD/exiftool/lib"
  cp "$LIBEXEC/bin/exiftool" "$BUILD/exiftool/exiftool.pl"
  cp -R "$LIBEXEC/lib/perl5/Image" "$LIBEXEC/lib/perl5/File" "$BUILD/exiftool/lib/"
  cat > "$BUILD/exiftool/exiftool" <<'WR'
#!/bin/sh
D="$(cd "$(dirname "$0")" && pwd)"
exec /usr/bin/perl -I"$D/lib" "$D/exiftool.pl" "$@"
WR
  chmod +x "$BUILD/exiftool/exiftool"
fi

# 3) Swift
echo "==> Compilando o app Swift"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$RES/app"
swiftc -O -target arm64-apple-macos13.0 -framework Cocoa -framework WebKit -framework UserNotifications \
  "$ROOT/native/AfterZeroApp.swift" -o "$APP/Contents/MacOS/afterZERO"

# 4) Resources
rsync -a --exclude '__pycache__' "$ROOT/backend" "$ROOT/frontend" "$ROOT/app.py" "$RES/app/"
mkdir -p "$RES/app/models"; [ -f "$ROOT/models/face_landmarker.task" ] && cp "$ROOT/models/face_landmarker.task" "$RES/app/models/"
rsync -a "$BUILD/python" "$RES/"
rsync -a "$BUILD/exiftool" "$RES/"
# limpeza do Python embutido
PYLIB=$(echo "$RES"/python/lib/python3.12)
rm -rf "$PYLIB/idlelib" "$PYLIB/tkinter" "$PYLIB/ensurepip" "$PYLIB/test" "$PYLIB/site-packages/pip" "$PYLIB/site-packages/pip-"*
find "$RES/python" -type d \( -name tests -o -name test \) -path '*site-packages*' -prune -exec rm -rf {} + 2>/dev/null || true
find "$RES" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
"$RES/python/bin/python3" -m compileall -q "$RES/app" >/dev/null 2>&1 || true

# ícone + Info.plist
"$ROOT/.venv/bin/python" - <<PY
import sys; sys.path.insert(0, "$ROOT")
from scripts.build_mac_app_legacy import _build_icns
from pathlib import Path
_build_icns(Path("$RES/AppIcon.icns"))
PY
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>afterZERO</string>
<key>CFBundleDisplayName</key><string>afterZERO</string>
<key>CFBundleIdentifier</key><string>com.cerradolabs.afterzero</string>
<key>CFBundleVersion</key><string>$VERSION</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleExecutable</key><string>afterZERO</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>CFBundleDocumentTypes</key><array><dict>
  <key>CFBundleTypeName</key><string>Pasta</string><key>CFBundleTypeRole</key><string>Viewer</string>
  <key>LSItemContentTypes</key><array><string>public.folder</string></array></dict></array>
</dict></plist>
PL

# 5) Assinatura ad-hoc (cada .so/.dylib antes)
echo "==> Assinando (ad-hoc)"
find "$APP" \( -name '*.so' -o -name '*.dylib' \) -exec codesign --force --sign - {} \; 2>/dev/null
find "$RES/python/bin" -type f -perm +111 -exec codesign --force --sign - {} \; 2>/dev/null || true
codesign --force --deep --sign - "$APP"

# 6) DMG
echo "==> Gerando DMG"
STAGE="$BUILD/dmg"; rm -rf "$STAGE"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
rm -f "$DIST/afterZERO-$VERSION.dmg"
hdiutil create -quiet -volname afterZERO -srcfolder "$STAGE" -ov -format UDZO "$DIST/afterZERO-$VERSION.dmg"
echo "App: $(du -sh "$APP" | cut -f1) | DMG: $(du -sh "$DIST/afterZERO-$VERSION.dmg" | cut -f1)"

if [ "${1:-}" = "--install" ]; then rm -rf /Applications/afterZERO.app; cp -R "$APP" /Applications/; echo "Instalado em /Applications"; fi
