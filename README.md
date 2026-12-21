# EPCare · 基于 RoboMaster EP 的居家地面巡检整理机器人

> [!WARNING]
> **试验分支 · 暗光保护 B · 真机未验证**
> 仅完成离线回归和仿真。真机验收通过前不合入 `main`。
> [查看验收单](docs/low_light_verification_20261222.md) · [离线结果](docs/low_light_offline_20261222.json) · [项目对话](agent-sessions/2026-12-22/codex-epcare-2026-12-22.md)

> **毕设题目**：基于单目深度估计、开放词汇视觉定位与大模型偏好归纳的居家地面巡检整理机器人系统设计与实现  
> **最后梳理**：`2026-12-22`（W1–W9 离线/双机协同/前沿技术融入已全量合入 `main`，洁净克隆 **70/70 pytest 全绿** + **真 Z3 10/10** + **ReproBridge 0.76s 一键复算**）  
> **审阅导航**：请先看 [PROJECT_INDEX.md](PROJECT_INDEX.md)（按角色/审阅目的整理的快速索引）与 [docs/progress_report_20261215.md](docs/progress_report_20261215.md)

面向独居老人家庭与养老机构的居家地面巡检整理机器人系统：RoboMaster EP 按路线自主巡检房间，结合单目深度估计、开放词汇目标检测与持久 3D 物体记忆账本识别地面绊倒隐患（水瓶、收纳包、纸箱、电线、水渍、大件障碍），在 **Z3 SMT 形式化安全契约（C0–C5）** 与 **动作前状态见证/幂等回滚** 保护下执行自主视觉伺服抓取、大件绕障与原点精准返航，并基于本地大模型归纳家庭收纳习惯与支持中文自然语言时空问答。

---

## 一、系统总体架构（双机异构协同）

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                     用户交互层（Web 12 页工作台 / CLI / MCP / Android）         │
│  Browser :8000 (驾驶舱/巡检/找物/收纳进化/数据中台/评估中台/Z3沙盒/安全自检)     │
│  CLI: cli/epcare.py   |   MCP: mcp/epcare_mcp.py   |   Android: feat/android-app │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │ HTTP / Cookie / 安全头 / 防爆破限流
┌──────────────────────────────────────▼───────────────────────────────────────┐
│                  业务与记忆编排后端 :8000（backend/, Python 3.12 ai312）         │
│  • app.py + db.py (SQLite WAL: 任务/告警/标定/规则版本/审计/LEDGER 3D 账本)     │
│  • z3_ep_safety_verifier.py (C0–C5 形式化门控) + action_witness.py (幂等回滚)   │
│  • auto_grasp.py (视觉伺服抓取) + obstacle_avoid.py (大件三扇区绕障回中线)       │
│  • object_ledger.py (第一视角 3D 记忆/视锥消失翻转/定向复巡)                     │
│  • frame_dedup.py (纯 CPU dHash 去重) + contact_sheet.py (4×3 12 宫格图鉴)     │
│  • ml.py (按类阈值 + 5层前景门控 + luma<20 暗光红线) + security_hygiene.py      │
└──────────────────┬───────────────────────────────────────────┬───────────────┘
                   │ 仅回环 127.0.0.1:8001                      │ LAN + X-API-Key (常量时间)
