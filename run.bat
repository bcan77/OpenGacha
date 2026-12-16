@echo off
setlocal enabledelayedexpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"
if "%HERE:~-1%"=="\" set "HERE=%HERE:~0,-1%"
set "DATA_DIR=%LOCALAPPDATA%\OpenZenless"
if not defined LOCALAPPDATA set "DATA_DIR=%USERPROFILE%\AppData\Local\OpenZenless"
set "VENV_DIR=%DATA_DIR%\venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYW=%VENV_DIR%\Scripts\pythonw.exe"
set "REQ_FILE=%HERE%\requirements.txt"
set "UV_DIR=%DATA_DIR%\uv"
set "UV_EXE=%UV_DIR%\uv.exe"
set "UV_ZIP=%DATA_DIR%\uv-win.zip"
set "VCREDIST_EXE=%DATA_DIR%\vc_redist.x64.exe"
set "SETUP_LOG=%DATA_DIR%\setup.log"
set "LAUNCH_LOG=%OPENZENLESS_LAUNCH_LOG%"
if not defined LAUNCH_LOG set "LAUNCH_LOG=%DATA_DIR%\launch.log"

set "REPAIR_MODE=0"
set "SETUP_ONLY=0"
set "NO_PAUSE=0"
set "APP_ARGS="
:parse_args
if "%~1"=="" goto :args_done
if /i "%~1"=="--repair" (
    set "REPAIR_MODE=1"
    shift
    goto :parse_args
)
if /i "%~1"=="--setup-only" (
    set "SETUP_ONLY=1"
    shift
    goto :parse_args
)
if /i "%~1"=="--no-pause" (
    set "NO_PAUSE=1"
    shift
    goto :parse_args
)
set "APP_ARGS=%APP_ARGS% %1"
shift
goto :parse_args
:args_done

if not exist "%DATA_DIR%" mkdir "%DATA_DIR%" 2>nul

if "%REPAIR_MODE%"=="1" (
    echo [OpenZenless] Repair mode: cleaning existing virtual environment... >&2
    if exist "%VENV_DIR%" rmdir /s /q "%VENV_DIR%" 2>nul
)

rem Check Visual C++ 2015-2022 Redistributable (required by PySide6 & Python 3.12+ C extensions)
set "SYS32=%SystemRoot%\System32"
if not defined SystemRoot set "SYS32=C:\Windows\System32"
set "NEED_VCREDIST=0"
if not exist "%SYS32%\vcruntime140_1.dll" set "NEED_VCREDIST=1"
if not exist "%SYS32%\msvcp140.dll" set "NEED_VCREDIST=1"
if "%NEED_VCREDIST%"=="1" (
    if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (
        echo [OpenZenless 1/3] Installing Microsoft Visual C++ 2015-2022 x64 Redistributable...
        where winget >nul 2>&1
        if !errorlevel! equ 0 (
            winget install --silent --accept-package-agreements --accept-source-agreements -e --id Microsoft.VCRedist.2015+.x64 >nul 2>&1
        )
        if not exist "%SYS32%\vcruntime140_1.dll" (
            where curl.exe >nul 2>&1
            if !errorlevel! equ 0 (
                curl.exe -fsSL -L --retry 2 "https://aka.ms/vs/17/release/vc_redist.x64.exe" -o "%VCREDIST_EXE%" >nul 2>&1
            ) else (
                powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' -OutFile $env:VCREDIST_EXE } catch { exit 1 }" >nul 2>&1
            )
            if exist "%VCREDIST_EXE%" (
                powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $p = Start-Process -FilePath $env:VCREDIST_EXE -ArgumentList '/install','/passive','/norestart' -Verb RunAs -Wait -PassThru; exit $p.ExitCode } catch { exit 1 }" >nul 2>&1
                if !errorlevel! neq 0 (
                    "%VCREDIST_EXE%" /install /passive /norestart >nul 2>&1
                )
                del /f /q "%VCREDIST_EXE%" >nul 2>&1
            )
        )
        if not exist "%SYS32%\vcruntime140_1.dll" (
            echo [OpenZenless WARN] vcruntime140_1.dll still not detected; PySide6 may require VC++ 2015-2022 x64 Redistributable. >&2
        )
    )
)

echo [OpenZenless 1/3] Checking Python runtime...

if "%REPAIR_MODE%"=="0" if exist "%VENV_PY%" (
    call :check_py "%VENV_PY%"
    if !errorlevel! equ 0 goto :ready_venv
)

