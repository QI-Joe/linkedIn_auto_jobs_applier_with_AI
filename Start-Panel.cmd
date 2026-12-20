@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Missing .venv\Scripts\python.exe in the project folder.
    popd
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m src.panel.launcher %*
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
