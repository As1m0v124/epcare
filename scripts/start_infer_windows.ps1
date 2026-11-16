# EPCare 远程推理服务（Mac 上传图片，5070 跑模型）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\start_infer_windows.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start_infer_windows.ps1 -ApiKey "my-secret"
param([string]$ApiKey = "epcare-demo-key")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path "$Root\logs" | Out-Null

$Py = Join-Path $Root "ai312\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Missing ai312 python. Run scripts\bootstrap_windows.ps1 first." }

# 停掉 8010 上的旧实例
Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1

$env:EPCARE_INFER_KEY = $ApiKey
Start-Process -FilePath $Py `
    -ArgumentList @("-m", "uvicorn", "services.infer.server:app", "--host", "0.0.0.0", "--port", "8010") `
    -WorkingDirectory $Root `
    -RedirectStandardOutput (Join-Path $Root "logs\infer.log") `
    -RedirectStandardError (Join-Path $Root "logs\infer.err.log") `
    -WindowStyle Hidden

$deadline = (Get-Date).AddSeconds(90)
$ok = $false
while ((Get-Date) -lt $deadline) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:8010/health" -UseBasicParsing -TimeoutSec 3 | Out-Null
        $ok = $true; break
    } catch { Start-Sleep -Seconds 1 }
}
if (-not $ok) { throw "Inference service did not start. See logs\infer.err.log" }

$ip = (Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.InterfaceAlias -notlike "*vEthernet*" } |
    Select-Object -First 1).IPAddress

Write-Host ""
Write-Host "Remote inference is running."
Write-Host "  Browser (Mac):  http://${ip}:8010/"
Write-Host "  API key:        $ApiKey"
Write-Host "  Health:         http://${ip}:8010/health"
Write-Host "  Stop:           powershell -ExecutionPolicy Bypass -File scripts\stop_infer_windows.ps1"
Write-Host ""
Write-Host "If Mac cannot connect: allow TCP 8010 in Windows Firewall, and make sure both are on the same Wi-Fi."
