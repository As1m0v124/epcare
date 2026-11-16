# 可复现说明（2026-11-17 起）

> 目标：换一台同规格机器（Windows 11 + RTX 5070 12GB），按本文档能在半天内重建环境、下载数据、复算指标。
> 环境现状见 `submission/2026-11-17/evidence/environment_versions.txt`。

## 一、一键重建环境（Windows 11）

```powershell
git clone https://github.com/As1m0v124/epcare.git
cd epcare
powershell -ExecutionPolicy Bypass -File scripts\bootstrap_windows.ps1
```

脚本会：

1. `uv python install 3.8 3.12`；
2. 创建 `ep38`（机器人控制）、`ai312`（AI/后端）、`.venv-la`（LocateAnything 对照）；
3. 按 `requirements-ep38.txt` / `requirements-ai312.txt` / `requirements-la.txt` 安装**固定版本**；
4. 运行 `scripts/check_env.py` 检查导入、CUDA、模型/数据目录。

只重建主环境、不装 LocateAnything：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\bootstrap_windows.ps1 -SkipLocateAnything
```

> 国内网络：`requirements-*.txt` 里的 `--extra-index-url https://download.pytorch.org/whl/cu128` 可能慢；可把 torch/torchvision 两行改用阿里云
> `--find-links https://mirrors.aliyun.com/pytorch-wheels/cu128/`（本机实测可用）。

## 二、固定版本（摘要）

| 环境 | Python | 关键版本 |
|---|---|---|
| `ai312` | 3.12.15 | torch 2.11.0+cu128、torchvision 0.26.0+cu128、transformers 5.23.0、FastAPI 0.163.1、OpenCV 5.0.0、NumPy 2.5.4 |
| `ep38` | 3.8.20 | robomaster 0.1.1.68、PyAV 12.3.0、OpenCV 5.0.0、NumPy 1.24.4 |
| `.venv-la` | 3.12.15 | torch 2.11.0+cu128、transformers 4.57.1、huggingface_hub 0.36.0、tokenizers 0.22.1、accelerate 1.15.0、decord 0.6.0、lmdb 3.0.0、peft 0.21.3 |

完整依赖见三个 `requirements-*.txt`（由 `uv pip freeze` 生成，含传递依赖）。

## 三、模型与数据（不入库）

| 资产 | 来源 | 落位 | 校验 |
|---|---|---|---|
| Depth Anything V2-Small | HF `depth-anything/Depth-Anything-V2-Small-hf` | `models/Depth-Anything-V2-Small` | 95MB，`check_env.py` 检查存在 |
| Grounding DINO tiny | HF `IDEA-Research/grounding-dino-tiny` | `models/grounding-dino-tiny` | 1.3GB |
| Qwen2.5-3B-Instruct | HF `Qwen/Qwen2.5-3B-Instruct` | `models/qwen2.5-3b` | 5.8GB |
| LocateAnything-3B | HF `nvidia/LocateAnything-3B`（gated） | `models/LocateAnything-3B` | 7.66GB，两分片 |
| COCO val2017 | HF `detection-datasets/coco` parquet → `scripts/convert_coco_parquet.py` | `data/coco/val2017` | 4952 张 + 36781 GT |
| DA-2K | HF `depth-anything/DA-2K` | `data/DA-2K/DA-2K` | 1034 张 + annotations |
| RefCOCO | HF `lmms-lab-encoder/RefCOCO` | `data/RefCOCO` | 6 个 parquet（val/testA/testB） |
| NYU-D | `horatio.cs.nyu.edu` `nyu_depth_v2_labeled.mat` | `data/NYUv2` | 2.97GB，下载中 |
| TidyBot | GitHub `jimmyyhwu/tidybot` | `third_party/tidybot` | 96 场景 |

下载命令见 `EPCARE_资料整理/05_资产清单.md`。下载后先跑：

```powershell
ai312\Scripts\python.exe scripts\check_env.py --profile ai312
```

## 四、复算指令

```powershell
# 一条命令跑第 1 周全部指标（已有结果默认跳过，--force 重跑）
ai312\Scripts\python.exe week1.py

# 单独复算
ai312\Scripts\python.exe scripts\eval_depth_nyu.py            # F1 NYU-D
ai312\Scripts\python.exe scripts\eval_da2k.py                 # F1 DA-2K
ai312\Scripts\python.exe scripts\eval_gdino_coco500.py --limit 500 --ann results/coco_val_gt.json --img-dir data/coco/val2017
ai312\Scripts\python.exe scripts\eval_refcoco.py --max-refs 1000
ai312\Scripts\python.exe scripts\eval_tidybot.py --n 96
```

**重要**：冒烟/小规模评测必须加 `--tag _smoke`（`eval_gdino_coco500.py`、`eval_depth_nyu.py`、`eval_tidybot.py` 支持），否则会覆盖正式结果文件。`eval_da2k.py`、`eval_refcoco.py` 没有 tag，跑前先备份 `results/da2k.json`、`results/refcoco.json`。

## 五、确定性

- F3 使用 `do_sample=False`（greedy），同一模型/输入可复现；
- F1/F2 推理本身是前向计算，但 CUDA/cuDNN 算子可能与 Mac MPS 有 ~0.001–0.01 的数值差异；以“同一设备、同一版本”为准；
- 快速对比时先跑 `--limit 8/20` 验证管线，再跑全量；
- 记录设备/版本：`submission/2026-11-17/evidence/environment_versions.txt`。

## 六、日志与运行证据

- 运行日志说明：`docs/logging.md`；
- 一次 replay 实验的日志：`logs/backend_requests.jsonl`、`logs/frontend_events.jsonl`、`logs/control_actions.jsonl`；
- 汇总：`scripts/analyze_logs.py`；
- 关键证据归档：`submission/2026-11-17/evidence/`、`archive/`。

## 七、已知差异与限制

- Windows 上 `ep38` 用官方 robomaster wheel，不需要 macOS 的拆包补丁；macOS 仍用 `scripts/install_robomaster_mac.sh`；
- `LocateAnything` 必须独立 `.venv-la`（transformers 4.57.1），不要和 `ai312`（5.x）混用；
- `nyu_depth_v2_labeled.mat` 的图像与深度是转置存储，读取时必须还原方向（LESSONS L1）；
- 模型权重/数据/视频不入 git；换机时按本文档重新下载。
