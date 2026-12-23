# One-time setup on Windows (PowerShell).  Needs Python 3.12 and git.
# NOTE: written from the Linux setup that was tested; this Windows script itself has not been run.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path vendor\Kronos)) {
    New-Item -ItemType Directory -Force vendor | Out-Null
    git clone --depth 1 https://github.com/shiyu-coder/Kronos vendor\Kronos
}
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

Write-Host "`nSetup done.  Calling every feed once (OpenBB builds itself on this first run)..."
.\.venv\Scripts\python.exe feedcheck.py
Write-Host "`nNext: put your FRED key in .env (optional), then start the screen with .\run.ps1"
