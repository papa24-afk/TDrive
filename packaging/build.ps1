# Builds dist\TDrive (the app) and dist\TDrive-Setup.exe (the installer).
# Usage: powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Python path\to\python.exe]
param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$vendor = Join-Path $PSScriptRoot "vendor"
New-Item -ItemType Directory -Force $vendor | Out-Null
Set-Location $root

$WinFspUrl = "https://github.com/winfsp/winfsp/releases/download/v2.2/winfsp-2.2.26323.msi"
$WinFspSha256 = "36ce01f9eedbbe6842b7fb4bedc79d7d4f71983e8aceb6877b46a07b331c7e19"
$CloudflaredUrl = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"

Write-Host "Installing Python dependencies"
& $Python -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw "pip failed" }

$msi = Join-Path $vendor "winfsp.msi"
if (-not (Test-Path $msi)) {
    Write-Host "Downloading WinFsp"
    curl.exe -sSL -o $msi $WinFspUrl
}
if ((Get-FileHash $msi -Algorithm SHA256).Hash.ToLower() -ne $WinFspSha256) {
    Remove-Item $msi
    throw "WinFsp installer checksum mismatch"
}

$cf = Join-Path $vendor "cloudflared.exe"
if (-not (Test-Path $cf)) {
    $installed = "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe"
    if (Test-Path $installed) { Copy-Item $installed $cf }
    else { Write-Host "Downloading cloudflared"; curl.exe -sSL -o $cf $CloudflaredUrl }
}
$sig = Get-AuthenticodeSignature $cf
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Cloudflare") {
    Remove-Item $cf
    throw "cloudflared.exe is not signed by Cloudflare"
}

Write-Host "Rendering icon"
& $Python packaging\make_icon.py
if ($LASTEXITCODE) { throw "icon failed" }

Write-Host "Building the app with PyInstaller"
& $Python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\tdrive.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 is not installed (winget install JRSoftware.InnoSetup)" }
Write-Host "Building the installer"
& $iscc /Qp packaging\installer.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "Done: dist\TDrive-Setup.exe"
