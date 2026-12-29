param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
)

$ErrorActionPreference = 'Stop'
$researchRoot = Join-Path $ProjectRoot 'integrations\open_deep_research'
if (-not (Test-Path (Join-Path $researchRoot '.venv\Scripts\langgraph.exe'))) {
    & (Join-Path $PSScriptRoot 'setup-open-deep-research.ps1') -ProjectRoot $ProjectRoot
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    python -m pip install --user uv
    $env:Path = "$env:APPDATA\Python\Python314\Scripts;$env:Path"
}

Push-Location $researchRoot
try {
    uv run --project $researchRoot langgraph dev --allow-blocking
}
finally {
    Pop-Location
}
