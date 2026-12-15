@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -Command "Start-Process -FilePath '%ROOT%.venv\Scripts\pythonw.exe' -ArgumentList '-m','skydive_ds.main' -WorkingDirectory '%ROOT%' -Verb RunAs"
endlocal