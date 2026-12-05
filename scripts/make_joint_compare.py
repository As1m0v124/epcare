#!/usr/bin/env python3
"""生成 30 帧 GT 上「GT vs 旧 GDINO（单类循环）vs 新 GDINO Joint+NMS」对比拼图。

输出：results/gt30_joint_compare.jpg（供第 7 周报告与论文直接引用）
"""
import json
import os
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from scripts.eval_det_gt import normalize_label  # noqa: E402

FRAMES = ["gt_02_1.jpg", "gt_07_3.jpg", "gt_08_4.jpg", "gt_09_5.jpg"]
COLORS = {
    "水瓶": (68, 68, 239),     # BGR 红
    "收纳包": (94, 197, 34),   # BGR 绿
    "纸箱": (11, 158, 245),    # BGR 橙
    "其他": (160, 160, 160),   # BGR 灰
}
EN_SHORT = {"水瓶": "bottle", "收纳包": "bag", "纸箱": "box", "其他": "other"}


def load_map(path, key="items"):
    return {r["file"]: r.get(key, []) for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def draw_panel(img, boxes, header, is_gt=False, thr=0.22):
    vis = img.copy()
    cv2.rectangle(vis, (0, 0), (vis.shape[1], 28), (24, 24, 24), -1)
    cv2.putText(vis, header, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (255, 255, 255), 1, cv2.LINE_AA)
    for b in boxes:
        if not is_gt and b["score"] < thr:
            continue
        xy = b["xyxy"] if is_gt else b["box"]
        lab = b["label"] if is_gt else normalize_label(b["label"], ["水瓶", "收纳包", "纸箱"])
        col = COLORS.get(lab, (255, 200, 0))
        x1, y1, x2, y2 = [int(round(v)) for v in xy]
        cv2.rectangle(vis, (x1, y1), (x2, y2), col, 2)
        tag = EN_SHORT.get(lab, lab) if is_gt else f"{EN_SHORT.get(lab, lab)} {b['score']:.2f}"
        ty = max(42, y1 - 4)
        cv2.putText(vis, tag, (x1, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
    return vis


def main():
    gt_dir = os.path.join(HERE, "submission", "2026-11-17", "evidence", "gt30_frames")
    gt_map = load_map(os.path.join(HERE, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl"), "boxes")
    old_map = load_map(os.path.join(HERE, "results", "det_gdino_gt30.jsonl"), "items")
    new_map = load_map(os.path.join(HERE, "results", "det_gdino_joint_gt30.jsonl"), "items")

    rows = []
    for fn in FRAMES:
        img = cv2.imread(os.path.join(gt_dir, fn))
        if img is None:
            continue
        p1 = draw_panel(img, gt_map.get(fn, []), f"{fn} | GT (red=bottle grn=bag org=box)", is_gt=True)
        p2 = draw_panel(img, old_map.get(fn, []), "Old GDINO single (mAP 0.1998, thr>=0.30)", is_gt=False, thr=0.30)
        p3 = draw_panel(img, new_map.get(fn, []), "New GDINO joint+NMS (mAP 0.5155, thr>=0.18)", is_gt=False, thr=0.18)
        rows.append(np.hstack([p1, p2, p3]))

    canvas = np.vstack(rows)
    out = os.path.join(HERE, "results", "gt30_joint_compare.jpg")
    cv2.imwrite(out, canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    print(f"saved {out} ({canvas.shape[1]}x{canvas.shape[0]}, {os.path.getsize(out)/1024:.0f} KB)")


if __name__ == "__main__":
    main()
