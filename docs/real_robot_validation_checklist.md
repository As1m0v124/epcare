# EPCare 剩余外部卡点与单次护膝真机验收手册（2026-12-22 飞书汇报前）

> 所有无小车/离线任务（前置收口、DART `.venv-dart` 环境、LEDGER 3D 账本、Action Witness 幂等回滚、Sim2Real 20 场景压测、ReproBridge + 5 组 300 DPI 论文图、5070 显存互斥 / 162 帧暗光模糊消融 / 18 图真拍 LEDGER / Qwen4-35B F3 96-EN `91.5%` & 40-ZH `99.2%`）均已完成并推送至分支 `feat/tech-integration-202612`。
>
> 当前仅剩 **2 项需人工/真机参与的闭环项**，按本手册可做到 **2 分钟电脑操作 + 1 次 25 分钟低弯腰真机验收** 一次性收口。

---

## 一、DART 第三臂权重解锁与一键实测（纯电脑，约 5 分钟，无需真机）

Windows RTX 5070 的独立 `.venv-dart`（PyTorch `2.11.0+cu128` + `triton-windows` + `decord` + `mkturkcan/DART`）已安装并通过实卡冒烟验证，唯一卡点为 Hugging Face `facebook/sam3` 人工审批。

1. **申请与下载权重**：
   - 登录 Hugging Face 访问 `https://huggingface.co/facebook/sam3` 提交访问申请，获批后下载 `sam3.pt` 放至：
     `models\sam3\sam3.pt`
2. **确认 5070 显存互斥**（先关闭 `bel-server.exe` 或 `:8010` 中其它重模型，确保空余显存 `>= 9 GB`）。
3. **一条命令跑通 GT30 实测 + 同集对比 + 掩码测距消融 + 自动刷新论文 Fig 2**：
   ```powershell
   # 1) DART 640px 实测 30 帧 GT（含延迟与显存峰值）
   .\.venv-dart\Scripts\python.exe scripts\det_run.py `
     --model dart --input-size 640 `
     --images submission\2026-11-17\evidence\gt30_frames `
     --out results\det_dart_5070_gt30.jsonl `
     --labels "水瓶,纸箱,收纳包,拖鞋,电线,药盒"

   # 2) 三臂同集 --by-class 帕累托对比
   .\ai312\Scripts\python.exe scripts\eval_det_gt.py `
     --gt submission\2026-12-01\evidence\gt30_gt.jsonl `
     --det results\det_gdino_gt30.jsonl results\det_gdino_joint_5070_gt30.jsonl results\det_la_30.jsonl results\det_dart_5070_gt30.jsonl `
     --by-class --ignore-label 其他

   # 3) 掩码底边接触点 vs 框底中点单目测距消融
   .\.venv-dart\Scripts\python.exe scripts\eval_mask_ranging_ablation.py --use-dart

   # 4) ReproBridge 复算并自动把 Fig 2 目标虚线框升级为 DART 真实星标点
   .\ai312\Scripts\python.exe scripts\repro_all_metrics.py
   .\ai312\Scripts\python.exe scripts\plot_paper_figures.py --out-dir docs\paper_figures
   ```

---

## 二、护膝单次真机受控验收清单（1 次落位，约 25 分钟，减少反复弯腰搬车）

> **护膝原则**：一次性将 RoboMaster EP 置于平直走廊/客厅基准点 `(0, 0)`，使用手机支架固定录屏（同框拍到机器人 + 电脑 `:8000` 网页），全程通过网页遥控回位与定向复巡，避免频繁弯腰搬车；如现场画面 `luma < 20`，先开灯补光（实测红线：极暗下 DA-V2 深度漂移 `26%–71%`）。

### 启动命令（Mac mini 端 + 5070 推理端）
- **5070 推理端（`:8010`）**：`powershell -File scripts\start_infer_windows.ps1`（可选 `LLM_API_BASE=http://127.0.0.1:8088/v1` 接入已验证的 `Qwen4-35B-A3B` 规则归纳，但注意与视觉重模型遵守 12GB 单槽位互斥）。
- **Mac 控制端（`:8001`）**：`ep38/bin/python services/control/server.py`
- **Mac 后端（`:8000`，开启 LEDGER 3D）**：`ENABLE_LEDGER_3D=1 ai312/bin/python backend/app.py`

