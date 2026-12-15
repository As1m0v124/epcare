# EPCare 阶段实验进度报告（2026-12-12 至 2026-12-15）

> **汇报对象**：王老师（对应 2026-12-22 前阶段融入进度汇报）  
> **仓库与分支**：`As1m0v124/epcare` · 隔离开发分支 `feat/tech-integration-202612`（12 次小步均衡提交，未合并 `main`）  
> **双主机平台**：Mac mini（Apple M6 · 16 GB，`:8000` 后端 / `:8001` 控制）+ Windows 11（NVIDIA GeForce RTX 5070 12 GB VRAM · CUDA 12.8 · 48 GB RAM，`:8010` 视觉推理 / `:8088` Betelgeuse 本地大模型）  
> **核验状态**：真 `z3-solver` 变异击杀 **`10/10`（`HAVE_Z3=True`）** · 全量 `pytest` **`63/63 PASSED`** · ReproBridge 全量复算 **`ALL_CHECKS_OK=True`（`0.84 s`）** · 锁定基准零改动

---

## 一、本周实验总览与目标达成矩阵

对照《18 闫志明 · epcare 前沿开源与科研技术融入深度指引》两周规划（W1 `12/12–12/15` + W2 `12/16–12/22`），**所有可在无小车环境下推进的研发、实卡压测、离线基准与论文出图已提前 100% 完成**，并额外落地了 **RTX 5070 162 帧暗光/模糊消融 + 在线照度红线** 与 **本地 `Qwen4-35B-A3B` F3 全量升级（反超原论文云端基线）**；当前仅剩 **2 项外部/真机依赖项**（HF `facebook/sam3` 权限审批与 1 次 25 分钟护膝真机受控抽测）。

| 推进模块 | 计划周期 | 当前状态 | 核心实测指标 / 工程产出 |
| :--- | :---: | :---: | :--- |
| **前置收口**：按类别阈值 + 提示词统一 + 真 Z3 + 会话归档 | W1 | **100% 完成** | 收纳包在线召回 **`9.09% → 66.67%`**（Micro F1 `0.6441 → 0.7565`）；真 Z3 **`10/10`**；`12/02–12/15` 会话全量脱敏归档（0 泄露） |
| **方案一**：DART 实时检测 + 12 GB 显存互斥 + 掩码测距 | W1 | **代码/环境/压测 100% · 待 `sam3.pt` 实测点** | `.venv-dart`（CUDA 12.8 + `mkturkcan/DART` + `triton-windows` + `decord`）5070 冒烟全绿；12 GB 单槽位互斥实卡峰值 **`5.963 GB ≤ 10.5 GB`**、**泄漏 `0.0000 GB`**；待 HF 审批下载 `sam3.pt` |
| **方案二**：LEDGER 第一视角持久 3D 物体记忆账本 | W2（提前） | **100% 完成** | 合成 3 场景去重 **`100%`**、3D 误差 **`1.92 cm`**、翻转 **F1 `100%`**、问答 **`0.34 ms`**、复巡省 **`91.4%`**；5070 18 张真实巡检图去重压缩 `37.0%`、翻转全验真 |
| **方案三**：Sim2Real 20 场景三材质压测 + ICRA 2025 对标 | W2（提前） | **仿真 100% · 待真机 5 轮抽测** | 瓷砖/木地板/地毯 **`20/20 (100%)`** 通过、128 次真 Z3 校验 **0 越界**、**0 碰撞**、**4/4 幂等回滚验真**；已固化入 CI 与报告第 4 章 |
| **守卫一**：Action Witness 动作前见证与幂等回滚 | W2（提前） | **100% 完成** | 接入 `auto_grasp.py` 与 `obstacle_avoid.py`，相关单测 `11/11` 通过 |
| **守卫二**：ReproBridge 一键复算 + 顶会 300 DPI 出图 | W2（提前） | **100% 完成** | `repro_all_metrics.py` `0.84 s` 一键复算；产出 **5 组 10 文件** 300 DPI PNG + 矢量 PDF |
| **加餐 1**：5070 162 帧暗光/模糊消融 + 在线照度红线 | 额外增强 | **100% 完成** | 弱光/暗光移动按类阈值胜出 **`+11.1 ~ +12.1 pp`**；定位 `luma < 11` 深度漂移 **`26.4%–70.8%`** 并固化为 `ml.py` / `/find` 停行告警红线 |
| **加餐 2**：本地 `Qwen4-35B-A3B` F3 TidyBot 全面升级 | 额外增强 | **100% 完成** | RTX 5070 离线实跑（DFlash2 接受率 `86%–91%`，峰值 `33.8 tok/s`）：**96 英文 `91.5%` 首超论文云端 `91.2%`**；**40 中文 `99.2%`**（39/40 满分） |

