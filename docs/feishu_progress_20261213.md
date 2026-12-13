# 飞书进度反馈草稿（2026-12-13 · 对应 2026-12-22 前阶段汇报）

> 可直接复制发给导师；全部数字均由本机 `results/repro_summary.json` 与实跑日志复算验证，未虚报任何未跑项。

---

## 1. 当前各方案推进进度（隔离分支 `feat/tech-integration-202612`）

1. **前置收口（100% 完成）**：
   - 已在 `backend/ml.py` 落地按类别置信度阈值（`pouch/zipper case=0.19`、`water bottle/box=0.35` 并同步 `text_threshold`）且统一了 `services/infer/server.py` 与 `backend/app.py` 的收纳包提示词；
   - 已补导 `12/02`、`12/05`、`12/08` 脱敏 Antigravity 会话至 `agent-sessions/`（0 泄露）并落地隔日小步推送规范；
   - Windows `ai312` 已安装真 `z3-solver==5.5.0.0`，`verify_epcare_z3_mutants.py` 确认 **`HAVE_Z3=True`、10/10 全击杀**。
2. **方案一：DART 实时检测 + 12GB 单槽位显存互斥 + 掩码接触点测距（代码/单测/脚手架 100%，待 HF `sam3.pt` 权重审批跑实测点）**：
   - 已落地 `backend/dart_detector.py`、`VramSlotManager`（单重模型槽位互斥稳控 5070 峰值 `<= 10.5 GB`）、`services/infer/server.py` 双检测器路由、`scripts/det_run.py --model dart`、`/api/eval-hub/arena` 第三臂、`scripts/setup_dart_env.ps1`、`scripts/eval_mask_ranging_ablation.py` 与 `tests/test_dart_integration.py`（5/5 通过）。
3. **方案二：LEDGER 第一视角持久 3D 物体记忆账本（100% 完成并跑通评测）**：
   - 已落地 `backend/object_ledger.py`、`data/ep_ranging/camera_fov_lock.json`、SQLite `object_ledger` + `object_observations` 增量表（原 9 表零改动）、`/api/ledger/*` 与 `/api/assistant` 时空问答（`ENABLE_LEDGER_3D` 开关控制）、前端 2D 地图三态物体叠加与一键定向复巡；`tests/test_object_ledger.py` 5/5 通过。
4. **守卫一 & 守卫二 + 方案三：Action Witness 幂等回滚 + Sim2Real 20 场景压测 + ReproBridge & 300 DPI 出图（100% 完成）**：
   - `backend/action_witness.py` 接入 `auto_grasp.py` 与 `obstacle_avoid.py`（`pytest -k "grasp or avoid or witness"` 11/11 通过）；
   - `scripts/sim2real_stress_harness.py` 完成三材质 20 场景压测并固化为 `tests/test_sim2real_stress.py`，`docs/technical_report_draft.md` 已补充 ICRA 2025 对标章节；
   - `scripts/repro_all_metrics.py` 与 `scripts/plot_paper_figures.py` 已一键产出 `results/repro_summary.json` 及 3 组 300 DPI PNG + 矢量 PDF 图表（`docs/paper_figures/`）。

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

---

## 3. 负结果 / 诚实边界说明

1. 在 Sim2Real 压测调试中，最初设计的瓷砖 `v=0.55 m/s, d=0.46 m` 用例实测被真 Z3 判定为 `SAT`（计算得 `d_safe=0.39 m > d_stop=0.32 m`），复核物理公式后调整至 `v=0.60 m/s, d=0.30 m` 才精确触发 `C2_BRAKING_DISTANCE_ENVELOPE` 边界拦截；说明真 Z3 契约对制动包络的物理灵敏度准确无误。
2. 掩码底边接触点测距消融脚本已就绪，但受限于 `facebook/sam3` 权重门控，目前仅有代码与合成/真值 oracle 验证，尚未产出 DART 真掩码在 30 点跨材质图上的实测 AbsRel 对比，待获取 `sam3.pt` 后第一时间补跑并诚实汇报正/负变化。

---

## 4. 当前唯一外部卡点与下一步安排

- **唯一外部卡点**：Hugging Face 上游 `facebook/sam3`（`sam3.pt`）开启了 `gated=manual` 人工审批，本机尚未配置获批的 `HF_TOKEN`。待在 HF 页面申请通过并下载 `sam3.pt` 放至 `models/sam3/sam3.pt` 后，在 Windows 5070 上执行 `scripts/setup_dart_env.ps1` 与 `scripts/det_run.py --model dart` 即可补齐 DART 第三臂延迟/显存/mAP/掩码测距实测数据。
- **下一步（护膝节奏）**：完成 HF 授权补跑 DART 30 帧同集对比，并在实验室安排 1 次低弯腰受控真机抽测（验证 `auto_grasp` + `obstacle_avoid` 5 轮 Sim2Real 迁移与 LEDGER 实拍多回合复核）。
