# EPCare Windows 一键重建环境（RTX 5070 / Python 3.8 + 3.12）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\bootstrap_windows.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\bootstrap_windows.ps1 -SkipLocateAnything
param([switch]$SkipLocateAnything)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv not found. Install: https://docs.astral.sh/uv/getting-started/installation/"
}

Write-Host "==> Python 3.8 / 3.12"
uv python install 3.8 3.12

Write-Host "==> ep38 (robot control)"
if (-not (Test-Path "ep38\Scripts\python.exe")) { uv venv --python 3.8 ep38 }
uv pip install --python ep38\Scripts\python.exe -r requirements-ep38.txt

Write-Host "==> ai312 (AI + backend)"
if (-not (Test-Path "ai312\Scripts\python.exe")) { uv venv --python 3.12 ai312 }
uv pip install --python ai312\Scripts\python.exe -r requirements-ai312.txt

if (-not $SkipLocateAnything) {
    Write-Host "==> .venv-la (LocateAnything-3B, transformers 4.57.1)"
    if (-not (Test-Path ".venv-la\Scripts\python.exe")) { uv venv --python 3.12 .venv-la }
    uv pip install --python .venv-la\Scripts\python.exe -r requirements-la.txt
}

Write-Host "==> environment check"
ai312\Scripts\python.exe scripts\check_env.py --profile ai312
ep38\Scripts\python.exe scripts\check_env.py --profile ep38
if (-not $SkipLocateAnything) {
    .venv-la\Scripts\python.exe scripts\check_env.py --profile la
}

Write-Host "Done. Models/data are not downloaded by this script; see EPCARE_资料整理/05_资产清单.md."
