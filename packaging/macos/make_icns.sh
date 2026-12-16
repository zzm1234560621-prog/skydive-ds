#!/usr/bin/env bash
# Generate a macOS .icns icon for Skydive-DS from assets/skydive.png.
#
# Requires macOS tools: sips and iconutil.
# Usage:
#   packaging/macos/make_icns.sh [output.icns]
# Default output: packaging/macos/skydive.icns
# The intermediate iconset is written to <repo>/build/skydive.iconset.
#
# To let the PyInstaller spec pick up the icon, copy the result to
# assets/skydive.icns, e.g.:
#   cp packaging/macos/skydive.icns assets/skydive.icns

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

SRC="$ROOT/assets/skydive.png"
ICONSET="$ROOT/build/skydive.iconset"
OUT="${1:-$ROOT/packaging/macos/skydive.icns}"

if ! command -v sips >/dev/null 2>&1 || ! command -v iconutil >/dev/null 2>&1; then
    echo "error: sips and iconutil are required (run this script on macOS)." >&2
    exit 1
fi

if [[ ! -f "$SRC" ]]; then
    echo "error: source icon not found: $SRC" >&2
    exit 1
fi

mkdir -p "$(dirname "$OUT")"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"

# Standard iconset sizes required by iconutil.
sips -z 16 16     "$SRC" --out "$ICONSET/icon_16x16.png"      >/dev/null
sips -z 32 32     "$SRC" --out "$ICONSET/icon_16x16@2x.png"   >/dev/null
sips -z 32 32     "$SRC" --out "$ICONSET/icon_32x32.png"      >/dev/null
sips -z 64 64     "$SRC" --out "$ICONSET/icon_32x32@2x.png"   >/dev/null
sips -z 128 128   "$SRC" --out "$ICONSET/icon_128x128.png"    >/dev/null
sips -z 256 256   "$SRC" --out "$ICONSET/icon_128x128@2x.png" >/dev/null
sips -z 256 256   "$SRC" --out "$ICONSET/icon_256x256.png"    >/dev/null
sips -z 512 512   "$SRC" --out "$ICONSET/icon_256x256@2x.png" >/dev/null
sips -z 512 512   "$SRC" --out "$ICONSET/icon_512x512.png"    >/dev/null
sips -z 1024 1024 "$SRC" --out "$ICONSET/icon_512x512@2x.png" >/dev/null

iconutil -c icns "$ICONSET" -o "$OUT"

echo "Generated: $OUT"
echo "To use it in the PyInstaller build, copy it to: $ROOT/assets/skydive.icns"