┌──────────────────▼─────────────────────────┐  ┌──────────────▼───────────────────────────────┐
│  机器人控制服务 :8001（Mac mini / 本机）     │  │  GPU 异构推理节点（Windows RTX 5070 12GB）    │
│  services/control/{driver,server}.py       │  │  • :8010 services/infer/server.py            │
│  • RealEPDriver / ReplayDriver             │  │    VramSlotManager 单重模型显存互斥 (≤10.5GB) │
│  • 40Hz 线性速度闭环 + 全局 target_yaw 锁死  │  │    Depth Anything V2-S (常驻 0.10GB)         │
│  • TCP 40921 裸 H.264 PyAV 解码 + MJPEG     │  │    Grounding DINO / DART (SAM3 .venv-dart)   │
│  • 有界队列 (QMAX=2) + 急停 423 + 心跳保活   │  │  • :8088 Betelgeuse Qwen4-35B-A3B-IQ4_XS     │
│          │ STA Wi-Fi / 40921 / 40923        │  │    (DFlash2 推测解码，96-EN 91.5% / 40-ZH 99.2%)│
│          ▼ RoboMaster EP 真机               │  └──────────────────────────────────────────────┘
└────────────────────────────────────────────┘
```

---

## 二、核心能力与全量实测指标总览

| 维度 | 核心方法与工程实现 | 关键实测指标（均由脚本实测生成） | 复现脚本与证据 |
|---|---|---|---|
| **F1 单目深度与跨材质测距** | Depth Anything V2 (NeurIPS 2024) + 地平面/深度融合标定（`calibration_lock.json`, `alpha_fuse=0.25`） | NYU-D `AbsRel 0.0624 / δ1 0.954`（论文 `0.053 / 0.973`）；DA-2K `94.78%`（论文 `95.3%`）；**30 点跨材质（瓷砖+木地板）留出集：方法 C `AbsRel 4.12% / RMSE 0.169m / δ1 1.00`** vs 方法 B `12.65%` vs 方法 A `145.37%` | `scripts/eval_ep_ranging.py`、[fig1](docs/paper_figures/fig1_ranging_residuals.png) |
| **F2 开放词汇定位与多臂帕累托** | Grounding DINO 同句竞争 + 跨类 NMS + **按类阈值**（`pouch=0.19`, `bottle/box=0.35`）+ 5 层前景门控；对照 **DART (SAM3)** & LocateAnything-3B | COCO `AP 40.8`；RefCOCO `52.9 / 55.5 / 43.5%`；**EP GT30 类别感知 `mAP@0.5`：`0.1998 → 0.5153`（5070 `191.1ms`）**；按类阈值救回收纳包召回 **`9.09% → 66.67%`**、Micro F1 **`0.6441 → 0.7565` (+11.2pp)**；DART SAM3 实卡 `1008px` `mAP 0.3075`（均时 **`398.6ms`** / 稳态 `397.1ms`, `3.90GB`，全面超越 LocateAnything `0.0688 @ 3508ms`，亦诚实记录远距小收纳包不及调优 GDINO） | `scripts/eval_det_gt.py`、[fig2](docs/paper_figures/fig2_f2_pareto_frontier.png)、[fig6](docs/paper_figures/fig6_dart_ablation_and_mask.png) |
| **F3 家庭收纳偏好归纳与进化** | TidyBot (Autonomous Robots 2023) + 本地 **Qwen4-35B-A3B** (Betelgeuse + DFlash2) + Seen≥3 硬规则 + 影子金丝雀回滚 | **TidyBot 96 英文场景**：`Qwen2.5-3B` `64.3%` → **`Qwen4-35B-A3B` `91.5%`（+27.2pp，消费级 12GB 离线首超原论文 `91.2%`）**；**中文 40 场景**：`98.3%` → **`99.2%`**（39/40 满分） | `scripts/eval_tidybot.py`、[fig4](docs/paper_figures/fig4_f3_tidybot_qwen4.png) |
| **LEDGER 3D 物体记忆账本** | 第一视角相机反投影 + 0.35m 同类 EMA 融合 + 连续 2 帧空视锥消失翻转 + 定向复巡 | 注入 4.12% 测距 + 0.76cm 里程计噪声实测：**去重 `100.0%`、3D 误差 `1.92 cm`、消失翻转 F1 `100.0%`、问答 `0.33 ms`、定向复巡省里程 `91.4%`**；18 张真拍巡检图实测跨 4 圈稳定合并（压缩 `37.0%`） | `scripts/eval_ledger_3d_memory.py`、[fig3](docs/paper_figures/fig3_return_and_ledger_map.png) |
| **安全契约、鲁棒性与控制闭环** | Z3 SMT 动作前门控（C0–C5）+ Action Witness 幂等回滚 + Sim2Real 20 场景 + 5070 162 帧暗光/模糊消融 + 显存互斥 | **真 Z3 变异体 `10/10` 击杀**；**Sim2Real `20/20`（128 次 Z3 0 越界、0 碰撞、4/4 回滚验真）**；**19m 真机返航偏差 `0.76 cm`（`#59`）**；5070 显存互斥峰值 `6.12 GB`、跨轮泄漏 **`0.0000 GB`**；沉淀 **`luma < 20` 暗光红线门控**（防极暗深度漂移 `26%–71%`） | `scripts/verify_epcare_z3_mutants.py`、[fig5](docs/paper_figures/fig5_5070_robustness_vram.png) |
| **W9 工程质量与安全卫生** | 洁净克隆惰性导入 + 纯 CPU 64-bit dHash 去重 + 4×3 12 宫格图鉴 + LAN 安全卫生加固 | **洁净克隆（无 `third_party/`、`models/`）`pytest` `70/70` 全绿**；`check_lan_security.py` 0 失败（常量时间鉴权、CORS 收敛、HTTP 安全头、`/api/login` 429 限流、`:8001` 仅回环） | `scripts/check_lan_security.py`、`tests/test_w9_features.py` |