rem Probe system Python >= 3.10 while ignoring Microsoft Store WindowsApps shim stubs
set "SYS_PY="
where py >nul 2>&1
if %errorlevel% equ 0 (
    for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable if (sys.version_info >= (3, 10) and 'WindowsApps' not in sys.executable) else '')" 2^>nul`) do (
        if not defined SYS_PY if exist "%%~fP" set "SYS_PY=%%~fP"
    )
)
if not defined SYS_PY (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined SYS_PY (
            echo "%%~fP" | findstr /i "WindowsApps" >nul
            if !errorlevel! neq 0 (
                "%%~fP" -c "import sys; raise SystemExit(0 if (sys.version_info >= (3, 10) and 'WindowsApps' not in sys.executable) else 1)" >nul 2>&1
                if !errorlevel! equ 0 set "SYS_PY=%%~fP"
            )
        )
    )
)

if "%REPAIR_MODE%"=="0" if "%SETUP_ONLY%"=="0" if defined SYS_PY (
    call :check_py "%SYS_PY%"
    if !errorlevel! equ 0 goto :ready_sys
)

if defined SYS_PY (
    echo [OpenZenless 2/3] Creating virtual environment in "%VENV_DIR%"...
    if exist "%VENV_DIR%" rmdir /s /q "%VENV_DIR%" 2>nul
    "%SYS_PY%" -m venv "%VENV_DIR%" > "%SETUP_LOG%" 2>&1
    if !errorlevel! equ 0 if exist "%VENV_PY%" (
        "%VENV_PY%" -m pip --version >nul 2>&1
        if !errorlevel! neq 0 (
            "%VENV_PY%" -m ensurepip --upgrade >> "%SETUP_LOG%" 2>&1
        )
        echo [OpenZenless 3/3] Downloading ^& installing PySide6 and GUI libraries ^(first run downloads ~250-300 MB and takes 1-3 minutes — please keep this window open^)...
        "%VENV_PY%" -m pip install --upgrade pip >> "%SETUP_LOG%" 2>&1
        "%VENV_PY%" -m pip install -r "%REQ_FILE%" >> "%SETUP_LOG%" 2>&1
        if !errorlevel! neq 0 (
            echo [OpenZenless 3/3] Retrying pip install with --no-cache-dir...
            "%VENV_PY%" -m pip install --no-cache-dir -r "%REQ_FILE%" >> "%SETUP_LOG%" 2>&1
        )
        call :check_py "%VENV_PY%"
        if !errorlevel! equ 0 goto :ready_venv
    )
    echo [OpenZenless] Standard venv/pip setup incomplete; falling back to portable uv...
)

rem Determine Windows architecture for portable uv (AMD64 vs ARM64)
set "WIN_ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "WIN_ARCH=%PROCESSOR_ARCHITEW6432%"
set "UV_ZIP_NAME=uv-x86_64-pc-windows-msvc.zip"
if /i "%WIN_ARCH%"=="ARM64" set "UV_ZIP_NAME=uv-aarch64-pc-windows-msvc.zip"
set "UV_URL=https://github.com/astral-sh/uv/releases/latest/download/%UV_ZIP_NAME%"

if not exist "%UV_EXE%" (
    echo [OpenZenless 2/3] Bootstrapping portable uv + Python 3.12 ^(%WIN_ARCH%^) into "%UV_DIR%"...
    if not exist "%UV_DIR%" mkdir "%UV_DIR%"
    set "UV_DL_OK=0"
    where curl.exe >nul 2>&1
    if !errorlevel! equ 0 (
        curl.exe -fsSL -L --retry 3 "%UV_URL%" -o "%UV_ZIP%" >> "%SETUP_LOG%" 2>&1
        if !errorlevel! equ 0 if exist "%UV_ZIP%" set "UV_DL_OK=1"
    )
    if "!UV_DL_OK!"=="0" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri $env:UV_URL -OutFile $env:UV_ZIP } catch { Write-Error $_; exit 1 }" >> "%SETUP_LOG%" 2>&1
        if !errorlevel! equ 0 if exist "%UV_ZIP%" set "UV_DL_OK=1"
    )
    if "!UV_DL_OK!"=="0" (
        call :fail_setup "Failed to download portable uv."
        exit /b 1
    )

    set "UV_EXT_OK=0"
    if exist "%SYS32%\tar.exe" (
        "%SYS32%\tar.exe" -xf "%UV_ZIP%" -C "%UV_DIR%" >> "%SETUP_LOG%" 2>&1
        if !errorlevel! equ 0 set "UV_EXT_OK=1"
    )
    if "!UV_EXT_OK!"=="0" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Add-Type -AssemblyName System.IO.Compression.FileSystem; try { Expand-Archive -Force -LiteralPath $env:UV_ZIP -DestinationPath $env:UV_DIR } catch { Write-Error $_; exit 1 }" >> "%SETUP_LOG%" 2>&1
        if !errorlevel! equ 0 set "UV_EXT_OK=1"
    )
    del /f /q "%UV_ZIP%" >nul 2>&1

    for /f "delims=" %%F in ('dir /b /s "%UV_DIR%\uv.exe" 2^>nul') do (
        if /i not "%%~fF"=="%UV_EXE%" copy /y "%%~fF" "%UV_EXE%" >nul
    )
)

