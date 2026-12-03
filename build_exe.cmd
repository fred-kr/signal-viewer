@echo off
rem Double-click: runs the tests and builds SignalViewer.exe. Details in packaging\build_exe.ps1.
rem "build_exe.cmd -SkipTests" builds without running the tests.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0packaging\build_exe.ps1" %*
set RESULT=%ERRORLEVEL%
echo.
if %RESULT% neq 0 (echo BUILD FAILED) else (echo BUILD SUCCEEDED)
pause
exit /b %RESULT%
