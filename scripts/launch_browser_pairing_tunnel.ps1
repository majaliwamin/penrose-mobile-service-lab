param(
    [int]$ApiPort = 8765,
    [int]$GatewayPort = 8766
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

$python = Get-Command python -ErrorAction Stop
$cloudflared = Get-Command cloudflared -ErrorAction SilentlyContinue
if (-not $cloudflared) {
    throw "cloudflared is not installed or not on PATH. Install Cloudflare Tunnel from the official Cloudflare documentation, then start this launcher again."
}

$logRoot = Join-Path $env:TEMP ("penrose-browser-tunnel-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $logRoot | Out-Null
$gatewayOut = Join-Path $logRoot "gateway.out.log"
$gatewayErr = Join-Path $logRoot "gateway.err.log"
$tunnelOut = Join-Path $logRoot "tunnel.out.log"
$tunnelErr = Join-Path $logRoot "tunnel.err.log"

$gatewayProcess = $null
$tunnelProcess = $null
$oldWorkstationUrl = $env:PENROSE_WORKSTATION_URL
$oldFeatureFlag = $env:PENROSE_PHASE24_REMOTE_WORKSTATION
$oldApiEnv = $env:PENROSE_ENV
$oldQrDevAccess = $env:PENROSE_QR_DEV_ACCESS
$oldGatewayPort = $env:PENROSE_BROWSER_GATEWAY_PORT
$oldGatewayUpstreamPort = $env:PENROSE_BROWSER_GATEWAY_UPSTREAM_PORT

try {
    $env:PENROSE_BROWSER_GATEWAY_PORT = "$GatewayPort"
    $env:PENROSE_BROWSER_GATEWAY_UPSTREAM_PORT = "$ApiPort"
    $gatewayProcess = Start-Process -FilePath $python.Source -ArgumentList @("-m", "scripts.browser_pairing_gateway") -WorkingDirectory $projectRoot -PassThru -WindowStyle Hidden -RedirectStandardOutput $gatewayOut -RedirectStandardError $gatewayErr

    $gatewayReady = $false
    for ($i = 0; $i -lt 30; $i++) {
        if ($gatewayProcess.HasExited) {
            throw "The restricted browser gateway exited during startup. $((Get-Content $gatewayErr -Raw -ErrorAction SilentlyContinue))"
        }
        $gatewayLog = Get-Content $gatewayOut -Raw -ErrorAction SilentlyContinue
        if ($gatewayLog -match "listening on") { $gatewayReady = $true; break }
        Start-Sleep -Milliseconds 250
    }
    if (-not $gatewayReady) { throw "The restricted browser gateway did not become ready." }

    $tunnelProcess = Start-Process -FilePath $cloudflared.Source -ArgumentList @("tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:$GatewayPort") -WorkingDirectory $projectRoot -PassThru -WindowStyle Hidden -RedirectStandardOutput $tunnelOut -RedirectStandardError $tunnelErr

    $publicUrl = $null
    for ($i = 0; $i -lt 120; $i++) {
        if ($tunnelProcess.HasExited) {
            throw "Cloudflare Tunnel exited before creating a URL. $((Get-Content $tunnelErr -Raw -ErrorAction SilentlyContinue))"
        }
        $logs = (Get-Content $tunnelOut -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content $tunnelErr -Raw -ErrorAction SilentlyContinue)
        if ($logs -match "https://[a-z0-9-]+\.trycloudflare\.com") {
            $publicUrl = $Matches[0]
            break
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $publicUrl) { throw "Cloudflare Tunnel did not publish a trycloudflare.com HTTPS URL within 60 seconds." }

    $env:PENROSE_WORKSTATION_URL = $publicUrl
    $env:PENROSE_PHASE24_REMOTE_WORKSTATION = "1"
    Write-Host ""
    Write-Host "Restricted HTTPS QR and Find My Phone tunnel ready: $publicUrl"
    Write-Host "Only browser pairing, one-time Agent QR redemption and Find My Phone agent routes are exposed."
    Write-Host "The Penrose API will start locally on 127.0.0.1:$ApiPort."
    Write-Host "Open http://127.0.0.1:$ApiPort/remote-workstation on this PC."
    Write-Host "For Find My Phone, use the same HTTPS URL in the installed Penrose Android agent."
    Write-Host "Keep this window open while pairing. Press Ctrl+C to stop the API and tunnel."
    Write-Host ""

    & (Join-Path $PSScriptRoot "launch_api.ps1") -HostAddress "127.0.0.1" -Port $ApiPort
}
finally {
    if ($tunnelProcess -and -not $tunnelProcess.HasExited) {
        Stop-Process -Id $tunnelProcess.Id -Force -ErrorAction SilentlyContinue
    }
    if ($gatewayProcess -and -not $gatewayProcess.HasExited) {
        Stop-Process -Id $gatewayProcess.Id -Force -ErrorAction SilentlyContinue
    }
    if ($null -eq $oldWorkstationUrl) { Remove-Item Env:PENROSE_WORKSTATION_URL -ErrorAction SilentlyContinue } else { $env:PENROSE_WORKSTATION_URL = $oldWorkstationUrl }
    if ($null -eq $oldFeatureFlag) { Remove-Item Env:PENROSE_PHASE24_REMOTE_WORKSTATION -ErrorAction SilentlyContinue } else { $env:PENROSE_PHASE24_REMOTE_WORKSTATION = $oldFeatureFlag }
    if ($null -eq $oldGatewayPort) { Remove-Item Env:PENROSE_BROWSER_GATEWAY_PORT -ErrorAction SilentlyContinue } else { $env:PENROSE_BROWSER_GATEWAY_PORT = $oldGatewayPort }
    if ($null -eq $oldGatewayUpstreamPort) { Remove-Item Env:PENROSE_BROWSER_GATEWAY_UPSTREAM_PORT -ErrorAction SilentlyContinue } else { $env:PENROSE_BROWSER_GATEWAY_UPSTREAM_PORT = $oldGatewayUpstreamPort }
    if ($null -eq $oldApiEnv) { Remove-Item Env:PENROSE_ENV -ErrorAction SilentlyContinue } else { $env:PENROSE_ENV = $oldApiEnv }
    if ($null -eq $oldQrDevAccess) { Remove-Item Env:PENROSE_QR_DEV_ACCESS -ErrorAction SilentlyContinue } else { $env:PENROSE_QR_DEV_ACCESS = $oldQrDevAccess }
    Remove-Item $logRoot -Recurse -Force -ErrorAction SilentlyContinue
}
