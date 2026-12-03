<#
Local build pipeline for Windows: dependencies -> tests -> PyInstaller -> self-test of the .exe -> ZIP.

Run from the repository folder (or double-click build_exe.cmd):

    powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
    powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1 -SkipTests

Result: dist\SignalViewer\SignalViewer.exe and dist\SignalViewer-<version>-windows-x64.zip.
Stops at the first failing step, so a failing test never yields a new .exe.
The steps are those of .github/workflows/build.yml, with the tests in front.
#>
param(
    [switch]$SkipTests
)

# Not "Stop": Windows PowerShell 5.1 would treat uv's progress output on stderr as an error. Every native command is
# checked through its exit code in `Step` instead, and the cmdlets below pass -ErrorAction Stop themselves.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# uv and a portable git are not necessarily on the PATH.
foreach ($dir in @("$env:USERPROFILE\.local\bin", "$env:LOCALAPPDATA\MinGit\cmd")) {
    if ((Test-Path $dir) -and ($env:Path -notlike "*$dir*")) { $env:Path = "$dir;$env:Path" }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv was not found. Installation: https://docs.astral.sh/uv/getting-started/installation/"
}

function Step([string]$Name, [scriptblock]$Action) {
    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan
    $started = Get-Date
    & $Action
    if ($LASTEXITCODE -ne 0) { throw "Step '$Name' failed (exit code $LASTEXITCODE)." }
    Write-Host ("    ok ({0:N0} s)" -f ((Get-Date) - $started).TotalSeconds) -ForegroundColor Green
}

$Version = (Select-String -Path "pyproject.toml" -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$Exe = Join-Path $Root "dist\SignalViewer\SignalViewer.exe"
$Zip = Join-Path $Root "dist\SignalViewer-$Version-windows-x64.zip"
Write-Host "SignalViewer $Version" -ForegroundColor Cyan

# A running SignalViewer.exe from dist\ locks its files, and PyInstaller would fail after minutes of work.
$running = Get-Process -Name SignalViewer -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith((Join-Path $Root "dist"), [StringComparison]::OrdinalIgnoreCase) }
if ($running) {
    Write-Host ""
    Write-Host "SignalViewer is still running from the dist folder (process $($running.Id -join ', '))." -ForegroundColor Red
    Write-Host "Close the program and start the build again." -ForegroundColor Red
    exit 1
}

Step "Install dependencies (uv sync)" {
    # --frozen: build with the versions of uv.lock, as the GitHub workflow does.
    uv sync --frozen --group dev
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    Note: 'being used by another process' means that SignalViewer, a test or another build is" -ForegroundColor Yellow
        Write-Host "    still running from this folder. End it and start the build again." -ForegroundColor Yellow
    }
}

if ($SkipTests) {
    Write-Host ""
    Write-Host "==> Tests skipped (-SkipTests)" -ForegroundColor Yellow
} else {
    Step "Tests (pytest)" { uv run --no-sync pytest -q }
}

Step "Build the package (PyInstaller)" { uv run --no-sync pyinstaller packaging/signal_viewer.spec --noconfirm --clean }

Step "Self-test of the .exe" {
    # The .exe is a GUI application without a console, hence Start-Process -Wait for the exit code.
    $p = Start-Process -FilePath $Exe -ArgumentList "--self-test" -Wait -PassThru -ErrorAction Stop
    $global:LASTEXITCODE = $p.ExitCode
}

Step "Create the ZIP" {
    # Right after the self-test the virus scanner often still holds the fresh .exe open for a few seconds.
    $global:LASTEXITCODE = 1
    for ($attempt = 1; $attempt -le 6; $attempt++) {
        try {
            if (Test-Path $Zip) { Remove-Item $Zip -ErrorAction Stop }
            Compress-Archive -Path (Join-Path $Root "dist\SignalViewer") -DestinationPath $Zip -ErrorAction Stop
            $global:LASTEXITCODE = 0
            break
        } catch {
            Write-Host "    File still locked (attempt $attempt of 6), waiting 5 s ..." -ForegroundColor Yellow
            Start-Sleep -Seconds 5
        }
    }
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "  Program: $Exe"
Write-Host ("  ZIP:     $Zip ({0:N0} MB)" -f ((Get-Item $Zip).Length / 1MB))
