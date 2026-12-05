# EPCare 项目资料索引（GitHub 审阅用）

> 最后同步：`2026-12-05` · 302 毕设「基于单目深度估计、开放词汇视觉定位与大模型偏好归纳的居家地面巡检整理机器人」

---

## 一、核心快速入口（审阅推荐顺序）

| 类别 | 内容 | 入口链接 |
|---|---|---|
| **总览** | 项目介绍、核心指标与启动方式 | [README.md](README.md)、[REPRO.md](REPRO.md) |
| **本周提交（第 7 周）** | 12/08 正式进度报告（已定稿，仅保留进度报告与实测证据） | [submission/2026-12-08/01_进度报告.md](submission/2026-12-08/01_进度报告.md) |
| **本周真机证据** | 真机巡检 `#34–#67`、自动返航 `0.76cm`、急停 `423` 审计与 `analyze_logs.py` 摘要 | [submission/2026-12-08/evidence/patrol_estop_verification.md](submission/2026-12-08/evidence/patrol_estop_verification.md) |
| **本周测距标定** | 30 张跨材质（瓷砖+木地板）A/B/C 残差对比（C `4.12%` vs B `12.65%` vs A `145.37%`）与锁定参数 | [submission/2026-12-08/evidence/ranging_30pt_2026-12-05.md](submission/2026-12-08/evidence/ranging_30pt_2026-12-05.md)、[data/ep_ranging/calibration_lock.json](data/ep_ranging/calibration_lock.json) |
| **本周检测优化** | 30 帧 GT `--by-class` 评测表（`mAP 0.1998 → 0.5155`）与 5 层前景/自爪过滤实测对比（背景 `-67.6%` / Top-1 `100%`） | [results/gt_eval.md](results/gt_eval.md)、[results/gt30_joint_compare.jpg](results/gt30_joint_compare.jpg)、[submission/2026-12-08/evidence/bg_filter_verification_2026-12-05.md](submission/2026-12-08/evidence/bg_filter_verification_2026-12-05.md) |
| **单测与形式验证** | **`pytest` 30 项全绿** + Z3 C0–C5 `10/10` 变异体击杀 | [tests/test_epcare.py](tests/test_epcare.py)、[scripts/verify_epcare_z3_mutants.py](scripts/verify_epcare_z3_mutants.py) |
| **跨主机交接** | 第 7 周 Mac ↔ RTX 5070 核验与现场待办清单 | [docs/handoff_week7_2026-12-05.md](docs/handoff_week7_2026-12-05.md) |
| **技术报告 & 工程台账** | 技术报告草稿（v0.5）、双中台方案、问题台账（#1–#34）、每日日志、错题本 | [docs/technical_report_draft.md](docs/technical_report_draft.md)、[docs/dual_hub_plan.md](docs/dual_hub_plan.md)、[docs/known_issues.md](docs/known_issues.md)、[docs/worklog.md](docs/worklog.md)、[LESSONS.md](LESSONS.md) |
| **AI 编程对话归档** | 本项目脱敏会话归档（含 10/20 – 11/29，Mac 侧已补齐） | [agent-sessions/INDEX.md](agent-sessions/INDEX.md)、[scripts/export_zcode_session.py](scripts/export_zcode_session.py) |

---

## 二、核心代码模块索引

