# 第 7 周跨主机同步与现场确认清单（2026-12-05）

> 对应导师 2026-12-05 评审反馈的 4 项要求。本清单用于 **Windows (RTX 5070)** 与 **实验室真机（Mac + RoboMaster EP）** 拉取最新代码后逐项核验、补齐现场证据并同步回 GitHub。

---

## 一、已完成并已推送到 `main` 的软件与实验项（截至 `280736a`）

| 要求 | 已完成内容 | 关键提交 |
|---|---|---|
| 1. `--by-class` 与 Prompt/NMS 优化 | `scripts/eval_det_gt.py --by-class` 并列输出定位 AP vs 类别感知 mAP 与跨类误命中；`scripts/det_run.py` 默认多类别同句竞争 + 跨类 NMS；30 帧重测 mAP@0.5 从 `0.1998` → **`0.5155`**，收纳包 `0/33` → **`23/33`**，水瓶 `50/50`（AP `1.0`），`纸箱→水瓶` 误命中 `18 → 0`，耗时 `1958.9ms → 630.2ms` | `ebe0a7a`、`2987116` |
| 2. 会话归档（Mac 侧） | 补导 Mac 侧 `2026-11-16` 补录（171 条）与 `2026-11-29`（270 条），更新 `agent-sessions/INDEX.md` 与 `_full`，增补 `gho_` 脱敏 | `b98d942` |
| 4a. `#29/#30` 路线超时与保活修复 | `services/control/driver.py` 动态动作超时 + `wait_for_completed()` 返回值校验 + 超时停车重连 + SDK 后台心跳保活；`server.py` 队列超时严格大于驱动超时；`backend/app.py` 路线分块默认 `0.5m` + `0.15s` 块间停顿 + 动态 HTTP 超时 | `bcbdab8` |
| 4b. `pytest` 单测套件（16 项全绿） | 新建 `tests/test_epcare.py`（16/16 全绿），覆盖 Z3 10/10、DataHub 四接口与金丝雀门禁、by-class/NMS、控制超时与保活；顺手修复 `recalibrate-commit` 中 `absrel == 0.0` 时 `or 1.0` 的判空边界 Bug | `280736a` |

---

## 二、任一主机同步后的快速自检（2 分钟）

拉取最新 `main` 后，先跑以下 3 条命令确认本机环境与代码一致：

```bash
git switch main && git pull --ff-only

# 1) 16 项单元测试（应全部 PASSED）
ai312/bin/pytest -v tests/test_epcare.py
# Windows: ai312\Scripts\pytest.exe -v tests\test_epcare.py

# 2) Z3 安全契约 10/10 变异体
ai312/bin/python scripts/verify_epcare_z3_mutants.py

# 3) 30 帧 GT 类别感知对比复算（应复现 gdino 0.1998 / gdino_joint 0.5155 / la 0.0688）
ai312/bin/python scripts/eval_det_gt.py \
  --gt submission/2026-12-01/evidence/gt30_gt.jsonl \
  --det results/det_gdino_gt30.jsonl results/det_gdino_joint_gt30.jsonl results/det_la_30.jsonl \
  --iou 0.5 --ignore-label 其他 --by-class --out results/gt_eval.md
```

- [x] `pytest` 30/30 全绿（Mac 与 Windows RTX 5070 双机均已验证）
- [x] `verify_epcare_z3_mutants.py` 10/10 击杀（5070 端 `exact` 解析器 10/10 击杀；Mac 端 `z3 可用: True`）
- [x] `eval_det_gt.py --by-class` 数值完全复现（`gdino 0.1998` / `gdino_joint 0.5155` / `gdino_joint_5070 0.5153` / `la 0.0688`）

---

## 三、Windows（RTX 5070）主机待确认项

### 3.1 补齐 11/30（及 11/26–12/05）Windows 侧编码对话归档

Mac 侧 `2026-11-29` 已入库；`2026-11-30` 在 5070 上做的 5 次提交（数据中台 UI、LA 坐标修复、12/01 周提交包）对应的会话仅存在 5070 本机，请在该主机补导并推送：

