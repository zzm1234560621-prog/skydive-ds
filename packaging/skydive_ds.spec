# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec building Skydive-DS (GUI) and Skydive-DS-MCP (stdio MCP) into one shared folder.

Windows is the fully supported target. macOS and Linux support is
experimental/untested and uses different pynput backends.
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

ROOT = Path(SPECPATH).resolve().parent
ASSETS = ROOT / "assets"

# Platform-specific application icon. Windows uses the .ico, macOS uses a
# generated .icns when present (see packaging/macos/make_icns.sh), Linux uses none.
if IS_WINDOWS:
    APP_ICON = str(ASSETS / "skydive.ico")
elif IS_MACOS:
    _icns_candidates = [ASSETS / "skydive.icns", ROOT / "packaging" / "macos" / "skydive.icns"]
    _icns_found = next((p for p in _icns_candidates if p.exists()), None)
    APP_ICON = str(_icns_found) if _icns_found else None
else:
    APP_ICON = None

datas = [
    (str(ASSETS / "skydive.png"), "assets"),
    (str(ROOT / "config.example.json"), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "README.md"), "."),
]
if IS_WINDOWS:
    # Keep the Windows bundle layout identical to the original (ico + png).
    datas.insert(0, (str(ASSETS / "skydive.ico"), "assets"))

binaries = []
hiddenimports = [
    "mss",
    "edge_tts",
    "httpx",
    "h2",
    "sounddevice",
]

if IS_WINDOWS:
    hiddenimports += [
        "comtypes",
        "comtypes.client",
        "comtypes.stream",
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "dxcam",
    ]
elif IS_MACOS:
    hiddenimports += [
        "pynput.keyboard._darwin",
        "pynput.mouse._darwin",
    ]
elif IS_LINUX:
    hiddenimports += [
        "pynput.keyboard._xorg",
        "pynput.mouse._xorg",
    ]

# Collect sherpa-onnx native DLLs & data (0.1s offline SenseVoiceSmall STT)
sv_datas, sv_bins, sv_hidden = collect_all("sherpa_onnx")
datas += sv_datas
binaries += sv_bins
hiddenimports += sv_hidden

# Collect PortAudio binary bundled inside _sounddevice_data. On Linux the
# _sounddevice_data package may be absent (system libportaudio2 is used
# instead), so never let the whole build fail here.
try:
    sd_datas, sd_bins, sd_hidden = collect_all("_sounddevice_data")
    datas += sd_datas
    binaries += sd_bins
    hiddenimports += sd_hidden
except Exception as exc:  # pragma: no cover - depends on installed wheel
    print(f"[skydive_ds.spec] Skipping _sounddevice_data collection: {exc}")

# comtypes generated UIA wrappers are Windows-only; comtypes must not be
# imported or collected on macOS/Linux.
if IS_WINDOWS:
    hiddenimports += collect_submodules("comtypes.gen")

EXCLUDES = [
    "faster_whisper",
    "ctranslate2",
    "av",
    "onnxruntime",
    "huggingface_hub",
    "tokenizers",
    "pytest",
    "_pytest",
    "tkinter",
    "matplotlib",
    "scipy",
    "torch",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtMultimedia",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
    "PyQt6.QtSql",
    "PyQt6.QtBluetooth",
    "PyQt6.QtPositioning",
    "PyQt6.QtSensors",
    "PyQt6.QtDesigner",
]

a_gui = Analysis(
    [str(ROOT / "packaging" / "entry_gui.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

a_mcp = Analysis(
    [str(ROOT / "packaging" / "entry_mcp.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES + ["PyQt6"],
    noarchive=False,
)

MERGE((a_gui, "Skydive-DS", "Skydive-DS"), (a_mcp, "Skydive-DS-MCP", "Skydive-DS-MCP"))

pyz_gui = PYZ(a_gui.pure)
exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="Skydive-DS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=APP_ICON,
    uac_admin=IS_WINDOWS,
)

pyz_mcp = PYZ(a_mcp.pure)
exe_mcp = EXE(
    pyz_mcp,
    a_mcp.scripts,
    [],
    exclude_binaries=True,
    name="Skydive-DS-MCP",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=APP_ICON,
    uac_admin=False,
)

coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    exe_mcp,
    a_mcp.binaries,
    a_mcp.datas,
    strip=False,
    upx=False,
    name="Skydive-DS",
)

if IS_MACOS:
    BUNDLE(
        coll,
        name="Skydive-DS.app",
        icon=APP_ICON,
        bundle_identifier="io.github.skydive-ds.app",
        info_plist={
            "CFBundleDisplayName": "Skydive-DS",
            "CFBundleShortVersionString": "0.3.1",
            "NSMicrophoneUsageDescription": "Skydive-DS uses the microphone for offline voice commands.",
            "NSScreenCaptureUsageDescription": "Skydive-DS captures screen frames for vision-guided desktop control.",
            "NSAppleEventsUsageDescription": "Skydive-DS controls applications and windows on your desktop.",
            "NSHighResolutionCapable": True,
        },
    )
