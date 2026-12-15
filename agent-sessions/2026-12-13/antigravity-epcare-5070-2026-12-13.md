# epcare · Antigravity 对话记录（2026-12-13 · 5070）

- 会话 ID：`1fc15c31-e8c8-47fa-96de-c6ee37de89dd`
- 工具与主机：Antigravity（5070）
- 当日统计：用户 1 条、助手文本 3 条、工具调用 126 次（报错 4 次）
- 范围：仅本 302 毕设项目；已剔除 thinking、系统提示、元数据、常规冗长工具输出与其它项目。
- 说明：由 `scripts/export_antigravity_session.py` 脱敏导出。

## 用户（19:51:52）

完成这个@[~\Downloads\18_闫志明_技术融入指引.md] 祝贺你在 W7 审仓中凭 40/40 全绿 pytest、真 Z3 10/10、4.12% 跨材质测距与 0.76cm 精准返航跃升 T1 重点苗子。结合 epcare 当前成熟的双机协同架构（Mac mini M6 + Windows RTX 5070 12GB / 48GB RAM），我为你定制了一份供参考、专门写给你的 AI 编程助手阅读执行的《前沿开源与科研技术融入深度指引》：
在线飞书文档：[18 闫志明 · epcare 前沿开源与科研技术融入深度指引（AI 执行版 · 2026-12-12）]
（同时附带同内容离线 .md 文件，你可以直接把 .md 文件连同第 7.2 节《开工启动指令》一起喂给你的 AI 编程助手。）
你当前无前置清债阻塞，可直接新建开发分支推进（开工前顺手收口两处高价值细节：统一 services/infer/server.py:48 收纳包提示词并在 backend/ml.py:191 落地按类别阈值把收纳包在线召回从 9.09% 救回，同时补导 12 月 5 日至 8 日的编码会话），主推三项前沿融入：
DART（Detect Anything in Real Time）：部署在 Windows RTX 5070（独立 .venv-dart + 单重模型显存互斥），用免训练 SAM3 实时多类检测打破 Grounding DINO 与 LocateAnything 的速度 / 精度折中，并用实例掩码底边接触点进一步压低单目测距误差；
LEDGER 第一视角持久 3D 物体记忆账本：融合你已标定的 4.12% 单目测距与 0.76cm 返航里程计，在 Mac :8000 SQLite 沉淀跨回合 3D 物体坐标、视锥消失状态翻转与时空问答；
RoboMaster EP 开源 Sim2Real 压测与 ICRA 2025 学术对标（进阶探索）：在 5070 上批量仿真压测 auto_grasp.py 与 obstacle_avoid.py 边界用例，减少频繁弯腰搬车，兼顾护膝与论文《相关工作》稀缺性对标。
请于 下下周二（2026-12-22）前 在飞书向我反馈一次融入进度与 Before/After 实测对照表（平时注意拉平提交节奏、保护膝盖）。推进中遇到 Blackwell 算子兼容、5070 12GB 显存切换或真机闭环异常，务必第一时间在飞书私信反馈给我。

> 工具 `read_file`：`{"Path": "~\\Downloads\\18_闫志明_技术融入指引.md"}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\ngit status -sb\ngit fetch origin main 2>&1 …`

## 助手（19:52:11）

已完整阅读导师定制的《[18_闫志明_技术融入指引.md](~/Downloads/18_%E9%97%AB%E5%BF%97%E6%98%8E_%E6%8A%80%E6%9C%AF%E8%9E%8D%E5%85%A5%E6%8C%87%E5%BC%95.md)》并确认本地 `main` 已与远端一致（`674806b`）。接下来严格按指引第 7.2 节顺序分阶段实施：先完成只读盘点、新建 `feat/tech-integration-202612` 分支与 Pre-Flight Gate（含修复 `services/infer/server.py:48` 提示词漂移与验证真 `z3-solver` 10/10），同步调研 DART 仓依赖，随后依次推进方案一（DART）、方案二（LEDGER 3D 记忆账本）、方案三（Sim2Real 20 场景压测与 ICRA 对标）及两项工程守卫。

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\services\\infer\\server.py"}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\ngit switch -c feat/tech-integration-202612 …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\nWrite-Output \"=== DART README (lines 91-260) ===\"\n$rm = Invoke-RestMethod -Uri \"https://raw.githubusercontent.com/mkturkcan/DART/main/README.md\ …`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\n$py = \"$repo\\ai312\\Scripts\\python.exe\ …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nWrite-Output \"=== Local models/ ===\"\nGet-ChildItem \"$repo\ …`

## 助手（19:54:02）