---

## 三、300 DPI 核心实测图表（`docs/paper_figures/`）

仓库内置 `scripts/plot_paper_figures.py`，可直接从 `results/*.json` 一键重绘以下 6 组 300 DPI PNG 与矢量 PDF 图表：

- `fig1_ranging_residuals.{png,pdf}`：F1 30 点跨材质测距残差（方法 A / B / C）
- `fig2_f2_pareto_frontier.{png,pdf}`：F2 多检测臂速度–精度帕累托前沿 + 按类阈值救回收纳包对比
- `fig3_return_and_ledger_map.{png,pdf}`：19m 精准返航（`0.76cm`）与 LEDGER 3D 物体记忆平面图
- `fig4_f3_tidybot_qwen4.{png,pdf}`：F3 TidyBot 本地 `Qwen4-35B-A3B` 96 英文（`91.5%`）与 40 中文（`99.2%`）对比
- `fig5_5070_robustness_vram.{png,pdf}`：5070 162 帧暗光/模糊消融、`luma < 20` 深度漂移红线与 12GB 单槽位显存互斥曲线
- `fig6_dart_ablation_and_mask.{png,pdf}`：DART (SAM3) 8 组分辨率/提示词消融与 9 图掩码底边接触点消融

---

## 四、演进里程碑（W1–W9）与诚实边界

- ✅ **W1–W3（10/18–11/08）**：修复 EP 机械臂 1 号舵机过载、攻克 macOS TCP 40921 裸 H.264 PyAV 解码、复现 F1/F2/F3 三大顶会基准、建成双进程控制/Web/CLI/MCP 骨架；
- ✅ **W4–W5（11/09–11/17）**：根治 36 并发堆积卡死（有界队列 `QMAX=2` + 429）、验证舵机 20 步误差 `1.55mm`、构建 30 帧 EP 人工 GT 与 9 点测距标定、部署 5070 远程推理与 LocateAnything-3B 对照；
- ✅ **W6–W7（11/29–12/08）**：落地 `--by-class` 评测与多类同句竞争 NMS（`mAP 0.5155`）、双中台（DataHub + EvalHub + Z3 沙盒）、30 点跨材质测距（`4.12%`）、5 层前景/自爪过滤、19m 自动返航（`0.76cm`）与双视角急停录屏；
- ✅ **W8（12/12–12/15）**：落地按类阈值救回收纳包（`9.09% → 66.67%`）、DART (SAM3 官方 `sam3.pt`) 全量 8 组消融与掩码接触点验证、LEDGER 3D 物体记忆账本、Action Witness 幂等回滚、Sim2Real 20 场景压测、5070 显存互斥与 162 帧暗光消融、本地 `Qwen4-35B-A3B` F3 首超论文（`91.5%`）、ReproBridge 与 6 组 300 DPI 图表；
- ✅ **W9 无小车周收口（12/19–12/22）**：修复洁净克隆 `eval_tidybot.py` 导入 Bug、全仓对齐 SAM3 `398.6 ms` 口径、落地纯 CPU dHash 去重 + 12 宫格图鉴 + 局域网安全卫生加固与实时控制台新交互、完成隔离洁净克隆 `70/70` 验真并合入 `main`；另在独立分支 `feat/android-app` 完成手机热点直连 EP 的原生 Kotlin 安卓客户端骨架与 15/15 单测；
- ⏳ **待返车后补齐的物理真机项（绝不伪造数据）**：
  1. `auto_grasp`（5 轮）、`obstacle_avoid`（5 轮）、遮光 `luma < 20` 拦截（5 轮）与急停幂等回滚真机实拍抽查（编排脚本已就绪：[scripts/real_robot_w9_runner.py](scripts/real_robot_w9_runner.py)）；
  2. 真实弱光 / 地垫测距补采并经 DataHub 金丝雀门禁更新标定；
  3. LEDGER 3D 两回合真机实拍验证与真机/活控制台同框实操视频补录；
  4. `feat/android-app` 打包真实 APK 并实机联调。

