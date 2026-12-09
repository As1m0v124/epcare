# epcare · Antigravity 对话记录（2026-12-02 · 5070）

- 会话 ID：`1fc15c31-e8c8-47fa-96de-c6ee37de89dd`
- 工具与主机：Antigravity（5070）
- 当日统计：用户 4 条、助手文本 5 条、工具调用 28 次（报错 2 次）
- 范围：仅本 302 毕设项目；已剔除 thinking、系统提示、元数据、常规冗长工具输出与其它项目。
- 说明：由 `scripts/export_antigravity_session.py` 脱敏导出。

## 用户（00:08:24）

现在有一个项目，所有的资料都在https://github.com/As1m0v124/epcare

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Stop'\ntry {\n    $repo = Invoke-RestMethod -Uri \"https://api.github.com/repos/As1m0v124/epcare\" -Headers @{\"User-Agent\"=\"Antigravity\"}\n    Write-Output \"=== REPO INFO ===\"\n    Write-Output \"Name: $($repo.f …`

> 工具 `run_command`：`{"CommandLine": "$ErrorActionPreference = 'Continue'\nif (Get-Command gh -ErrorAction SilentlyContinue) {\n    Write-Output \"=== gh auth status ===\"\n    gh auth status 2>&1\n    Write-Output \"=== gh repo view ===\"\n    gh repo view As1m0v124/epcare 2>&1\n …`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\nif (Test-Path $target) {\n    Write-Output \"Already exists at $target\"\n    git -C $target status -s\n    git -C $target log -n 5 --oneline\n} else {\n    New-Item -ItemType Directory - …`

## 助手（00:09:12）

正在将 `As1m0v124/epcare` 仓库克隆到本地目录以便查看项目资料，稍候完成后立即为你梳理项目内容。

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\nif (Test-Path $target) { Remove-Item -Recurse -Force $target }\ngit -c http.version=HTTP/1.1 clone --depth 1 --filter=blob:none --no-checkout https://github.com/As1m0v124/epcare.git $targ …`

> 工具 `manage_task`：`{"Action": "kill", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-10"}`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\nWrite-Output \"=== TOP LEVEL ===\"\ngit -C $target -c core.quotepath=false ls-tree HEAD\nWrite-Output \"'n=== FULL TREE ===\"\ngi …`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\ngit -C $target checkout HEAD -- README.md PROJECT_INDEX.md submission/2026-12-01/README.md 2>&1\nWrite-Output \"=== DONE ===\"",  …`

> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\PROJECT_INDEX.md"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\README.md"}`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\ngit -C $target checkout HEAD -- submission/2026-12-01/01_进度报告.md submission/2026-12-01/README.md 2>&1", "WaitMsBeforeAsync": 10000, "toolSummary": "Checkout latest 2026-12-01 progress rep …`

> 工具报错：+ CategoryInfo          : NotSpecified: (error: unable t...78ad11d99e0e20):String) [], RemoteException | + FullyQualifiedErrorId : NativeCommandError

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\ngit -C $target config http.version HTTP/1.1\ngit -C $target show HEAD:submission/2026-12-01/01_进度报告.md | Out-File -FilePath \"$target\\tmp_report.md\" -Encoding utf8\nWrite-Output \"Exit: …`

> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\tmp_report.md"}`

> 工具 `run_command`：`{"CommandLine": "Remove-Item -Force \"~\\.gemini\\antigravity\\scratch\\epcare\\tmp_report.md\" -ErrorAction SilentlyContinue", "WaitMsBeforeAsync": 5000, "toolSummary": "Remove temporary report file"}`

## 助手（00:20:01）

已拉取并查阅了 `https://github.com/As1m0v124/epcare` 仓库的核心索引与最新进度（已创建轻量本地副本至 `~\.gemini\antigravity\scratch\epcare`，详见 [README.md](~/.gemini/antigravity/scratch/epcare/README.md) 和 [PROJECT_INDEX.md](~/.gemini/antigravity/scratch/epcare/PROJECT_INDEX.md)）。

### 当前项目概况（截至 2026-12-01）
- **定位**：EPCare —— 基于 RoboMaster EP 的居家地面巡检整理机器人（毕设项目），核心包含三大 AI 模块：
  - **F1 单目深度估计**：Depth Anything V2
  - **F2 开放词汇视觉定位**：Grounding DINO（主线） + LocateAnything-3B（RTX 5070 对照臂）
  - **F3 偏好归纳规划**：TidyBot
- **系统架构**：控制服务（`ep38`，限速/急停/审计）+ 后端与前端 10+ 页面（`backend/`）+ CLI / MCP + 5070 远程推理服务。
- **最新进展（12/01 检查点）**：
  - 数据中台网页端已完成（标定锁查看、B 标定滑块、网页点选标注、一键重拟合 + 金丝雀门禁）。
  - 30 帧人工 GT 双模型对比完成：GDINO（AP@0.5 `0.5416` / F1 `0.6331`）明显优于 LocateAnything-3B（AP@0.5 `0.1113` / F1 `0.2293`，无置信度导致 FP 较多）。
  - 真机方形巡检 #25–#27 跑通，#28 验证急停中断；自定义路线 #29/#30 出现首步动作超时待查。
- **待推进项（12/02–12/08 计划）**：
  1. 双模型竞技场 UI（5070 端 LocateAnything 独立服务 + 网页并排对比/模型下拉，注意显存占用）
  2. TidyBot 拖拽纠偏闭环（纠正样本 → 规则更新 → 金丝雀）
  3. 排查自定义路线 #29/#30 首步超时与长步稳定性
  4. 实验室真机补采（200 张测距图 / 300 张标注图 / 100 条找东西真值 / 双视角录屏与急停物理响应）
  5. 技术报告补充与日常 Git 工作流提交

---

请问这次具体想让我协助做什么？（如果你本机已有正在开发的本地仓库目录，也可以直接告诉我路径；或者将 `~\.gemini\antigravity\scratch\epcare` 设为当前工作区后继续开发。）

## 用户（00:20:57）

接下来我我需要干什么

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\nWrite-Output \"=== docs/ ===\"\ngit -C $target -c core.quotepath=false ls-tree -r --name-only HEAD docs/\nWrite-Output \"'n=== su …`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\ngit -C $target checkout HEAD -- docs/dual_hub_plan.md docs/phase2_plan.md docs/known_issues.md docs/worklog.md submission/2026-12-01/04_提交清单.md submission/2026-12-01/01_进度报告.md docs/techn …`

> 工具 `manage_task`：`{"Action": "kill", "TaskId": "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-34"}`

> 工具报错：Encountered error in step execution: cannot kill task "1fc15c31-e8c8-47fa-96de-c6ee37de89dd/task-34": task is not running (status: DONE)

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n$files = @(\n    \"docs/dual_hub_plan.md\",\n    \"docs/phase2_plan.md\",\n    \"docs/known_issues.md\",\n    \"docs/worklog.md\",\n    \"submission/2026-12-01/04_提交清单.md\",\n    \"submis …`

> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\docs\\dual_hub_plan.md"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\docs\\phase2_plan.md"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\docs\\known_issues.md"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\submission\\2026-12-01\\04_提交清单.md"}`

> 工具 `read_file`：`{"EndLine": 120, "Path": "~\\.gemini\\antigravity\\scratch\\epcare\\docs\\worklog.md", "StartLine": 1}`

> 工具 `read_file`：`{"EndLine": 513, "Path": "~\\.gemini\\antigravity\\scratch\\epcare\\docs\\worklog.md", "StartLine": 450}`

## 助手（00:22:28）

结合仓库里的 [01_进度报告.md](~/.gemini/antigravity/scratch/epcare/submission/2026-12-01/01_%E8%BF%9B%E5%BA%A6%E6%8A%A5%E5%91%8A.md)、[04_提交清单.md](~/.gemini/antigravity/scratch/epcare/submission/2026-12-01/04_%E6%8F%90%E4%BA%A4%E6%B8%85%E5%8D%95.md)、[dual_hub_plan.md](~/.gemini/antigravity/scratch/epcare/docs/dual_hub_plan.md) 和 [phase2_plan.md](~/.gemini/antigravity/scratch/epcare/docs/phase2_plan.md)，当前距离**阶段 2 截止（12/15）只剩两周**，接下来按优先级分三块推进：

---

### 一、先确认本周提交收尾（最优先）
- 现在刚过周二 24:00（12/02），先核对 [04_提交清单.md](~/.gemini/antigravity/scratch/epcare/submission/2026-12-01/04_%E6%8F%90%E4%BA%A4%E6%B8%85%E5%8D%95.md) 的三样提交物（审核后的进度报告、约 5 分钟录屏视频、自己改写的日志总结）是否已发给王老师。
- 仓库远端最新 tag 仍停留在 `checkpoint-2026-11-17`，建议补打本周检查点 tag（如 `checkpoint-2026-12-01`）并保持每日提交和 [worklog.md](~/.gemini/antigravity/scratch/epcare/docs/worklog.md) 更新。

---

### 二、本周（12/02–12/08）无真机即可直接开干的开发任务
在台式机（RTX 5070）或 Mac 上就能完成，建议按下面顺序做：

1. **双模型竞技场 UI + 5070 端 LocateAnything 独立服务**（本周主线 #1）
   - 30 帧对比数据（`results/det_la_30.jsonl`、`results/gt_eval.md`）已就绪，只差把 **LA 封装成独立推理服务** + 在网页端加上 **模型下拉切换 & GDINO / LA 并排对比视图**。
   - 注意显存限制：GDINO + LA 同时加载约 10GB（5070 为 12GB），需要做好独立进程/按需卸载或串行推理保护，避免 OOM。
2. **TidyBot 拖拽纠偏进化闭环**（双中台 Tier-2 遗留项）
   - 在收纳习惯页实现：`用户拖拽/手动纠正分类` → 记录纠偏样本（并按规则沉淀到 `LESSONS.md`）→ 触发规则更新 → 影子金丝雀对比验证（不退化才生效）→ 支持一键回滚。
3. **先在代码层排查自定义路线 #29/#30 首步超时**
   - 11/29 实测 8 步自定义路线首步前进 `1.0m (0.5m/s)` 返回「动作执行超时：连接可能已失效」，后续步骤全部 `skipped`。去实验室前先把控制服务的长步分块（默认 0.8m / 90°）、超时阈值和队列/重连日志查清楚并加固。
4. **补充技术报告草稿**
   - 在 [technical_report_draft.md](~/.gemini/antigravity/scratch/epcare/docs/technical_report_draft.md) 中补上「数据中台 + 30 帧双模型对比（GDINO vs LocateAnything）」章节，数据与配图已经现成。

---

### 三、12/15（阶段 2 截止）前必须回实验室补齐的真机硬缺口
这部分是目前最大的风险点，一旦能进实验室、拿到 EP 机器人（注意电量先充到 `>80%`），集中补齐：

1. **测距标定集（当前 9 张 pilot）**：
   - 先快速补采 **21 张**凑够 ≥30 张，触发一次 `recalibrate-commit` 达成双中台 Tier-1 验收；
   - 再按「3 种地面 × 2 种光照」推进到阶段 2 目标 **200 张**（用 `scripts/collect_ranging_data.py` + 数据中台网页标注）。
2. **检测标注 & 找东西真值**：
   - 补采 **300 张居家地面图**（只拍地面和物品）并标注；
   - 建立 `data/zh_find_instructions.csv`（**100 条中文找东西指令 + 真值框**）。
3. **真机闭环与录屏验收**：
   - 复测修好后的自定义路线（替代失败的 #29/#30）；
   - 补录 **巡检双视角视频** 与 **急停物理响应**（#28 目前仅验证了网页软急停中断）；
   - 打通「走到物体前 → 夹起 → 抬升 → 放下」整条抓取链路与「找东西 → 取回」串联；
   - 按 3 角色（家属/护理员/管理员）跑模拟用户真机测试并记录完成率与耗时。

---

### 建议现在立刻开始哪一步？
如果本周提交已经处理完，当前最适合马上动手的是：
- **选项 A**：先排查 **自定义路线 #29/#30 超时 bug**（改动小、能快速修掉真机隐患）；
- **选项 B**：直接开发 **双模型竞技场 UI + 5070 LA 独立服务**（本周计划第一项）；
- **选项 C**：开发 **TidyBot 拖拽纠偏闭环** 或 **补充技术报告**。

你想先从哪一项开始？如果本机已经有完整的本地代码仓库（而不是我刚才临时建的浅克隆），把路径告诉我，我直接基于你的本地目录查代码和动手改。

## 用户（00:25:01）

现在的问题是，grounding模型在标注时标注的过多，比如背景元素，这是否意味着会影响小车实际运行时的判断？我是否需要进行脱敏训练？

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n$files = @(\"backend/ml.py\", \"scripts/det_run.py\", \"results/gt_eval.md\", \"services/infer/server.py\")\nforeach ($f in $files) {\n    $outPath = Join-Path $target $f\n    $dir = Spli …`

> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\backend\\ml.py"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\scripts\\det_run.py"}`
> 工具 `read_file`：`{"Path": "~\\.gemini\\antigravity\\scratch\\epcare\\results\\gt_eval.md"}`

> 工具 `run_command`：`{"CommandLine": "$target = \"~\\.gemini\\antigravity\\scratch\\epcare\"\n$appContent = git -C $target -c http.version=HTTP/1.1 show \"HEAD:backend/app.py\" 2>$null\n$lines = $appContent -split \"'n\"\nWrite-Output \"=== backend/app.py matches for detect / find …`

## 助手（00:26:01）

### 一、会影响小车实际运行时的判断吗？

**会，而且影响很直接。** 看你现在的 [ml.py](~/.gemini/antigravity/scratch/epcare/backend/ml.py#L97-L124)，`detect()` 目前只是按 `score` 降序把所有框原样返回，没有任何空间、尺寸或背景过滤，这在真机上会导致三个问题：

1. **巡检假告警**：墙面、桌腿、远处的箱子或实验室设备被框进来，导致频繁误报，或把不可移动的背景大件当成地面杂物。
2. **「找东西 → 趋近/抓取」跑偏**：一旦背景框的分数高于地上的真目标，小车就会朝桌子/墙角开过去；而且高处或接近地平线的框在 B 方法测距 $Z = a / (v - y_h)$ 下会算出失真距离或 `None`，进一步干扰决策。
3. **污染下游 F3 规划**：误检的背景元素一旦进入 TidyBot 收纳规划，会产生无意义的整理指令。

---

### 二、需要做“脱敏训练”（微调）吗？

**现阶段（阶段 2）不建议立刻做微调，先把「零训练的几何与规则过滤」做扎实。** 原因很现实：

1. **小样本微调反而容易把模型训坏**：现在只有 30 帧 GT（阶段 2 补齐也只有 300 张）。这么小的数据量直接微调 Grounding DINO 很容易**灾难性遗忘**——确实不框你实验室的背景了，但也会把「开放词汇泛化能力」磨掉（换个房间或换一句新描述就检不出来），反倒伤了毕设核心亮点。
2. **从你自己的评测看，GDINO 本身误检并不夸张**：[gt_eval.md](~/.gemini/antigravity/scratch/epcare/results/gt_eval.md) 里，GDINO 在阈值 `0.404` 时 Precision 已经达到 **84.62%**，30 帧总共只有 **8 个 FP**。当前觉得“标得过多”，主要来自**默认阈值偏低（`0.30`）、提示词太泛（如 `box`、`object`）、没有空间约束**，或者看的是 **LocateAnything（无置信度、FP 384）** 的结果。

---

### 三、推荐的解决路径（分两阶段）

#### 1. 立即落地：5 层「零训练」后处理过滤（可干掉 80%–90% 背景误检）
在 [ml.py](~/.gemini/antigravity/scratch/epcare/backend/ml.py) 的 `detect()` 之后加一层可开关的过滤管线：

- **① 提高并分级设置置信度阈值**：把默认 `box_threshold` 从 `0.30` 调到你实测最优的 **`0.40`**（巡检防误报可用 `0.40–0.45`，找东西需高召回可用 `0.35`）。
- **② F1 深度 + B 地平面标定协同过滤（最大优势）**：
  - 丢弃底部接触点 $y_2$ 在画面上半区/地平线以上（例如 $y_2 < 0.35H$ 或 `dist_m is None`）的框——EP 是**地面巡检**机器人，桌上/墙上的框直接排除；
  - 限制有效工作距离（例如只保留 `dist_m <= 2.5m`），远处背景等小车靠近后再判断。
- **③ 框面积/尺寸上限过滤**：过滤掉面积占全图过大（如 `> 35%`）的背景大框（墙、柜子、整张桌子），它们既不是地面杂物也不是 EP 机械爪能抓的物体。
- **④ Prompt 细化 + 负向竞争词（Distractor Prompts）**：
  - 把 [det_run.py](~/.gemini/antigravity/scratch/epcare/scripts/det_run.py#L25-L29) 中过宽的 `box`、`object` 细化为 `small cardboard box`、`plastic bottle` 等；
  - 在 GDINO 提问时显式加入常见背景竞争词（如 `water bottle . chair . desk . wall . cabinet .`），让背景元素被竞争词“吸走”，后处理时直接剔除竞争词标签的框。
- **⑤ 跨类 NMS + 真机多帧确认**：同一区域被多个词重复框中时做跨类 NMS（IoU > 0.6 取最高分）；真机触发告警或趋近前要求**连续 2–3 帧稳定命中**，过滤单帧闪现噪点。

> **毕设加分点**：这 5 步做成开关后，正好可以在 30 帧（以及后续 300 帧）GT 上跑出一张**消融实验表**（原始 GDINO → 调阈值 → +深度/地面 ROI 门禁 → +背景竞争词 → +多帧确认），直接体现你题目里「单目深度估计 + 开放词汇定位协同」的价值，比盲目微调更有说服力。

#### 2. 阶段 3（12/16 后）再评估是否做轻量脱敏微调
等实验室 **300 张真机标注图**（含一定比例纯背景负样本帧）补齐后，如果加完上面 5 层过滤，仍有特定顽固背景高频误报（例如固定地板反光、特定家具纹理），再考虑：
- **LoRA / 冻结骨干轻量微调**（混入少量 COCO 数据防遗忘）；或
- 更稳妥的方案：加一个**轻量级二级过滤器**（结合裁剪图 + 距离/面积/位置特征做二分类“地面目标 vs 背景误检”），既能针对本场景脱敏，又完全不破坏 Grounding DINO 的开放词汇能力。

---

如果你愿意，我可以直接基于你们现有的 30 帧 GT（`gt30_gt.jsonl` + `det_gdino_gt30.jsonl`）先帮你算一遍**加上阈值、地面 ROI、距离和面积过滤后**，FP 能降多少、Precision/F1 能提多少，或者直接把这套可配置过滤管线加到 `backend/ml.py` 里。你想先试哪一种？

## 用户（00:28:40）

那么计划里的训练，我可以自己上传图片，不用真机拍摄的进行吗？

## 助手（00:28:40）

**得分模块看，不能一刀切：** F2 检测/找东西的**训练集**可以部分用你自己拍/上传的图，但 **F1 测距标定/训练** 和 **所有最终真机测试集** 都不能用非真机图替代。

具体按三个模块划分如下：

---

### 1. F1 单目测距（200 张测距图）：❌ 必须用 EP 真机拍，不能替代
- **原因**：你的测距公式（B 方法地平面标定 $Z = a/(v - y_h)$ 以及与 C 方法融合）强绑定 **EP 相机本身的光学内参（120° 广角）、固定离地高度（约 25cm）和固定俯仰角**。
- 手机或网图的焦距、视角、高度完全不同，用它们拟合出来的参数装回小车上测距会直接失效（之前 11 张合并评测因姿态变化导致误差变大也是同样原因）。
- **能用来干什么**：无真机时，自己上传图片只能用于**调试数据中台 UI 和标定流程**，不能写入正式的 `calibration_lock.json`，也不能充当 200 张标定集。

---

### 2. F2 开放词汇检测 / 脱敏训练（300 张标注图 + 100 条找东西）：⚠️ 训练集可混用，但测试集必须是 EP 真机
- **可以自己拍并上传作为训练集补充**，但有两个前提：
  1. **尽量模拟 EP 的“贴地低视角”**：不要用人站着的俯拍图或网图（域差太大，训完放到小车上效果会掉）。把手机**贴近地面约 25cm 高度**，横向拍摄（16:9，后续缩放到 `640×360`），专门拍地上的水瓶、拖鞋、电线、药盒、老花镜、收纳包，以及一些**纯地面/桌腿/墙角的负样本图**。
  2. **严格区分目录与评测口径（切忌混为一谈）**：
     - 自己上传的手机图单独存目录（例如 `data/phone_lowangle/`），只进**训练集**，不混进 `data/ep_ranging/` 或真机测试集；
     - **最终汇报的 Precision / Recall / AP@0.5 必须全部在纯 EP 真机拍的测试集上测**（如现有的 30 帧 GT + 后续补采的 EP 真机帧），并在报告里如实标明「手机低视角辅助训练 + EP 真机评测」。
- **顺便变成毕设亮点**：你可以直接把这做成一个**跨域迁移消融实验**——对比「零样本 GDINO」 vs 「仅用手机低视角图微调」 vs 「手机低视角 + 少量 EP 真机图混合微调」在 EP 真机测试集上的表现，既解决了真机采集时间紧的现实问题，写进技术报告还非常严谨。

---

### 3. F3 TidyBot 偏好归纳 / 纠偏训练：✅ 完全不需要真机图
- 这部分是纯文本/结构化规则，直接用 `data/zh_scenarios.yml` 和网页交互即可完成全部训练、纠偏与评测。

---

### 给你的实操建议（当前没真机时）
1. **想现在就推进 F2**：用手机**贴地 25cm 横屏**拍 100–200 张居家地面物品 + 背景负样本图，上传标注，先把「过滤管线 / 轻量微调脚本 / 100 条中文找东西指令」全部跑通；
2. **数据隔离**：单独建文件夹存手机图，保留清晰的数据来源标签，不覆盖真机标定与真机 GT；
3. **等下次进实验室**：把有限的真机时间优先全部花在**不可替代的两件事**上——① 补齐 EP 真机测距图（先冲 ≥30 张达成 Tier-1，再冲 200 张）；② 采一批纯 EP 真机检测测试帧和巡检/抓取实测录屏。

如果你想现在就开始，我可以帮你设计一下手机低视角采集规范（需要拍哪些类、多少正负样本），或者先在现有的 30 帧 EP 真机 GT 上验证「零训练几何过滤」的效果。你想先做哪一步？
