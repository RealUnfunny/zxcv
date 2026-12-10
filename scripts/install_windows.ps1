<#
.SYNOPSIS
    Installs zxcv.exe on Windows and adds it to your User PATH so you can run `zxcv` from anywhere.
.DESCRIPTION
    Finds the built zxcv Windows binary (or uses -BinaryPath), copies it as zxcv.exe
    into %LOCALAPPDATA%\Programs\zxcv, and adds that directory to the User PATH.
.EXAMPLE
    .\scripts\install_windows.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\install_windows.ps1 -BinaryPath .\dist\zxcv-windows-x86_64.exe
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$BinaryPath,

    [Parameter(Mandatory = $false)]
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Programs\zxcv")
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot

if (-not $BinaryPath) {
    $Candidates = @(
        (Join-Path $RepoRoot "dist\zxcv.exe"),
        (Join-Path $RepoRoot "dist\zxcv-windows-x86_64.exe"),
        (Join-Path $RepoRoot "cmdline\dist\zxcv.exe")
    )
    foreach ($Candidate in $Candidates) {
        if (Test-Path -LiteralPath $Candidate -PathType Leaf) {
            $BinaryPath = $Candidate
            break
        }
    }
}

if (-not $BinaryPath -or -not (Test-Path -LiteralPath $BinaryPath -PathType Leaf)) {
    Write-Error (
        "Could not find a built zxcv Windows binary.`n" +
        "Build it first with .\scripts\build_windows.ps1 or pass -BinaryPath <path-to-exe>."
    )
    exit 1
}

$ResolvedBinary = (Resolve-Path -LiteralPath $BinaryPath).Path
$TargetExe = Join-Path $InstallDir "zxcv.exe"

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
Copy-Item -LiteralPath $ResolvedBinary -Destination $TargetExe -Force
Write-Host "Installed: $TargetExe (from $ResolvedBinary)"

# Normalize paths for comparison when updating User PATH
$NormalizedInstallDir = $InstallDir.TrimEnd('\', '/')
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) {
    $UserPath = ""
}

$PathEntries = $UserPath -split ';' | Where-Object { $_ -and $_.Trim() -ne "" }
$AlreadyInUserPath = $false
foreach ($Entry in $PathEntries) {
    if ($Entry.Trim().TrimEnd('\', '/') -ieq $NormalizedInstallDir) {
        $AlreadyInUserPath = $true
        break
    }
}

if (-not $AlreadyInUserPath) {
    $NewUserPath = if ($PathEntries.Count -gt 0) {
        ($PathEntries + $NormalizedInstallDir) -join ';'
    } else {
        $NormalizedInstallDir
    }
    [Environment]::SetEnvironmentVariable("Path", $NewUserPath, "User")
    Write-Host "Added '$NormalizedInstallDir' to your User PATH."
} else {
    Write-Host "'$NormalizedInstallDir' is already in your User PATH."
}

# Also update the current PowerShell session's PATH
$SessionEntries = ($env:Path -split ';') | Where-Object { $_ -and $_.Trim() -ne "" }
$AlreadyInSession = $false
foreach ($Entry in $SessionEntries) {
    if ($Entry.Trim().TrimEnd('\', '/') -ieq $NormalizedInstallDir) {
        $AlreadyInSession = $true
        break
    }
}
if (-not $AlreadyInSession) {
    $env:Path = "$env:Path;$NormalizedInstallDir"
}

# Check if another zxcv (e.g. from uv tool install) appears earlier in PATH
$ResolvedCmd = Get-Command zxcv -ErrorAction SilentlyContinue
if ($ResolvedCmd -and ($ResolvedCmd.Source -ne $TargetExe)) {
    Write-Warning (
        "Another 'zxcv' was found earlier in PATH: $($ResolvedCmd.Source)`n" +
        "Typing 'zxcv' will run that copy instead of '$TargetExe'.`n" +
        "If it came from 'uv tool install', you can remove it with: uv tool uninstall zxcv"
    )
}

Write-Host ""
Write-Host "Verifying installation:"
& $TargetExe --version

Write-Host ""
Write-Host "Done! Open a NEW terminal (PowerShell, Command Prompt, or Windows Terminal) and run:"
Write-Host "  zxcv --help"