---

## 五、快速启动与一键全量验真

### 1. 启动活控制台（无需真机即可在 `replay` 模式完整演示）

**Windows（PowerShell）**：
```powershell
# 窗口 1：控制服务回放模式 (:8001，仅绑定 127.0.0.1)
.\ai312\Scripts\python.exe services\control\server.py --mode replay

# 窗口 2：Web 控制台 (:8000，开启 LEDGER 3D)
$env:ENABLE_LEDGER_3D = "1"
.\ai312\Scripts\python.exe backend\app.py
```

**macOS / Linux**：
```bash
bash start.sh replay          # 或 bash start.sh real（真机 STA 模式）
# 浏览器打开 http://127.0.0.1:8000
# 演示账号：admin/admin123 · caregiver1/care123 · family1/family123
```

#### 暗光保护 B 的离线试验

使用同一版本的 Web 后端和控制服务。控制台的“亮度检测”只测分类。要复测动作拦截和断点续行，可在安装测试依赖后执行 `python -m pytest -q tests/test_low_light.py`。测试使用回放、模拟底盘与隔离数据库，无需真机。

- **触发**　沿用整帧平均亮度阈值。`luma < 20` 中止自主任务，`20 ≤ luma < 45` 显示弱光，`luma ≥ 45` 正常。缺失、解码失败或真机解码帧超过 1 秒也拦截自主动作。手动接管仍受急停、电量和限幅约束。
- **复核**　补光后在控制台点击“补光后重新感知”。检查新画面和设备反馈。巡检、避障和返航会重扫前方通道。侧后方和整段路线仍需人工核实。点击“确认现场并从断点继续”后再复测一次。确认限同一账号、30 秒内、一次有效。光线恢复不会触发移动。
- **底盘**　整段完成后只续走未执行部分。中途停车用动作起点与停车后的两次新里程读数，沿指令方向投影求余程，转动用有符号航向差。禁止用时间推算。里程不确定或绕障后偏离原路线时需手动接管。遇到未核实的半段位移，需重新定位并重设基准点后再返航。
- **抓取**　开启 `ENABLE_LEDGER_3D=1`，保持同一基准点。新画面需有唯一可抓取目标，并与 LEDGER 中近期、在场、同类别的位置记录唯一匹配。复核帧不写回账本。编号相同也不能证明实物相同，需人工核对。机械臂或夹爪已经动作时只提供画面、反馈和接管建议，不自动收臂、张爪或重放。已发给 SDK 的单步机械臂动作可能完成。
- **断点**　单个 Web 进程只在内存保留最近一次中断的断点。重启、切换连接、接管移动或重设基准点后，不使用旧断点。任务记录中的检查结果只用于追溯。

试验参数尚待真机标定。位姿读数最多允许滞后 0.25 秒，两次停车读数相差至多 5 毫米、0.5°。直线横向偏差上限 3 厘米、航向偏差上限 3°。续行前允许相对停车位置变化至多 2 厘米、2°。离线测试只能核实指令与计算过程，无法测出实车制动距离、轮胎打滑或物品是否夹牢。

### 2. 洁净克隆一键验收（4 条门禁命令）

```bash
# 1) 全量单元测试（无需 third_party/ 与 models/）
pytest -v tests/

# 2) 真 Z3 动作前安全契约 10/10 变异体击杀
python scripts/verify_epcare_z3_mutants.py

# 3) ReproBridge 一键复算全部 6 大套件指标（~0.8s）
python scripts/repro_all_metrics.py

# 4) 局域网安全卫生自检（0 FAIL）
python scripts/check_lan_security.py
```

### 3. CLI 与 MCP

- **CLI**：`python cli/epcare.py status | find "水瓶" | depth --image x.jpg --out d.png | patrol --room 客厅 --dry-run | tidy-rules --household f.txt | eval`
- **MCP**：`python mcp/epcare_mcp.py`（stdio JSON-RPC）

---

## 六、分支拓扑与仓库目录结构

### 分支说明
- `main`（默认主线）：W1–W9 全部验证通过的主干代码、论文图表、复现脚本与证据归档（洁净克隆 `70/70` 全绿）；
- `feat/tech-integration-202612`：W8–W9 前沿技术融入开发分支（已 `--no-ff` 完整合入 `main`）；
- `feat/android-app`：独立手机热点直连 EP 的原生 Android（Kotlin）客户端分支（含本地 WebBundle 构建脚本与 GitHub Actions APK 构建流，保持与主线解耦）。

