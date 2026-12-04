@echo off
REM ============================================================
REM  run_python_qgis.bat
REM  Run a .py script inside the Python environment bundled with
REM  a local QGIS installation.
REM
REM  Usage:
REM      run_python_qgis.bat  <script.py>  [args...]
REM
REM  Configuring the QGIS location:
REM      By default this script looks for a QGIS install in the
REM      folders listed in QGIS_CANDIDATES below. Set the
REM      environment variable QGIS_ROOT to override it, e.g.
REM          set QGIS_ROOT=D:\QGIS
REM      QGIS_ROOT must be the folder containing bin\python-qgis-ltr.bat
REM      (on Linux/macOS the equivalent is <prefix>/bin/python-qgis).
REM
REM  Why this wrapper exists:
REM      Calling <QGIS>\apps\Python3xx\python.exe directly fails with
REM      "ImportError: DLL load failed while importing QtCore" or
REM      "No module named 'qgis'", because the OSGeo4W environment
REM      variables are not set. <QGIS>\bin\python-qgis-ltr.bat sets
REM      OSGEO4W_ROOT / PATH / PYTHONHOME / PYTHONPATH /
REM      QGIS_PREFIX_PATH / QT_PLUGIN_PATH / GDAL_DATA / PROJ_DATA
REM      and then launches the correct python.exe, so we delegate to it.
REM
REM  NOTE: this file is intentionally ASCII-only. A .bat containing
REM        non-ASCII comments gets mis-decoded under the default
REM        OEM code page and cmd.exe then tries to execute fragments
REM        of the comment text as commands.
REM ============================================================
setlocal enabledelayedexpansion

if "%~1"=="" (
    echo [ERROR] Missing argument: script path.
    echo Usage: %~nx0 ^<script.py^> [args...]
    exit /b 2
)

REM Resolve the QGIS root: explicit override first, then known layouts.
set "ROOT=%QGIS_ROOT%"
if not "%ROOT%"=="" goto :check_root

for %%D in (
    "D:\QGIS"
    "C:\Program Files\QGIS 3.44.14"
    "C:\Program Files\QGIS 3.44.0"
    "C:\Program Files\QGIS 3.40.0"
    "C:\Program Files\QGIS 3.34.0"
    "C:\Program Files\QGIS 3.28.0"
    "C:\OSGeo4W"
    "C:\OSGeo4W64"
) do (
    if "!ROOT!"=="" (
        if exist "%%~D\bin\python-qgis-ltr.bat" set "ROOT=%%~D"
    )
)

:check_root
if "%ROOT%"=="" (
    echo [ERROR] QGIS installation not found.
    echo         Set QGIS_ROOT to the folder containing bin\python-qgis-ltr.bat
    echo         Example:  set QGIS_ROOT=D:\QGIS
    exit /b 3
)

set "LAUNCHER=%ROOT%\bin\python-qgis-ltr.bat"
if not exist "%LAUNCHER%" set "LAUNCHER=%ROOT%\bin\python-qgis.bat"
if not exist "%LAUNCHER%" (
    echo [ERROR] Neither python-qgis-ltr.bat nor python-qgis.bat found under
    echo         "%ROOT%\bin"
    exit /b 3
)

REM Do not shift before passing %* - %* already contains %1, and
REM shifting would duplicate the script path.
call "%LAUNCHER%" %*
exit /b %ERRORLEVEL%