| 模块 | 文件 | 职责 |
|---|---|---|
| **控制服务 (`:8001`)** | [services/control/driver.py](services/control/driver.py)、[services/control/server.py](services/control/server.py) | 真机/回放双驱动、TCP 40921 H.264 解码与按帧 JPEG 缓存、40Hz 线性速度与全局 `target_yaw` 闭环、防堵转机械爪、有界队列、安全护栏与心跳保活 |
| **业务后端 (`:8000`)** | [backend/app.py](backend/app.py)、[backend/db.py](backend/db.py) | 三角色登录鉴权、巡检基准点与路线数学倒推返航（`reverse`/`turn_back` + 末尾全向精微对准）、按时间文件夹自动定时抓拍、数据中台与评估中台 API、TidyBot 纠偏进化回滚 |
| **AI 视觉与安全** | [backend/ml.py](backend/ml.py)、[backend/ranging_calib.py](backend/ranging_calib.py)、[backend/safety_z3.py](backend/safety_z3.py) | Depth Anything V2 + Grounding DINO 多类别同句 Prompt + 跨类 NMS + 标定锁定测距 + Z3 SMT 动作前契约校验 |
| **模块化 Web GUI** | [backend/static/index.html](backend/static/index.html)、[backend/static/app.css](backend/static/app.css)、[backend/static/app.js](backend/static/app.js) | 12 页暗色工程工作台（6 项实时遥测 HUD、档位分段控制、2D 路线返航画布、按任务时间筛选相册、数据中台、评估中台竞技场、Z3 沙盒） |
| **远程推理 (`:8010`)** | [services/infer/server.py](services/infer/server.py)、[docs/remote_infer.md](docs/remote_infer.md) | Windows RTX 5070 远程开放词汇检测/深度推理服务与 Mac 客户端 |
| **CLI / MCP** | [cli/epcare.py](cli/epcare.py)、[mcp/epcare_mcp.py](mcp/epcare_mcp.py) | 命令行控制与 stdio MCP 工具接口 |

---

## 三、历周提交包与历史证据归档

| 周期 | 目录 | 核心交付内容 |
|---|---|---|
| **第 7 周（12/08）** | [submission/2026-12-08/01_进度报告.md](submission/2026-12-08/01_进度报告.md) | `--by-class` mAP `0.5155`（5070 稳态 `191.1ms`）、30 点跨材质测距（C `4.12%`）、5 层前景/自爪过滤（背景 `-67.6%`）、真机 `#34–#67`（返航 `0.76cm`）、急停 `423` 审计、`30/30` 单测与双主机完整会话归档 |
| **第 6 周（12/01）** | [submission/2026-12-01/](submission/2026-12-01/) | Z3 `10/10` 变异体、数据中台与 `calibration_lock.json`、LocateAnything-3B 30 帧对照、`#25–#28` 方形巡检 |
| **第 5 周（11/17）** | [submission/2026-11-17/](submission/2026-11-17/) | 30 帧 EP 人工 GT 集、F1/F2 消融实验、5070 远程推理、工程规范与校验和 |
| **第 4 周（11/10）** | [submission/2026-11-10/](submission/2026-11-10/) | 36 并发堆积卡死复现/消除、舵机 20 步稳定性、9 点测距标定 pilot、巡检 `#24` |
| **第 1–3 周** | [submission/2026-10-27/](submission/2026-10-27/)、[submission/2026-11-03/](submission/2026-11-03/)、[archive/](archive/) | 机械臂修复、三论文基准复现（NYU-D / DA-2K / COCO / RefCOCO / TidyBot）、10/25 与 11/08 里程碑全量快照 |

---

## 四、没有入库的内容（体积 / 安全原因）

- **模型权重与缓存**（`models/`、`cache/`）：数 GB，按 [REPRO.md](REPRO.md) 自动下载；
- **大体积原始视频**（`.mp4/.mov`）：存本地与网盘，仓库仅留提纲、证据与链接校验登记（`submission/*/videos/README.md`）；
- **原始公开数据集**（NYU / COCO / RefCOCO / TidyBot）：按 [REPRO.md](REPRO.md) 获取；
- **敏感配置与运行日志**（`.env`、`db/secret`、`ep_sta_qrcode.png`、`logs/`）：受 `.gitignore` 保护，绝不入库。

---

## 五、跨主机同步（Mac ↔ Windows RTX 5070）

1. 拉取最新代码：`git switch main && git pull --ff-only`；
2. 跑 3 条自检命令（`pytest tests/test_epcare.py`、`verify_epcare_z3_mutants.py`、`eval_det_gt.py --by-class`）；
3. 具体 5070 侧待办（补导 `11/30` 会话等）见 [docs/handoff_week7_2026-12-05.md](docs/handoff_week7_2026-12-05.md)。
