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

& $Python -m PyInstaller `
    --noconfirm --clean --onefile --windowed `
    --name NeonObservatory `
    --icon (Join-Path $root "assets/NeonObservatory.ico") `
    --collect-all customtkinter `
    --hidden-import openpyxl `
    --hidden-import xlrd `
    --specpath $specDir `
    (Join-Path $root "neon_observatory_macos.py")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exe = Join-Path $root "dist/NeonObservatory.exe"
if (-not (Test-Path $exe)) { throw "Expected executable not found: $exe" }
Write-Output "Built: $exe"
