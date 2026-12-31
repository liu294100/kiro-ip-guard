param(
    [string]$Version = "",
    [string]$SourceExe = "",
    [switch]$InstallInnoSetup
)

# Builds release\KiroIPGuard-Windows-x64-Setup-v<version>.exe with Inno Setup 6.
# -InstallInnoSetup downloads and installs Inno Setup for the current user when it is missing.

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if ([string]::IsNullOrWhiteSpace($Version)) {
    $VersionSource = Get-Content (Join-Path $Root "ip_guard\__init__.py") -Raw
    $VersionMatch = [regex]::Match($VersionSource, '(?m)^__version__\s*=\s*"([^"]+)"')
    if (-not $VersionMatch.Success) {
        throw "Unable to read __version__ from ip_guard\__init__.py"
    }
    $Version = $VersionMatch.Groups[1].Value
}
if ($Version -notmatch '^[0-9A-Za-z][0-9A-Za-z._-]*$') {
    throw "Invalid release version: $Version"
}
$NumericMatch = [regex]::Match($Version, '^\d+(\.\d+){0,3}')
$NumericVersion = if ($NumericMatch.Success) { $NumericMatch.Value } else { "0.0.0" }

if ([string]::IsNullOrWhiteSpace($SourceExe)) {
    $SourceExe = Join-Path $Root "dist\KiroIPGuard.exe"
}
if (-not (Test-Path -LiteralPath $SourceExe)) {
    throw "Executable not found: $SourceExe. Run scripts\windows\build.cmd first."
}
$SourceExe = (Resolve-Path -LiteralPath $SourceExe).Path
$Release = Join-Path $Root "release"
New-Item -ItemType Directory -Force $Release | Out-Null

function Find-Iscc {
    $Candidates = @()
    if ($env:ISCC) { $Candidates += $env:ISCC }
    $OnPath = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($OnPath) { $Candidates += $OnPath.Source }
    $Candidates += @(
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    foreach ($Candidate in $Candidates) {
        if ($Candidate -and (Test-Path -LiteralPath $Candidate)) { return $Candidate }
    }
    return $null
}

$Iscc = Find-Iscc
if (-not $Iscc -and $InstallInnoSetup) {
    Write-Output "Inno Setup 6 not found; installing it for the current user..."
    $ProgressPreference = "SilentlyContinue"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $Installer = Join-Path $env:TEMP "innosetup-6.exe"
    $Url = if ($env:INNO_SETUP_URL) { $env:INNO_SETUP_URL } else { "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe" }
    Invoke-WebRequest -Uri $Url -OutFile $Installer -UseBasicParsing
    $Process = Start-Process -FilePath $Installer -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/SP-" -Wait -PassThru
    if ($Process.ExitCode -ne 0) { throw "Inno Setup installer exited with code $($Process.ExitCode)" }
    $Iscc = Find-Iscc
}
if (-not $Iscc) {
    throw "Inno Setup 6 (ISCC.exe) not found. Install it from https://jrsoftware.org/isdl.php, set ISCC, or rerun with -InstallInnoSetup."
}

$Script = Join-Path $Root "installer\KiroIPGuard.iss"
& $Iscc "/Qp" "/DAppVersion=$Version" "/DNumericVersion=$NumericVersion" "/DSourceExe=$SourceExe" "/DOutputDir=$Release" $Script
if ($LASTEXITCODE -ne 0) {
    throw "ISCC failed with exit code $LASTEXITCODE"
}
$Output = Join-Path $Release "KiroIPGuard-Windows-x64-Setup-v$Version.exe"
if (-not (Test-Path -LiteralPath $Output)) {
    throw "Installer was not created: $Output"
}
Write-Output "Created: $Output"
