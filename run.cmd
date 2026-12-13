@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "PHOTOSELECT_TEMP=%TEMP%\photoselect"
if not exist "%PHOTOSELECT_TEMP%" mkdir "%PHOTOSELECT_TEMP%"
if errorlevel 1 exit /b 1
set "MPLCONFIGDIR=%PHOTOSELECT_TEMP%\matplotlib"
if not exist "%MPLCONFIGDIR%" mkdir "%MPLCONFIGDIR%"
if errorlevel 1 exit /b 1
if not defined PHOTOSELECT_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "PHOTOSELECT_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined PHOTOSELECT_PYTHON set "PHOTOSELECT_PYTHON=python"
"%PHOTOSELECT_PYTHON%" -B "%~dp0app.py" %*
if errorlevel 1 pause
