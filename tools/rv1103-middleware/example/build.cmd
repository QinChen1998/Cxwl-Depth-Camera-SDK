@echo off
setlocal
cd /d "%~dp0"
where cl >nul 2>nul || call "D:\Software\VS\Community\VC\Auxiliary\Build\vcvars64.bat"
cl /nologo /std:c++17 /EHsc /O2 /utf-8 /W4 /Fe:tri_test.exe tri_test.cpp user32.lib gdi32.lib ws2_32.lib
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /utf-8 /W4 /Fe:audit.exe audit.cpp ../src/clock.c
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /utf-8 /W4 /Fe:h265_check.exe h265_check.cpp ws2_32.lib
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /utf-8 /W4 /Fe:clock_test.exe clock_test.cpp ../src/clock.c
if errorlevel 1 exit /b 1
clock_test.exe
