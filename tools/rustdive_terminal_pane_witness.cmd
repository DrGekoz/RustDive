@echo off
setlocal
if "%~1"=="" exit /b 2
if not exist "%~1\." exit /b 2
set "RD_VSROOT="
set "RD_ARCH=x64"
set "RD_COMPONENT=Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
if /i "%RUNNER_ARCH%"=="ARM64" (
    set "RD_ARCH=arm64"
    set "RD_COMPONENT=Microsoft.VisualStudio.Component.VC.Tools.ARM64"
)
for /f "usebackq delims=" %%I in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires %RD_COMPONENT% -property installationPath`) do set "RD_VSROOT=%%I"
if not defined RD_VSROOT exit /b 3
call "%RD_VSROOT%\Common7\Tools\VsDevCmd.bat" -no_logo -host_arch=%RD_ARCH% -arch=%RD_ARCH% || exit /b 3
pushd "%~1" || exit /b 3
cl.exe /nologo /std:c++20 /W4 /WX /EHsc /MT "%~dp0rustdive_terminal_pane_witness.cpp" /Fe:terminal-pane-witness.exe /link Ole32.lib OleAut32.lib User32.lib Uiautomationcore.lib Gdi32.lib D3D11.lib WindowsApp.lib
exit /b %ERRORLEVEL%