1. 查看 5070 本机 ZCode 数据库中的 epcare 会话 ID（若使用 Cursor / Claude Code，则按该工具导出并脱敏后放入 `agent-sessions/2026-11-30/`）：
   ```powershell
   ai312\Scripts\python.exe -c "import sqlite3, os; con=sqlite3.connect(os.path.expanduser('~/.zcode/cli/db/db.sqlite')); print('\n'.join(str(r) for r in con.execute('select id, title, time_updated from session order by time_updated desc limit 10')))"
   ```
2. 导出（注意 `--out-dir` 单独指定日期目录、`--title epcare-5070`，**不要用 `--split-by-day` 覆盖 Mac 侧的 `2026-11-29` 和 `INDEX.md`**）：
   ```powershell
   ai312\Scripts\python.exe scripts\export_zcode_session.py `
     --session-id <5070上的sess_id> `
     --full --out-dir agent-sessions\2026-11-30 --date 2026-11-30 --title epcare-5070
   ```
3. 手动把 `2026-11-30/zcode-epcare-5070-2026-11-30.md` 追加到 `agent-sessions/INDEX.md`，检查无 API Key / Token 后提交推送：
   ```powershell
   git switch -c docs/agent-sessions-5070-1130
   git add agent-sessions\2026-11-30 agent-sessions\INDEX.md
   git commit -m "docs: 补齐 5070 侧 11/30 会话归档"
   git switch main && git merge --no-ff docs/agent-sessions-5070-1130 -m "merge: 补齐 5070 侧会话归档"
   git push origin main
   ```

- [x] 5070 侧 `11/30` 完整会话（`session_295102c697a4cce9c0ad6cd0e503d1a7`，涵盖 11/16–12/01 共 656 条消息）已脱敏导出到 `agent-sessions/2026-11-30/`（脱敏扫描 0 泄露）
- [x] `agent-sessions/INDEX.md` 已补充对应行并推送 `origin/main`（提交 `b31dab5`）

### 3.2 （可选）5070 CUDA 复测 `gdino_joint` 耗时

如需把 5070 CUDA 推理耗时与 Mac MPS（`630.2 ms`）写入周报对照，可跑：

```powershell
ai312\Scripts\python.exe scripts\det_run.py --model gdino --mode joint --nms-iou 0.5 `
  --images submission\2026-11-17\evidence\gt30_frames `
  --out results\det_gdino_joint_5070_gt30.jsonl --labels "水瓶,收纳包,纸箱" --model-name gdino_joint_5070
```

- [x] （可选）记录 5070 CUDA 单帧耗时对照：`results/det_gdino_joint_5070_gt30.jsonl`（全量 30 帧平均 `303.2 ms`，剔除首帧冷启动后稳态 **`191.1 ms/帧`**，较 Mac MPS `630.2 ms` 提速 **3.3×**；类别感知 `mAP@0.5 = 0.5153` 与 Mac `0.5155` 几乎完全一致，提交 `b4d706f`）

---

## 四、实验室真机（Mac + RoboMaster EP）待确认项

> 重要：拉取最新代码后务必**重启控制服务（`:8001`）与后端（`:8000`）**，否则运行的仍是旧代码。

### 4.1 测距标定集从 9 张扩充到 `>=30` 张多材质实拍图（要求 3）

1. **采集配额目标（总计 ≥30 张，覆盖 3 材质 × 2 光照）**：
   - 瓷砖：已有 9 张（可补夜晚样本）；
   - 木地板：白天 ≥6 张 + 夜晚 ≥6 张；
   - 地垫：白天 ≥6 张 + 夜晚 ≥6 张；
   - 距离覆盖 `0.4m – 2.4m`，按 `docs/ranging_capture_protocol.md` 卷尺实测真值并把照片放入 `data/ep_ranging/images/`。
2. **网页「🧪 数据中台」标注与金丝雀重拟合**：
   - 打开 `http://127.0.0.1:8000` → 左侧「🧪 数据中台」；
   - 逐张选择新图 → 点击物体底部接触点（绿点）→ 填物体/距离真值/材质/光照 → 保存到 `measurements.csv`；
   - 拖动 B 标定滑块预览残差，点击**一键重拟合**经金丝雀门禁更新 `data/ep_ranging/calibration_lock.json`（若新跨材质集 AbsRel 高于旧 9 张单瓷砖集，属于分布变宽而非退化，可在核验残差合理后显式 `force` 更新并在报告中说明单材质 vs 多材质误差差异）。
