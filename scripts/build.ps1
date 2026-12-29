# Build the desktop application without downloading models or touching user data.
param([switch]$IncludeModels)
$ErrorActionPreference="Stop"
$root=Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $env:PYTHONUTF8=1
    $py=Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath "$root\runtime\llama-server.exe") -or
        -not (Test-Path -LiteralPath "$root\runtime\vulkan\ggml-vulkan.dll")) {
        & "$PSScriptRoot\setup_engine.ps1"
    }
    if (-not (Test-Path -LiteralPath $py)) {
        & py.exe -3.13 -m venv .venv
        if ($LASTEXITCODE) { throw "Python 3.13 is required to build." }
    }
    & $py -m pip install -r requirements.lock
    if ($LASTEXITCODE) { throw "Python dependency installation failed." }
    & npm.cmd --prefix ui ci --no-fund --no-audit
    if ($LASTEXITCODE) { throw "UI dependency installation failed." }
    & npm.cmd --prefix ui run build
    if ($LASTEXITCODE) { throw "UI build failed." }
    Copy-Item -LiteralPath "$root\docs\A-Star\AgentHarness.ico" -Destination "$root\scripts\agent.ico" -Force
    & $py -m PyInstaller --noconfirm --distpath build/stage AgentHarness.spec
    if ($LASTEXITCODE) { throw "Application build failed." }
    & $py scripts/package.py $(if ($IncludeModels) {"--include-models"} else {"--no-models"})
    if ($LASTEXITCODE) { throw "Packaging failed." }
}
finally { Pop-Location }
