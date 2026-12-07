# scripts/build-release.ps1 - one-command production build of Banyan.
# (ASCII only: PowerShell 5.1 misreads UTF-8-no-BOM, so no fancy dashes here.)
#
# Chain:
#   1. PyInstaller-bundle the Python sidecar (fresh, from current source)
#   2. Copy it to src-tauri/binaries/ under the target triple name
#   3. Source MSVC env (same trick as dev.ps1) and run `tauri build`
#
# Output: src-tauri/target/release/bundle/nsis/Banyan_<ver>_x64-setup.exe
# Run the setup exe once to get Start Menu + desktop shortcuts like any app.
#
# Usage (PowerShell):  .\scripts\build-release.ps1

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repoRoot

$py = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error "No .venv found. Run: pip install -r sidecar/requirements.txt"
}

# ---------- 1. Fresh sidecar binary ----------
Write-Host "`n[1/3] Building sidecar binary (PyInstaller, onefile)..." -ForegroundColor Cyan
Set-Location (Join-Path $repoRoot "sidecar")
& $py -m PyInstaller --onefile main.py --name cf-sidecar --noconfirm --log-level WARN --collect-data kernels --exclude-module pkg_resources
if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller failed (exit $LASTEXITCODE)" }

# ---------- 2. Place it where Tauri's externalBin expects it ----------
$triple = "x86_64-pc-windows-msvc"
$dest = Join-Path $repoRoot "src-tauri\binaries\cf-sidecar-$triple.exe"
Copy-Item -Force "dist\cf-sidecar.exe" $dest
$sizeMb = [math]::Round((Get-Item $dest).Length / 1MB)
Write-Host "[2/3] Sidecar staged: $dest ($sizeMb MB)" -ForegroundColor Cyan
Set-Location $repoRoot

# ---------- 3. MSVC env + tauri build ----------
$pfx86 = ${env:ProgramFiles(x86)}
if (-not $pfx86) { $pfx86 = "C:\Program Files (x86)" }
$vswhere = Join-Path $pfx86 "Microsoft Visual Studio\Installer\vswhere.exe"
if (Test-Path $vswhere) {
    $vsPath = & $vswhere -latest -products '*' `
        -requires Microsoft.VisualCpp.Tools.HostX64.TargetX64 `
        -property installationPath
    if ($vsPath) {
        $vcvars = Join-Path $vsPath "VC\Auxiliary\Build\vcvars64.bat"
        Write-Host "Sourcing MSVC env from $vcvars..." -ForegroundColor Cyan
        $envDump = & cmd.exe /c "`"$vcvars`" >nul && set"
        foreach ($line in $envDump) {
            if ($line -match "^([^=]+)=(.*)$") {
                Set-Item -Path "env:\$($matches[1])" -Value $matches[2]
            }
        }
    }
}
# Ensure rustup's cargo is on PATH regardless of what vcvars did.
$cargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
if (Test-Path $cargoBin) { $env:PATH = "$cargoBin;$env:PATH" }

Write-Host "`n[3/3] tauri build (NSIS bundle only)..." -ForegroundColor Cyan
npm run tauri -- build --bundles nsis
if ($LASTEXITCODE -ne 0) { Write-Error "tauri build failed (exit $LASTEXITCODE)" }

$bundleDir = Join-Path $repoRoot "src-tauri\target\release\bundle\nsis"
Write-Host "`nDone. Installer:" -ForegroundColor Green
Get-ChildItem $bundleDir -Filter *.exe | ForEach-Object { Write-Host "  $($_.FullName)" }
