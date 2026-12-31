@echo off
setlocal
if "%~1"=="" exit /b 2
if not exist "%~1\." exit /b 2
set "RD_VSROOT="
for /f "usebackq delims=" %%I in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RD_VSROOT=%%I"
if not defined RD_VSROOT exit /b 3
call "%RD_VSROOT%\VC\Auxiliary\Build\vcvars64.bat" || exit /b 3
pushd "%~1" || exit /b 3
cl.exe /nologo /std:c++17 /W4 /WX /EHsc /MT "%~dp0rustdive_terminal_pane_witness.cpp" /Fe:terminal-pane-witness.exe /link Ole32.lib OleAut32.lib User32.lib Uiautomationcore.lib
exit /b %ERRORLEVEL%
