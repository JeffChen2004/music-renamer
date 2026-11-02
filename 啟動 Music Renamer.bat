@echo off
setlocal DisableDelayedExpansion

rem Keep the caller's quotes: even an explicitly empty argument is rejected.
rem Do not forward arguments into PowerShell's parameter/help binder.
if not [%1]==[] goto arguments_not_supported

pushd "%~dp0" || (
    echo Failed to switch to the Music Renamer repository directory.
    pause
    exit /b 1
)

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dpn0.ps1" -BatchOnly
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="64" (
    popd
    exit /b 2
)

if not "%EXIT_CODE%"=="0" (
    echo.
    echo Music Renamer failed to start. Exit code: %EXIT_CODE%
    pause
)

popd
exit /b %EXIT_CODE%

:arguments_not_supported
>&2 echo The batch launcher accepts no arguments. Invoke the .ps1 launcher directly with -Folder instead.
exit /b 2
