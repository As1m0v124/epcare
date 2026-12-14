# 飞书进度反馈草稿（2026-12-15 更新 · 对应 2026-12-22 前阶段汇报）

> 可直接复制发给导师；全部数字均由本机 `results/repro_summary.json` 与实跑日志复算验证，未虚报任何未跑项。

---

## 1. 当前各方案推进进度（隔离分支 `feat/tech-integration-202612`）

1. **前置收口（100% 完成）**：
   - 已在 `backend/ml.py` 落地按类别置信度阈值（`pouch/zipper case=0.19`、`water bottle/box=0.35` 并同步 `text_threshold`）且统一了 `services/infer/server.py` 与 `backend/app.py` 的收纳包提示词；
   - 已补导 `12/02`、`12/05`、`12/08` 脱敏 Antigravity 会话至 `agent-sessions/`（0 泄露）并落地隔日小步推送规范；
   - Windows `ai312` 已安装真 `z3-solver==5.5.0.0`，`verify_epcare_z3_mutants.py` 确认 **`HAVE_Z3=True`、10/10 全击杀**。
2. **方案一：DART 实时检测 + 12GB 单槽位显存互斥 + 掩码接触点测距（代码/独立 `.venv-dart` CUDA 12.8 环境/单测/实卡显存互斥压测 100%，待 HF `sam3.pt` 审批跑第三臂实测点）**：
   - 已落地 `backend/dart_detector.py`、`VramSlotManager`（5070 实卡 2 轮 `gdino <-> Qwen2.5-3B` 压测峰值 `5.963 GB / 6.117 GB <= 10.5 GB`，单次卸载回收 `5.854 GB`，跨轮泄漏 `0.0000 GB`）、`services/infer/server.py` 双检测器路由、`scripts/det_run.py --model dart`、`/api/eval-hub/arena` 第三臂、`scripts/setup_dart_env.ps1`、消融脚本 `scripts/eval_mask_ranging_ablation.py` 与 `tests/test_dart_integration.py`（5/5 通过）；
   - Windows RTX 5070 独立 `.venv-dart`（`torch 2.11.0+cu128` + `triton-windows` + `decord` + `mkturkcan/DART`）已安装并完成实卡冒烟验证（`SMOKE_OK`）。
3. **方案二：LEDGER 第一视角持久 3D 物体记忆账本（100% 完成并跑通评测）**：
   - 已落地 `backend/object_ledger.py`、`data/ep_ranging/camera_fov_lock.json`、SQLite `object_ledger` + `object_observations` 增量表（原 9 表零改动）、`/api/ledger/*` 与 `/api/assistant` 时空问答（`ENABLE_LEDGER_3D` 开关控制）、前端 2D 地图三态物体叠加与一键定向复巡；`tests/test_object_ledger.py` 5/5 通过。
4. **守卫一 & 守卫二 + 方案三：Action Witness 幂等回滚 + Sim2Real 20 场景压测 + ReproBridge & 300 DPI 出图（100% 完成）**：
   - `backend/action_witness.py` 接入 `auto_grasp.py` 与 `obstacle_avoid.py`（`pytest -k "grasp or avoid or witness"` 11/11 通过）；
   - `scripts/sim2real_stress_harness.py` 完成三材质 20 场景压测并固化为 `tests/test_sim2real_stress.py`，`docs/technical_report_draft.md` 已补充 ICRA 2025 对标章节；
   - `scripts/repro_all_metrics.py` 与 `scripts/plot_paper_figures.py` 已一键产出 `results/repro_summary.json` 及 3 组 300 DPI PNG + 矢量 PDF 图表（`docs/paper_figures/`）。
5. **加餐进阶：本地 `Qwen4-35B-A3B`（Betelgeuse + DFlash2）F3 TidyBot 偏好归纳全量升级实测（100% 完成）**：
   - 在 Windows RTX 5070 12GB + 48GB RAM 上通过 Betelgeuse (`--moe-cache-mib 3072 --spec-type draft-dflash2`) 离线跑完 **96 英文场景 + 40 中文场景**，并同步完成了 5070 162 帧暗光/模糊退化消融与 18 张真实巡检图 LEDGER 序列评测。

