@echo off
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"
set "PYTHONPATH=%ROOT%"

if not exist "%ROOT%.venv\Scripts\pythonw.exe" (
    echo [Skydive-DS] Virtual environment not found. Run install_profile.bat first.
    pause
    exit /b 1
)

start "" /D "%ROOT%" "%ROOT%.venv\Scripts\pythonw.exe" -m skydive_ds.main --task-file "%ROOT%benchmark_task.txt" --report "%ROOT%benchmark_run_report.json"
endlocal