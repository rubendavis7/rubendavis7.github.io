@echo off
title Funding chat
cd /d "%~dp0"
if exist .venv\ready.txt goto run
echo First-time setup. This takes a minute or two...
py -3.12 -m venv .venv
if errorlevel 1 goto nopython
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto nopackages
echo ok> .venv\ready.txt
:run
.venv\Scripts\python.exe app.py --open
if errorlevel 2 if not errorlevel 3 goto stopped
:again
echo The chat stopped. Starting it again in 5 seconds. Close this window to turn it off.
timeout /t 5 /nobreak >nul
.venv\Scripts\python.exe app.py
if errorlevel 2 if not errorlevel 3 goto stopped
goto again
:nopython
echo.
echo Python 3.12 was not found. Open PowerShell and run:  winget install Python.Python.3.12
echo Then double-click start.bat again.
pause
exit /b 1
:nopackages
echo.
echo The download failed. Check your internet, then double-click start.bat again.
pause
exit /b 1
:stopped
pause
