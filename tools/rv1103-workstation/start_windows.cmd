@echo off
setlocal
cd /d "%~dp0app" || exit /b 1
if exist "D:\Python\Python310\python.exe" (
  "D:\Python\Python310\python.exe" -B -S gui.py %*
) else (
  py -3.10-64 -B -S gui.py %*
)
if errorlevel 1 (
  pause
  exit /b 1
)
