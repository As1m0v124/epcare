# EPCare 项目资料索引（GitHub 审阅与答辩总导航）

> 最后同步于 2026 年 12 月 26 日。本分支是独立联调版本。主分支 `main` 已合入 W1–W9 验证成果（洁净克隆 **70/70 pytest** + **真 Z3 10/10** + **ReproBridge ALL_CHECKS_OK** + **LAN 安全自检 0 FAIL**）

---

## 一、核心快速入口（审阅推荐顺序）

| 类别 | 内容摘要 | 入口链接 |
|---|---|---|
| **12 月 26 日晚家庭对照** | Qwen4-35B 实际推断，运动回放。三批 56 次同类选区、24 次规则外复核，6 个归档检测标签。测距脚本支持按登记表分组 | [实验与复跑命令](docs/household_validation_20261226.md)、[原始问答](docs/lab_20261226_qwen/)、[测距核查](docs/ranging_capture_protocol.md)、[项目对话](agent-sessions/2026-12-26/codex-epcare-household-2026-12-26.md) |
| **12 月 26 日独立联调** | 实验室本机已通过停车保护验证，版本待同步。双区回放 16 个用例符合预期 | [图文报告](docs/progress_report_20261226.md)、[逐例结果](docs/lab_20261226_replay.json)、[墙标复核](docs/lab_20261226_tags.csv)、[核图清单](docs/templates/ranging_review_20261205.csv) |
| **12 月 24 日图文进度** | 4 场、11 条记录。两次指定区搬运完成，自主整理待测 | [进度与实拍](docs/progress_report_20261224.md)、[晚间复测](docs/lab_20261223_evening.md)、[采集协议](docs/ranging_capture_protocol.md)、[原图登记表](docs/templates/image_task_index.csv) |
| **1 月 3 日真机验收与视频** | 靠墙 A/B 墙标已实测，区界和实际落点待量。元旦可用车补测 | [执行计划](docs/final_validation_plan_20261222.md)、[墙标试贴样张](docs/images/epcare-apriltag-ab-a4.svg)、[每日场地表](docs/templates/daily_lab_areas.csv)、[逐轮记录表](docs/templates/zone_trials.csv)、[与大模型的对话记录](agent-sessions/2026-12-22/codex-epcare-plan-2026-12-22.md) |
| **项目总览与复现** | 架构图、W1–W9 全指标汇总、启动与 4 条门禁命令 | [README.md](README.md)、[REPRO.md](REPRO.md) |
| **12 月 22 日图文周报** | 巡检图鉴、暗光续行离线验证、检测结果与 6 个真机日安排。墙标与分区归位待现场验证 | [Markdown](docs/progress_report_20261222.md) · [PDF](docs/progress_report_20261222.pdf) |
| **12 月 15 日技术报告（W8–W9）** | 单文件内嵌 7 图进度报告 & 飞书汇报精简稿（含按类阈值/DART/LEDGER/Qwen4-35B/Sim2Real） | [docs/progress_report_20261215.md](docs/progress_report_20261215.md)、[docs/feishu_progress_20261213.md](docs/feishu_progress_20261213.md) |
| **一键复算与论文图表** | 0.8s 复算全部 6 大基准套件 + 6 组 300 DPI PNG / 矢量 PDF 论文图 | [scripts/repro_all_metrics.py](scripts/repro_all_metrics.py)、[results/repro_summary.json](results/repro_summary.json)、[docs/paper_figures/](docs/paper_figures/) |
| **单测、Z3 与安全门禁** | 洁净克隆 **70/70 pytest** + **真 Z3 C0–C5 10/10** + 局域网安全卫生自检 | [tests/](tests/)、[scripts/verify_epcare_z3_mutants.py](scripts/verify_epcare_z3_mutants.py)、[scripts/check_lan_security.py](scripts/check_lan_security.py) |
| **W9 实操录屏 & 返车手册** | 3 分钟活控制台+终端录屏分镜、护膝单次真机清单与 5 轮闭环编排脚本 | [docs/w9_live_demo_recording_guide.md](docs/w9_live_demo_recording_guide.md)、[docs/real_robot_validation_checklist.md](docs/real_robot_validation_checklist.md)、[scripts/real_robot_w9_runner.py](scripts/real_robot_w9_runner.py) |
| **核心实测数据集与锁文件** | 30 点跨材质测距锁（`4.12%`）、相机 FOV 锁、30 帧 GT 评测与 DART/Qwen4/LEDGER/暗光消融 JSON | [data/ep_ranging/calibration_lock.json](data/ep_ranging/calibration_lock.json)、[data/ep_ranging/camera_fov_lock.json](data/ep_ranging/camera_fov_lock.json)、[results/gt_eval.md](results/gt_eval.md) |
| **技术报告 & 工程台账** | 技术报告草稿（含 ICRA 2025 学术对标）、问题台账、每日工作日志、错题本 | [docs/technical_report_draft.md](docs/technical_report_draft.md)、[docs/known_issues.md](docs/known_issues.md)、[docs/worklog.md](docs/worklog.md)、[LESSONS.md](LESSONS.md) |
| **AI 编程对话归档** | 分日期查看项目对话，含排期、双区设计和 12 月 24 日数据复用讨论 | [agent-sessions/INDEX.md](agent-sessions/INDEX.md)、[scripts/export_antigravity_session.py](scripts/export_antigravity_session.py) |

