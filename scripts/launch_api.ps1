param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$DbPath = "",
    [string]$DataDir = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

# Parallel checkouts otherwise share %LOCALAPPDATA%\Penrose\MobileServiceLab,
# which makes one process hold the other's log file and database.
if ($DataDir -ne "") {
    $resolved = [System.IO.Path]::GetFullPath($DataDir)
    New-Item -ItemType Directory -Force -Path $resolved | Out-Null
    $env:PENROSE_DATA_DIR = $resolved
    Write-Host "Data directory: $resolved"
}

$python = Get-Command python -ErrorAction Stop
Write-Host "Penrose Mobile Service Lab API (loopback only)"
Write-Host "Project: $projectRoot"
Write-Host "Python: $($python.Source)"

$arguments = @("-m", "app.api.server", "--host", $HostAddress, "--port", "$Port")
if ($DbPath -ne "") {
    $arguments += @("--db-path", $DbPath)
}

& $python.Source @arguments
exit $LASTEXITCODE
