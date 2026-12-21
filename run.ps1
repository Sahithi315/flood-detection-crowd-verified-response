param(
    [Parameter(Position=0)]
    [string]$Task = "help"
)

$VenvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$VenvPip = Join-Path $PSScriptRoot ".venv\Scripts\pip.exe"

switch ($Task) {
    "install" {
        if (-not (Test-Path ".venv")) { python -m venv .venv }
        & $VenvPip install --upgrade pip
        & $VenvPip install -r requirements.txt
        if (Test-Path "frontend/package.json") {
            Push-Location frontend
            npm install
            Pop-Location
        }
    }
    "data"        { & $VenvPython -m gis.download_data }
    "flood"       { & $VenvPython -m gis.flood_detection }
    "overlay"     { & $VenvPython -m gis.overlay_exposure }
    "seed"        { & $VenvPython -m backend.seed_synthetic }
    "eval"        { & $VenvPython -m notebooks.evaluate_prioritization }
    "validate"    { & $VenvPython -m gis.validate }
    "test"        { & $VenvPython -m pytest -v }
    "run-backend" { & $VenvPython -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload }
    "run-frontend"{ Push-Location frontend; npm run dev; Pop-Location }
    "run" {
        Write-Host "Starting Backend (port 8000) and Frontend (port 5173)..."
        Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$PSScriptRoot'; & '$VenvPython' -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload"
        Push-Location frontend
        npm run dev
        Pop-Location
    }
    default {
        Write-Host "Usage: .\run.ps1 <task>"
        Write-Host "Tasks: install, data, flood, overlay, seed, eval, validate, test, run-backend, run-frontend, run"
    }
}
