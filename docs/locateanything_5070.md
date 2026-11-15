# LocateAnything-3B 在 RTX 5070 (12GB) 上本地跑：冒烟步骤

> 目标：先确认“能加载、单图能出框、显存峰值多少”，不做精度评测。
> 结论先说：**12GB 可以试 BF16 + 单图 + 512 分辨率**；4K/大 batch 不够。OOM 就降到 384、4-bit 或 GGUF Q4。
> 模型：<https://huggingface.co/nvidia/LocateAnything-3B>（NVIDIA 非商用研究许可，商用需单独授权）。

## 1. 环境

推荐 **Windows 11 原生 Python 3.11**（或 WSL2 Ubuntu 22.04）；Python 3.10/3.11 均可。

```powershell
# 0) 驱动：nvidia-smi 能看到 RTX 5070，CUDA Version >= 12.8
nvidia-smi

# 1) 建独立环境，避免和项目其它依赖冲突
py -3.11 -m venv .venv-la
.venv-la\Scripts\Activate.ps1

# 2) 关键：50 系（Blackwell）必须用 cu128 的 PyTorch
python -m pip install --upgrade pip
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_capability(0))"
# 期望：True 和 (12, 0)；如果是 False 或 sm_120 不兼容，就是 torch 不是 cu128

# 3) 模型依赖（transformers 必须 4.57.1；5.x 不兼容远程代码）
pip install -r requirements-locateanything.txt
```

Linux/WSL 把激活命令换成 `source .venv-la/bin/activate`，其余相同。

## 2. 下载模型（需要 HF 许可）

先在 <https://huggingface.co/nvidia/LocateAnything-3B> 点接受许可，然后：

```bash
huggingface-cli login
huggingface-cli download nvidia/LocateAnything-3B --local-dir models/LocateAnything-3B
```

国内网络可用镜像/代理（模型是 gated，仍需 token）：

```bash
export HF_ENDPOINT=https://hf-mirror.com
# 或按你的代理：export HTTPS_PROXY=http://127.0.0.1:7897
```

权重约 7–8GB；不要提交到 git。

## 3. 跑冒烟脚本

```bash
python scripts/locateanything_smoke.py ^
  --model models/LocateAnything-3B ^
  --image results/patrol/loop_24_1.jpg ^
  --query "water bottle" --max-side 512
```

Linux/WSL 用 `\` 换行。输出：

- `results/locateanything_smoke.jpg`：画框图；
- `results/locateanything_smoke.json`：原始输出、框、显存峰值；
- 终端会打印 `torch` 版本、GPU、输入 key、原始输出、框数量、显存峰值。

**第一张图建议看三件事**：进程不 OOM、输出里出现 `<box><...></box>`、显存峰值 < 11GB。

## 4. 12GB 的显存策略

| 设置 | 大概占用 | 说明 |
|---|---|---|
| BF16 + 512 + 单图 | 最稳的首选 | 权重 ~8GB，留 ~3GB 给视觉 token/上下文 |
| BF16 + 384 | 更省 | 远小物体可能丢；先求跑通 |
| 4-bit（bitsandbytes） | ~3–4GB | 需确认远程模型支持量化加载 |
| GGUF Q4_K_M + mmproj | ~3–4GB | Ollama/llama.cpp 路线，最省；但提示词/输出格式要另调 |

4-bit 试法（如果远程模型接受 `BitsAndBytesConfig`）：

```python
from transformers import BitsAndBytesConfig
import torch
bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16)
model = AutoModel.from_pretrained(model_id, trust_remote_code=True,
                                  quantization_config=bnb, device_map="cuda")
```

如果报 `quantization_config` 不支持，就不要硬改模型代码，直接走 GGUF：

```bash
ollama run hf.co/yuuko-eth/LocateAnything-3B-GGUF:Q4_K_M
```

（GGUF 适合验证“能不能跑/框大概对不对”，不适合直接当 F2 正式评测口径。）

## 5. 常见问题

- `torch.cuda.is_available() == False`：装成 CPU 版或 cu121/cu124；重装 cu128。
- `sm_120 is not compatible`：PyTorch 太旧，不支持 Blackwell。
- CUDA OOM：先 `--max-side 384`、关掉浏览器/游戏/其它 GPU 程序；再 4-bit/GGUF。
- `No module named decord/lmdb`：`pip install decord lmdb`。
- 输出没有 `<box>`：用英文 query；确认 prompt 是 `Locate all the instances that matches the following description: ... .`；把 `raw_output` 发出来排查。
- 中文指代：模型页面只声明英文，中文 query 不作为正式结果。
- 许可：NVIDIA Non-Commercial Research License；论文/毕设可用，商用不行；权重不要入库/再分发。

## 6. 和毕设的关系

- 主线仍是 **Grounding DINO**；LocateAnything 只作为 F2 的对照臂（英文 RefCOCO/COCO 子集、Top-1、延迟、显存）；
- 5070 上先跑通单图，再考虑 batch/分辨率；不要为了它改主线；
- 跑通后把 `results/locateanything_smoke.json` 的显存/延迟记下来，作为“本地可行性”证据。
