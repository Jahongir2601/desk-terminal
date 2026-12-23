@echo off
rem Start the screen in your browser at http://localhost:8000
rem Written on Linux from the tested run.sh; this file has not been run on Windows yet.
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat echo Run setup.bat first. & exit /b 1
call .venv\Scripts\activate.bat
echo Open http://localhost:8000 in your browser. Press Ctrl+C in this window to stop.
textual serve --port 8000 "python app.py"
