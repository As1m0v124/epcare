# 远程找东西链路实测（Mac → RTX 5070）

- 日期：2026-11-16
- 拓扑：Mac（`10.81.87.152`）→ `http://10.81.215.183:8010`（5070，Grounding DINO + Depth Anything）
- 服务：`services/infer/server.py`，`device=cuda`，torch 2.11.0+cu128，transformers 5.23.0
- 模型：本机 `models/grounding-dino-tiny`（1382MB）、`models/Depth-Anything-V2-Small`（99MB）

## 结果

| 图片 | query | 框数 | Top-1 | 延迟 |
|---|---|---|---|---|
| `1794130877_000.jpg`（水瓶 0.6m） | 水瓶 | 1 | water bottle **0.920** | **393 ms** |
| 同上（带深度） | 水瓶 | 1 | water bottle 0.920 | 171 ms（模型已热） |
| `1794130950_003.jpg`（盒子 0.6m） | 盒子 | 6 | box 0.500 | 384 ms |
| `1794131089_006.jpg`（收纳包 0.6m） | 收纳包 | 7 | storage bag **0.519** | 168 ms |

- 输出：`results/remote_find_client/*_annotated.jpg` / `.json`；带深度时另存 `*_annotated_depth.png`
- 端到端可用：Mac 上传 → 5070 CUDA 推理 → 返回框/分数/标注图，浏览器页 `http://10.81.215.183:8010/` 同链路

## 观察

1. CUDA 比 Mac MPS 快约 **4 倍**（393ms vs 1550ms 首图；热身后 168–384ms）；
2. 框质量：水瓶框准确套住瓶身；盒子/收纳包会出现背景高架上的假框（分数 0.30–0.47），属零样本阈值 0.3 的正常表现；
3. `dist_m` 多数为 `null`：框底边在画面中线以上（v<180），旧「俯角 0」公式不适用——与 11/08 标定结论一致，需用 B 地平面标定替换；
4. 首次测试时的 500 在服务重启后不再出现；服务端已加 `/diagnose` 与 `logs/infer_errors.log`，便于后续定位。
