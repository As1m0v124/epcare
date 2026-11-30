# 30 帧 GT 标注实例（挑选）

- `contact_sheet.jpg`：4 张不同密度的 GT 标注实例（2×2）。
- `gt_02_1_gt.jpg` / `gt_07_3_gt.jpg` / `gt_08_4_gt.jpg` / `gt_09_5_gt.jpg`：单张 GT 画框。
- `gt_02_1_compare.jpg`：同一帧的 GT / Grounding DINO / LocateAnything 三方对比。

颜色：红=水瓶，绿=收纳包，橙=纸箱，灰=其他（不参与评分）。
GT 共 30 张、87 个计分框、47 个「其他」忽略框；IoU 0.5，类别无关。
LA 输出没有置信度（score 固定 1.0），图中框数多、FP 多，只作对照。
