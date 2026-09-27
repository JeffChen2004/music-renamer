@echo off
setlocal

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

"%PYTHON_EXE%" -m music_renamer_gui
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo Music Renamer failed to start. Exit code: %EXIT_CODE%
    pause
)

popd
exit /b %EXIT_CODE%
