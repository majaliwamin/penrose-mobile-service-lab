#requires -Version 5.1
<#
.SYNOPSIS
    Build, package and sign the Penrose remote capture agent with the Android SDK.

.DESCRIPTION
    Penrose does not depend on Gradle for the Phase 24 agent. This script uses
    the installed SDK build tools (aapt2, d8, zipalign, apksigner) and the JDK
    to produce android/penrose-agent/build/penrose-agent.apk.

    The APK is signed with a local debug keystore generated on first build. That
    key is for laboratory sideloading only; production deployments must supply
    their own signing configuration.
#>
[CmdletBinding()]
param(
    [string]$SdkRoot = $env:ANDROID_HOME,
    [string]$Output = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$agent = Join-Path $root "android\penrose-agent"
$build = Join-Path $agent "build"

if (-not $SdkRoot) {
    $SdkRoot = $env:ANDROID_SDK_ROOT
}
if (-not $SdkRoot -or -not (Test-Path $SdkRoot)) {
    throw "ANDROID_HOME/ANDROID_SDK_ROOT is not set to a valid Android SDK."
}

function Resolve-Latest([string]$pattern) {
    $items = Get-ChildItem -Path $pattern -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    if (-not $items) { return $null }
    return $items[0].FullName
}

$buildTools = Resolve-Latest (Join-Path $SdkRoot "build-tools\*")
if (-not $buildTools) {
    throw "No Android build-tools were found under $SdkRoot."
}

$platform = $null
foreach ($candidate in @("android-34", "android-36", "android-35", "android-33")) {
    $path = Join-Path $SdkRoot "platforms\$candidate\android.jar"
    if (Test-Path $path) { $platform = $path; break }
}
if (-not $platform) {
    $latestPlatform = Resolve-Latest (Join-Path $SdkRoot "platforms\android-*")
    if ($latestPlatform) {
        $platform = Join-Path $latestPlatform "android.jar"
    }
}
if (-not $platform -or -not (Test-Path $platform)) {
    throw "android.jar was not found under $SdkRoot\platforms."
}

$aapt2 = Join-Path $buildTools "aapt2.exe"
$d8 = Join-Path $buildTools "d8.bat"
$zipalign = Join-Path $buildTools "zipalign.exe"
$apksigner = Join-Path $buildTools "apksigner.bat"
foreach ($tool in @($aapt2, $d8, $zipalign, $apksigner)) {
    if (-not (Test-Path $tool)) { throw "Required build tool is missing: $tool" }
}

$javac = "javac"
if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin\javac.exe"))) {
    $javac = Join-Path $env:JAVA_HOME "bin\javac.exe"
}
$keytool = Join-Path (Split-Path -Parent $javac) "keytool.exe"
if (-not (Test-Path $keytool)) { $keytool = "keytool" }

if (-not $Output) {
    $Output = Join-Path $build "penrose-agent.apk"
}

$classes = Join-Path $build "classes"
$dex = Join-Path $build "dex"
$unsigned = Join-Path $build "penrose-agent-unsigned.apk"
$aligned = Join-Path $build "penrose-agent-aligned.apk"
$keystore = Join-Path $build "penrose-debug.keystore"

Remove-Item -Recurse -Force $classes, $dex, $unsigned, $aligned -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $classes, $dex, $build | Out-Null

$sources = Get-ChildItem -Path (Join-Path $agent "src") -Recurse -Filter *.java |
    ForEach-Object { $_.FullName }
if (-not $sources) { throw "No Java sources were found for the agent." }

Write-Host "Compiling $($sources.Count) Java sources against $platform"
& $javac -encoding UTF-8 --release 8 -classpath $platform `
    -d $classes $sources
if ($LASTEXITCODE -ne 0) { throw "javac failed with exit code $LASTEXITCODE" }

Write-Host "Dexing classes for API 29"
$classFiles = Get-ChildItem -Path $classes -Recurse -Filter *.class |
    ForEach-Object { $_.FullName }
& $d8 --min-api 29 --lib $platform --output $dex $classFiles
if ($LASTEXITCODE -ne 0) { throw "d8 failed with exit code $LASTEXITCODE" }

$dexFile = Join-Path $dex "classes.dex"
if (-not (Test-Path $dexFile)) { throw "d8 did not produce classes.dex" }

Write-Host "Linking resources and manifest"
& $aapt2 link -o $unsigned `
    -I $platform `
    --manifest (Join-Path $agent "AndroidManifest.xml") `
    --min-sdk-version 29 `
    --target-sdk-version 34 `
    --version-code 1 `
    --version-name "1.0"
if ($LASTEXITCODE -ne 0) { throw "aapt2 link failed with exit code $LASTEXITCODE" }

Write-Host "Adding classes.dex to the APK"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::Open($unsigned, "Update")
try {
    $entry = $archive.GetEntry("classes.dex")
    if ($entry) { $entry.Delete() }
    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
        $archive, $dexFile, "classes.dex",
        [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
} finally {
    $archive.Dispose()
}

Write-Host "Aligning"
& $zipalign -f -p 4 $unsigned $aligned
if ($LASTEXITCODE -ne 0) { throw "zipalign failed with exit code $LASTEXITCODE" }

if (-not (Test-Path $keystore)) {
    Write-Host "Creating local laboratory keystore"
    & $keytool -genkeypair -v `
        -keystore $keystore -storepass android -keypass android `
        -alias penrose -keyalg RSA -keysize 2048 -validity 10000 `
        -dname "CN=Penrose Remote Agent, OU=Mobile Service Lab, O=Penrose, C=IN"
    if ($LASTEXITCODE -ne 0) { throw "keytool failed with exit code $LASTEXITCODE" }
}

Write-Host "Signing $Output"
& $apksigner sign --ks $keystore --ks-pass pass:android --key-pass pass:android `
    --out $Output $aligned
if ($LASTEXITCODE -ne 0) { throw "apksigner failed with exit code $LASTEXITCODE" }

& $apksigner verify --print-certs $Output
if ($LASTEXITCODE -ne 0) { throw "APK signature verification failed" }

$file = Get-Item $Output
Write-Host ("Built {0} ({1:N0} bytes, sha256 {2})" -f `
    $file.FullName, $file.Length, `
    (Get-FileHash -Algorithm SHA256 $file.FullName).Hash.ToLowerInvariant())
