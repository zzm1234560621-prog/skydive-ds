# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec building both Skydive-DS.exe (GUI) and Skydive-DS-MCP.exe (stdio MCP) into one shared folder."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "assets" / "skydive.ico"), "assets"),
    (str(ROOT / "assets" / "skydive.png"), "assets"),
    (str(ROOT / "config.example.json"), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "README.md"), "."),
]
binaries = []
hiddenimports = [
    "comtypes",
    "comtypes.client",
    "comtypes.stream",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "dxcam",
    "mss",
    "edge_tts",
    "httpx",
    "h2",
    "sounddevice",
]

# Collect sherpa-onnx native DLLs & data (0.1s offline SenseVoiceSmall STT)
sv_datas, sv_bins, sv_hidden = collect_all("sherpa_onnx")
datas += sv_datas
binaries += sv_bins
hiddenimports += sv_hidden

# Collect PortAudio binary bundled inside _sounddevice_data
sd_datas, sd_bins, sd_hidden = collect_all("_sounddevice_data")
datas += sd_datas
binaries += sd_bins
hiddenimports += sd_hidden

# Collect comtypes generated UIA wrappers if present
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
    icon=str(ROOT / "assets" / "skydive.ico"),
    uac_admin=True,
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
    icon=str(ROOT / "assets" / "skydive.ico"),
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
