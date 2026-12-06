@echo off
setlocal
set "PYTHON="
where uv >nul 2>nul
if not errorlevel 1 for /f "delims=" %%i in ('uv python find --no-project ">=3.10" 2^>nul') do set "PYTHON=%%i"
if defined PYTHON (
    "%PYTHON%" -B "%~dp0tools\buttercube\build_local.py"
) else (
    py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
    if errorlevel 1 (
        echo Python 3.10 or newer is required. Install it or use uv.
        echo Press any key to close.
        pause >nul
        exit /b 1
    )
    py -3 -B "%~dp0tools\buttercube\build_local.py"
)
if errorlevel 1 (
    echo Press any key to close.
    pause >nul
    exit /b 1
)
endlocal
