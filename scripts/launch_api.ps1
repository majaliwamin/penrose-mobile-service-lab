param(
    [string]$HostAddress = "0.0.0.0",
    [int]$Port = 8765,
    [string]$DbPath = "",
    [string]$DataDir = "",
    [switch]$RequireLogin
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

# Open-source development default: ready to use without email/local sign-in,
# with the Phase 24 remote-workstation QR + Hardware Intelligence flow
# available as a scoped development technician. Pass -RequireLogin to disable
# the development QR access and require normal sign-in.
if ($RequireLogin) {
    $env:PENROSE_DEPLOYMENT_MODE = "production"
    $env:PENROSE_QR_DEV_ACCESS = "0"
    Write-Host "Authentication mode: sign-in required"
} else {
    $env:PENROSE_DEPLOYMENT_MODE = "development"
    $env:PENROSE_QR_DEV_ACCESS = "1"
    Write-Host "Authentication mode: DEVELOPMENT QR ACCESS (remote-workstation QR and Hardware Intelligence only; admin APIs still require sign-in)"
}
$env:PENROSE_PHASE24_REMOTE_WORKSTATION = "1"

$python = Get-Command python -ErrorAction Stop
Write-Host "Penrose Mobile Service Lab API"
Write-Host "Project: $projectRoot"
Write-Host "Python: $($python.Source)"

$arguments = @("-m", "app.api.server", "--host", $HostAddress, "--port", "$Port")
if ($DbPath -ne "") {
    $arguments += @("--db-path", $DbPath)
}

$lanIp = ""
try {
    $lanIp = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -ne "127.0.0.1" -and $_.PrefixOrigin -ne "WellKnown" } |
        Select-Object -First 1).IPAddress
} catch {
    $lanIp = ""
}

Write-Host "Local: http://127.0.0.1:$Port/ui"
if ($lanIp) {
    Write-Host "LAN:   http://$lanIp`:$Port/remote-workstation"
} else {
    Write-Host "LAN:   use this machine's IP with port $Port for /remote-workstation"
}

& $python.Source @arguments
exit $LASTEXITCODE
