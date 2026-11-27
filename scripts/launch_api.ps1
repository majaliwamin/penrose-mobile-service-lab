param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$DbPath = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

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