### 目录总览
```text
epcare/
├── README.md                    项目总览、架构图、指标表与快速开始
├── PROJECT_INDEX.md             GitHub 审阅与答辩全量索引
├── REPRO.md / LESSONS.md        环境与评测复现手册 / 工程错题本
├── start.sh / tests_smoke.sh    一键启动与端到端冒烟测试脚本
│
├── services/
│   ├── control/                 机器人控制服务 (:8001, ep38)
│   │   ├── driver.py            RealEPDriver / ReplayDriver、40Hz 线速/航向闭环、TCP40921 解码
│   │   └── server.py            有界动作队列 (QMAX=2)、急停 423、安全护栏、异步 MJPEG 流
│   └── infer/server.py          RTX 5070 推理服务 (:8010, 常量时间鉴权/CORS/GDINO/DART/Depth)
│
├── backend/                     Web 业务后端 (:8000, Python 3.12 ai312)
│   ├── app.py / db.py           FastAPI 主服务（安全头/限流/12页 API）与 SQLite WAL 存储
│   ├── ml.py / ranging_calib.py DA-V2 + GDINO 按类阈值/5层前景过滤/luma<20红线 + 标定测距
│   ├── dart_detector.py         DART (SAM3) 封装 + 掩码接触点提取 + 12GB 单槽位 VramSlotManager
│   ├── object_ledger.py         LEDGER 第一视角 3D 物体记忆账本 + 视锥消失翻转 + 定向复巡
│   ├── z3_ep_safety_verifier.py Z3 SMT 动作前安全契约校验器（C0–C5）
│   ├── action_witness.py        动作前状态见证（action_witness.jsonl）与故障幂等回滚
│   ├── auto_grasp.py            视觉伺服自主识别对准与分段安全抓取闭环
│   ├── obstacle_avoid.py        大型障碍走廊投影、三扇区深度净空与绕障回中线闭环
│   ├── frame_dedup.py           纯 CPU 64-bit dHash 流式/批量多帧去重
│   ├── contact_sheet.py         纯 CPU 4×3 12 宫格图鉴（含照度与暗光红线徽章）
│   ├── security_hygiene.py      常量时间密钥比对、CORS 收敛、登录防爆破限流与仓库安全自检
│   └── static/                  模块化 12 页前端工作台（index.html / app.css / app.js）
│
├── tests/                       pytest 测试，含暗光中断和续行回归验证
│   ├── test_epcare.py           核心安全/DataHub/EvalHub/控制/抓取/避障/按类阈值单测
│   ├── test_dart_integration.py DART 掩码接触点、显存互斥与推理路由单测
│   ├── test_object_ledger.py    LEDGER 3D 投影、去重、视锥翻转与定向复巡单测
│   ├── test_sim2real_stress.py  Sim2Real 20 场景回归门禁
│   └── test_w9_features.py      洁净克隆导入、SAM3 口径、去重、12 宫格、安全卫生与 W9 编排单测
│
├── cli/epcare.py                命令行工具
├── mcp/epcare_mcp.py            MCP Server (stdio)
├── scripts/                     评测、ReproBridge、300 DPI 出图、Sim2Real、安全自检与真机编排脚本
├── data/                        中文场景配置、标定锁定参数（calibration_lock.json / camera_fov_lock.json）
├── results/                     各阶段评测 JSON/MD、ReproBridge 汇总与对比证据图
├── docs/                        技术报告草稿、6 组 300 DPI 论文图、W9 录屏与护膝真机验收手册、工作日志
├── submission/                  历周正式提交包（10/27 – 12/08）
├── archive/                     历史里程碑本地归档快照
└── agent-sessions/              脱敏后的双主机 AI 编程对话归档（10/20 – 12/21，含 INDEX.md）
```

> **不入库内容（受 `.gitignore` 保护）**：大模型权重与缓存（`models/`、`cache/`）、上游第三方源码（`third_party/`）、独立虚拟环境（`ai312/`、`ep38/`、`.venv-dart/`）、大体积视频（`.mp4`）、运行日志（`logs/`）、密钥与配网二维码（`.env`、`db/secret`、`ep_sta_qrcode.png`）。
