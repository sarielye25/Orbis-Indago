param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
)

$ErrorActionPreference = 'Stop'
$researchRoot = Join-Path $ProjectRoot 'integrations\open_deep_research'
if (-not (Test-Path (Join-Path $researchRoot 'pyproject.toml'))) {
    New-Item -ItemType Directory -Path (Split-Path $researchRoot) -Force | Out-Null
    git clone --depth 1 https://github.com/langchain-ai/open_deep_research.git $researchRoot
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    python -m pip install --user uv
    $env:Path = "$env:APPDATA\Python\Python314\Scripts;$env:Path"
}

$pythonVersion = if (Get-Command py -ErrorAction SilentlyContinue) { & py -3.12 -c "import sys; print(sys.executable)" 2>$null }
if ($LASTEXITCODE -eq 0 -and $pythonVersion) {
    uv sync --project $researchRoot --python 3.12
} else {
    uv sync --project $researchRoot
}
if ($LASTEXITCODE -ne 0) {
    throw "Open Deep Research dependency installation failed."
}
if (-not (Test-Path (Join-Path $researchRoot '.env'))) {
    Copy-Item (Join-Path $researchRoot '.env.example') (Join-Path $researchRoot '.env')
    Write-Host "Created $researchRoot\.env. Add the model and search credentials before starting the service."
}

Write-Host "Open Deep Research is ready at $researchRoot"
