# EPCare 项目资料索引（GitHub 审阅用）

本仓库是 302 毕设「基于单目深度估计、开放词汇视觉定位与大模型偏好归纳的居家地面巡检整理机器人」的代码、文档、真机证据与对话记录。

## 快速入口

| 内容 | 位置 |
|---|---|
| 项目介绍 / 运行方式 | [README.md](README.md)、[REPRO.md](REPRO.md) |
| **第 7 周跨主机同步与现场确认清单（12/05）** | [docs/handoff_week7_2026-12-05.md](docs/handoff_week7_2026-12-05.md) |
| 最新周提交（12/01 检查点） | [submission/2026-12-01/](submission/2026-12-01/) |
| 历史周提交（11/10 检查点） | [submission/2026-11-10/](submission/2026-11-10/) |
| 最终进度报告快照（用户修改版，含舵机说明） | [archive/2026-11-08/01_进度报告_用户修改版.md](archive/2026-11-08/01_进度报告_用户修改版.md) |
| 11/08 归档（数据/证据/巡检照片/校验和） | [archive/2026-11-08/README.md](archive/2026-11-08/README.md) |
| ZCode 对话记录（仅本项目，含 11/29） | [agent-sessions/INDEX.md](agent-sessions/INDEX.md) |
| 单元测试套件（`pytest` 16 项） | [tests/test_epcare.py](tests/test_epcare.py) |
| 对话导出脚本 | [scripts/export_zcode_session.py](scripts/export_zcode_session.py) |
| LocateAnything-3B / RTX 5070 冒烟 | [docs/locateanything_5070.md](docs/locateanything_5070.md)、[scripts/locateanything_smoke.py](scripts/locateanything_smoke.py) |
| 问题台账（30 条） | [docs/known_issues.md](docs/known_issues.md) |
| Git 工作流 | [docs/git_workflow.md](docs/git_workflow.md) |
| 可复现说明 | [docs/reproducibility.md](docs/reproducibility.md)、`requirements-{ai312,ep38,la}.txt`、`scripts/bootstrap_windows.ps1` |
| 运行日志说明 | [docs/logging.md](docs/logging.md)、`scripts/analyze_logs.py` |
| 远程找东西（Mac 控制 + 5070 推理） | [docs/remote_infer.md](docs/remote_infer.md)、`scripts/start_infer_windows.ps1`、`scripts/mac_find_client.py` |
| 测距采集协议 / 评测 | [docs/ranging_capture_protocol.md](docs/ranging_capture_protocol.md)、[scripts/eval_ep_ranging.py](scripts/eval_ep_ranging.py) |
| 旧版/修复版连接脚本 | [docs/robot_start_scripts.md](docs/robot_start_scripts.md) |

## 关键真机证据

- 卡死复现/修复：`archive/2026-11-08/results/pileup_before.json`、`pileup_after.json`、`pileup_webdemo.json`
- 旧版整页卡死截图：`archive/2026-11-08/results/web_freeze_annotated.png`
- 舵机 20 步稳定性：`archive/2026-11-08/results/servo_stability.json`
- 测距 9 张正式评测：`archive/2026-11-08/results/ep_ranging_eval_9.json`（B 3.04% / C 3.21%）
- 11 张合并评测（补采姿态不同，仅存档）：`archive/2026-11-08/results/ep_ranging_eval_11.json`
- 巡检 #24 四张角照片：`archive/2026-11-08/patrol/`
- 真机采集数据 11 张 + CSV：`archive/2026-11-08/data/`
- 控制审计日志：`archive/2026-11-08/logs/control_audit.jsonl`

## 没有入库的内容（体积/许可原因）

- 模型权重（`models/`、HF 缓存）：约数 GB，不入库；按文档/脚本重新下载。
- 125MB 的第三周视频：超过 GitHub 常规单文件限制，保留在本地/网盘；仓库只放录屏提纲与证据。
- 原始大数据集（NYU/COCO/RefCOCO/TidyBot）：按 `REPRO.md` 下载，不入库。
- 机器人实时会话/服务状态：属于现场环境，不入库。

## 跨主机继续（Mac → RTX 5070）

1. 在 5070 上 `git clone https://github.com/As1m0v124/epcare.git`（或 `git pull`）；
2. 先读本索引、`docs/locateanything_5070.md`、`agent-sessions/2026-11-09/README.md`；
3. 本对话的 Markdown 已入库，但 **ZCode 实时会话不能直接跨机恢复**；在 5070 上新建会话，把本索引和相关 docs 作为上下文即可接着做；
4. 5070 上的新对话，用 `scripts/export_zcode_session.py`（或 Cursor/CC 自带导出）按 `agent-sessions/YYYY-MM-DD/` 追加，只导本项目。