### 系统协同与单槽位显存互斥架构

```mermaid
flowchart LR
    EP["RoboMaster EP 真机\n(H.264 TCP 40921 + 麦轮/机械臂)"] <--> CTRL["Mac 控制服务 :8001\n(ep38 + Z3 C0-C5 + Action Witness)"]
    CTRL <--> APP["Mac 后端与中台 :8000\n(SQLite + LEDGER 3D 账本 + DataHub/EvalHub)"]
    APP -- "HTTP /find + luma 红线" --> INF["Windows RTX 5070 :8010\n(VramSlotManager 单槽位互斥 <= 10.5 GB)"]
    INF --> GDINO["Grounding DINO + DA-V2\n(按类阈值 0.19/0.35 · 191.1 ms)"]
    INF -. "单槽位切换 (0.0000 GB 泄漏)" .-> DART["DART / SAM3 (.venv-dart)\n(环境已就绪 · 待 sam3.pt)"]
    APP -- "LLM_API_BASE (独立槽位)" --> BEL["Betelgeuse :8088\n(Qwen4-35B-A3B + DFlash2 · 33.8 tok/s)"]
```

---

## 二、核心实验实测结果与可视化图表

### 2.1 F1 单目跨材质测距基线复核（30 点瓷砖 / 木地板，锁定基准零污染）

通过 ReproBridge（`scripts/repro_all_metrics.py`）对只读锁定标定集（`data/ep_ranging/calibration_lock.json`，SHA-256 `946d9b1c4a309534`）逐位复算，确认三类标定方法结果完全可复现：

- **Method A（固定针孔）**：`145.37%` AbsRel
- **Method B（地平面统一 / 分材质）**：统一 `12.65%`；分材质瓷砖 `2.42%`（`n=15`）、木地板 `3.64%`（`n=15`）
- **Method C（Depth Anything V2 跨材质）**：**`4.12%` AbsRel**，`RMSE = 0.169 m`

![图 1：F1 30 点跨材质单目测距残差分布与 Method A/B/C 误差对比](paper_figures/fig1_ranging_residuals.png)

---

### 2.2 F2 开放词汇多臂帕累托与按类别阈值救回收纳包（GT30，87 计分框）

修复 `backend/ml.py` 固定单阈值 `@0.30` 与 `services/infer/server.py` 提示词漂移（统一 `收纳包 -> "pouch . zipper case . backpack"`，落地按类别阈值 `pouch/zipper case=0.19`、`water bottle/box=0.35` 并同步 `text_threshold`）后，在同份锁定 `gt30_gt.jsonl` 上复算对比：

