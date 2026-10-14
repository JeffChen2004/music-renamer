@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || (
    echo Failed to switch to the Music Renamer repository directory.
    pause
    exit /b 1
)
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)
echo Shared GUI DEVELOPMENT environment - NOT production settings.
"%PYTHON_EXE%" -B "dev\shared_gui_smoke.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo Shared test setup or GUI failed. Exit code: %EXIT_CODE%
    pause
)
popd
exit /b %EXIT_CODE%
