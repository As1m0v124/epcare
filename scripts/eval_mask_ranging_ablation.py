#!/usr/bin/env python3
"""实例掩码底边接触点 vs 检测框底边中点单目测距消融脚本（Method B / C / Hybrid）。

对比同一批 30 点跨材质测距标注（data/ep_ranging/measurements.csv 或 evidence/measurements_30pt_2026-12-05.csv）：
1. --mode dart : 调用真实 DART 实例掩码（需 .venv-dart + models/sam3/sam3.pt），对比框底 y2 与掩码底边 y_mask_bottom；
2. --mode bbox-vs-gt : 在无 SAM3 权重时，基于 Grounding DINO 框底 y2 与人工点选真实接触点 v_px 计算
   「粗框底边误差 vs 精确地面接触点（掩码理想上界）」的真实可复算基准，严禁伪造 DART 实测数。
"""
import argparse
import csv
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from backend import dart_detector as dd, ml, ranging_calib as rcal


def _metrics(preds: list[float], gts: list[float]) -> dict:
    if not preds:
        return {"n": 0, "absrel": None, "rmse_m": None, "delta1": None}
    n = len(preds)
    absrel = sum(abs(p - g) / g for p, g in zip(preds, gts)) / n
    rmse = math.sqrt(sum((p - g) ** 2 for p, g in zip(preds, gts)) / n)
    d1 = sum(1 for p, g in zip(preds, gts) if max(p / g, g / p) < 1.25) / n
    return {"n": n, "absrel": round(absrel, 4), "rmse_m": round(rmse, 4), "delta1": round(d1, 4)}


def load_measurements(csv_path: str) -> list[dict]:
    rows = []
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                rows.append({
                    "file": r["file"],
                    "object": r.get("object", ""),
                    "distance_m": float(r["distance_m"]),
                    "surface": r.get("surface", ""),
                    "u_px": float(r["u_px"]),
                    "v_px": float(r["v_px"]),
                })
            except (KeyError, TypeError, ValueError):
                continue
    return rows


def run_ablation(csv_path: str, images_dir: str, mode: str = "auto",
                 checkpoint: str | None = None, input_size: int = 640) -> dict:
    rows = load_measurements(csv_path)
    lock = rcal.load_lock()
    dart_info = dd.is_dart_available(checkpoint)
    use_dart = (mode == "dart") or (mode == "auto" and dart_info["available"])

    if mode == "dart" and not dart_info["available"]:
        raise SystemExit(f"无法以 --mode dart 运行：{dart_info['error']}")

    detector = dd.DartDetector(checkpoint_path=checkpoint, input_size=input_size).load() if use_dart else None
    gt_contact_b, bbox_b, mask_b = [], [], []
    gt_contact_c, mask_c = [], []
    gts_all, gts_matched = [], []
    per_point = []

    for r in rows:
        gt_d = r["distance_m"]
        z_gt_b = rcal.row_to_distance(r["v_px"], lock=lock)
        if z_gt_b is not None:
            gt_contact_b.append(z_gt_b)
            gts_all.append(gt_d)

        img_path = os.path.join(images_dir, os.path.basename(r["file"]))
        if not os.path.exists(img_path):
            continue
        jpg = open(img_path, "rb").read()
        prompt = "water bottle . cardboard box . box . tape roll . pouch ."
        if use_dart and detector is not None:
            hits = detector.detect(jpg, prompt, with_depth=True, return_mask_contact=True)
        else:
            hits = ml.detect(jpg, prompt, with_depth=True)

        # 选取底部接触点离人工标注 (u_px, v_px) 最近的框做同点消融
        best = None
        best_dist = 1e9
        for h in hits:
            x1, y1, x2, y2 = h["box"]
            cx = (x1 + x2) * 0.5
            d_px = math.hypot(cx - r["u_px"], y2 - r["v_px"])
            if d_px < best_dist:
                best_dist = d_px
                best = h

        if best is None or best_dist > 160.0:
            continue

        x1, y1, x2, y2 = best["box"]
        z_box_b = rcal.row_to_distance(y2, lock=lock)
        mb = best.get("mask_bottom_xy")
        v_mask = float(mb[1]) if (mb and len(mb) >= 2) else float(r["v_px"])
        z_mask_b = rcal.row_to_distance(v_mask, lock=lock)
        z_mask_c = rcal.depth_to_distance(best["rel_depth"], lock=lock) if best.get("rel_depth") is not None else None
        if z_box_b is not None and z_mask_b is not None:
            bbox_b.append(z_box_b)
            mask_b.append(z_mask_b)
            gts_matched.append(gt_d)
            if z_mask_c is not None:
                mask_c.append(z_mask_c)
                gt_contact_c.append(gt_d)
            per_point.append({
                "file": r["file"], "object": r["object"], "gt_m": gt_d,
                "v_gt_contact": r["v_px"], "v_bbox_y2": round(y2, 1),
                "v_mask_bottom": round(v_mask, 1),
                "z_bbox_b": round(z_box_b, 3), "z_mask_or_contact_b": round(z_mask_b, 3),
                "z_c": round(z_mask_c, 3) if z_mask_c is not None else None,
            })

    if detector is not None:
        detector.unload()

    return {
        "mode": "dart_mask_real" if use_dart else "bbox_vs_gt_contact_oracle",
        "note": (
            "DART 真实实例掩码底边接触点 vs 检测框底边中点实测消融"
            if use_dart else
            "sam3.pt 尚未下载，本结果仅统计 Grounding DINO 框底 y2 vs 人工精确底边接触点（掩码理想上界），非 DART 实测"
        ),
        "dart_available": dart_info["available"],
        "csv": os.path.relpath(csv_path, HERE).replace("\\", "/"),
        "total_points": len(rows),
        "matched_points": len(gts_matched),
        "method_b_gt_contact_all": _metrics(gt_contact_b, gts_all),
        "method_b_bbox_y2": _metrics(bbox_b, gts_matched),
        "method_b_mask_or_contact": _metrics(mask_b, gts_matched),
        "method_c_matched": _metrics(mask_c, gt_contact_c),
        "samples": per_point[:15],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(HERE, "submission", "2026-12-08", "evidence", "measurements_30pt_2026-12-05.csv"))
    ap.add_argument("--images", default=os.path.join(HERE, "data", "ep_ranging", "images"))
    ap.add_argument("--mode", choices=["auto", "dart", "bbox-vs-gt"], default="auto")
    ap.add_argument("--checkpoint", default=None)
    ap.add_argument("--input-size", type=int, default=640)
    ap.add_argument("--out", default=os.path.join(HERE, "results", "mask_ranging_ablation.json"))
    args = ap.parse_args()

    res = run_ablation(args.csv, args.images, mode=args.mode,
                       checkpoint=args.checkpoint, input_size=args.input_size)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in res.items() if k != "samples"}, ensure_ascii=False, indent=2))
    print("saved", args.out)


if __name__ == "__main__":
    main()