| 检测臂 / 阈值配置 | 稳态延迟 (ms/帧) | 类别感知 mAP@0.5 | 收纳包召回 (TP/33) | 收纳包 F1 | 水瓶召回 (TP/50) | 整体 Micro F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `gdino` 旧单类循环（Mac M6） | `1917.3` | `0.1998` | `0.00%` (0/33) | `0.0000` | `56.0%` (28/50) | — |
| `la` LocateAnything-3B（RTX 5070） | `3508.0` | `0.0688` | `9.09%` (3/33) | `0.0259` | `34.0%` (17/50) | — |
| `gdino_joint_5070` 固定 `@0.30`（Before） | `191.1` | `0.5153` | `9.09%` (3/33) | `0.1500` | `100.0%` (50/50) | `0.6441` |
| **`gdino_joint_5070` 按类阈值（After）** | **`191.1`** | **`0.5153`** | **`66.67%` (22/33)** | **`0.6111`** | **`100.0%` (50/50)** | **`0.7565` (+11.2 pp)** |
| `dart_5070`（DART / SAM3） | 待 `sam3.pt` 审批 | 待实测 | 待实测 | 待实测 | 待实测 | 待实测 |

![图 2：F2 开放词汇检测器延迟-mAP 帕累托前沿与按类别阈值救回收纳包对比](paper_figures/fig2_f2_pareto_frontier.png)

> 附：GT30 实拍帧三方检测画框对照证据图（旧单类循环 vs 同句竞争 + 跨类 NMS vs LocateAnything-3B）：

![附图：GT30 实拍帧检测框定性对照](../results/gt30_joint_compare.jpg)

---

### 2.3 方案二：LEDGER 第一视角持久 3D 物体记忆账本（合成基准 + 18 张真实巡检图）

融合已标定的 `4.12%` 单目测距与 `0.76 cm / 0.18°` 19 m 自动返航里程计，在 Mac `:8000` SQLite 增量建表 `object_ledger` 与 `object_observations`（原 9 表零改动），支持 `0.35 m` 同类去重 EMA 平滑、视锥连续 2 帧未见自动翻转 `moved_or_cleared`、身后物体保护及 `/api/assistant` 秒级查账与定向复巡。

| 评测维度 | 无持久记忆基线 | LEDGER 3D 合成 3 场景实测 | LEDGER 5070 真实巡检图实测（18 帧） |
| :--- | :---: | :---: | :--- |
| 重复检测去重 | `0%`（逐帧重复告警） | **`100.0%` (15/15)**（目标 `≥ 95%`） | 4 圈 14 帧 `27` 前景框 → **`17` 唯一 3D 实例（压缩 `37.0%`）**；走廊 4 帧 `19→19` 无误合并 |
| 3D 坐标回查误差 | 无法回答 | **均值 `1.92 cm` / P95 `4.64 cm`**（目标 `≤ 20 cm`） | 同角 `收纳包#1` 跨 4 圈稳定聚合并更新 4 次 |
| 移位/消失翻转 | 无法判定 | **F1 `100.0%`**（P=100%, R=100%） | 复访空视锥 2 帧精准翻转 `moved_or_cleared`（两序列均验真） |
| 查账耗时 / 复巡距离 | 重巡 `19.0 m` | **`0.34 ms` / `1.64 m`（省 `91.4%`）** | 4 圈查账 **`0.59 ms`**；走廊查账 **`0.46 ms`**，复巡 `2.51 m` |

![图 3：19 米闭环自动返航精度轨迹与 LEDGER 3D 持久物体记忆平面图](paper_figures/fig3_return_and_ledger_map.png)

---

### 2.4 加餐突破：F3 TidyBot 偏好归纳本地大模型升级（`Qwen4-35B-A3B` + `DFlash2`）

在 Windows RTX 5070 12 GB + 48 GB RAM 上部署 Betelgeuse `bel-server.exe`，实测加载 `Qwen4-35B-A3B-UD-IQ4_XS`（双分片均通过官方 HF LFS SHA-256 完整校验）+ `Qwen4-35B-A3B-DFlash2-MXFP4` 推测解码小模型（接受率 **`86%–91%`**，满载生成速度达 **`33.8 tok/s`**，GPU 温度 `32.9–38.9°C`，0 OOM），完成全量同口径对照并接入在线 `backend/ml.py` `tidy_rules()`：

