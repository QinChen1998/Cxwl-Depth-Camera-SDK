@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where cl >nul 2>nul || call "D:\Software\VS\Community\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 exit /b 1
set "obj=%TEMP%\tri133_%RANDOM%_%RANDOM%"
mkdir "%obj%" || exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W4 /Fo"%obj%\\" /Fe:bridge.exe bridge.cpp ws2_32.lib
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W4 /Fo"%obj%\\" /Fe:h265_check.exe example\h265_check.cpp ws2_32.lib
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W4 /Fo"%obj%\\" /Fe:audit.exe example\audit.cpp src\clock.c
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W4 /Fo"%obj%\\" /Fe:imu_windows.exe imu_windows.cpp src\clock.c
exit /b %errorlevel%
