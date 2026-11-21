@echo off
setlocal

cd /d "%~dp0"
set PYTHONUTF8=1
set "PYTHON_BIN=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON_BIN=%~dp0.venv\Scripts\python.exe"
"%PYTHON_BIN%" "%~dp0refresh.py" %*
set "EXITCODE=%ERRORLEVEL%"

endlocal & exit /b %EXITCODE%