### 5 项受控验收流水（顺序执行，无需搬车）

| 序号 | 验收项 | 操作要点 | 验收通过判据 & 回填目标 |
| :---: | :--- | :--- | :--- |
| **1** | **Sim2Real 迁移 · 窄通道绕障（2 轮）** | 在 EP 前方 `0.9 m` 放 1 个大纸箱（右侧留出 `0.6 m` 通道），网页下发 `/api/tasks/avoid_forward`（勾选真机确认） | 0 碰撞绕障并回归中线，Z3 0 越界，`logs/action_witness.jsonl` 有完整见证记录；回填 `technical_report_draft.md` `obstacle_avoid` `k/5` |
| **2** | **Sim2Real 迁移 · 自动视觉抓取（2 轮）** | 地面先后放置水瓶（1 轮）与收纳包（1 轮，验证按类阈值 `0.19` 救回效果），网页下发 `/api/tasks/auto_grasp` | 视觉对准误差收敛并完成合爪夹起，无超行程报错；记录实机像素/侧移偏差并回填 `auto_grasp` `k/5` |
| **3** | **故障幂等回滚 + 急停验证（1 轮）** | 抓取或绕障途中在网页点击**急停**（或人为移开目标触发连续 3 帧丢失） | `< 50 ms` 打断、机械爪松开并缩回 `(75, 58) mm` 安全位，`logs/action_witness.jsonl` 记录 `undo_verified=true` |
| **4** | **LEDGER 3D 两回合巡检与消失翻转** | 设基准锚点后跑 1 圈短路径记录水瓶+收纳包位置；人手拿走其中 1 件（不搬车），网页跑第 2 圈 | 第 1 圈 2D 地图出现绿点；第 2 圈被拿走物体经 2 帧空视锥自动翻红 `moved_or_cleared`；在 `/api/assistant` 问「水瓶在哪」秒答坐标并测一次「定向复巡」 |
| **5** | **地垫 / 弱光 10 点测距补采（选做）** | 在同一走廊铺地垫或拉半帘（`luma 30–50`），分别于 `0.6 / 1.0 / 1.4 / 1.8 / 2.2 m` 拍 2 组照片并在网页 DataHub 标注点位 | 确认 DataHub 金丝雀门禁正常工作，记录地垫/弱光实测 AbsRel；**保持只读基准 `calibration_lock.json` 不被污染** |

---

## 三、2026-12-22 前飞书向导师汇报速查包

1. **直接发送文字稿**：[docs/feishu_progress_20261213.md](feishu_progress_20261213.md)（若补跑完 DART 或真机 5 轮，把对应表格的「待实测」替换为真实数值即可）。
2. **直接附带 5 张 300 DPI 实测图**（`docs/paper_figures/`）：
   - `fig1_ranging_residuals.png`（F1 30 点跨材质测距 `4.12%`）
   - `fig2_f2_pareto_frontier.png`（F2 多臂帕累托 + 按类阈值救回收纳包 `9.09% -> 66.67%`）
   - `fig3_return_and_ledger_map.png`（19m 返航 `0.76cm` + LEDGER 3D 物体账本平面图）
   - `fig4_f3_tidybot_qwen4.png`（F3 本地 `Qwen4-35B-A3B` 96 英文 `91.5%` 首超论文 `91.2%` + 40 中文 `99.2%`）
   - `fig5_5070_robustness_vram.png`（5070 162 帧暗光/模糊消融 + `luma < 20` 深度红线 + 12GB 单槽位显存互斥零泄漏）
3. **提交前最终门禁**：
   ```powershell
   .\ai312\Scripts\python.exe scripts\verify_epcare_z3_mutants.py
   .\ai312\Scripts\python.exe scripts\repro_all_metrics.py
   .\ai312\Scripts\python.exe -m pytest -q tests\test_epcare.py tests\test_dart_integration.py tests\test_object_ledger.py tests\test_sim2real_stress.py
   ```
