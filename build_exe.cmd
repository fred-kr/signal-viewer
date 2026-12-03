@echo off
rem Doppelklick: Tests ausfuehren und SignalViewer.exe bauen. Details in packaging\build_exe.ps1.
rem "build_exe.cmd -SkipTests" baut ohne Tests.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0packaging\build_exe.ps1" %*
set RESULT=%ERRORLEVEL%
echo.
if %RESULT% neq 0 (echo BUILD FEHLGESCHLAGEN) else (echo BUILD ERFOLGREICH)
pause
exit /b %RESULT%
