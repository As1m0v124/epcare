<#
.SYNOPSIS
  在 Windows RTX 5070 (Blackwell sm_120, CUDA 12.8) 上搭建独立 DART 虚拟环境 .venv-dart，
  绝不污染 ai312 或 .venv-la。

.USAGE
  powershell -ExecutionPolicy Bypass -File scripts\setup_dart_env.ps1
  # 如已获得 HuggingFace facebook/sam3 审批，提前设置 $env:HF_TOKEN 后重跑即可下载 sam3.pt
#>
param(
    [string]$PythonVersion = "3.12",
    [string]$VenvDir = ".venv-dart",
    [string]$DartRepoDir = "third_party\DART",
    [string]$CheckpointOut = "models\sam3\sam3.pt"
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "=== 1. 创建独立虚拟环境 $VenvDir (Python $PythonVersion) ===" -ForegroundColor Cyan
if (-not (Test-Path "$VenvDir\Scripts\python.exe")) {
    uv venv $VenvDir --python $PythonVersion
}
$Py = Join-Path $Root "$VenvDir\Scripts\python.exe"

Write-Host "=== 2. 安装 PyTorch cu128 (Blackwell RTX 5070) ===" -ForegroundColor Cyan
uv pip install --python $Py --index-url https://mirrors.aliyun.com/pytorch-wheels/cu128/ torch==2.11.0+cu128 torchvision==0.26.0+cu128
& $Py -c "import torch; print('torch:', torch.__version__, 'cuda:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"

Write-Host "=== 3. 拉取并安装 mkturkcan/DART (锁定 setuptools<81 与 numpy<2) ===" -ForegroundColor Cyan
if (-not (Test-Path "$DartRepoDir\.git")) {
    New-Item -ItemType Directory -Force -Path (Split-Path $DartRepoDir -Parent) | Out-Null
    git -c http.version=HTTP/1.1 clone --depth 1 https://github.com/mkturkcan/DART.git $DartRepoDir
}
uv pip install --python $Py --index-url https://mirrors.aliyun.com/pypi/simple/ "setuptools<81" wheel "numpy>=1.26,<2" scipy opencv-python pillow tqdm "ftfy==6.1.1" regex "iopath>=0.1.10" typing_extensions huggingface_hub "timm>=1.0.17" safetensors transformers einops pycocotools decord psutil triton-windows fastapi uvicorn requests
uv pip install --python $Py --no-build-isolation --no-deps -e $DartRepoDir

Write-Host "=== 4. 检查 SAM3 权重 ($CheckpointOut) ===" -ForegroundColor Cyan
if (Test-Path $CheckpointOut) {
    Write-Host "OK: 已存在 $CheckpointOut" -ForegroundColor Green
} elseif ($env:HF_TOKEN) {
    New-Item -ItemType Directory -Force -Path (Split-Path $CheckpointOut -Parent) | Out-Null
    & $Py -c "from huggingface_hub import hf_hub_download; import shutil; p=hf_hub_download('facebook/sam3', 'sam3.pt'); shutil.copy2(p, r'$CheckpointOut'); print('Downloaded:', r'$CheckpointOut')"
} else {
    Write-Host "提示: facebook/sam3 为 HuggingFace 手动审批仓库。请先在 https://huggingface.co/facebook/sam3 申请授权，设置 `$env:HF_TOKEN 后重跑本脚本或手动放入 $CheckpointOut。" -ForegroundColor Yellow
}

Write-Host "=== 5. 完成后 30 帧 GT 评测命令 ===" -ForegroundColor Cyan
Write-Host "  $VenvDir\Scripts\python.exe scripts\det_run.py --model dart --input-size 640 --images submission\2026-11-17\evidence\gt30_frames --out results\det_dart_5070_gt30.jsonl --labels `"水瓶,收纳包,纸箱`""