if not exist "%UV_EXE%" (
    call :fail_setup "uv.exe not found after extraction."
    exit /b 1
)

echo [OpenZenless 2/3] Creating managed Python 3.12 virtual environment in "%VENV_DIR%"...
"%UV_EXE%" venv --clear --python 3.12 --python-preference managed "%VENV_DIR%" >> "%SETUP_LOG%" 2>&1
if %errorlevel% neq 0 (
    "%UV_EXE%" venv --clear --python 3.12 "%VENV_DIR%" >> "%SETUP_LOG%" 2>&1
)
if %errorlevel% neq 0 (
    call :fail_setup "Failed to create managed Python 3.12 venv via uv."
    exit /b 1
)
echo [OpenZenless 3/3] Downloading ^& installing PySide6 and GUI libraries ^(first run downloads ~250-300 MB and takes 1-3 minutes — please keep this window open^)...
"%UV_EXE%" pip install --python "%VENV_PY%" -r "%REQ_FILE%" >> "%SETUP_LOG%" 2>&1
if %errorlevel% neq 0 (
    echo [OpenZenless 3/3] Retrying uv pip install with --no-cache...
    "%UV_EXE%" pip install --no-cache --python "%VENV_PY%" -r "%REQ_FILE%" >> "%SETUP_LOG%" 2>&1
)
call :check_py "%VENV_PY%"
if %errorlevel% neq 0 (
    call :fail_setup "Failed to verify installed dependencies from requirements.txt."
    exit /b 1
)

:ready_venv
if "%SETUP_ONLY%"=="1" exit /b 0
for /f "tokens=*" %%A in ("%APP_ARGS%") do set "APP_ARGS=%%A"
if not defined APP_ARGS (
    if "%OPENZENLESS_NO_CONSOLE%"=="1" if exist "%VENV_PYW%" (
        start "" "%VENV_PYW%" "%HERE%\openzenless.py" gui
        exit /b 0
    )
    "%VENV_PY%" "%HERE%\openzenless.py" gui
) else (
    "%VENV_PY%" "%HERE%\openzenless.py" %APP_ARGS%
)
exit /b %errorlevel%

:ready_sys
if "%SETUP_ONLY%"=="1" exit /b 0
for /f "tokens=*" %%A in ("%APP_ARGS%") do set "APP_ARGS=%%A"
if not defined APP_ARGS (
    "%SYS_PY%" "%HERE%\openzenless.py" gui
) else (
    "%SYS_PY%" "%HERE%\openzenless.py" %APP_ARGS%
)
exit /b %errorlevel%

:check_py
"%~1" -c "import sys, PySide6, PIL, numpy, OpenGL, pygltflib; __import__('zstandard') if sys.version_info < (3, 14) else __import__('compression.zstd')" >> "%SETUP_LOG%" 2>&1
exit /b %errorlevel%

:fail_setup
echo [OpenZenless ERROR] %~1 >&2
echo [OpenZenless] Setup log: "%SETUP_LOG%" >&2
echo [setup_error] %~1>> "%LAUNCH_LOG%"
if exist "%SETUP_LOG%" (
    powershell -NoProfile -Command "Get-Content -LiteralPath $env:SETUP_LOG -Tail 25 -ErrorAction SilentlyContinue" 2>nul
    powershell -NoProfile -Command "Get-Content -LiteralPath $env:SETUP_LOG -Tail 25 -ErrorAction SilentlyContinue | Add-Content -LiteralPath $env:LAUNCH_LOG -ErrorAction SilentlyContinue" 2>nul
)
if "%NO_PAUSE%"=="0" pause
exit /b 1