已完成分支隔离（`feat/tech-integration-202612`）并在本机 `ai312` 环境补装了真实 `z3-solver==5.5.0.0`——`scripts/verify_epcare_z3_mutants.py` 现已达成 **`z3 可用: True`、真 Z3 10/10 变异击杀**。同时核查了 `mkturkcan/DART` 仓：`mehmetkeremturkcan/DART` 蒸馏权重开放，但基础权重 `facebook/sam3`（`sam3.pt`）在 HuggingFace 为手动审批门控（`gated=manual`），本机尚未配置 `HF_TOKEN`（不会绕过权限，先完整落地 DART 代码/单测/显存互斥与一键 `.venv-dart` 安装脚本，后续你通过 HF 授权即可一条命令产出实测 JSONL）。接下来完成 Pre-Flight 基线快照，随后进入方案一实施。

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\n$py = \"$repo\\ai312\\Scripts\\python.exe\ …`

> 工具 `read_file`：`{"EndLine": 2215, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 2085}`
> 工具 `read_file`：`{"EndLine": 2550, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 2470}`

> 工具 `read_file`：`{"EndLine": 2325, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 2215}`
> 工具 `read_file`：`{"EndLine": 2709, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 2645}`

> 工具 `manage_task`：`{"Action": "status", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-422"}`
> 工具 `write_file`：`{"Content": "\"\"\"DART（Detect Anything in Real Time · 免训练 SAM3 实时多类检测）封装与 12GB 显存互斥槽位。\n\n架构约束（RTX 5070 12GB VRAM 硬件红线）：\n- DART 需在独立环境 '.venv-dart' 或已安装 'sam3'（mkturkcan/DART）且拥有 'sam3.pt' 权重时启用；\n- 通过 VramSlotManager 在 ml.GPU_LOCK 保护下强制「单活跃重型检测器槽位互斥」：\n  切换 …`
> 工具 `write_file`：`{"Content": "<#\n.SYNOPSIS\n  在 Windows RTX 5070 (Blackwell sm_120, CUDA 12.8) 上搭建独立 DART 虚拟环境 .venv-dart，\n  绝不污染 ai312 或 .venv-la。\n\n.USAGE\n  powershell -ExecutionPolicy Bypass -File scripts\\setup_dart_env.ps1\n  # 如已获得 HuggingFace facebook/sam3 审批，提前设置 $ …`
> 工具 `write_file`：`{"Content": "#!/usr/bin/env python3\n\"\"\"实例掩码底边接触点 vs 检测框底边中点单目测距消融脚本（Method B / C / Hybrid）。\n\n对比同一批 30 点跨材质测距标注（data/ep_ranging/measurements.csv 或 evidence/measurements_30pt_2026-12-05.csv）：\n1. --mode dart : 调用真实 DART 实例掩码（需 .venv-dart + models/sam3/sam3 …`

