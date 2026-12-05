# EPCare · 基于 RoboMaster EP 的居家地面巡检整理机器人

> **毕设题目**：基于单目深度估计、开放词汇视觉定位与大模型偏好归纳的居家地面巡检整理机器人系统设计与实现  
> **GitHub 审阅导航**：请先看 [PROJECT_INDEX.md](PROJECT_INDEX.md)（按角色/审阅目的整理的快速索引）

给独居老人家庭和养老机构用的地面巡检整理机器人：RoboMaster EP 按设定路线巡检房间，用摄像头找出地上容易绊倒人的杂物并估算安全距离，能捡的用机械爪按这户人家的习惯归位，捡不了的（电线、水渍、大件）拍照告警，还能听懂中文「帮我找一下水瓶/药盒」并定位或自动巡检返航。

---

## 一、核心能力与实测指标总览

| 模块 | 复现/采用方案 | 关键实测指标 | 说明与复现入口 |
|---|---|---|---|
| **F1 单目深度与标定测距** | Depth Anything V2 (NeurIPS 2024) + 地平面/深度融合标定 (`calibration_lock.json`) | NYU-D `AbsRel 0.0624 / δ1 0.954`（论文 `0.053 / 0.973`）；DA-2K `94.78%`（论文 `95.3%`）；**30 张跨材质（瓷砖+木地板）留出测试：方法 C（DA-V2）`AbsRel 4.12% / δ1 1.00`** vs 方法 B `12.65%`（单瓷砖 `2.42%` / 单木地板 `3.64%`）vs 方法 A `145.37%` | `scripts/eval_depth_nyu.py`、`scripts/eval_ep_ranging.py`、[30点报告](submission/2026-12-08/evidence/ranging_30pt_2026-12-05.md) |
| **F2 开放词汇视觉定位** | Grounding DINO (ECCV 2024) + 多类别同句竞争 Prompt + 跨类 NMS + 5 层前景/自爪门控（对照 LocateAnything-3B） | COCO 全量 `AP 40.8`（前 500 张 `43.4`）；RefCOCO `val 52.9% / testA 55.5% / testB 43.5%`；**30 帧 EP 实拍 GT 类别感知 `mAP@0.5`：`0.1998 → 0.5155`（2.58×）**，收纳包 `0/33 → 23/33`，`纸箱→水瓶` 误命中 `18 → 0`，耗时 `1958.9ms → 630.2ms`；**5 层前景/自爪过滤剔除 `67.6%` 背景框、压减 `88.2%` 非抓取干扰，Top-1 前景命中 `25% → 100%`** | `scripts/det_run.py`、`scripts/eval_det_gt.py --by-class`、[GT对比图](results/gt30_joint_compare.jpg)、[前景过滤证据](submission/2026-12-08/evidence/bg_filter_verification_2026-12-05.md) |
| **F3 收纳偏好归纳与进化** | TidyBot (Autonomous Robots 2023) + 纠偏 Seen≥3 硬规则 + 影子金丝雀回滚 | 96 场景 `46.9% / 64.3%`（本地 Qwen2.5-3B）；中文 40 场景 `88.3% / 98.3%`；网页端支持纠偏录入、影子金丝雀门禁进化与一键回滚 | `scripts/eval_tidybot.py`、网页「🏠 家庭收纳习惯」 |
| **安全契约与真机控制闭环** | Z3 SMT 动作前契约（C0–C5）+ 线性 `drive_speed` 40Hz 闭环 + 全局航向锁死 + 基准点自动倒推返航 | Z3 变异体 **`10/10` 击杀**；`pytest` **`30/30` 全绿**；19m 长路线单程自动返航实测回原点偏差 **`0.76cm`（`#59`，航向差 `0.18°`）**、`1.02cm`（`#60`）；急停 `<50ms` 刹停 + `423` 强制拦截 | `scripts/verify_epcare_z3_mutants.py`、`tests/test_epcare.py`、[真机验证证据](submission/2026-12-08/evidence/patrol_estop_verification.md) |

---

## 二、阶段进展里程碑（2026-10-18 – 2026-12-05）

