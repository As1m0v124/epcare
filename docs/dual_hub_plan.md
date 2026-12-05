# 双中台补充规划（Tier-1 落地记录）

> 来源：302 实验室平台补充规划（2026-11）。本文是本仓库的落地版，只写「做什么、对应哪个文件、当前状态」。

## 一、目标

在现有三层架构（Mac 网页 `:8000` / 控制服务 `:8001` / 5070 推理 `:8010`）上原地长出两个中台：

1. **互动式数据中台**：网页上标注 GT 框 + 地面接触点 + 测距真值，实时看方法 A/B/C 残差，标定参数一键热更新；
2. **评估与自进化中台**：Grounding DINO vs LocateAnything-3B 竞技场、Z3 制动/抓取安全包络、TidyBot 收纳偏好纠偏进化。

## 二、当前状态（2026-12-05）

| 模块 | 文件 | 状态 |
|---|---|---|
| 标定参数统一模块 | `backend/ranging_calib.py` | ✅ 30 张平视多材质标定：B(`a=103.10, y_h=76.0`) / C(DA-V2, `4.12%`)、`alpha_fuse=0.25`、sha256 锁定、安全下界 |
| 标定锁文件 | `data/ep_ranging/calibration_lock.json` | ✅ 已入库（数据集本身不入库） |
| 在线测距接入 | `backend/ml.py: rough_distance_m()` | ✅ 实验室 0.6m 图返回 `dist_m=0.6`（原为 null） |
| Z3 安全契约 | `backend/z3_ep_safety_verifier.py` | ✅ C0–C5，move/grab 分动作，UNSAT core |
| 变异体自检 | `scripts/verify_epcare_z3_mutants.py` | ✅ 10/10 击杀 |
| 数据中台接口 | `GET /api/data-hub/ranging-overview`、`POST /api/data-hub/recalibrate-commit` | ✅ 含 A/B/C 三方法残差对比与金丝雀门禁（已修 0.0 判空边界） |
| 数据中台上传与标注接口 | `POST /api/data-hub/upload`、`GET /api/data-hub/image/{name}`、`POST /api/data-hub/measurement` | ✅ 2026-12-05 支持网页直接上传实拍图 |
| **网页标注/滑块 UI** | `backend/static/index.html` → 「🧪 数据中台」页 | ✅ 锁文件/30 点配额/A·B·C 残差对比/滑块预览/上传与点击标接触点/金丝雀提交 |
| 安全校验接口与沙盒 | `POST /api/eval-hub/verify-z3-motion` + 「⚔️ 评估中台」 | ✅ 2026-12-05 交互式 Z3 契约沙盒上线 |
| 30 帧 GT `--by-class` 与双模型优化 | `scripts/eval_det_gt.py`、`scripts/det_run.py`、`results/gt_eval.md` | ✅ 2026-12-05：旧 GDINO mAP 0.1998 → 同句+跨类 NMS **mAP 0.5155**（Mac 630.2ms）/ **0.5153**（5070 稳态 191.1ms）；LA mAP 0.0688；5 层前景与自爪过滤已上线 |
| **双模型竞技场 UI** | `GET /api/eval-hub/arena` + `backend/static/index.html` → 「⚔️ 评估中台」 | ✅ 2026-12-05：总表 + 每类明细 + 逐帧 Canvas 三方画框对比 + 置信度滑块 |
| **TidyBot 纠偏进化闭环** | `backend/db.py` + `backend/app.py` + 「🏠 家庭收纳习惯」 | ✅ 2026-12-05：纠偏样本 Seen≥3 硬规则 + 影子金丝雀门禁 + 规则版本一键回滚 |
| **自动化单测套件** | `tests/test_epcare.py` | ✅ 2026-12-05：Mac 与 5070 双机 `pytest` **30/30 全绿**（零副作用隔离临时目录） |

## 三、Tier-1 验收（对照规划）

1. 网页上传找东西返回标定后的物理距离 —— **已达成**（在线接入 `calibration_lock.json` B/C 融合测距与 5 层前景门控）；
2. 实拍标注集 ≥30 张并生成 SHA-256 锁 —— **已达成**：30 帧检测 GT 已完成；30 张多材质平视测距集（瓷砖 15 + 木地板 15）已完成重拟合与 SHA-256 锁更新（`946d9b1c4a309534`，C 深度标定 `4.12%`）；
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