| 评测基准 | 模型与部署方式 | 只看示例 (`examples_only`) | 先归纳再推断 (`summarization`) | 归纳净增益 | 单请求均时 / 关键亮点 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| TidyBot 96 英文场景 | 原论文云端 `text-davinci-003` | `78.5%` | `91.2%` | `+12.7 pp` | OpenAI 云端参考基线 |
| TidyBot 96 英文场景 | 本地 `Qwen2.5-3B-Instruct`（Before） | `46.9%` | `64.3%` | `+17.4 pp` | 本地 Transformers |
| **TidyBot 96 英文场景** | **本地 `Qwen4-35B-A3B` + `DFlash2`（After）** | **`66.9%` (+20.0 pp)** | **`91.5%` (+27.2 pp)** | **`+24.6 pp`** | **`9.64 s/req`；纯离线 12 GB 显卡首超论文 `91.2%`（59/96 满分）** |
| 自建 40 中文场景 | 本地 `Qwen2.5-3B-Instruct`（Before） | `88.3%` | `98.3%` | `+10.0 pp` | 本地 Transformers |
| **自建 40 中文场景** | **本地 `Qwen4-35B-A3B` + `DFlash2`（After）** | **`97.5%` (+9.2 pp)** | **`99.2%` (+0.9 pp)** | **`+1.7 pp`** | **`6.06 s/req`；39/40 场景满分（120 未见物品仅错 1 项）** |

![图 4：F3 TidyBot 96 英文与 40 中文场景模型升级对照（离线 Qwen4-35B 反超论文云端基线）](paper_figures/fig4_f3_tidybot_qwen4.png)

---

### 2.5 RTX 5070 162 帧暗光/模糊消融与 12 GB 单槽位显存互斥真卡压测

1. **162 帧暗光与运动模糊消融（`results/lowlight_blur_robustness_5070.json`）**：
   - 在 `dim_indoor`（`luma=39–45`）、`low_light`（`luma=16–19.5`）与 `dark_plus_blur` 退化下，按类别阈值全面领先固定 `@0.30`（`+4.9 ~ +12.1 pp`），9 px 运动模糊下 9 图目标召回保持 `100%` 且深度漂移仅 `4.7%`。
   - **诚实负结果与闭环修复**：极暗档 `very_dark`（`luma < 11`）下，Depth Anything V2 相对深度漂移飙升至 **`26.4%–70.8%`**，且水瓶置信度跌入 `0.30–0.34` 导致按类阈值 `0.35` 略低于固定 `0.30`（`4/9 vs 5/9`）。据此已在 `backend/ml.py` 落地 `assess_frame_illumination()` 并在 `/find` 实时透出 **`luma < 20` 停行/补光告警红线**。
2. **12 GB 单槽位显存互斥 2 轮真卡压测（`results/vram_mutex_5070_bench.json`）**：
   - 常驻 `Depth-Anything-V2-Small`（`0.101 GB`），交替加载推理 `grounding-dino-tiny`（`0.745 GB`）与 `Qwen2.5-3B fp16`（`5.955 GB`）完整 2 轮：进程峰值显存 **`allocated = 5.963 GB / reserved = 6.117 GB ≤ 10.5 GB`**，每次卸载真实回收 **`5.854 GB`**，跨轮显存泄漏 **`0.0000 GB`**，热切回 Grounding DINO 仅 `679–705 ms`。

![图 5：RTX 5070 6 档暗光/模糊退化与 DA-V2 深度红线（左）及 12 GB 单槽位显存互斥 2 轮零泄漏曲线（右）](paper_figures/fig5_5070_robustness_vram.png)

---

### 2.6 方案三 & 守卫一：Sim2Real 20 场景三材质边界压测与 Action Witness 幂等回滚

在 `SimControlAdapter`（对齐 `:8001` 与 `robomaster_ros`，注入瓷砖 `mu=0.45`、木地板 `0.55`、地毯 `0.70` 物理摩擦与测距噪声）上完成 20 组边界场景闭环压测（`results/sim2real_stress_report.json`），并将 `Action Witness` 接入 `auto_grasp.py` 与 `obstacle_avoid.py`：

