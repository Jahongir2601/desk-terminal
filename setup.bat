@echo off
rem One-time setup on Windows.  Needs Python 3.12 and Git.
rem Written on Linux from the tested setup.sh; this file has not been run on Windows yet.
cd /d "%~dp0"

echo Creating the Python environment...
py -3.12 -m venv .venv 2>nul || python -m venv .venv
if not exist .venv\Scripts\python.exe echo Python 3.12 was not found. Install it from python.org, then run setup.bat again. & exit /b 1

rem Long timeouts and retries for slow connections.  A failed pip upgrade is not a problem.
.venv\Scripts\python.exe -m pip install --upgrade pip --timeout 120 --retries 10
echo.
echo Installing the packages (exact tested versions from constraints.txt). This is a large download...
.venv\Scripts\python.exe -m pip install --timeout 120 --retries 10 -r requirements.txt -c constraints.txt
if errorlevel 1 echo Installing the packages failed. See the messages above. Running setup.bat again continues where it stopped. & exit /b 1

if not exist vendor\Kronos\model\kronos.py git clone --depth 1 https://github.com/shiyu-coder/Kronos vendor\Kronos
if not exist vendor\Kronos\model\kronos.py echo Could not download Kronos. Is Git installed? The screen still runs, without the forecast.

if not exist .env copy .env.example .env >nul

echo.
echo Calling every feed once. OpenBB builds itself on this first run, about a minute...
.venv\Scripts\python.exe feedcheck.py
echo.
echo Setup done. Optional: put your FRED key in the .env file. Start the screen with run.bat
