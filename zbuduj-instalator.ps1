# Buduje instalator Chicken AI: PyInstaller (dist\ChickenAI.exe) -> Inno Setup (installer_out\ChickenAI-Setup.exe).
# Wymaga: Python 3.10+ oraz Inno Setup 6 (https://jrsoftware.org/isdl.php).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install nie wyszedl" }

python -m PyInstaller --noconfirm ChickenAI.spec
if ($LASTEXITCODE -ne 0 -or -not (Test-Path "dist\ChickenAI.exe")) { throw "PyInstaller nie zbudowal dist\ChickenAI.exe" }

$iscc = @("$env:ProgramFiles(x86)\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Nie znaleziono Inno Setup 6 (ISCC.exe)." }
& $iscc installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup zglosil blad" }
Write-Host "Gotowe: installer_out\ChickenAI-Setup.exe" -ForegroundColor Green
