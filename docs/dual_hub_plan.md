# 双中台补充规划（Tier-1 落地记录）

> 来源：302 实验室平台补充规划（2026-11）。本文是本仓库的落地版，只写「做什么、对应哪个文件、当前状态」。

## 一、目标

在现有三层架构（Mac 网页 `:8000` / 控制服务 `:8001` / 5070 推理 `:8010`）上原地长出两个中台：

1. **互动式数据中台**：网页上标注 GT 框 + 地面接触点 + 测距真值，实时看方法 A/B/C 残差，标定参数一键热更新；
2. **评估与自进化中台**：Grounding DINO vs LocateAnything-3B 竞技场、Z3 制动/抓取安全包络、TidyBot 收纳偏好纠偏进化。

## 二、当前状态（2026-11-30）

| 模块 | 文件 | 状态 |
|---|---|---|
| 标定参数统一模块 | `backend/ranging_calib.py` | ✅ B(a=90.12,y_h=-12)/C 参数、sha256 锁定、安全下界 |
| 标定锁文件 | `data/ep_ranging/calibration_lock.json` | ✅ 已入库（数据集本身不入库） |
| 在线测距接入 | `backend/ml.py: rough_distance_m()` | ✅ 实验室 0.6m 图返回 `dist_m=0.6`（原为 null） |
| Z3 安全契约 | `backend/z3_ep_safety_verifier.py` | ✅ C0–C5，move/grab 分动作，UNSAT core |
| 变异体自检 | `scripts/verify_epcare_z3_mutants.py` | ✅ 10/10 击杀 |
| 数据中台接口 | `GET /api/data-hub/ranging-overview`、`POST /api/data-hub/recalibrate-commit` | ✅ 含「AbsRel 不退化才写 lock」金丝雀门禁 |
| 数据中台标注接口 | `GET /api/data-hub/image/{name}`、`POST /api/data-hub/measurement` | ✅ 2026-11-30 新增 |
| **网页标注/滑块 UI** | `backend/static/index.html` → 「数据中台」页 | ✅ 2026-11-30：锁文件/配额/滑块预览/点击标接触点/保存/金丝雀提交 |
| 安全校验接口 | `POST /api/eval-hub/verify-z3-motion` | ✅ |
| 30 帧 GT + GDINO 精度 | `data/gt_gt30/gt.jsonl`、`results/gt_eval.md` | ✅ AP@0.5 0.542 / F1 0.633（87 计分框） |
| 30 帧双模型对比 | `results/det_la_30.jsonl`、`results/gt_eval.md` | ✅ 2026-11-30：GDINO AP 0.5416 / F1 0.6331；LA AP 0.1113 / F1 0.2293（LA 无置信度、FP 384，只作对照） |
| **双模型竞技场 UI** | 同上 | ⬜ 数据已就绪，前端未做 |
| **TidyBot 拖拽纠偏进化** | `backend/app.py` + 前端 | ⬜ 待做 |

## 三、Tier-1 验收（对照规划）

1. 网页上传找东西返回标定后的物理距离 —— **已达成**（`dist_m=0.6`，AbsRel 3.04% 来自 9 张标定集）；
2. 实拍标注集 ≥30 张并生成 SHA-256 锁 —— **部分**：30 帧检测 GT 已完成；测距标定集仍 9 张（返校补 21 张后触发 `recalibrate-commit`）；
3. Z3 脚本 10/10 全绿 —— **已达成**。

## 四、Tier-2 待办

- 200 张 3×2 材质光照标定集 + 混合标定器（`alpha_fuse`）；
- 5070 端 LocateAnything 独立服务 + 网页模型下拉切换；
- TidyBot 纠偏 → `LESSONS.md`（Seen 3x）→ 影子金丝雀 → 一键回滚；
- `.repro.json` 跨机确定性复现包。

## 五、可复跑命令

```bash
# 1) 标定残差与锁文件
ai312/bin/python scripts/eval_ep_ranging.py --csv data/ep_ranging/measurements.csv \
  --data data/ep_ranging --out results/ep_ranging_eval.json

# 2) Z3 安全契约 10 个变异体
ai312/bin/python scripts/verify_epcare_z3_mutants.py

# 3) 检测精度（30 帧 GT）
ai312/bin/python scripts/eval_det_gt.py --gt data/gt_gt30/gt.jsonl \
  --det results/det_gdino_gt30.jsonl --iou 0.5 --ignore-label 其他
```
