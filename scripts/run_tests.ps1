$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

Write-Host "== pytest =="
python -m pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== ruff =="
python -m ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== compileall =="
python -m compileall -q app alembic tests tools
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== alembic current =="
python -m alembic current
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "All checks passed."
exit 0
