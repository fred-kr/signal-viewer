<#
Lokale Build-Pipeline fuer Windows: Abhaengigkeiten -> Tests -> PyInstaller -> Selbsttest der .exe -> ZIP.

Aufruf aus dem Projektordner (oder per Doppelklick auf build_exe.cmd):

    powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
    powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1 -SkipTests

Ergebnis: dist\SignalViewer\SignalViewer.exe und dist\SignalViewer-<version>-windows-x64.zip.
Bricht beim ersten fehlgeschlagenen Schritt ab; ein roter Test verhindert also jede neue .exe.
Entspricht den Schritten von .github/workflows/build.yml, nur lokal.
#>
param(
    [switch]$SkipTests
)

# Not "Stop": Windows PowerShell 5.1 would treat uv's progress output on stderr as an error. Every native command is
# checked through its exit code in `Step` instead, and the cmdlets below pass -ErrorAction Stop themselves.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# uv und das portable git liegen nicht zwingend im PATH.
foreach ($dir in @("$env:USERPROFILE\.local\bin", "$env:LOCALAPPDATA\MinGit\cmd")) {
    if ((Test-Path $dir) -and ($env:Path -notlike "*$dir*")) { $env:Path = "$dir;$env:Path" }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv wurde nicht gefunden. Installation: https://docs.astral.sh/uv/getting-started/installation/"
}

function Step([string]$Name, [scriptblock]$Action) {
    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan
    $started = Get-Date
    & $Action
    if ($LASTEXITCODE -ne 0) { throw "Schritt '$Name' fehlgeschlagen (Exit-Code $LASTEXITCODE)." }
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
    Write-Host "SignalViewer laeuft noch aus dem dist-Ordner (Prozess $($running.Id -join ', '))." -ForegroundColor Red
    Write-Host "Bitte das Programm schliessen und den Build neu starten." -ForegroundColor Red
    exit 1
}

Step "Abhaengigkeiten installieren (uv sync)" {
    uv sync --group dev
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    Hinweis: 'wird von einem anderen Prozess verwendet' heisst, dass noch SignalViewer, ein Test oder" -ForegroundColor Yellow
        Write-Host "    ein anderer Build aus diesem Ordner laeuft. Diesen beenden und den Build neu starten." -ForegroundColor Yellow
    }
}

if ($SkipTests) {
    Write-Host ""
    Write-Host "==> Tests uebersprungen (-SkipTests)" -ForegroundColor Yellow
} else {
    Step "Tests (pytest)" { uv run --no-sync pytest -q }
}

Step "Paket bauen (PyInstaller)" { uv run --no-sync pyinstaller packaging/signal_viewer.spec --noconfirm --clean }

Step "Selbsttest der .exe" {
    # Die .exe ist eine GUI-Anwendung ohne Konsole, daher Start-Process -Wait fuer den Exit-Code.
    $p = Start-Process -FilePath $Exe -ArgumentList "--self-test" -Wait -PassThru -ErrorAction Stop
    $global:LASTEXITCODE = $p.ExitCode
}

Step "ZIP erstellen" {
    # Right after the self-test the virus scanner often still holds the fresh .exe open for a few seconds.
    $global:LASTEXITCODE = 1
    for ($attempt = 1; $attempt -le 6; $attempt++) {
        try {
            if (Test-Path $Zip) { Remove-Item $Zip -ErrorAction Stop }
            Compress-Archive -Path (Join-Path $Root "dist\SignalViewer") -DestinationPath $Zip -ErrorAction Stop
            $global:LASTEXITCODE = 0
            break
        } catch {
            Write-Host "    Datei noch gesperrt (Versuch $attempt von 6), warte 5 s ..." -ForegroundColor Yellow
            Start-Sleep -Seconds 5
        }
    }
}

Write-Host ""
Write-Host "Fertig." -ForegroundColor Green
Write-Host "  Programm: $Exe"
Write-Host ("  ZIP:      $Zip ({0:N0} MB)" -f ((Get-Item $Zip).Length / 1MB))