---

## 2. Before / After 同集实测对照表

### (1) F2 按类别阈值救回收纳包 & 检测帕累托（30 帧 GT，87 计分框）

| 臂 / 配置 | 稳态延迟 (ms/帧) | 类别感知 mAP@0.5 | 收纳包召回 (TP/33) | 收纳包 F1 | 水瓶召回 (TP/50) | 整体 Micro F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `gdino` 旧单类循环（Mac） | `1917.0` | `0.1998` | `0.00%` (0/33) | `0.0000` | `56.0%` (28/50) | — |
| `la` LocateAnything-3B（5070） | `3508.0` | `0.0688` | `9.09%` (3/33) | `0.0259` | `34.0%` (17/50) | — |
| `gdino_joint_5070` 固定 `@0.30`（Before） | `191.1` | `0.5153` | `9.09%` (3/33) | `0.1500` | `100.0%` (50/50) | `0.6441` |
| **`gdino_joint_5070` 按类阈值（After）** | **`191.1`** | **`0.5153`** | **`66.67%` (22/33)** | **`0.6111`** | **`100.0%` (50/50)** | **`0.7565` (+11.2pp)** |
| `dart_5070`（DART / SAM3） | 待 `sam3.pt` 审批实测 | 待实测 | 待实测 | 待实测 | 待实测 | 待实测 |

### (2) LEDGER 3D 持久记忆账本（3 居家场景 × 放回/移位/收走各 5 次，注入实测 4.12% 测距 + 0.76 cm 里程计误差）

| 能力指标 | 无持久记忆基线 | LEDGER 3D 账本（实测） | 验收目标 |
| :--- | :---: | :---: | :---: |
| 重复检测去重准确率 | `0%` | **`100.0%` (15/15)** | `>= 95%` |
| 跨回合 3D 坐标回查误差 | 无法回答 | **均值 `1.92 cm` / P95 `4.64 cm`** | `<= 20 cm` |
| 物体移位/收走状态翻转 F1 | 无法判定 | **`100.0%` (P=100%, R=100%)** | `>= 85%` |
| 自然语言问答耗时 / 复巡距离 | 需重巡 `19.0 m` | **`0.33 ms` / `1.64 m`（省 `91.4%`）** | `< 50 ms` |

### (3) Sim2Real 20 场景三材质边界压测（瓷砖 / 木地板 / 地毯，`z3_strict=true`）

| 压测维度（20 场景） | 仿真闭环通过率 | 真 Z3 越界 | 碰撞次数 | 幂等回滚验真 | 真机迁移抽测 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `obstacle_avoid` 窄通道绕障与回归（8 场景） | **`8/8 (100%)`** | **`0`** | **`0`** | `1/1` | 待现场抽测 (`0/5`) |
| `auto_grasp` 视觉伺服对准与夹取（7 场景） | **`7/7 (100%)`** | **`0`** | **`0`** | `2/2` | 待现场抽测 (`0/5`) |
| 急停 / 低电 / 队列满 / Z3 边界注入（5 场景） | **`5/5 (100%)`** | **`0`** | **`0`** | `1/1` | 待现场抽测 (`0/5`) |

### (4) F3 TidyBot 偏好归纳模型升级（RTX 5070 12GB 离线实测：Qwen2.5-3B → Qwen4-35B-A3B + DFlash2）

