# EPCare stop script for Windows: free ports 8000/8001
# Usage: powershell -ExecutionPolicy Bypass -File scripts\stop_windows.ps1
$ErrorActionPreference = "SilentlyContinue"

foreach ($port in 8001, 8000) {
    $pids = Get-NetTCPConnection -LocalPort $port -State Listen |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($id in $pids) {
        Stop-Process -Id $id -Force
        Write-Host "Stopped PID $id on port $port"
    }
}
Write-Host "EPCare services stopped."
