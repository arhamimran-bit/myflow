@echo off
rem Starts MyFlow from source in the background (tray icon, no console window).
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.py"
