param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

& $Python tools/make_icon.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$specDir = Join-Path $root "build/windows-spec"
New-Item -ItemType Directory -Path $specDir -Force | Out-Null
$version = (Get-Content (Join-Path $root "VERSION") -Raw).Trim()
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid app version: $version" }
$versionTuple = "($($version.Replace('.', ', ')), 0)"
$versionTemplate = Get-Content (Join-Path $root "tools/windows_version_info.txt") -Raw
$versionFile = Join-Path $specDir "version_info.txt"
$versionTemplate.Replace('@VERSION_TUPLE@', $versionTuple).Replace('@VERSION_STRING@', $version) |
    Set-Content -Path $versionFile -Encoding utf8

& $Python -m PyInstaller `
    --noconfirm --clean --onefile --windowed `
    --name NeonObservatory `
    --icon (Join-Path $root "assets/NeonObservatory.ico") `
    --version-file $versionFile `
    --collect-all customtkinter `
    --add-data "$(Join-Path $root 'design/directions/tokens_*.json');design/directions" `
    --add-data "$(Join-Path $root 'assets/ui/*.png');assets/ui" `
    --hidden-import openpyxl `
    --hidden-import xlrd `
    --specpath $specDir `
    (Join-Path $root "neon_observatory_macos.py")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exe = Join-Path $root "dist/NeonObservatory.exe"
if (-not (Test-Path $exe)) { throw "Expected executable not found: $exe" }
Write-Output "Built: $exe"
