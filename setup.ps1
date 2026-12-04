# Developer setup: creates .venv and installs everything needed to run MyFlow from source.
# Run from the repo folder:  powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) { py -3.12 -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Write-Host ""
Write-Host "Done. Run MyFlow with start.bat (background) or debug.bat (with live log)."
Write-Host "First run downloads the speech model (and GPU libraries on NVIDIA PCs)."
