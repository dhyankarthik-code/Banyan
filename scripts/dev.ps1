# scripts/dev.ps1 — start Tauri dev with MSVC + Python venv on PATH.
#
# Why: rustc on Windows uses link.exe from MSVC. Without VS env vars set,
# Cargo picks up Git's link.exe (a Unix-style "link" tool) and fails to
# build native crates. This script runs vcvars64.bat from the latest VS
# install, then prepends our Python venv to PATH so the spawned sidecar
# uses the right interpreter.
#
# Usage (PowerShell):
#   .\scripts\dev.ps1
#
# Falls back gracefully if MSVC isn't found and prints a clear message.

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repoRoot

# 1. Find MSVC via vswhere. ${env:ProgramFiles(x86)} is the literal env
# var name; ${env:...} braces are required when the name contains
# parentheses (otherwise PowerShell parses (x86) as a sub-expression).
$pfx86 = ${env:ProgramFiles(x86)}
if (-not $pfx86) { $pfx86 = "C:\Program Files (x86)" }
$vswhere = Join-Path $pfx86 "Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) {
    Write-Error "vswhere.exe not found at $vswhere. Install Visual Studio or Build Tools 2022."
}

$vsPath = & $vswhere -latest -products '*' `
    -requires Microsoft.VisualCpp.Tools.HostX64.TargetX64 `
    -property installationPath
if (-not $vsPath) {
    Write-Error @"
Visual Studio C++ Build Tools not installed. Install with:
  winget install --id Microsoft.VisualStudio.2022.BuildTools -e ``
    --override "--passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
"@
}

# 2. Source vcvars64.bat by running it in cmd.exe and dumping env back
$vcvars = Join-Path $vsPath "VC\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvars)) { Write-Error "vcvars64.bat not found at $vcvars" }

Write-Host "Sourcing MSVC env from $vcvars..." -ForegroundColor Cyan
$envDump = & cmd.exe /c "`"$vcvars`" >nul && set"
foreach ($line in $envDump) {
    if ($line -match "^([^=]+)=(.*)$") {
        Set-Item -Path "env:\$($matches[1])" -Value $matches[2]
    }
}

# 3. Prepend Python venv to PATH so spawned sidecar uses our interpreter
$venvScripts = Join-Path $repoRoot ".venv\Scripts"
if (Test-Path $venvScripts) {
    $env:PATH = "$venvScripts;$env:PATH"
    Write-Host "Prepended venv to PATH: $venvScripts" -ForegroundColor Cyan
} else {
    Write-Warning "No .venv found at $venvScripts. Sidecar may fail to start."
}

# 3b. Ensure rustup's cargo bin is on PATH. The MSVC vcvars step above
# clears any non-MSVC entries it doesn't recognise, so $HOME\.cargo\bin
# can drop off. Re-add it explicitly.
$cargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
if (Test-Path (Join-Path $cargoBin "cargo.exe")) {
    $env:PATH = "$cargoBin;$env:PATH"
    Write-Host "Prepended cargo bin to PATH: $cargoBin" -ForegroundColor Cyan
} else {
    Write-Warning "cargo.exe not found at $cargoBin. Rust may not be installed."
}

# 3c. Kill stale processes from a prior crashed session. Without this,
# a leftover Vite listener on 1420 or sidecar listener on 8765 can make
# the next launch attach to a mismatched process tree.
function Stop-DevProcess {
    param(
        [int]$ProcessId,
        [string]$Reason
    )

    if ($ProcessId -eq $PID -or $ProcessId -le 0) { return }

    try {
        $proc = Get-Process -Id $ProcessId -ErrorAction Stop
        Write-Host "Killing stale $($proc.ProcessName) (PID $ProcessId): $Reason" -ForegroundColor Yellow
        Stop-Process -Id $ProcessId -Force
    } catch {
        # Process already exited.
    }
}

foreach ($port in 1420, 8765) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-DevProcess -ProcessId $_ -Reason "port $port listener" }
}

foreach ($name in 'cf-software', 'cf-sidecar') {
    Get-Process $name -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-DevProcess -ProcessId $_.Id -Reason "orphan $name" }
}

Get-CimInstance Win32_Process -Filter "name = 'node.exe'" |
    Where-Object { $_.CommandLine -like "*$repoRoot*" } |
    ForEach-Object { Stop-DevProcess -ProcessId $_.ProcessId -Reason "old Tauri/Vite node process" }

Get-CimInstance Win32_Process -Filter "name = 'cargo.exe'" |
    Where-Object { $_.CommandLine -like "*run --no-default-features --color always*" } |
    ForEach-Object { Stop-DevProcess -ProcessId $_.ProcessId -Reason "old Tauri cargo runner" }

# 4. Run tauri dev
Write-Host "Starting npm run tauri dev..." -ForegroundColor Green
& npm.cmd run tauri dev
