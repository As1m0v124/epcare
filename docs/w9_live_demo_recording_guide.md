# W9 实时控制台 + 终端复验录屏脚本（3 分钟实操版 · 无小车周适配）

> **设计目标**：回应 W8 审仓建议——**不剪纯 PPT，全片真控制台 `:8000` 实时交互 + 真终端一键验真**；同时严守科研诚信，明确标注本段为无小车周的回放/离线实测演示，返车后补录 60 秒真机 5 轮闭环片段即可无缝拼接。

---

## 一、开录前一键启动（2 条终端命令）

### Windows（RTX 5070 本机）
```powershell
# 终端 1：启动控制服务回放模式（:8001，自动使用仓库真实 EP 实拍帧，仅绑定 127.0.0.1）
.\ai312\Scripts\python.exe services\control\server.py --mode replay

# 终端 2：启动后端控制台（:8000，开启 LEDGER 3D 持久物体记忆）
$env:ENABLE_LEDGER_3D = "1"
.\ai312\Scripts\python.exe backend\app.py
```

### macOS（Mac mini M6）
```bash
# 终端 1：控制服务回放模式
ep38/bin/python services/control/server.py --mode replay

# 终端 2：后端控制台（开启 LEDGER 3D）
ENABLE_LEDGER_3D=1 ai312/bin/python backend/app.py
```

浏览器打开 `http://127.0.0.1:8000`，默认管理员账号 `admin` / `admin123` 登录（建议录屏窗口左侧放浏览器 `:8000`，右侧放终端）。

---

## 二、3 分钟实操分镜脚本

| 时段 | 画面内容 | 操作动作 | 核心口播 / 字幕要点 |
| :---: | :--- | :--- | :--- |
| **0:00–0:25** | **总览页 & 设备安全页** | 展示仪表盘 F1/F2/F3 指标 → 切到「设备与安全」→ 展示回放连接状态与下方 **🔒 局域网安全卫生自检**（点击「重新自检」） | 本周将 `feat/tech-integration-202612` 合并进 `main` 并完成洁净克隆全绿验证；同时补齐 `:8000/:8001/:8010` 局域网安全基线（常量时间鉴权、CORS 白名单、安全头、登录防爆破限流、`:8001` 仅回环绑定）。 |
| **0:25–1:05** | **巡检任务 · LEDGER 3D + 12 宫格图鉴** | 切到「巡检任务」→ 展示 2D 路线画布与 **LEDGER 3D 物体账本**（点一次「🎯 定向复巡」生成短路径）→ 滑到「巡检相册」点击 **🖼️ 生成 12 宫格图鉴（CPU 去重）** | 展示纯 CPU 64-bit dHash 自动去重压缩率与 4×3 12 宫格图鉴（每格自动标出帧号、亮度 `luma` 与暗光红线徽章），无 GPU 也能零延迟做巡检视觉摘要。 |
| **1:05–1:55** | **评估中台 · 双模型竞技场 + Z3 沙盒 + 暗光红线** | 切到「评估中台」→ 切换 30 帧 GT 竞技场对比 `gdino` vs `gdino_joint` vs `dart_5070` → 在 **Z3 沙盒** 依次点 `✅ 安全基线`、`M02 贴墙 0.2m`、`M07 急停中` → 在下方 **🌙 照度红线门控演练** 依次点 `⛔ 极暗红线 (luma=8)` 与 `☀️ 正常光照 (luma=110)` | 演示真 Z3 实时 `SAT / UNSAT` 契约裁决，以及将 162 帧暗光消融发现的 `luma < 20` 深度漂移红线沉淀为在线门控，遇到极暗立刻停行告警。 |
| **1:55–2:40** | **终端实测一键复验（一镜到底）** | 切到右侧终端依次运行下方 4 条命令（全过程约 15 秒，不剪辑） | 展示真 Z3 10/10 击杀、`repro_all_metrics.py` 一键复算全指标（含 SAM3 `398.6 ms` 对齐）、`check_lan_security.py` 全绿、`pytest -v tests/` 洁净克隆全通过。 |
| **2:40–3:00** | **诚实边界说明 & 返车计划** | 终端运行 `python scripts/real_robot_w9_runner.py --dry-run-sim` | 明确说明本周为无小车环境，未伪造真机 5 轮数字也未改动锁定 `calibration_lock.json`；已将返车后的 5 轮抓取/绕障/遮光暗光测试与弱光地毯补采编排进 `real_robot_w9_runner.py`，返车后一次护膝时段即可补齐真机闭环实测。 |

---

## 三、录屏终端命令速查（建议提前测通，录屏直接复制执行）

```powershell
# 1. 真 Z3 变异体 10/10 验真
.\ai312\Scripts\python.exe scripts\verify_epcare_z3_mutants.py

# 2. ReproBridge 一键全指标复算（F1/F2/F3/DART/LEDGER/Sim2Real）
.\ai312\Scripts\python.exe scripts\repro_all_metrics.py

# 3. 局域网安全卫生自检
.\ai312\Scripts\python.exe scripts\check_lan_security.py

# 4. 全量单测（含洁净克隆断网/缺 third_party 防回归单测）
.\ai312\Scripts\python.exe -m pytest -q tests/

# 5. W9 真机 5 轮验收脚本离线干跑演示（不写入假真机数据）
.\ai312\Scripts\python.exe scripts\real_robot_w9_runner.py --dry-run-sim
```

---

## 四、返车后真机补录命令（一次性 25 分钟护膝验收）

真机连上 STA 并确认 `:8000` 处于 `mode=real`、电量 `>25%`、急停可用后执行：

```powershell
.\ai312\Scripts\python.exe scripts\real_robot_w9_runner.py `
  --base-url http://127.0.0.1:8000 `
  --username admin --password <你的密码> `
  --suite all --trials 5 --surface tile --confirm-real
```

脚本将逐轮等待现场安全确认并自动落盘 `results/real_robot_w9_trials.json` 与 Markdown 对照表，可直接回填 `docs/technical_report_draft.md` 与飞书汇报。
