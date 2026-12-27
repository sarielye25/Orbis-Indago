param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
)

$ErrorActionPreference = 'Stop'
$researchRoot = Join-Path $ProjectRoot 'integrations\open_deep_research'
if (-not (Test-Path (Join-Path $researchRoot '.venv\Scripts\langgraph.exe'))) {
    & (Join-Path $PSScriptRoot 'setup-open-deep-research.ps1') -ProjectRoot $ProjectRoot
}

Push-Location $researchRoot
try {
    & (Join-Path $researchRoot '.venv\Scripts\langgraph.exe') dev --allow-blocking
}
finally {
    Pop-Location
}
