@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv || goto :error
.venv\Scripts\python -m pip install -U -r requirements.txt || goto :error
.venv\Scripts\python bot.py
:error
pause
