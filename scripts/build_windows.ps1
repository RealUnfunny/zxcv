<#
.SYNOPSIS
    Builds a standalone Windows executable for zxcv using PyInstaller.
.DESCRIPTION
    Run from anywhere in the repo. Outputs:
      - dist\zxcv-windows-x86_64.exe
      - dist\zxcv.exe
    Pass -Install to also install zxcv.exe into your User PATH via install_windows.ps1.
.EXAMPLE
    .\scripts\build_windows.ps1
.EXAMPLE
    .\scripts\build_windows.ps1 -Install
#>
[CmdletBinding()]
param(
    [switch]$Install
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$CmdlineDir = Join-Path $RepoRoot "cmdline"
$DistDir = Join-Path $RepoRoot "dist"

Write-Host "==> Building zxcv (Windows)"
Push-Location $CmdlineDir
try {
    uv run --with pyinstaller pyinstaller `
        --clean `
        --onefile `
        --name zxcv `
        --paths src `
        --collect-submodules zxcv `
        ..\packaging\pyinstaller_entry.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

New-Item -ItemType Directory -Path $DistDir -Force | Out-Null

$BuiltExe = Join-Path $CmdlineDir "dist\zxcv.exe"
$ReleaseExe = Join-Path $DistDir "zxcv-windows-x86_64.exe"
$PlainExe = Join-Path $DistDir "zxcv.exe"

Copy-Item -LiteralPath $BuiltExe -Destination $ReleaseExe -Force
Copy-Item -LiteralPath $BuiltExe -Destination $PlainExe -Force

Write-Host "==> Built: $ReleaseExe"
Write-Host "==> Built: $PlainExe"

if ($Install) {
    & (Join-Path $PSScriptRoot "install_windows.ps1") -BinaryPath $PlainExe
}