| 压测维度（20 场景） | 仿真闭环通过率 | 真 Z3 校验 / 越界 | 碰撞次数 | 幂等回滚验真 (`undo_verified`) | 真机受控迁移抽测 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `obstacle_avoid` 窄通道绕障与回归（8 场景） | **`8/8 (100%)`** | 0 越界 | **`0`** | `1/1` | 待现场抽测 (`0/5`) |
| `auto_grasp` 视觉伺服对准与夹取（7 场景） | **`7/7 (100%)`** | 0 越界 | **`0`** | `2/2` | 待现场抽测 (`0/5`) |
| 急停 / 低电 / 队列满 / Z3 边界注入（5 场景） | **`5/5 (100%)`** | 0 越界（共 128 次真 Z3） | **`0`** | `1/1` | 待现场抽测 (`0/5`) |

---

## 三、诚实负结果、外部卡点与下周（2026-12-22 前）收口清单

### 诚实边界与负结果记录
1. **极暗照度深度失真**：`very_dark`（`luma < 11/255`）下 DA-V2 深度相对漂移高达 `26.4%–70.8%` 且按类阈值对水瓶召回略低于 `0.30`，已直接转化为线上 `luma < 20` 停行/补光安全告警。
2. **Z3 制动包络边界校核**：Sim2Real 初版瓷砖 `v=0.55 m/s, d=0.46 m` 被真 Z3 判定为 `SAT`（物理公式计算 `d_safe=0.39 m > d_stop=0.32 m`），复核后收紧至 `v=0.60 m/s, d=0.30 m` 精准触发 `C2_BRAKING_DISTANCE_ENVELOPE` 拦截，反向验证了 Z3 契约的物理严谨性。
3. **DART 第三臂权重门控**：独立 `.venv-dart`（RTX 5070 CUDA 12.8 + `mkturkcan/DART` + `triton-windows` + `decord`）已就绪并通过实卡冒烟，但上游 `facebook/sam3`（`sam3.pt`）在 Hugging Face 开启了 `gated=manual` 人工审批，未伪造任何 DART 指标或掩码测距实测点。

### 剩余仅有的 2 项收口动作（详见 `docs/real_robot_validation_checklist.md`）
1. **DART 权重解锁（纯电脑约 5 分钟）**：完成 Hugging Face `facebook/sam3` 访问审批并将 `sam3.pt` 置入 `models/sam3/sam3.pt` 后，执行手册第一节一键命令补跑 GT30 第三臂与掩码底边测距消融，自动把图 2 的绿色虚线目标区升级为 DART 真实实测点。
2. **护膝单次真机受控抽测（回实验室约 25 分钟，一次落位少弯腰）**：按手册第二节完成 Sim2Real 5 轮真机抽测（绕障×2 + 抓取×2 + 急停/幂等回滚×1）、LEDGER 真机两回合消失翻转与地垫/弱光 10 点测距补采。

---

## 四、可复现性门禁与提交节律核验

- **提交节律**：`2026-12-13`（6 次）→ `2026-12-14`（3 次）→ `2026-12-15`（3 次），共 12 次均衡小步提交，全部推送至 `origin/feat/tech-integration-202612`。
- **会话脱敏归档**：`agent-sessions/` 已完整覆盖 `2026-12-02`、`12-05`、`12-08`、`12-13`、`12-14`、`12-15`（敏感词审计 0 泄露）。
- **一键验收命令与当前结果**：
  - `python scripts/verify_epcare_z3_mutants.py` → **`z3 可用: True`，`10/10` 击杀**
  - `python scripts/repro_all_metrics.py` → **`ALL_CHECKS_OK=True`（`0.84 s`）**
  - `pytest -q tests/test_epcare.py tests/test_dart_integration.py tests/test_object_ledger.py tests/test_sim2real_stress.py` → **`63/63 PASSED`**
  - 锁定基准 `data/ep_ranging/calibration_lock.json` 与 `submission/2026-12-01/evidence/gt30_gt.jsonl` → **零改动**
