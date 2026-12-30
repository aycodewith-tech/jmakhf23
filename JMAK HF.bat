@echo off
REM JMAK HF — Windows launcher (double-click this file)
cd /d "%~dp0"

set PY=
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
if "%PY%"=="" (where py >nul 2>&1 && set PY=py -3)
if "%PY%"=="" (where python >nul 2>&1 && set PY=python)

if "%PY%"=="" (
  echo JMAK HF: Python 3 was not found.
  echo Install it from https://www.python.org/downloads/ ^(tick "Add Python to PATH"^)
  pause
  exit /b 1
)

%PY% run.py
if errorlevel 1 (
  echo.
  echo JMAK HF exited with an error.
  pause
)