- ✅ **第 1–3 周（复现与骨架）**：修复 EP 机械臂 1 号舵机过载、攻克 macOS 裸 H.264 TCP 40921 + PyAV 原生解码、完成 F1/F2/F3 全量基准复现（NYU-D / DA-2K / COCO / RefCOCO / TidyBot），建成双进程控制/后端/Web/CLI/MCP 系统骨架；
- ✅ **第 4–5 周（真机稳定性与数据采集）**：复现并根治 36 并发指令堆积卡死（有界队列 + 429），验证舵机 20 步误差 `1.55mm`，完成 30 帧 EP 人工 GT 标注与 9 点实拍测距标定闭环、5070 远程推理与 LocateAnything-3B 跨机对照；
- ✅ **第 6–7 周（双中台 + 算法升级 + 真机闭环 + 单测）**：
  - 落地 **`--by-class` 类别感知评测**，修复单类循环盲区，`mAP@0.5` 提升至 **`0.5155`**；
  - 建成 **数据中台（测距标定滑块/金丝雀/A-B-C 对比/一键抓拍）**、**评估中台（30 帧 3 路画框竞技场 + Z3 C0–C5 实时沙盒）** 与 **TidyBot 纠偏进化回滚闭环**；
  - 重构 **模块化高性能 Web GUI**（`index.html + app.css + app.js`）与底层控制链路：线性速度闭环、全局 `target_yaw` 航向锁死、巡检基准点与单程自动倒推返航（`reverse` / `turn_back`）+ 末尾全向精微对准（`0.76cm`）、按任务时间分文件夹自动定时抓拍、非阻塞防堵转机械爪；
  - 完成 **30 张跨材质测距实拍（瓷砖 15 + 木地板 15）与 A/B/C 残差对比**，实证方法 C（DA-V2）跨材质 `4.12%` 显著优于单一地平面 `12.65%`，已更新 `calibration_lock.json`（`alpha_fuse=0.25`）；
  - 落地 **`30/30` `pytest` 单元测试**（含 5 层前景/自爪安全过滤验证），完成 **双视角真机巡检 + 急停验证录屏与证据归档**（`submission/2026-12-08/evidence/`）；
- ⏳ **待补项**：Windows 5070 主机补导 `11/30` 会话归档（详见 [docs/handoff_week7_2026-12-05.md](docs/handoff_week7_2026-12-05.md)）；后续有暗光条件可继续追加夜晚测距样本。

---

## 三、快速启动与验证

### 1. 启动系统（网页 12 页 + 控制服务 + 后端）

```bash
bash start.sh replay     # 回放模式（开发/演示，不动真机）：控制服务 :8001 + 后端 :8000
bash start.sh real       # 真机模式（STA 组网，EP 需与主机在同一 Wi-Fi）
# 浏览器访问 http://127.0.0.1:8000
# 演示账号：admin/admin123 · caregiver1/care123 · family1/family123
```

12 个网页模块：**数据看板、实时驾驶舱（6 项遥测 HUD / 档位 / 键盘与机械臂遥控 / 一键抓拍 / 设基准点）、巡检与返航（基准点 / 单程自动倒推返航 / 2D 轨迹画布 / 定时抓拍相册）、找东西、家庭收纳习惯（TidyBot 纠偏进化回滚）、房间与地标、告警中心、数据中台、评估中台（双模型竞技场 + Z3 沙盒）、复现评测、设备与安全、审计日志** + 可折叠侧边栏助手。

### 2. 一键运行测试与核验

```bash
# 1) 30 项全量单元测试（无需真机即可跑）
ai312/bin/pytest -v tests/test_epcare.py

# 2) Z3 动作前安全契约 10/10 变异体验证
ai312/bin/python scripts/verify_epcare_z3_mutants.py

# 3) 30 帧 GT 类别感知评测复算
ai312/bin/python scripts/eval_det_gt.py \
  --gt submission/2026-12-01/evidence/gt30_gt.jsonl \
  --det results/det_gdino_gt30.jsonl results/det_gdino_joint_gt30.jsonl results/det_la_30.jsonl \
  --iou 0.5 --ignore-label 其他 --by-class --out results/gt_eval.md

# 4) 运行日志全量分析汇总
ai312/bin/python scripts/analyze_logs.py
```

