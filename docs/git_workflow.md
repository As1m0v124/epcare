# Git 工作流（从 2026-11-17 起执行）

> 目标：每次工作可追溯、可回滚、可复现；不再出现「两周没有提交、日志断档」。
> 适用：本仓库所有后续开发（含实验/论文/部署）。

## 一、分支规则

| 分支 | 用途 | 生命周期 |
|---|---|---|
| `main` | 稳定可复现版本；每次检查点提交/打 tag | 长期 |
| `feat/<主题>` | 新功能（如 `feat/windows-5070-logging`） | 完成并验证后合并，删除 |
| `fix/<主题>` | 修 bug（如 `fix/replay-move-arg`） | 同上 |
| `docs/<主题>` | 文档/报告/归档 | 同上 |
| `exp/<主题>` | 实验性代码（可能不合并） | 保留或删除，结论写进 docs |

约定：

1. **一个分支只做一件事**，分支名用小写 + 连字符；
2. 从最新 `main` 切出：`git switch main && git pull && git switch -c feat/xxx`；
3. 合并用 `--no-ff`，保留分支历史：`git switch main && git merge --no-ff feat/xxx`；
4. 合并前必须：
   - `python -m py_compile` 或对应测试通过；
   - `bash tests_smoke.sh` 通过（replay 模式）；
   - `scripts/analyze_logs.py` 能看到本次操作的日志；
   - 不包含 `models/`、`data/*`、`.venv-la/`、`logs/`、提交包 zip 等大文件/敏感文件。

## 一·五、每步同步（2026-11-16 起硬规则）

> 用户要求：**以后每一步都同步**。Mac 与 RTX 5070 两台机器靠 GitHub 作为唯一同步通道。

1. 每完成一个有意义的动作（改代码 / 加脚本 / 跑出证据 / 更新文档）→ 立刻 `git commit` + `git push origin main`；
2. 不攒改动、不等日终；推送失败**不算完成**，必须落到后台重试并如实说明「本地已提交、远端未同步」；
3. 推送后用 `git ls-remote origin main` 确认远端 hash 与本地一致；
4. 换机器开工前先 `git pull --ff-only`，收工前确认已推送；
5. 大文件（模型权重、视频、原始数据集）仍不入库，见 `.gitignore`；
6. **拉平推送节律（2026-12-09 补充硬规则）**：禁止连续多日空白（如 12/02–04 无提交）后单日集中爆发推送（如 12/05 单日 70 次）；保持**每日/隔日 2–5 次小步可验证提交**，并在每次换工具或跨日收工时同步补导 `agent-sessions/` 脱敏对话。

## 二、提交规则

- 每个有意义的改动至少 1 个提交；**每天至少 1 次**（项目原规则）；
- 提交信息格式：`type: 中文简述`，type 用 `feat/fix/docs/chore/exp/results`；
- 一个提交只做一件事；不要把「代码 + 数据 + 报告」混在一个提交里；
- 提交前 `git status` 和 `git diff --stat` 自查；
- 不提交密钥（`db/secret`、`.env`）、二维码、模型权重、原始数据、大视频。

示例：

```
feat: 支持在 Windows/RTX 5070 上运行（CUDA、本机模型、启停脚本）
feat: 运行时日志（前端事件/后端请求/控制动作）
fix: replay 模式 move/arm 兼容 wait 参数
docs: 2026-11-17 周提交包
```

## 三、检查点 tag

每个周检查点合并后打 tag：

```bash
git tag -a checkpoint-2026-11-17 -m "阶段 2 第 1 周：Windows/5070 + LocateAnything 9 图"
git push origin main --tags
```

tag 命名统一 `checkpoint-YYYY-MM-DD`；tag 必须指向 `main` 上已验证的提交。

## 四、每周流程（建议）

1. 周一/周二：从 `main` 切 `feat/week-YYYY-MM-DD`；
2. 开发 + 每天提交；日志写 `docs/worklog.md`；
3. 周三/周四：跑验证（smoke、analyze_logs、check_env）；
4. 周五：合并 `main`，打 `checkpoint-YYYY-MM-DD`，推送；
5. 周二 24:00 前交三样材料（报告/视频/日志总结）。

## 五、当前状态

- 当前分支：`feat/windows-5070-logging`（从 `main` 的 `e70e0ef` 切出）；
- 已完成提交：Windows/CUDA 支持、LocateAnything 9 图、2026-11-17 提交包；
- 本分支完成后合并 `main` 并打 `checkpoint-2026-11-17`；
- 远程推送前确认网络/代理，避免把未验证内容推上去。
