@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"

for %%I in ("%~dp0.") do set "APPNAME=%%~nxI"
set "ICON=%~dp0app_icon.ico"
set "ENTRY=%~dp0run.py"
set "SPEC=%~dp0pyinstaller_slim.spec"
set "DIST=%~dp0dist"
set "WORK=%~dp0build"

title %APPNAME% - Build

echo ==================================================
echo   %APPNAME% - build (onedir: exe + _internal)
echo ==================================================
echo Output: %DIST%\%APPNAME%\
echo Icon:   %ICON%
echo.

if not exist "%ICON%" goto :noicon
if not exist "%ENTRY%" goto :noentry
if not exist "%SPEC%" goto :nospec

set "PY="
for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if not defined PY (
    for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
)
if not defined PY goto :nopython

set "PYBASE="
for /f "delims=" %%P in ('"%PY%" -c "import sys;print(sys.base_prefix)" 2^>nul') do set "PYBASE=%%P"
if defined PYBASE set "PATH=%PYBASE%\DLLs;%PYBASE%;%PATH%"

if /I "%~1"=="--dry-run" (
    echo [DRYRUN] Python: %PY%
    echo [DRYRUN] Name:   %APPNAME%
    echo [DRYRUN] Entry:  %ENTRY%
    echo [DRYRUN] Icon:   %ICON%
    echo [DRYRUN] Spec:   %SPEC%
    echo [DRYRUN] Deps:   would be installed or verified
    echo [DRYRUN] No files were changed.
    exit /b 0
)

echo [1/5] Installing and verifying dependencies...
"%PY%" -m pip install --upgrade pip
if errorlevel 1 echo [WARN] pip update failed. Continuing with the installed pip.

"%PY%" -m pip install "PySide6>=6.6" "opencv-python>=4.8" "PyMuPDF>=1.23" "Flask>=3.0" "pandas>=2.0" "matplotlib>=3.7" "openpyxl>=3.1" "requests>=2.31" "qrcode>=7.4" "pillow>=10.0" "numpy>=1.24" -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo [WARN] Mirror install failed. Trying the default PyPI index...
    "%PY%" -m pip install "PySide6>=6.6" "opencv-python>=4.8" "PyMuPDF>=1.23" "Flask>=3.0" "pandas>=2.0" "matplotlib>=3.7" "openpyxl>=3.1" "requests>=2.31" "qrcode>=7.4" "pillow>=10.0" "numpy>=1.24"
)
if errorlevel 1 goto :depfail

echo Installing or updating PyInstaller...
"%PY%" -m pip install --upgrade "pyinstaller>=6.0" -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo [WARN] Mirror install failed. Trying the default PyPI index...
    "%PY%" -m pip install --upgrade "pyinstaller>=6.0"
)
if errorlevel 1 goto :depfail

"%PY%" -c "import PySide6, cv2, fitz, flask, pandas, matplotlib, openpyxl, requests, qrcode, PIL, numpy; import PyInstaller" >nul 2>nul
if errorlevel 1 goto :depfail

echo [2/5] Cleaning old build and dist folders...
if exist "%WORK%" rmdir /s /q "%WORK%"
if exist "%DIST%" rmdir /s /q "%DIST%"
if exist "%WORK%" goto :cleanfail
mkdir "%WORK%" 2>nul

echo [3/5] Running PyInstaller with slim spec...
"%PY%" -m PyInstaller --clean --noconfirm --distpath "%DIST%" --workpath "%WORK%" "%SPEC%"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :buildfail

if not exist "%DIST%\%APPNAME%\%APPNAME%.exe" goto :noexe

if not exist "%DIST%\%APPNAME%\_internal\app_icon.ico" (
    copy /y "%ICON%" "%DIST%\%APPNAME%\_internal\app_icon.ico" >nul
    if errorlevel 1 goto :iconfail
)

echo [4/5] Writing release config.ini without API key...
"%PY%" -c "import configparser,os,sys; src=os.path.join(os.getcwd(),'config.ini'); c=configparser.ConfigParser(interpolation=None); c.read(src,encoding='utf-8'); c.add_section('AI') if not c.has_section('AI') else None; c.set('AI','api_key',''); f=open(sys.argv[1],'w',encoding='utf-8'); c.write(f); f.close()" "%DIST%\%APPNAME%\config.ini"
if errorlevel 1 goto :configfail

echo [5/5] Cleaning temporary build files...
if exist "%WORK%" rmdir /s /q "%WORK%" 2>nul
for /d /r "%~dp0app" %%D in (__pycache__) do @if exist "%%D" rmdir /s /q "%%D" 2>nul
del /s /q "%~dp0app\*.pyc" 2>nul
if exist "%WORK%" echo [WARN] Could not remove %WORK%; you can delete it manually.

echo.
echo [OK] Build completed.
echo EXE: %DIST%\%APPNAME%\%APPNAME%.exe
echo Root layout: EXE + _internal + config.ini only.
echo config.ini in the release folder has an empty AI API key.
echo The icon is stored at _internal\app_icon.ico.
echo Copy the whole folder "%DIST%\%APPNAME%" to other computers.
echo Do not copy the EXE alone; _internal is required.
echo.
pause
exit /b 0

:noicon
echo [ERROR] app_icon.ico not found.
goto :fail

:noentry
echo [ERROR] run.py not found.
goto :fail

:nospec
echo [ERROR] Packaging spec not found: %SPEC%
goto :fail

:nopython
echo [ERROR] Python was not found in PATH.
echo Install Python 3.10-3.13 and enable "Add Python to PATH".
goto :fail

:depfail
echo.
echo [ERROR] Dependency installation failed.
echo Check the network and the Python installation, then try again.
goto :fail

:cleanfail
echo [ERROR] Could not remove the old build or dist folder.
echo Close any running copy of the program, then try again.
goto :fail

:buildfail
echo.
echo [ERROR] PyInstaller failed. See the messages above.
goto :fail

:noexe
echo [ERROR] The expected EXE was not generated.
goto :fail

:iconfail
echo [ERROR] Could not place app_icon.ico into _internal.
goto :fail

:configfail
echo [ERROR] Could not write the release config.ini.
goto :fail

:fail
echo.
if exist "%WORK%" rmdir /s /q "%WORK%" 2>nul
for /d /r "%~dp0app" %%D in (__pycache__) do @if exist "%%D" rmdir /s /q "%%D" 2>nul
pause
exit /b 1