### 3. CLI 与 MCP

- **CLI**：`ai312/bin/python cli/epcare.py status | find "水瓶" | depth --image x.jpg --out d.png | patrol --room 客厅 --dry-run | tidy-rules --household f.txt | eval`
- **MCP**：`ai312/bin/python mcp/epcare_mcp.py`（stdio JSON-RPC）
- **冒烟测试**：`bash tests_smoke.sh`（需先 `start.sh replay`）

---

## 四、仓库目录结构

```text
epcare/
├── README.md                    项目总览与快速开始
├── PROJECT_INDEX.md             GitHub 审阅导航索引（最新提交、核心文档与证据入口）
├── REPRO.md / LESSONS.md        环境与评测复现手册 / 工程错题本
├── start.sh / tests_smoke.sh    一键启动与端到端冒烟测试脚本
│
├── services/control/            机器人控制服务 (:8001, Python 3.8 ep38)
│   ├── driver.py                RealEPDriver / ReplayDriver、40Hz 线性速度与航向锁死闭环、防堵转机械爪、TCP40921 解码
│   └── server.py                有界动作队列、安全护栏（急停/限速/低电量/转向补偿）、异步 MJPEG 流
├── services/infer/              5070 远程推理服务 (:8010, GDINO + Depth + LocateAnything)
│
├── backend/                     Web 业务后端 (:8000, Python 3.12 ai312)
│   ├── app.py                   认证鉴权、巡检基准点与路线倒推返航、定时抓拍、双中台 API、TidyBot 进化闭环
│   ├── ml.py / ranging_calib.py Depth Anything V2 + Grounding DINO 同句+跨类 NMS + 标定测距融合
│   ├── safety_z3.py             Z3 SMT 动作前安全契约（C0–C5）
│   ├── db.py                    SQLite WAL 数据层（任务、告警、规则版本与纠偏、审计）
│   └── static/                  模块化重构前端（index.html / app.css / app.js）
│
├── tests/test_epcare.py         30 项 pytest 单元测试套件
├── cli/epcare.py                命令行工具
├── mcp/epcare_mcp.py            MCP Server (stdio)
├── scripts/                     评测、标定、日志分析、跨机部署与会话导出脚本（50 个）
├── data/                        中文场景配置与标定锁定参数（calibration_lock.json）
├── results/                     各阶段评测 JSON/MD、对比图（gt30_joint_compare.jpg）与巡检按时间分类相册目录
├── docs/                        技术报告草稿（v0.5）、问题台账（#1–#34）、工作日志、双中台方案与跨主机交接清单
├── submission/                  历周正式提交包（10/27、11/03、11/10、11/17、12/01、12/08）
├── archive/                     历史里程碑本地归档快照（10/25、11/08）
└── agent-sessions/              脱敏后的本项目 AI 编程对话归档（含 INDEX.md）
```

---

## 五、环境、跨机协作与工程规范

- **双环境隔离**：控制端 `ep38`（Python 3.8 + 补丁版 RoboMaster SDK + PyAV TCP 40921 原生解码），AI 推理与后端 `ai312`（Python 3.12 + PyTorch MPS / CUDA），依赖锁定见 `requirements-{ai312,ep38,la}.txt`；
- **远程找东西（Mac + Windows RTX 5070）**：详见 [docs/remote_infer.md](docs/remote_infer.md) 与 [docs/locateanything_5070.md](docs/locateanything_5070.md)；
- **工程规范**：[docs/git_workflow.md](docs/git_workflow.md)（分支开发 + `--no-ff` 合入）、[docs/reproducibility.md](docs/reproducibility.md)、[docs/logging.md](docs/logging.md)。
- **不入库内容**：模型权重（`models/`、`cache/`）、大体积数据集与原始视频（`.mp4`）、运行日志（`logs/`）、密钥与配网二维码（`.env`、`db/secret`、`ep_sta_qrcode.png`）。