---

## 二、核心代码模块架构图谱

| 子系统 | 关键文件 | 核心职责 |
|---|---|---|
| **机器人控制服务 (`:8001`)** | [services/control/driver.py](services/control/driver.py)、[services/control/server.py](services/control/server.py) | RealEP / Replay 双驱动、TCP 40921 H.264 PyAV 解码、40Hz 线速与全局 `target_yaw` 航向锁死、防堵转机械爪、有界队列 (`QMAX=2`)、急停 `423`、回环安全绑定 |
| **Web 后端与数据层 (`:8000`)** | [backend/app.py](backend/app.py)、[backend/db.py](backend/db.py) | 三角色 Cookie 鉴权、安全响应头与 `/api/login` 防爆破限流、巡检基准点与路线倒推返航、双中台 API、12 宫格/安全自检/暗光演练接口、SQLite WAL 持久化 |
| **感知与标定测距** | [backend/ml.py](backend/ml.py)、[backend/ranging_calib.py](backend/ranging_calib.py)、[backend/dart_detector.py](backend/dart_detector.py) | Depth Anything V2 + Grounding DINO 同句竞争/跨类 NMS/按类阈值/5 层前景过滤、`luma < 20` 暗光红线门控、DART (SAM3) 封装与 12GB 单槽位 `VramSlotManager` |
| **持久 3D 记忆与自主闭环** | [backend/object_ledger.py](backend/object_ledger.py)、[backend/auto_grasp.py](backend/auto_grasp.py)、[backend/obstacle_avoid.py](backend/obstacle_avoid.py) | LEDGER 第一视角 3D 记忆/视锥消失翻转/定向复巡、自主视觉伺服对准夹取、大件三扇区净空评估与绕障回归中线 |
| **形式化安全与幂等回滚** | [backend/z3_ep_safety_verifier.py](backend/z3_ep_safety_verifier.py)、[backend/action_witness.py](backend/action_witness.py) | Z3 SMT 动作前 C0–C5 安全契约求解器、动作前状态见证落盘与故障严格幂等回滚（松爪→缩臂→回中线） |
| **W9 轻量多模态与安全卫生** | [backend/frame_dedup.py](backend/frame_dedup.py)、[backend/contact_sheet.py](backend/contact_sheet.py)、[backend/security_hygiene.py](backend/security_hygiene.py) | 纯 CPU 64-bit dHash 去重、4×3 12 宫格巡检图鉴、常量时间 API Key 比对、CORS 白名单收敛、滑窗限流与局域网安全卫生自检 |
| **GPU 远程推理 (`:8010`)** | [services/infer/server.py](services/infer/server.py)、[scripts/start_betelgeuse_qwen4.ps1](scripts/start_betelgeuse_qwen4.ps1) | RTX 5070 开放词汇检测/DART/深度推理服务与本地 Betelgeuse `Qwen4-35B-A3B` 推理服务启动脚本 |
| **12 页模块化前端** | [backend/static/index.html](backend/static/index.html)、[backend/static/app.css](backend/static/app.css)、[backend/static/app.js](backend/static/app.js) | 实时驾驶舱 HUD、巡检返航 2D 画布与 LEDGER 叠加、12 宫格图鉴、评估中台竞技场 + Z3 沙盒 + 暗光红线演练、设备与安全自检面板 |
| **CLI / MCP / 测试套件** | [cli/epcare.py](cli/epcare.py)、[mcp/epcare_mcp.py](mcp/epcare_mcp.py)、[tests/](tests/) | 命令行工具、stdio MCP Server 与 5 文件共 70 项洁净克隆全绿单元测试 |

