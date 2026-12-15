@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -Command "Start-Process -FilePath '%ROOT%.venv\Scripts\pythonw.exe' -ArgumentList '-m','skydive_ds.main','--task-file','%ROOT%benchmark_task.txt','--report','%ROOT%benchmark_run_report.json' -WorkingDirectory '%ROOT%' -Verb RunAs"
endlocal