# EPCare one-click start for Windows (control :8001 + backend :8000 + browser)
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 replay
#         powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 real
param([ValidateSet("replay", "real")][string]$Mode = "replay")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path "$Root\logs" | Out-Null

$Py = Join-Path $Root "ai312\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "Missing venv python: $Py. Create ai312 first (see EPCARE_资料整理\04_本机环境方案.md)."
}

function Stop-Port([int]$Port) {
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
}

Stop-Port 8001
Stop-Port 8000
Start-Sleep -Seconds 2

Start-Process -FilePath $Py `
    -ArgumentList @("-m", "uvicorn", "services.control.server:app", "--host", "127.0.0.1", "--port", "8001") `
    -WorkingDirectory $Root `
    -RedirectStandardOutput (Join-Path $Root "logs\control.log") `
    -RedirectStandardError (Join-Path $Root "logs\control.err.log") `
    -WindowStyle Hidden

Start-Process -FilePath $Py `
    -ArgumentList @("-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $Root `
    -RedirectStandardOutput (Join-Path $Root "logs\backend.log") `
    -RedirectStandardError (Join-Path $Root "logs\backend.err.log") `
    -WindowStyle Hidden

Start-Sleep -Seconds 2

function Wait-Http([string]$Url, [int]$TimeoutSec = 90) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 | Out-Null
            return
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    throw "Timed out waiting for $Url (see logs\*.err.log)"
}

Wait-Http "http://127.0.0.1:8001/health"
Wait-Http "http://127.0.0.1:8000/"

$session = $null
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/login" -Method Post `
    -ContentType "application/json" `
    -Body '{"username":"admin","password":"admin123"}' `
    -SessionVariable session | Out-Null

Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/control/connect" -Method Post `
    -ContentType "application/json" `
    -Body "{`"mode`":`"$Mode`"}" `
    -WebSession $session -TimeoutSec 30 | Out-Null

Write-Host "EPCare started (mode=$Mode): http://127.0.0.1:8000  admin/admin123"
Start-Process "http://127.0.0.1:8000"
