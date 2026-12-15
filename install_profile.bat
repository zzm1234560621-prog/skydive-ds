@echo off
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"
if not exist "%ROOT%.tmp" mkdir "%ROOT%.tmp"
if not exist "%ROOT%.pip-cache" mkdir "%ROOT%.pip-cache"
set "TEMP=%ROOT%.tmp"
set "TMP=%ROOT%.tmp"
set "PIP_CACHE_DIR=%ROOT%.pip-cache"

echo ==================================================
echo   Skydive-DS Hardware Profile Installer
echo ==================================================
echo   [1] Cloud-First (default, zero local load)
echo   [2] iGPU / Intel Arc / AMD (+local Whisper + RapidOCR + DirectML)
echo   [3] NVIDIA CUDA GPU (+CUDA FP16 Whisper + GPU OCR)
echo ==================================================
set /p CHOICE="Select profile (1/2/3, default 1): "
if "%CHOICE%"=="" set "CHOICE=1"

if not exist "%ROOT%.venv\Scripts\python.exe" (
    echo Creating Python venv...
    python -m venv "%ROOT%.venv"
)

echo Installing core packages...
"%ROOT%.venv\Scripts\python.exe" -m pip install -r "%ROOT%requirements.txt"

if "%CHOICE%"=="2" (
    echo Installing iGPU acceleration packages...
    "%ROOT%.venv\Scripts\python.exe" -m pip install faster-whisper rapidocr-onnxruntime onnxruntime-directml
) else if "%CHOICE%"=="3" (
    echo Installing NVIDIA CUDA acceleration packages...
    "%ROOT%.venv\Scripts\python.exe" -m pip install faster-whisper rapidocr-onnxruntime onnxruntime-gpu
)

echo Done! Double-click start.bat to launch Skydive-DS.
pause
endlocal