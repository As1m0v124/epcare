# 停止 EPCare 远程推理服务（端口 8010）
$ErrorActionPreference = "SilentlyContinue"
$pids = Get-NetTCPConnection -LocalPort 8010 -State Listen |
    Select-Object -ExpandProperty OwningProcess -Unique
foreach ($id in $pids) {
    Stop-Process -Id $id -Force
    Write-Host "Stopped PID $id on port 8010"
}
Write-Host "Inference service stopped."