---

## 三、历周进展与证据归档（W1–W9）

| 周期 | 主要里程碑与交付入口 |
|---|---|
| **第 9 周（12/19–12/22）** | 修复洁净克隆 `eval_tidybot.py` 导入 Bug、对齐 SAM3 `398.6ms` 口径、落地纯 CPU 去重/12 宫格图鉴/LAN 安全卫生与 W9 实操录屏/返车编排脚本，**洁净克隆 70/70 全绿并合入 `main`**；独立分支 `feat/android-app` 完成手机热点直连 Kotlin 客户端 |
| **第 8 周（12/12–12/15）** | 按类阈值救回收纳包（`9.09% → 66.67%`）、DART SAM3 5070 全消融（`mAP 0.3075, 398.6ms`）、LEDGER 3D 记忆账本、Action Witness 幂等回滚、Sim2Real 20/20、162 帧暗光消融与 `luma<20` 红线、本地 `Qwen4-35B-A3B` F3 首超论文（`91.5%` / 中文 `99.2%`）、ReproBridge + 6 组 300 DPI 图（见 [docs/progress_report_20261215.md](docs/progress_report_20261215.md)） |
| **第 7 周（12/08）** | [submission/2026-12-08/01_进度报告.md](submission/2026-12-08/01_进度报告.md)（`--by-class` mAP `0.5155`、30 点跨材质测距 `4.12%`、5 层前景过滤、真机 `#34–#67` 返航 `0.76cm`、急停 `423` 双视角实拍） |
| **第 6 周（12/01）** | [submission/2026-12-01/](submission/2026-12-01/)（Z3 `10/10` 变异体、数据中台与 `calibration_lock.json`、LocateAnything-3B 30 帧对照、`#25–#28` 方形巡检） |
| **第 5 周（11/17）** | [submission/2026-11-17/](submission/2026-11-17/)（30 帧 EP 人工 GT 集、F1/F2 消融、5070 远程推理、工程规范与校验和） |
| **第 4 周（11/10）** | [submission/2026-11-10/](submission/2026-11-10/)（36 并发堆积卡死根治、舵机 20 步稳定性、9 点测距 pilot、巡检 `#24`） |
| **第 1–3 周（10/20–11/08）** | [submission/2026-10-27/](submission/2026-10-27/)、[submission/2026-11-03/](submission/2026-11-03/)、[archive/](archive/)（机械臂维修、三论文基准复现、系统骨架与里程碑快照） |

---

## 四、分支管理与剩余真机收口项

### Git 分支说明
- **`main`**：主干交付分支，包含 W1–W9 全部验证通过的代码、结果、论文图与归档；
- **`feat/tech-integration-202612`**：W8–W9 前沿技术融入开发分支（已完整合入 `main`）；
- **`feat/android-app`**：手机独立热点直连 EP 的原生 Android 客户端开发分支（保持独立，待实机打包 APK 联调后按需合并）。

### W9 真机检查项

后续按[自主整理与真机验收计划](docs/final_validation_plan_20261222.md)安排。停车保护通过结论仅适用于实验室已测版本。实地覆盖瓷砖和木地板，导师已同意三项任务共用原图、分别计数。故障恢复与极暗分类分开统计。
1. 运行 [scripts/real_robot_w9_runner.py](scripts/real_robot_w9_runner.py) 完成 `auto_grasp`（5 轮）、`obstacle_avoid`（5 轮）、`luma < 20` 遮光拦截（5 轮）与急停幂等回滚实机抽查，并按实际试验类型更新[报告草稿](docs/technical_report_draft.md)；
2. 补采瓷砖、木地板两种地面的真实弱光测距图片。经 DataHub 评估后再决定是否更新 `calibration_lock.json`；
3. 真机实拍 LEDGER 两回合消失翻转与「活控制台 + 真机实拍」演示视频。