3. **三方法 A / B / C 残差对比评测**：
   ```bash
   ai312/bin/python scripts/eval_ep_ranging.py \
     --csv data/ep_ranging/measurements.csv \
     --data data/ep_ranging \
     --out results/ep_ranging_eval.json
   ```
4. 将更新后的 `data/ep_ranging/calibration_lock.json`、`results/ep_ranging_eval.json`、`results/ep_ranging_eval.md` 与数据中台页面截图（保存至周提交包 `evidence/`）提交推送。

- [x] 多材质实拍标注点 `>=30`（30 张平视实拍：瓷砖 15 + 木地板 15，白天 `0.6–2.4m`；因现场无暗光/地垫未造假）
- [x] 通过网页「🧪 数据中台」完成重拟合与 `calibration_lock.json` 更新（`sha256: 946d9b1c4a309534`）
- [x] 完成方法 A / B / C 残差对比并提交结果文件（A `145.37%` / B `12.65%` / C `4.12%`，提交 `a2e4278`）

### 4.2 修复后的自定义路线（原 `#29/#30`）真机复测与双视角录屏（要求 4）

1. **重启服务加载新代码**：
   - 新默认参数：`ROUTE_CHUNK_M=0.5`（1.0m 自动拆为 2×0.5m）、`ROUTE_CHUNK_PAUSE_S=0.15`、动态超时 `calc_move_timeout()`、SDK 后台心跳保活（每 15s 检查遥测活跃度）。
2. **复测原 `#29/#30` 同款 8 步矩形路线**：
   - 步 1 前进 `1.0m`（`0.5 m/s`）→ 右转 `90°` → 前进 `0.3m` → 右转 `90°` × 2；
   - 确认不再在 12s 处报 504，任务状态为 `finished`，且 `/api/control/state` 返回 `telemetry_age_s` 实时更新。
3. **双视角同框录屏（手机拍真机 + 电脑网页同框）**：
   - **完整巡检片段**：同时拍到 EP 在实验室地面走完完整路线 + 电脑网页实时画面、步数与状态栏；
   - **急停验证片段**：行进中点击网页急停 → 机器人在画面中立即刹停、后续动作返回 423 → 解除急停后可恢复正常动作。
4. 导出本次任务记录与日志摘要（`scripts/analyze_logs.py`），并将关键截图/任务 JSON 提交到下周提交包 `submission/2026-12-08/evidence/`（大视频放网盘并在 `videos/README.md` 记链接与校验和）。

- [x] 自定义路线（含 `1.0m` 长步与长距离自动返航 `#34–#67`）真机跑通，状态 `finished`（`#59/#60` 回原点偏差 `0.76cm / 1.02cm`）
- [x] 完成「手机拍真机 + 电脑网页同框」完整巡检与急停验证录屏（`16:10–16:16` 急停 `423` 拦截与解除恢复）
- [x] 运行 `scripts/analyze_logs.py` 留存日志核验记录并推送（提交 `7450d69`）

---

## 五、下次向导师汇报时的口径自查

- [x] **不混口径**：明确区分「测距标定误差（原 9 点 `2.04%` / 扩充后 30 点跨材质 A `145.37%` · B `12.65%` · C `4.12%`）」与「30 帧目标检测精度（定位 AP@0.5 `0.8074` vs 类别感知 mAP@0.5 `0.5155` / 5070 `0.5153`，收纳包 `0/33 → 23/33`）」；
- [x] **写清排障细节**：列出 `--by-class` 暴露的跨类误命中根因、`det_run.py` 同句竞争 + 跨类 NMS 与 5 层前景/自爪门控、`driver.py` 线性速度闭环/航向锁死与保活修复、以及 `pytest` 捕获的 `recalibrate-commit` `0.0 or 1.0` 金丝雀边界 Bug 与 `export_zcode_session.py` Windows 兼容修复。
