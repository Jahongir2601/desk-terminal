# Start the screen in your browser at http://localhost:8000  (Windows, PowerShell)
Set-Location $PSScriptRoot
. .\.venv\Scripts\Activate.ps1
textual serve --port 8000 "python app.py"
