<#
.SYNOPSIS
  在 Windows RTX 5070 (12GB VRAM + 48GB RAM) 上通过 Betelgeuse 启动本地 Qwen4-35B-A3B
  OpenAI 兼容服务（端口 8088，避开 :8000/:8001/:8010），用于 EPCare F3 TidyBot 升级评测。

.USAGE
  powershell -ExecutionPolicy Bypass -File scripts\start_betelgeuse_qwen4.ps1
  # 启动后在另一终端运行：
  #   .\ai312\Scripts\python.exe scripts\eval_tidybot.py --api-base http://127.0.0.1:8088/v1 --model-name qwen4-35b-a3b --n 96 --out-tag _qwen4_35b
  #   .\ai312\Scripts\python.exe scripts\eval_tidybot.py --api-base http://127.0.0.1:8088/v1 --model-name qwen4-35b-a3b --n 40 --scenarios data\zh_scenarios.yml --out-tag _qwen4_35b
#>
param(
    [string]$ModelDir = "",
    [string]$ZipPath = "E:\motrix\betelgeuse-0.10.0-windows-x86_64-cuda13.zip",
    [string]$ExtractDir = "",
    [int]$Port = 8088,
    [int]$CtxSize = 8192,
    [int]$MoeCacheMiB = 3072,
    [switch]$NoDraft
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path -Parent $PSScriptRoot
if (-not $ExtractDir) {
    $ExtractDir = Join-Path $Root "third_party\betelgeuse"
}

$BelServer = Join-Path $ExtractDir "bin\bel-server.exe"
if (-not (Test-Path $BelServer)) {
    if (-not (Test-Path $ZipPath)) {
        Write-Error "未找到 Betelgeuse 压缩包：$ZipPath"
    }
    Write-Host "=== 解压 Betelgeuse 到 $ExtractDir ===" -ForegroundColor Cyan
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
}

if (-not $ModelDir) {
    if (Test-Path "E:\motrix\qwen4_ready\Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf") {
        $ModelDir = "E:\motrix\qwen4_ready"
    } else {
        $ModelDir = "E:\motrix"
    }
}

$Shard1 = Join-Path $ModelDir "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"
$Shard2 = Join-Path $ModelDir "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"
$Draft  = Join-Path $ModelDir "Qwen4-35B-A3B-DFlash2-MXFP4.gguf"

$missing = @()
if (-not (Test-Path $Shard1)) { $missing += $Shard1 }
if (-not (Test-Path $Shard2)) { $missing += $Shard2 }

if ($missing.Count -gt 0) {
    Write-Host "缺少必须的模型分片文件：" -ForegroundColor Yellow
    foreach ($m in $missing) { Write-Host "  - $m" -ForegroundColor Red }
    Write-Host "请从 https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF 补齐上述分片至 $ModelDir 后重试。" -ForegroundColor Yellow
    exit 2
}

$argsList = @(
    "--host", "127.0.0.1",
    "--port", "$Port",
    "-m", $Shard1,
    "-a", "qwen4-35b-a3b",
    "-c", "$CtxSize",
    "-fa", "on",
    "--moe-cache-mib", "$MoeCacheMiB"
)

if (-not $NoDraft -and (Test-Path $Draft)) {
    Write-Host "已检测到 DFlash2 推测解码小模型：$Draft" -ForegroundColor Green
    $argsList += @("-md", $Draft, "--spec-type", "draft-dflash2")
}

Write-Host "=== 启动 Betelgeuse bel-server (Qwen4-35B-A3B @ http://127.0.0.1:$Port/v1) ===" -ForegroundColor Cyan
Write-Host "  注意：启动前请确保 5070 上未常驻其它重型视觉模型（单重模型显存互斥铁律）" -ForegroundColor Yellow
Write-Host "  F3 英文 96 场景评测命令：" -ForegroundColor Green
Write-Host "    .\ai312\Scripts\python.exe scripts\eval_tidybot.py --api-base http://127.0.0.1:$Port/v1 --model-name qwen4-35b-a3b --n 96 --out-tag _qwen4_35b"
Write-Host "  F3 中文 40 场景评测命令：" -ForegroundColor Green
Write-Host "    .\ai312\Scripts\python.exe scripts\eval_tidybot.py --api-base http://127.0.0.1:$Port/v1 --model-name qwen4-35b-a3b --n 40 --scenarios data\zh_scenarios.yml --out-tag _qwen4_35b"

& $BelServer @argsList
