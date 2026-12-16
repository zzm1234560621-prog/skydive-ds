#!/usr/bin/env bash
# Skydive-DS Linux installer (experimental / untested).
#
# Installs an extracted PyInstaller "Skydive-DS" folder into
# ~/.local/share/skydive-ds, links Skydive-DS and Skydive-DS-MCP into
# ~/.local/bin, and installs the desktop entry.
#
# Usage:
#   ./install.sh [path/to/Skydive-DS]
# If no path is given, the script looks for a Skydive-DS folder next to
# itself, one level up, and in ../../dist.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Resolve the extracted PyInstaller bundle directory.
SRC_DIR="${1:-}"
if [[ -z "$SRC_DIR" ]]; then
    for candidate in \
        "$SCRIPT_DIR" \
        "$SCRIPT_DIR/Skydive-DS" \
        "$SCRIPT_DIR/../Skydive-DS" \
        "$SCRIPT_DIR/../../dist/Skydive-DS" \
        "$PWD/Skydive-DS"
    do
        if [[ -d "$candidate" && ( -f "$candidate/Skydive-DS" || -x "$candidate/Skydive-DS" ) ]]; then
            SRC_DIR="$candidate"
            break
        fi
    done
fi

if [[ -z "$SRC_DIR" || ! -d "$SRC_DIR" ]]; then
    echo "error: could not find the extracted 'Skydive-DS' folder." >&2
    echo "usage: $0 /path/to/Skydive-DS" >&2
    exit 1
fi

SRC_DIR="$(cd "$SRC_DIR" && pwd)"
INSTALL_DIR="$HOME/.local/share/skydive-ds"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
DESKTOP_FILE="$SCRIPT_DIR/skydive-ds.desktop"

if [[ ! -f "$SRC_DIR/Skydive-DS" ]]; then
    echo "warning: '$SRC_DIR/Skydive-DS' not found; the install may be incomplete." >&2
fi
if [[ ! -f "$SRC_DIR/Skydive-DS-MCP" ]]; then
    echo "warning: '$SRC_DIR/Skydive-DS-MCP' not found; the MCP server will not be linked." >&2
fi

echo "Installing Skydive-DS from: $SRC_DIR"
echo "Install location:          $INSTALL_DIR"

mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$APPS_DIR"
# Replace any previous installation cleanly.
rm -rf "$INSTALL_DIR"
cp -a "$SRC_DIR" "$INSTALL_DIR"

for exe in Skydive-DS Skydive-DS-MCP; do
    if [[ -f "$INSTALL_DIR/$exe" ]]; then
        chmod +x "$INSTALL_DIR/$exe"
        ln -sfn "$INSTALL_DIR/$exe" "$BIN_DIR/$exe"
        echo "Linked: $BIN_DIR/$exe -> $INSTALL_DIR/$exe"
    fi
done

if [[ -f "$DESKTOP_FILE" ]]; then
    sed "s|%h|$HOME|g" "$DESKTOP_FILE" > "$APPS_DIR/skydive-ds.desktop"
    chmod 0644 "$APPS_DIR/skydive-ds.desktop"
    echo "Installed desktop entry: $APPS_DIR/skydive-ds.desktop"
else
    echo "warning: desktop entry not found at $DESKTOP_FILE; skipping." >&2
fi

# Best-effort desktop database refresh; harmless if the tool is missing.
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo
    echo "NOTE: $BIN_DIR is not on your PATH. Add it to your shell profile, e.g.:"
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

cat <<'EOF'

====================================================================
 Skydive-DS Linux support is experimental and untested.
====================================================================
Recommended system packages (install with your distro's package manager):
  - libportaudio2   (microphone / audio capture)
  - xclip           (clipboard integration)
  - xdotool         (window activation / keyboard input helpers)
  - wmctrl          (window management)

Examples:
  Debian/Ubuntu: sudo apt install libportaudio2 xclip xdotool wmctrl
  Fedora:        sudo dnf install portaudio xclip xdotool wmctrl
  Arch:          sudo pacman -S portaudio xclip xdotool wmctrl

You can launch Skydive-DS from your application menu or run:
  ~/.local/bin/Skydive-DS
  ~/.local/bin/Skydive-DS-MCP
====================================================================
EOF
