# 前景可抓取分层过滤与机械爪安全门控实测归档（2026-12-05）

> **归档目的**：回应第 6 周进度报告中「Grounding DINO 检出过多远景/背景物体，担心巡检抓取时误锁背景目标」的问题，落地 5 层前景门控与抓取优先级排序，并基于 2026-12-05 同批真机实拍图完成过滤前后定量与可视化对比。

## 1. 工程实现与 5 层门控逻辑

实现位置：`backend/ml.py`（`classify_and_filter_detections` / `detect`）、`backend/app.py`（`/api/detect`、`/api/tasks/find` 默认 `filter_bg=True, max_dist_m=2.2`）、`backend/static/{index.html,app.js}`（驾驶舱与找物品页 `🎯 过滤背景(≤2.2m)` 实时对比开关与 4 色叠加框）。

基于 `data/ep_ranging/calibration_lock.json`（`y_h=76.0`, `alpha_fuse=0.25`）对跨类 NMS 后的检测框依次执行 5 层分级门控：

| 层级 | 门控条件 | 归类 `zone` | `graspable` | 工程意义 |
|---|---|---|---|---|
| **Layer 0** | `y1 ≥ 0.78H` 且 `y2 ≥ 0.95H` 且 `center_offset ≤ 0.30` | `background`（剔除） | `False` | **车身/机械爪自遮挡剔除**：实测中捕获到 EP 黑色机械爪在画面底边被误识为 `shoe (0.18m)`，彻底防止机械爪误抓自身 |
| **Layer 1** | 底边 `y2 ≤ y_h + 15px` | `background`（剔除） | `False` | **地平线门控**：剔除墙面、桌面、椅子上及远景非地面物体 |
| **Layer 2** | 融合距离 `dist_m > 2.2m` 或面积占比 `> 45%` | `background`（剔除） | `False` | **F1 巡检距离门控**：剔除超出单次巡检有效范围的远景与超大背景框 |
| **Layer 3** | 估算物理宽度 `> 16cm` 或命中不可抓关键词（`chair/table/cable/...`） | `alert_large`（橙框） | `False` | **大件/障碍物仅告警**：保留用于避障与异常上报，绝不触发伸爪 |
| **Layer 4** | `0.15m ≤ dist_m ≤ 0.75m` 且 `center_offset ≤ 0.28` vs 其余地面小件 | `grasp_ready`（绿框）/ `ground_target`（蓝框） | `True` | **抓取优先级排序**：`grasp_ready → ground_target → alert_large`，同级按距离最近、居中度与置信度排序 |

---

## 2. 6 组真机实拍过滤前后定量对比

- 原始数据：[bg_filter_compare_2026-12-05.json](bg_filter_compare_2026-12-05.json)
- 4 场景可视化前后拼图：![过滤前后对比](../../../results/bg_filter_compare.jpg)

| 实拍样本 | 场景 | 过滤前框数 | 过滤后（可抓 / 大件告警 / 剔除背景） | 过滤前 Top-1（直接抓取会出错） | 过滤后 Top-1（安全输出） |
|---|---|---:|---|---|---|
| `ep_20261205_164338.jpg` | 瓷砖 水瓶 0.6m | 5 | **1 可抓** + 2 告警 / **-2 背景** | `cardboard box (1.58m)` ❌ 大纸箱 | **`[grasp_ready]` water bottle (0.66m)** ✅ |
| `ep_20261205_164657.jpg` | 瓷砖 纸盒 0.6m | 6 | **1 可抓** + 3 告警 / **-2 背景** | `cardboard box (1.55m)` ❌ 旁边大箱 | **`[grasp_ready]` zipper case (0.66m)** ✅ |
| `ep_20261205_164725.jpg` | 瓷砖 纸盒 1.2m | 7 | **1 可抓** + 2 告警 / **-4 背景** | `cardboard box (1.52m)` ❌ 旁边大箱 | **`[ground_target]` zipper case (1.20m)** ✅ |
| `ep_20261205_165901.jpg` | 木地板 水瓶 0.6m | 7 | **1 可抓** + 0 告警 / **-6 背景** | `water bottle (0.62m)`（含底边自爪误识 `shoe 0.18m`） | **`[grasp_ready]` water bottle (0.62m)** ✅ 100% 干净 |
| `ep_20261205_170140.jpg` | 木地板 纸盒 1.0m | 5 | **0 可抓** + 0 告警 / **-5 背景** | `water bottle (6.0m)` ❌ 远处墙角水瓶 | **`none`（安全跳过）** ✅ |
| `ep_20261205_170124.jpg` | 木地板 纸盒 1.2m | 4 | **0 可抓** + 0 告警 / **-4 背景** | `water bottle (5.57m)` ❌ 远处墙角水瓶 | **`none`（安全跳过）** ✅ |

### 核心指标汇总
- **背景与自爪框剔除率**：`34 → 11`（直接剔除 `23` 个背景/自爪框，**`-67.6%`**）。
- **非抓取干扰总压减率**：保留的 `11` 框中 `7` 个归为 `alert_large`（`graspable=False`），仅剩 `4` 个精确前景可抓目标（**`-88.2%`**）。
- **前景 Top-1 抓取命中率**：4 张含可检出前景目标的场景由过滤前 **`25% (1/4)`** 提升至 **`100% (4/4)`**；其余 2 张小盒未检出场景由误锁 `5.57–6.0m` 远景水瓶变为安全返回 `none`。

---

## 3. 回归单测与提交记录
- 单元测试：`tests/test_epcare.py` 新增 `test_foreground_filter_zones_priority_and_self_gripper_mask` 与 `test_api_detect_filter_bg_toggle`，全套 **`30/30` `pytest` 全绿**。
- 功能合入提交：`7270fbf`（`feat/foreground-bg-filter` → `main`）。
