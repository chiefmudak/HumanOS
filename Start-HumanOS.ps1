param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    New-Item -ItemType Directory -Force .qa | Out-Null
    & $Python -B -c "from app import Application; from storage import Store; Application(('127.0.0.1',8000), Store(path='.qa/security-local.db')).serve_forever()"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally { Pop-Location }
