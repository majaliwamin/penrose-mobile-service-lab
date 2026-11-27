param(
    [switch]$SkipTests,
    [switch]$SkipWheel,
    [switch]$Sign
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

function Assert-ExitCode {
    param([string]$Label)
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

Write-Host "== compileall =="
python -m compileall -q app alembic tests tools
Assert-ExitCode "compileall"

Write-Host "== ruff =="
python -m ruff check .
Assert-ExitCode "ruff"

if (-not $SkipTests) {
    Write-Host "== pytest =="
    python -m pytest -q
    Assert-ExitCode "pytest"
} else {
    Write-Host "== pytest = SKIPPED (-SkipTests) =="
}

$buildData = Join-Path $env:TEMP ("penrose-build-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $buildData -Force | Out-Null
$oldData = $env:PENROSE_DATA_DIR
$env:PENROSE_DATA_DIR = $buildData
try {
    Write-Host "== alembic upgrade head (isolated data dir) =="
    python -m alembic upgrade head
    Assert-ExitCode "alembic upgrade head"

    Write-Host "== alembic current (isolated data dir) =="
    python -m alembic current
    Assert-ExitCode "alembic current"
} finally {
    if ($null -eq $oldData) {
        Remove-Item Env:PENROSE_DATA_DIR -ErrorAction SilentlyContinue
    } else {
        $env:PENROSE_DATA_DIR = $oldData
    }
}

if (-not $SkipWheel) {
    Write-Host "== wheel build =="
    python -m pip wheel . --no-deps --wheel-dir dist
    Assert-ExitCode "wheel build"
} else {
    Write-Host "== wheel build = SKIPPED (-SkipWheel) =="
}

Write-Host "== artifact checklist =="
if ($Sign) {
    python tools/build_release_artifacts.py --dist-dir dist --sign
} else {
    python tools/build_release_artifacts.py --dist-dir dist
}
Assert-ExitCode "artifact checklist"

Write-Host "Build completed without committing or pushing."
