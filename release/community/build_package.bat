@echo off
rem Copyright (c) 2026 Axara Pty Ltd.
rem SPDX-License-Identifier: AGPL-3.0-or-later
rem Build a GPG-signed offline install bundle for the Axara AIOps Community edition (Windows).
rem
rem Usage:  release\community\build_package.bat VERSION [--sign-key KEY] [--out DIR] [--replace] [--no-archive]
rem                                                     [any build_offline_package.py option ...]
rem Defaults:
rem   --sign-key  %AXARA_COMMUNITY_SIGN_KEY% (the Community release key, never the Enterprise one)
rem   --out       %AXARA_DIST_DIR%, else <parent of repo>\AxaraDist (kept outside the repository)
rem   --archive   on (also writes a signed single-file .tar); --no-archive turns it off
rem   --replace   delete an existing bundle of the same VERSION first (otherwise the build refuses)
rem Examples:
rem   release\community\build_package.bat 2.1.0 --sign-key community@axara.example
rem   release\community\build_package.bat 2.1.0-rc1 --replace --out D:\AxaraDist
setlocal EnableExtensions DisableDelayedExpansion

set "HERE=%~dp0"
for %%I in ("%HERE%..\..") do set "REPO=%%~fI"

set "VERSION=%~1"
if "%VERSION%"=="" goto :usage
if "%VERSION:~0,1%"=="-" goto :usage
if /i "%VERSION%"=="/?" goto :usage
rem block path characters before VERSION is used in a folder name (Python re-validates strictly)
set "_V=%VERSION:\=%"
set "_V=%_V:/=%"
set "_V=%_V::=%"
set "_V=%_V:..=%"
if not "%_V%"=="%VERSION%" goto :badversion
shift

set "SIGNKEY=%AXARA_COMMUNITY_SIGN_KEY%"
set "OUT=%AXARA_DIST_DIR%"
if not defined OUT for %%I in ("%REPO%\..\AxaraDist") do set "OUT=%%~fI"
set "REPLACE="
set "ARCHIVE=--archive"
set "EXTRA="

rem Parse the options after VERSION.
:parse
if "%~1"=="" goto :parsed
if /i "%~1"=="--sign-key" goto :opt_signkey
if /i "%~1"=="--out" goto :opt_out
if /i "%~1"=="--replace" (set "REPLACE=1" & shift & goto :parse)
if /i "%~1"=="--no-archive" (set "ARCHIVE=" & shift & goto :parse)
if /i "%~1"=="--help" goto :usage
set EXTRA=%EXTRA% %1
shift
goto :parse

rem --sign-key KEY
:opt_signkey
if "%~2"=="" (echo ERROR: --sign-key needs a value& exit /b 1)
set "SIGNKEY=%~2"
shift & shift
goto :parse

rem --out DIR
:opt_out
if "%~2"=="" (echo ERROR: --out needs a value& exit /b 1)
set "OUT=%~2"
shift & shift
goto :parse

rem Options parsed: check the signing key and find Python 3.9+.
:parsed
if not defined SIGNKEY (echo ERROR: no signing key - pass --sign-key KEY or set AXARA_COMMUNITY_SIGN_KEY& exit /b 1)

rem Python 3.9+ : prefer "python" (honours an active venv), else the "py" launcher
set "PY="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY (echo ERROR: Python 3.9+ not found - install it from python.org and tick "Add to PATH"& exit /b 1)
for /f "delims=" %%V in ('%PY% -c "import sys; print(sys.executable, sys.version.split()[0])"') do echo Using %%V  (agent wheels default to this Python version)

rem Prepare the output folder.
if not exist "%OUT%\" mkdir "%OUT%" || (echo ERROR: cannot create output folder "%OUT%"& exit /b 1)
for %%I in ("%OUT%") do set "OUT=%%~fI"
set "_OUTP=%OUT%\"
call set "_REST=%%_OUTP:%REPO%\=%%"
if /i not "%_REST%"=="%_OUTP%" echo WARNING: output folder is inside the repository - add it to .gitignore

set "BUNDLE=%OUT%\axara-aiops-community-%VERSION%"
if not exist "%BUNDLE%\" goto :clean_tar
if not defined REPLACE (echo ERROR: "%BUNDLE%" already exists - re-run with --replace, or use a new VERSION& exit /b 1)
echo Removing existing "%BUNDLE%"
rmdir /s /q "%BUNDLE%" || exit /b 1

rem --replace: delete an existing archive of this version.
:clean_tar
if not defined REPLACE goto :build
if exist "%OUT%\axara-aiops-community-%VERSION%.tar" del /q "%OUT%\axara-aiops-community-%VERSION%.tar"
if exist "%OUT%\axara-aiops-community-%VERSION%.tar.asc" del /q "%OUT%\axara-aiops-community-%VERSION%.tar.asc"

rem Build the bundle with build_offline_package.py.
:build
cd /d "%REPO%"
%PY% "%HERE%build_offline_package.py" --version "%VERSION%" --sign-key "%SIGNKEY%" --out "%OUT%" %ARCHIVE%%EXTRA%
exit /b %ERRORLEVEL%

rem Invalid version text.
:badversion
echo ERROR: invalid VERSION "%VERSION%" - letters, digits, . _ - only
exit /b 1

rem Print usage.
:usage
echo Usage: release\community\build_package.bat VERSION [--sign-key KEY] [--out DIR] [--replace] [--no-archive] [build options...]
echo   --sign-key    GPG key id or email of the Community release key   (default: AXARA_COMMUNITY_SIGN_KEY)
echo   --out         output folder   (default: AXARA_DIST_DIR, else AxaraDist next to the repo)
echo   --replace     delete an existing bundle of the same VERSION first
echo   --no-archive  skip the signed single-file .tar
echo   Other options go to build_offline_package.py, e.g. --agent-os linux --skip-model
exit /b 1
