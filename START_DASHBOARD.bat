@echo off
title Fraud Detection Dashboard
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% --version >nul 2>nul || (echo Python is not installed. Get Python 3.11 or newer from python.org and tick "Add python.exe to PATH". & pause & exit /b 1)
if not exist .venv (echo Creating virtual environment... & %PY% -m venv .venv)
if not exist .venv\Scripts\python.exe (echo Could not create the virtual environment. & pause & exit /b 1)
echo Installing requirements Progress is shown below. Do NOT press Ctrl+C.
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt || (echo Installation failed. Check your internet connection. & pause & exit /b 1)
.venv\Scripts\python.exe init_db.py || (echo Database setup failed. & pause & exit /b 1)
echo Starting dashboard. Keep this window open.
.venv\Scripts\python.exe -m streamlit run app.py --server.address localhost --browser.gatherUsageStats false
pause