| 基准集 | 模型与运行方式 | 只看示例 (`examples_only`) | 先归纳再推断 (`summarization`) | 归纳净增益 | 单请求均时 / 备注 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| TidyBot 96 英文场景 | 原论文云端 `text-davinci-003` | `78.5%` | `91.2%` | `+12.7 pp` | OpenAI 云端参考基线 |
| TidyBot 96 英文场景 | 本地 `Qwen2.5-3B-Instruct`（Before） | `46.9%` | `64.3%` | `+17.4 pp` | 本地 Transformers |
| **TidyBot 96 英文场景** | **本地 `Qwen4-35B-A3B-UD-IQ4_XS` + `DFlash2`（After）** | **`66.9%` (+20.0pp)** | **`91.5%` (+27.2pp)** | **`+24.6 pp`** | **`9.64 s/req`，离线 12GB 显存首超论文 `91.2%`** |
| 自建 40 中文场景 | 本地 `Qwen2.5-3B-Instruct`（Before） | `88.3%` | `98.3%` | `+10.0 pp` | 本地 Transformers |
| **自建 40 中文场景** | **本地 `Qwen4-35B-A3B-UD-IQ4_XS` + `DFlash2`（After）** | **`97.5%` (+9.2pp)** | **`99.2%` (+0.9pp)** | **`+1.7 pp`** | **`6.06 s/req`，39/40 场景全对（120 物品仅错 1）** |

### (5) 无车 5070 实卡鲁棒性补充（162 帧暗光/模糊退化 + 18 张真实巡检图 LEDGER）

- **12GB 显存互斥实测（`results/vram_mutex_5070_bench.json`）**：`gdino <-> Qwen2.5-3B fp16` 2 轮切换峰值 `5.963 GB`（reserved `6.117 GB <= 10.5 GB`），回收 `5.854 GB`，泄漏 `0.0000 GB`；`Qwen4-35B-A3B` 独立槽位峰值 `11.17 GB / 11.94 GB`（GPU `38.9°C`，0 OOM）。
- **162 帧暗光/模糊消融（`results/lowlight_blur_robustness_5070.json`）**：中弱光 `dim_indoor` 与暗光移动 `dark_plus_blur` 下按类阈值全面占优（`+11.1pp ~ +12.1pp`）；同时暴露诚实安全边界——极暗 `very_dark`（`luma < 11`）下 DA-V2 深度漂移 `26.4%–70.8%`，工程上据此划定 `luma < 20` 强制停行/告警红线。
- **18 张真图 LEDGER 序列（`results/ledger_real_frames_5070.json`）**：4 圈方形巡检 14 图将 `27` 前景框去重压缩 `37.0%` 为 `17` 个 3D 实例（`0.59 ms` 查账）；走廊 4 图 `19` 框无误合并（`0.46 ms` 查账，复巡 `2.51 m`），视锥消失翻转均验真。

---

## 3. 负结果 / 诚实边界说明

1. 在 Sim2Real 压测调试中，最初设计的瓷砖 `v=0.55 m/s, d=0.46 m` 用例实测被真 Z3 判定为 `SAT`（计算得 `d_safe=0.39 m > d_stop=0.32 m`），复核物理公式后调整至 `v=0.60 m/s, d=0.30 m` 才精确触发 `C2_BRAKING_DISTANCE_ENVELOPE` 边界拦截；说明真 Z3 契约对制动包络的物理灵敏度准确无误。
2. 掩码底边接触点测距消融脚本已就绪，但受限于 `facebook/sam3` 权重门控，目前仅有代码与合成/真值 oracle 验证，尚未产出 DART 真掩码在 30 点跨材质图上的实测 AbsRel 对比，待获取 `sam3.pt` 后第一时间补跑并诚实汇报正/负变化。

---

## 4. 当前唯一外部卡点与下一步安排

- **唯一外部卡点**：Hugging Face 上游 `facebook/sam3`（`sam3.pt`）开启了 `gated=manual` 人工审批，本机尚未配置获批的 `HF_TOKEN`。独立 `.venv-dart`（CUDA 12.8 + `mkturkcan/DART` + `triton-windows` + `decord`）已在 RTX 5070 上完全就绪并通过实卡冒烟，待在 HF 页面申请通过并下载 `sam3.pt` 放至 `models/sam3/sam3.pt` 后，执行 `scripts/det_run.py --model dart` 即可直接补齐 DART 第三臂延迟/显存/mAP/掩码测距实测数据。
- **下一步（护膝节奏）**：完成 HF 授权补跑 DART 30 帧同集对比，并在实验室安排 1 次低弯腰受控真机抽测（验证 `auto_grasp` + `obstacle_avoid` 5 轮 Sim2Real 迁移与 LEDGER 实拍多回合复核）。
