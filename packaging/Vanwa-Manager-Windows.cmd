@echo off
setlocal
set "ROOT=%~dp0"
set "PY=%ROOT%Runtime\Windows\python.exe"
if not exist "%PY%" (
  echo Runtime Python Vanwa absent.
  if "%~1"=="" pause
  exit /b 1
)
"%PY%" -B "%ROOT%Manager\portable_launcher.py" %*
if errorlevel 1 (
  echo Echec du demarrage de Vanwa Manager.
  if "%~1"=="" pause
  exit /b 1
)
