@echo off
setlocal
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PY=.venv-3dm\Scripts\python.exe"
if not exist "%PY%" (
  echo Preparing a local Python 3.11 environment...
  py -3.11 -m venv .venv-3dm
  if errorlevel 1 goto fail
)
"%PY%" -I -c "import make3d, ezdxf, cadquery; assert make3d.__version__ == '0.7.0'" >nul 2>&1
if errorlevel 1 (
  echo Installing CAD dependencies. First run requires Internet access.
  "%PY%" -m pip install ".[cad]"
  if errorlevel 1 goto fail
)
echo Open http://127.0.0.1:8768/ in your browser. Press Ctrl+C to stop.
"%PY%" -I -u -m make3d.cli studio --out runs\studio --port 8768
if errorlevel 1 goto fail
exit /b 0
:fail
echo Could not start 3D Maker. Check Python 3.11, packages, and port 8768.
pause
exit /b 1