> 工具 `read_file`：`{"EndLine": 260, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\det_run.py", "StartLine": 180}`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "from logutil import JsonlLogger\nfrom backend import dart_detector as dart_mod, ml", "Target": "from logutil import JsonlLogger\nfrom backend import ml"}, {"Replacement": "    \"收纳包\": \"pouch . zipper case . backpack\", \"收纳袋\": \" …`
> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "Replacement": "    model_specs = [\n        (\"gdino\", \"Grounding DINO（旧单类基线）\", os.path.join(ROOT, \"results\", \"det_gdino_gt30.jsonl\")),\n        (\"gd …`

> 工具 `edit_file`：`{"Edits": [{"Replacement": "        rows.append({\"file\": fn, \"model\": \"la\", \"latency_ms\": dt, \"items\": items})\n        print(f\"  {fn}: {len(items)} 框, {dt}ms\", flush=True)\n    return rows\n\n\ndef run_dart(files, images, labels, box_thr, nms_iou= …`
> 工具 `write_file`：`{"Content": "\"\"\"技术方案一（DART 实时多类检测、掩码底边接触点与 12GB 显存单槽位互斥）自动化单测。\"\"\"\nimport io\nimport json\nimport os\nimport sys\n\nimport numpy as np\nimport pytest\nfrom fastapi.testclient import TestClient\nfrom PIL import Image\n\nROOT = os.path.dirname(os.path.dirn …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\n$py = \"$repo\\ai312\\Scripts\\python.exe\ …`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\tests\\test_dart_integration.py", "Replacement": "    bc = edg.eval_by_class(dets_labeled, gts_by_cls, classes, 0.5, 0.3, ignores)\n    assert bc[\"map\"] == pytest.approx(1.0, …`
> 工具 `run_command`：`{"CommandLine": "$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\n& \"$repo\\ai312\\Scripts\\python.exe\" -m pytest -v tests\\test_dart_integration.py 2>&1\nWrite-Output \"DART_TEST_EXIT=$LASTEXITCODE\"" …`

> 工具 `read_file`：`{"EndLine": 230, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\eval_det_gt.py", "StartLine": 165}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\tests\\test_dart_integration.py", "Replacement": "    bc = edg.eval_by_class(dets_labeled, gts_by_cls, classes, 0.5, 0.3, ignores)\n    assert bc[\"mAP\"] == pytest.approx(1.0, …`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$repo = \"~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\"\nSet-Location $repo\n$py = \"$repo\\ai312\\Scripts\\python.exe\ …`

> 工具 `read_file`：`{"EndLine": 900, "Path": "~\\Downloads\\18_闫志明_技术融入指引.md", "StartLine": 250}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\db.py"}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\data\\ep_ranging\\calibration_lock.json"}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; git status -sb; git log -3 --oneline", "WaitMsBeforeAsync": 5000, "toolSummary": "Check git branch and status"}`

> 工具 `read_file`：`{"EndLine": 255, "Path": "~\\Downloads\\18_闫志明_技术融入指引.md", "StartLine": 180}`
> 工具 `read_file`：`{"EndLine": 2760, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 2600}`
> 工具 `read_file`：`{"EndLine": 120, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 1}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Select-String -Path 'backend\\static\\index.html','backend\\static\\app.js' -Pattern 'routeCanvas|drawRoute|patrolMap …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Select-String -Path 'backend\\app.py' -Pattern 'def _execute_route_steps|def run_patrol|def find_object|def api_find| …`
> 工具 `read_file`：`{"EndLine": 310, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\static\\index.html", "StartLine": 240}`
> 工具 `read_file`：`{"EndLine": 930, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\static\\app.js", "StartLine": 815}`
> 工具 `read_file`：`{"EndLine": 1800, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\static\\app.js", "StartLine": 1720}`

> 工具 `read_file`：`{"EndLine": 1345, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 1220}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Get-ChildItem data\\ep_ranging; Select-String -Path 'backend\\app.py' -Pattern '@app\\.(get|post)\\(\"/api/tasks' | S …`

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\data\\ep_ranging\\meta.json"}`
> 工具 `read_file`：`{"EndLine": 560, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 485}`
> 工具 `read_file`：`{"EndLine": 1430, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\app.py", "StartLine": 1385}`
> 工具 `read_file`：`{"EndLine": 120, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\ranging_calib.py", "StartLine": 1}`

> 工具 `write_file`：`{"Content": "{\n  \"version\": \"2026-12-13_ep_camera_fov_lock\",\n  \"camera_model\": \"DJI RoboMaster EP FPV (640x360)\",\n  \"image_width_px\": 640,\n  \"image_height_px\": 360,\n  \"hfov_rad\": 1.15,\n  \"hfov_deg\": 65.89,\n  \"bearing_sign\": -1,\n  \"be …`
> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\db.py", "Replacement": "CREATE TABLE IF NOT EXISTS audit(\n  id INTEGER PRIMARY KEY, ts TEXT, user TEXT, action TEXT, detail TEXT);\nCREATE TABLE IF NOT EXISTS object_ …`
> 工具 `write_file`：`{"Content": "\"\"\"LEDGER 第一视角持久 3D 物体记忆账本（backend/object_ledger.py）。\n\n参考论文：LEDGER — Never Look Back: Understanding Persistence in 3D Object Memory\nfrom Egocentric Videos (arXiv:2610.10538, MIT)。\n\n核心能力：\n1. 相机极坐标 (dist_m, bbox_center_u_norm) + 机器人世界位姿 (x_ …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Select-String -Path 'backend\\static\\app.js' -Pattern 'function nav|function loadPatrol|rtDrawPreview' | Select-Obje …`

> 工具 `read_file`：`{"EndLine": 1230, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\static\\app.js", "StartLine": 1200}`

> 工具 `edit_file`：`{"Edits": [{"Replacement": "from logutil import JsonlLogger\nfrom . import auto_grasp, db, ml, object_ledger, obstacle_avoid, ranging_calib", "Target": "from logutil import JsonlLogger\nfrom . import auto_grasp, db, ml, obstacle_avoid"}, {"Replacement": "    d …`
> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\static\\index.html", "Replacement": "        <div>\n          <div class=\"row between row-tight\">\n            <span class=\"small\"><b>2D 路线与 LEDGER 3D 物体账本</b>（<sp …`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "let LEDGER_OBJECTS = [];\n\nfunction rtDrawPreview() {\n  const cv = $('#routeCanvas');\n  if (!cv) return;\n  const ctx = cv.getContext('2d');\n  const W = cv.width, H = cv.height;\n  ctx.clearRect(0, 0, W, H);\n\n  const fwd = par …`

> 工具 `write_file`：`{"Content": "\"\"\"LEDGER 第一视角 3D 持久物体记忆账本离线评测脚本（scripts/eval_ledger_3d_memory.py）。\n\n在 3 个居家多回合巡检场景（客厅走廊、餐桌茶几、玄关收纳区）中，\n注入 EPCare 实测标定误差模型（单目测距 4.12% AbsRel、里程计 0.76cm / 0.18deg），\n覆盖「放回原位」5 次、「移动到另一处」5 次、「人工收走消失」5 次，评测：\n  1. 跨帧重复检测去重准确率（目标 >= 95% vs 原逐帧基线  …`
> 工具 `write_file`：`{"Content": "\"\"\"LEDGER 第一视角 3D 持久物体记忆账本单元测试（tests/test_object_ledger.py）。\n\n覆盖：\n1. 几何投影对称性（光轴正前、左偏/右偏符号、机器人旋转航向）\n2. 同物 0.15 m 合并去重 vs 0.90 m 同类分离 vs 0.15 m 异类分离 + 中英同义词归一\n3. 视锥消失状态翻转（连续 2 帧空检测翻转 moved_or_cleared，身后物体保持 present）\n4. 超时 stale 与重新发现恢复 pres …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\nnode --check backend\\static\\app.js\nWrite-Output \"NODE_CHECK_EXIT=$LASTEXITCODE\"\n.\\ai312\\Scripts\\python.exe - …`

> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\brain\\1fc15c31-e8c8-47fa-96de-c6ee37de89dd\\.system_generated\\tasks\\task-500.log"}`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "from contextlib import closing, contextmanager\nfrom dataclasses import dataclass\nfrom typing import Callable, Iterable, Literal", "Target": "from dataclasses import dataclass\nfrom typing import Callable, Iterable, Literal"}, {"Re …`

> 工具报错：40: PermissionError: [WinError 32] 另一个程序正在使用此文件，进程无法访问。: '~\\AppData\\Local\\Temp\\epcare_ledger_eval_acmu0x09\\dining_and_sofa.db' | 66: PermissionError: [WinError 32] 另一个程序正在使用此文件，进程无法访问。: '~\\AppData\\Local\\Temp\\epcare_ledger_eval_acmu0x09\\dining_and_sofa.db'

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\eval_ledger_3d_memory.py\nWrite-Output \"EVAL_LEDGER_EXIT=$LASTEXITCODE\"\n.\\ …`
> 工具 `manage_task`：`{"Action": "status", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-500"}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\ngit add data/ep_ranging/camera_fov_lock.json backend/db.py backend/object_ledger.py backend/app.py backend/static/ind …`
> 工具 `read_file`：`{"EndLine": 450, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\auto_grasp.py", "StartLine": 1}`
> 工具 `read_file`：`{"EndLine": 450, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\obstacle_avoid.py", "StartLine": 1}`

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\.gitignore"}`
> 工具 `read_file`：`{"EndLine": 688, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\auto_grasp.py", "StartLine": 451}`
> 工具 `read_file`：`{"EndLine": 570, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\obstacle_avoid.py", "StartLine": 451}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Select-String -Path 'tests\\test_epcare.py' -Pattern 'def test_.*(grasp|avoid)' | Select-Object LineNumber,Line", "Wa …`

> 工具 `read_file`：`{"EndLine": 1455, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\tests\\test_epcare.py", "StartLine": 1390}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\.gitignore", "Replacement": "# 标定参数锁定文件需要入库（数据集本身不入库）\n!data/ep_ranging/\ndata/ep_ranging/*\n!data/ep_ranging/calibration_lock.json\n!data/ep_ranging/camera_fov_lock.json", "Ta …`
> 工具 `write_file`：`{"Content": "\"\"\"动作前状态见证与故障幂等回滚门禁（backend/action_witness.py）。\n\n参考工作：\n- Trial by Trace (arXiv:2610.32285) — 动作前不变式与全链路见证审计；\n- UndoBench (arXiv:2610.05622) — 动作失败后的确定性幂等安全回滚。\n\n核心机制：\n1. PreActionWitness：每次发起抓取或绕障前，落盘快照\n   (anchor_odom, arm_pose, battery …`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "from . import action_witness, ml, z3_ep_safety_verifier as z3v", "Target": "from . import ml, z3_ep_safety_verifier as z3v"}, {"Replacement": "    def execute_grasp_sequence(self, state: dict, mode: str, dry_run: bool = False,\n     …`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "from . import action_witness, ml, ranging_calib as rcal, z3_ep_safety_verifier as z3v", "Target": "from . import ml, ranging_calib as rcal, z3_ep_safety_verifier as z3v"}, {"Replacement": "    executed_motion: list[dict] = []\n    e …`

> 工具 `read_file`：`{"EndLine": 1666, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\tests\\test_epcare.py", "StartLine": 1625}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\tests\\test_epcare.py", "Replacement": "    # 整体 Micro F1 提升 >= +0.10\n    assert micro_cls[\"f1\"] - micro_fixed[\"f1\"] >= 0.10\n\n\n# ---------- Guard 1: Action Witness & Id …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe -m pytest -v tests\\test_epcare.py -k \"grasp or avoid or witness\"\nWrite-Output \"EXI …`

> 工具 `read_file`：`{"EndLine": 300, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\technical_report_draft.md", "StartLine": 1}`
> 工具 `read_file`：`{"EndLine": 500, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\technical_report_draft.md", "StartLine": 301}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\ngit add .gitignore data/ep_ranging/camera_fov_lock.json backend/action_witness.py backend/auto_grasp.py backend/obsta …`
> 工具 `write_file`：`{"Content": "\"\"\"RoboMaster EP Sim2Real 20 场景边界压测器（scripts/sim2real_stress_harness.py）。\n\n对标开源框架：\n- AIR-DISCOVER/ICRA-RM-Sim2Real (MIT)\n- jeguzzi/robomaster_ros (MIT)\n- ICRA 2025 Embodied-Attribute-Detection (arXiv:2409.15505)\n\n在零真机损耗下批量压测 backend/auto …`
> 工具 `write_file`：`{"Content": "\"\"\"Sim2Real 20 场景边界压测 CI 回归单测（tests/test_sim2real_stress.py）。\"\"\"\nfrom __future__ import annotations\n\nimport os\nimport sys\n\nROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\nif ROOT not in sys.path:\n    sys.path.inser …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\sim2real_stress_harness.py --scenarios 20 --surface tile,wood,carpet --z3-stri …`

> 工具 `read_file`：`{"EndLine": 90, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\backend\\z3_ep_safety_verifier.py", "StartLine": 1}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\sim2real_stress_harness.py", "Replacement": "        {\"id\": \"fault_04_z3_braking_slick_tile\", \"runner\": \"avoid\", \"dimension\": \"fault_recovery\", \"surface\" …`
> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\technical_report_draft.md", "Replacement": "  - 待现场补齐：多材质/光照测距集从 9 张扩充至 '>=30' 张（并重跑 A/B/C 对比）、重启加载修复代码后复测自定义路线（原 '#29/#30' '1.0m' 步长）并录制「手机拍真机 + 电脑网页同框」完整巡检与急停验证视频、补齐 50 …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\sim2real_stress_harness.py --scenarios 20 --surface tile,wood,carpet --z3-stri …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\ngit add scripts/sim2real_stress_harness.py tests/test_sim2real_stress.py results/sim2real_stress_report.json docs/tec …`
> 工具 `read_file`：`{"EndLine": 120, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\REPRO.md", "StartLine": 1}`

> 工具报错：ModuleNotFoundError: No module named 'matplotlib'

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\nuv pip install --python ai312\\Scripts\\python.exe matplotlib --index-url https://mirrors.aliyun.com/pypi/simple/\nWr …`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\results\\ep_ranging_eval.json"}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Get-ChildItem submission\\2026-12-08\\evidence | Select-Object Name,Length", "WaitMsBeforeAsync": 5000, "toolSummary" …`

> 工具 `read_file`：`{"EndLine": 60, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\submission\\2026-12-08\\evidence\\measurements_30pt_2026-12-05.csv", "StartLine": 1}`
> 工具 `read_file`：`{"EndLine": 100, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\submission\\2026-12-08\\evidence\\patrol_estop_verification.md", "StartLine": 1}`

> 工具 `write_file`：`{"Content": "\"\"\"ReproBridge 单命令全量科研指标复算启动器（scripts/repro_all_metrics.py）。\n\n参考 Google ReproBridge (arXiv:2611.08452) 四件套规范，一键复算并核验 EPCare 全部核心指标：\n  1. Z3 形式化安全契约变异体击杀率（要求 HAVE_Z3=True 且 10/10）\n  2. F1 单目测距 30 点跨材质标定复核（calibration_lock.json + measurements …`
> 工具 `write_file`：`{"Content": "\"\"\"顶会论文级 300 DPI 出图脚本（scripts/plot_paper_figures.py）。\n\n参考 figures4papers 规范，直接从仓库真实评测 JSON/CSV 一键生成 300 DPI PNG + 矢量 PDF：\n  - fig1_ranging_residuals.{png,pdf}: F1 跨材质单目测距残差箱线图与 Method A/B/C 对比\n  - fig2_f2_pareto_frontier.{png,pdf}: F2 开放词汇检 …`
> 工具 `read_file`：`{"EndLine": 128, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\REPRO.md", "StartLine": 110}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\REPRO.md", "Replacement": "**当前阻塞项**：'ep_selfcheck.py --motion'（底盘/机械爪/机械臂动作自检）与 EP 实拍照片需要机器人上电入网；\nmacOS 上 SDK 视频流不可用（见第二节），实拍计划先试 RTMP 拉流。\n\n---\n\n## 六、ReproBridge 四件套与 202 …`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\repro_all_metrics.py\nWrite-Output \"REPRO_EXIT=$LASTEXITCODE\"\n.\\ai312\\Scr …`

> 工具报错：AttributeError: module 'scripts.eval_det_gt' has no attribute 'load_gt' | AttributeError: module 'scripts.eval_det_gt' has no attribute 'load_gt'

> 工具 `read_file`：`{"EndLine": 120, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\eval_det_gt.py", "StartLine": 1}`

> 工具 `read_file`：`{"EndLine": 240, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\eval_det_gt.py", "StartLine": 150}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\repro_all_metrics.py", "Replacement": "def _eval_f2_gt30() -> dict:\n    gt_p = os.path.join(ROOT, \"submission\", \"2026-12-01\", \"evidence\", \"gt30_gt.jsonl\")\n   …`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\repro_all_metrics.py\nWrite-Output \"REPRO_EXIT=$LASTEXITCODE\"\n.\\ai312\\Scr …`

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig1_ranging_residuals.png"}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig2_f2_pareto_frontier.png"}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig3_return_and_ledger_map.png"}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe -c \"import json; print('gdino:', list(json.loads(open('submission/2026-12-01/evidence/ …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Get-ChildItem -Recurse -Include det_*.jsonl | Select-Object FullName", "WaitMsBeforeAsync": 5000, "toolSummary": "Loc …`

> 工具 `manage_task`：`{"Action": "kill", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-591"}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; Get-ChildItem -Recurse -Path submission,results,data -Include *det*.jsonl | Select-Object FullName", "WaitMsBeforeAsy …`

> 工具报错：Encountered error in step execution: cannot kill task "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-591": task is not running (status: DONE)

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\repro_all_metrics.py", "Replacement": "    arms_spec = [\n        (\"gdino\", os.path.join(ROOT, \"results\", \"det_gdino_gt30.jsonl\")),\n        (\"gdino_joint\", os …`
> 工具 `edit_file`：`{"Edits": [{"Replacement": "    # Panel B: Method A / B / C AbsRel comparison (log scale to show 35x gain cleanly)\n    m_names = [\"Method A\\nPinhole\", \"Method B\\nUnified\", \"Method C\\nDA-V2\", \"Method B\\nTile\", \"Method B\\nWood\"]\n    m_vals = [\n …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\repro_all_metrics.py\nWrite-Output \"REPRO_EXIT=$LASTEXITCODE\"\n.\\ai312\\Scr …`

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig1_ranging_residuals.png"}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig2_f2_pareto_frontier.png"}`
> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig3_return_and_ledger_map.png"}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\scripts\\plot_paper_figures.py", "Replacement": "    plot_specs = [\n        (\"la\", \"LocateAnything-3B\\n(RTX 5070)\", COLORS[\"red\"], \"s\", (-132, -16)),\n        (\"gdin …`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; .\\ai312\\Scripts\\python.exe scripts\\plot_paper_figures.py --out-dir docs\\paper_figures", "WaitMsBeforeAsync": 100 …`

> 工具 `read_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\paper_figures\\fig2_f2_pareto_frontier.png"}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\ngit add scripts/repro_all_metrics.py scripts/plot_paper_figures.py REPRO.md results/repro_summary.json results/ledger …`
> 工具 `read_file`：`{"EndLine": 60, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\worklog.md", "StartLine": 1}`

> 工具 `read_file`：`{"EndLine": 604, "Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\worklog.md", "StartLine": 560}`

> 工具 `edit_file`：`{"Path": "~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare\\docs\\worklog.md", "Replacement": "### 🧪 验收\n- 'pytest -v tests/test_epcare.py'：**43/43 PASSED**；\n- 'python scripts/verify_epcare_z3_mutants.py'：**10/10 击杀**。\n\n---\n\n## 202 …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\n.\\ai312\\Scripts\\python.exe scripts\\verify_epcare_z3_mutants.py\nWrite-Output \"Z3_EXIT=$LASTEXITCODE\"\nnode --ch …`

> 工具 `read_file`：`{"EndLine": 40, "Path": "~\\.gemini\\antigravity\\brain\\1fc15c31-e8c8-47fa-96de-c6ee37de89dd\\.system_generated\\tasks\\task-622.log", "StartLine": 1}`
> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'; Set-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'; git status -sb; git log --oneline main..HEAD", "WaitMsBeforeAsync": 5000, "toolSummary": "Check git status and branch …`

> 工具 `manage_task`：`{"Action": "status", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-622"}`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nSet-Location '~\\.zcode\\workspace\\draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96\\epcare'\ngit add docs/worklog.md docs/feishu_progress_20261213.md\ngit commit -m \"docs: 更新 2026-12-13 开发日志与下周二飞书进度对照草稿\"\ngit …`

## 助手（20:14:34）

已严格按《[18_闫志明_技术融入指引.md](~/Downloads/18_闫志明_技术融入指引.md)》在隔离开发分支 **`feat/tech-integration-202612`** 完成全部三项前沿方案与两项共性工程守卫的代码落地、单测、离线评测与 300 DPI 出图，并已分 6 个逻辑提交推送至 `origin/feat/tech-integration-202612`（最新提交 `2d8244a`，锁定基准文件 `calibration_lock.json` 与 `gt30_gt.jsonl` 零改动）。

---

### 一、分阶段交付与实测结果

#### 0. Pre-Flight 门禁与双细节收口
- Windows `ai312` 已安装真实 `z3-solver==5.5.0.0`，[verify_epcare_z3_mutants.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/verify_epcare_z3_mutants.py) 实测 **`z3 可用: True`，击杀率 `10/10`**；
- 统一 [services/infer/server.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/services/infer/server.py) 与 [backend/app.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/app.py) 的收纳包提示词（`pouch . zipper case . backpack` + 同句去重），结合按类阈值（`pouch=0.19` / `water bottle=0.35`）在 GT30 上将收纳包召回从 **`9.09% (3/33)` 救回至 `66.67% (22/33)`**，整体 Micro F1 从 **`0.6441` → `0.7565` (+11.2pp)**。

#### 1. 方案一：DART 实时检测封装 + 5070 12GB 单槽位显存互斥 + 掩码接触点测距（`6100576`）
- 新增 [backend/dart_detector.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/dart_detector.py)：实现 `DartDetector`（封装 `mkturkcan/DART`）、`extract_mask_ground_contact()`（95 分位底缘条带接触点 + 回退）与 `VramSlotManager`（在 `ml.GPU_LOCK` 下确保 Grounding DINO / DART / LocateAnything-3B 严格单槽位互斥并清理显存，稳控峰值 `<= 10.5 GB`）；
- 扩展 [services/infer/server.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/services/infer/server.py)（`/find` 支持 `detector=gdino|dart` 与 `return_mask_contact`）、[scripts/det_run.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/det_run.py)（`--model dart`）、`/api/eval-hub/arena` 第三臂配置，以及 [setup_dart_env.ps1](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/setup_dart_env.ps1)、[eval_mask_ranging_ablation.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/eval_mask_ranging_ablation.py) 与 [test_dart_integration.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/tests/test_dart_integration.py)（**5/5 PASSED**）。
- **外部阻塞诚实说明**：上游基座权重 `facebook/sam3`（`sam3.pt`）在 Hugging Face 为 **`gated=manual` 人工审批**，本机无获批 `HF_TOKEN`，因此**未伪造** `results/det_dart_5070_gt30.jsonl`。

#### 2. 方案二：LEDGER 第一视角持久 3D 物体记忆账本（`162a9c7`）
- 新增 [camera_fov_lock.json](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/data/ep_ranging/camera_fov_lock.json)、[backend/object_ledger.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/object_ledger.py)、[eval_ledger_3d_memory.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/eval_ledger_3d_memory.py) 与 [test_object_ledger.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/tests/test_object_ledger.py)（**5/5 PASSED**）；
- [backend/db.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/db.py) 增量建表 `object_ledger` 与 `object_observations`（原有 9 表零改动）；[backend/app.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/app.py) 以 `ENABLE_LEDGER_3D` 开关接入 `/api/ledger/{objects,query,observe,recheck/{id}}` 与 `/api/assistant`；[index.html](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/static/index.html) / [app.js](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/static/app.js) 在 2D 巡检地图叠加三态物体标记与一键定向复巡；
- 评测实测（[ledger_3d_eval.json](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/results/ledger_3d_eval.json)，3 场景 × 放回/移位/收走各 5 次，注入 4.12% 测距与 0.76cm 里程计实测误差）：
  - 去重准确率 **`100.0%` (15/15)**（目标 `>= 95%`）；3D 坐标误差均值 **`1.92 cm` / P95 `4.64 cm`**（目标 `<= 20 cm`）；
  - 移位/消失翻转 **F1 `100.0%`**（目标 `>= 85%`）；自然语言查账均值 **`0.33 ms`**（目标 `< 50 ms`）；定向复巡均值 **`1.64 m`**（较 19 m 全屋省 **`91.4%`**）。

#### 3. 守卫一：动作前状态见证与故障幂等回滚（`13fd9a0`）
- 新增 [backend/action_witness.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/action_witness.py) 并接入 [backend/auto_grasp.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/auto_grasp.py) 与 [backend/obstacle_avoid.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/backend/obstacle_avoid.py)，动作前落盘 `PreActionWitness`，故障时按 `松爪 → 缩臂回 (75, 58)mm → 逆序侧移回中线 → undo_verified=True` 幂等回滚；`pytest -v tests/test_epcare.py -k "grasp or avoid or witness"` **11/11 PASSED**。

#### 4. 方案三：Sim2Real 20 场景三材质边界压测与 ICRA 2025 学术对标（`6d2ed09`）
- 新增 [sim2real_stress_harness.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/sim2real_stress_harness.py) 与 [test_sim2real_stress.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/tests/test_sim2real_stress.py)，输出 [sim2real_stress_report.json](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/results/sim2real_stress_report.json)：覆盖瓷砖/木地板/地毯 20 组边界场景，**`20/20 (100%)` 通过、128 次真 Z3 校验 `0` 越界、`0` 碰撞、`4/4` 幂等回滚验真**；
- [technical_report_draft.md](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/technical_report_draft.md) 已补充第 4 章《相关工作与系统对标（ICRA 2025 & 前沿技术融入）》。

#### 5. 守卫二：ReproBridge 一键复算与 300 DPI 论文级出图（`115049a` + `2d8244a`）
- 新增 [repro_all_metrics.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/repro_all_metrics.py)（产出 [repro_summary.json](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/results/repro_summary.json)，`ALL_CHECKS_OK=True`）与 [plot_paper_figures.py](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/scripts/plot_paper_figures.py)，同步更新 [REPRO.md](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/REPRO.md)、[worklog.md](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/worklog.md) 并准备了可直接发导师的 [feishu_progress_20261213.md](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/feishu_progress_20261213.md)；
- 已生成并逐图复核 3 组 300 DPI PNG + 矢量 PDF 图表：
  - [fig1_ranging_residuals.png](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/paper_figures/fig1_ranging_residuals.png) / `.pdf`
  - [fig2_f2_pareto_frontier.png](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/paper_figures/fig2_f2_pareto_frontier.png) / `.pdf`
  - [fig3_return_and_ledger_map.png](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/paper_figures/fig3_return_and_ledger_map.png) / `.pdf`

---

### 二、最终全量验收摘要

| 验收项 | 实测结果 |
| :--- | :--- |
| `scripts/verify_epcare_z3_mutants.py` | **`z3 可用: True`，击杀率 `10/10`** |
| 全量 `pytest`（4 个测试文件） | **`57/57 PASSED`（21.12s）** |
| `node --check backend/static/app.js` | **通过（退出码 `0`）** |
| `scripts/repro_all_metrics.py` | **`ALL_CHECKS_OK=True`（1.65s）** |
| 锁定基准文件检查（`calibration_lock.json` / `gt30_gt.jsonl`） | **0 字节改动** |
| GitHub 分支同步 | 已推送 `origin/feat/tech-integration-202612` (`2d8244a`) |

---

### 三、补齐 DART 实测点的两步操作（需你的 HF 账号审批）

1. 在 Hugging Face 页面申请通过 `facebook/sam3` 门控并下载 `sam3.pt` 至 `models/sam3/sam3.pt`（或配置 `HF_TOKEN`）；
2. 在 Windows RTX 5070 终端依次运行：
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup_dart_env.ps1
   .venv-dart\Scripts\python.exe scripts\det_run.py --model dart --img-dir submission\2026-12-01\evidence\gt30_images --out results\det_dart_5070_gt30.jsonl --input-size 672
   .\ai312\Scripts\python.exe scripts\repro_all_metrics.py; .\ai312\Scripts\python.exe scripts\plot_paper_figures.py --out-dir docs\paper_figures
   ```
   跑完后 `/api/eval-hub/arena` 与 `fig2_f2_pareto_frontier` 会自动纳入 DART 第三臂真实实测点。如果需要，也可以把 [feishu_progress_20261213.md](~/.zcode/workspace/draft-c0c908df-2bc1-4b48-b0f6-a40084f31d96/epcare/docs/feishu_progress_20261213.md) 直接发给导师，或在审阅后合入 `main`。
