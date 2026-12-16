@echo off
setlocal
pushd "%~dp0" || exit /b 1
where py.exe >nul 2>&1
if errorlevel 1 (
    python -E -S -B simulator.py
) else (
    py -3 -E -S -B simulator.py
)
set "result=%errorlevel%"
popd
pause
exit /b %result%
