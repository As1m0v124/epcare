"""RTX 5070 实拍图暗光与运动模糊退化鲁棒性消融脚本（scripts/eval_lowlight_blur_5070.py）。

使用本机真实 RoboMaster EP 实拍照片，在 RTX 5070 CUDA 上实跑 Grounding DINO + Depth Anything V2，
系统评估 6 档居家光照/运动退化（clean / dim_indoor / low_light / very_dark / motion_blur_k9 / dark_plus_blur）：
  - 子集 A（9 张实测测距真值图 data/ep_ranging/images/，含 水瓶×3 / 盒子×3 / 收纳包×3，真值 0.6/1.2/1.8m）：
    对比「固定 @0.30 阈值」vs「按类别阈值 (pouch=0.19, bottle/box=0.35)」的真值类别命中率与测距漂移；
  - 子集 B（18 张真实巡检抓拍图 patrol + patrol_samples）：
    统计前景框保持率（相对 clean IoU>=0.5）、深度图相对漂移与 5070 单帧推理耗时。

输出：results/lowlight_blur_robustness_5070.json
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
import os
import statistics
import sys
import time
from collections import defaultdict

import cv2
import numpy as np
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import ml  # noqa: E402
from backend import object_ledger as ol  # noqa: E402

JOINT_PROMPT_RANGING = "water bottle . beverage carton . pouch . zipper case . backpack . cardboard box . box ."
JOINT_PROMPT_PATROL = (
    "water bottle . pouch . zipper case . cardboard box . chair . table . desk . "
    "trash can . backpack . slippers . cable ."
)


def apply_degradation(bgr: np.ndarray, mode: str, seed: int = 2026) -> np.ndarray:
    """对 BGR 实拍帧施加可控物理光照衰减、ISO 噪点或麦轮水平运动模糊。"""
    if mode == "clean":
        return bgr.copy()
    rng = np.random.default_rng(seed)
    img = bgr.astype(np.float32) / 255.0

    def _darken(arr: np.ndarray, gamma: float, scale: float, noise_std: float) -> np.ndarray:
        out = np.power(np.clip(arr, 0.0, 1.0), gamma) * scale
        if noise_std > 0:
            out = out + rng.normal(0.0, noise_std / 255.0, size=out.shape).astype(np.float32)
        return np.clip(out, 0.0, 1.0)

    def _hblur(arr: np.ndarray, ksize: int) -> np.ndarray:
        kernel = np.zeros((ksize, ksize), dtype=np.float32)
        kernel[ksize // 2, :] = 1.0 / float(ksize)
        return cv2.filter2D(arr, -1, kernel)

    if mode == "dim_indoor":
        img = _darken(img, gamma=2.0, scale=0.65, noise_std=4.0)
    elif mode == "low_light":
        img = _darken(img, gamma=2.8, scale=0.42, noise_std=9.0)
    elif mode == "very_dark":
        img = _darken(img, gamma=3.6, scale=0.26, noise_std=14.0)
    elif mode == "motion_blur_k9":
        img = _hblur(img, ksize=9)
    elif mode == "dark_plus_blur":
        img = _hblur(_darken(img, gamma=2.0, scale=0.65, noise_std=5.0), ksize=7)
    else:
        raise ValueError(f"unknown degradation mode: {mode}")

    return (np.clip(img, 0.0, 1.0) * 255.0).round().astype(np.uint8)


def _encode_jpg(bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    assert ok
    return buf.tobytes()


def _load_ranging_gt() -> list[dict]:
    csv_p = os.path.join(ROOT, "data", "ep_ranging", "measurements.csv")
    img_dir = os.path.join(ROOT, "data", "ep_ranging", "images")
    seen = set()
    rows = []
    with open(csv_p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            fn = r["file"].strip()
            if fn in seen:
                continue
            p = os.path.join(img_dir, fn)
            if not os.path.exists(p):
                continue
            seen.add(fn)
            rows.append({
                "file": fn,
                "path": p,
                "label_zh": ol.canonical_label_zh(r["object"].strip()),
                "raw_object": r["object"].strip(),
                "distance_m": float(r["distance_m"]),
            })
    return rows


def _load_patrol_images() -> list[dict]:
    dirs = [
        ("patrol_1201", os.path.join(ROOT, "submission", "2026-12-01", "evidence", "patrol")),
        ("patrol_1208", os.path.join(ROOT, "submission", "2026-12-08", "evidence", "patrol_samples")),
    ]
    out = []
    for tag, d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith(".jpg"):
                out.append({"source": tag, "file": fn, "path": os.path.join(d, fn)})
    return out


def _detect_both_modes(jpg: bytes, prompt: str, filter_bg: bool) -> tuple[list[dict], list[dict], np.ndarray, float]:
    """一次前向推理同时拿到固定 @0.30 与按类别阈值结果（保证零额外耗时且同前向可比）。"""
    t0 = time.perf_counter()
    # 先用较低底限跑一次（含 depth），再用两套阈值过滤
    raw_items = ml.detect(
        jpg, prompt, box_threshold=0.18, text_threshold=0.18,
        with_depth=True, nms_iou=0.5, filter_bg=False, use_class_thresholds=False,
    )
    _, depth_np = ml.depth_map(jpg, colorize=False)
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    ms = round((time.perf_counter() - t0) * 1000.0, 1)

    fixed_items = [it for it in raw_items if float(it.get("score", 0.0)) >= 0.30]
    per_cls_items = ml.filter_by_class_threshold(raw_items)
    if filter_bg:
        fixed_items = [it for it in fixed_items if it.get("zone") != "background"]
        per_cls_items = [it for it in per_cls_items if it.get("zone") != "background"]
    return fixed_items, per_cls_items, depth_np, ms


def _retention_rate(ref_items: list[dict], deg_items: list[dict], iou_thr: float = 0.5) -> tuple[int, int]:
    if not ref_items:
        return 0, 0
    matched = 0
    used = set()
    for r in ref_items:
        best_i, best_v = -1, 0.0
        for idx, d in enumerate(deg_items):
            if idx in used:
                continue
            v = ml.box_iou(r["box"], d["box"])
            if v > best_v:
                best_v, best_i = v, idx
        if best_v >= iou_thr and best_i >= 0:
            used.add(best_i)
            matched += 1
    return matched, len(ref_items)


def run_ablation() -> dict:
    modes = ["clean", "dim_indoor", "low_light", "very_dark", "motion_blur_k9", "dark_plus_blur"]
    ranging_rows = _load_ranging_gt()
    patrol_rows = _load_patrol_images()

    # 预热 GPU（排除首帧 CUDA kernel 编译抖动）
    if ranging_rows:
        warm_bgr = cv2.imread(ranging_rows[0]["path"])
        _detect_both_modes(_encode_jpg(warm_bgr), JOINT_PROMPT_RANGING, filter_bg=False)

    # ---------- 子集 A：9 张测距真值实拍图 ----------
    ranging_summary: dict[str, dict] = {}
    ranging_clean_depths: dict[str, np.ndarray] = {}

    for m_idx, mode in enumerate(modes):
        fix_hits = cls_hits = 0
        per_cls_fix: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        per_cls_thr: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        dist_drifts_vs_clean: list[float] = []
        luma_means: list[float] = []
        lat_ms: list[float] = []

        for r_idx, row in enumerate(ranging_rows):
            bgr = cv2.imread(row["path"])
            deg = apply_degradation(bgr, mode, seed=1000 + m_idx * 100 + r_idx)
            luma_means.append(float(cv2.cvtColor(deg, cv2.COLOR_BGR2GRAY).mean()))
            fixed, per_cls, depth_np, ms = _detect_both_modes(_encode_jpg(deg), JOINT_PROMPT_RANGING, filter_bg=False)
            lat_ms.append(ms)

            if mode == "clean":
                ranging_clean_depths[row["file"]] = depth_np
            else:
                ref_d = ranging_clean_depths[row["file"]]
                drift = float(np.mean(np.abs(depth_np - ref_d)) / (np.mean(np.abs(ref_d)) + 1e-6))
                dist_drifts_vs_clean.append(drift)

            gt_cls = row["label_zh"]
            hit_fix = any(ol.canonical_label_zh(it["label"]) == gt_cls for it in fixed)
            hit_cls = any(ol.canonical_label_zh(it["label"]) == gt_cls for it in per_cls)
            fix_hits += int(hit_fix)
            cls_hits += int(hit_cls)
            per_cls_fix[gt_cls][0] += int(hit_fix)
            per_cls_fix[gt_cls][1] += 1
            per_cls_thr[gt_cls][0] += int(hit_cls)
            per_cls_thr[gt_cls][1] += 1

        n = max(1, len(ranging_rows))
        ranging_summary[mode] = {
            "n_frames": len(ranging_rows),
            "mean_luma_0_255": round(statistics.mean(luma_means), 1) if luma_means else 0.0,
            "mean_latency_ms": round(statistics.mean(lat_ms), 1) if lat_ms else 0.0,
            "fixed_0.30_recall": round(fix_hits / n, 4),
            "fixed_0.30_hits": f"{fix_hits}/{len(ranging_rows)}",
            "per_class_thr_recall": round(cls_hits / n, 4),
            "per_class_thr_hits": f"{cls_hits}/{len(ranging_rows)}",
            "per_class_breakdown": {
                k: {
                    "fixed_0.30": f"{per_cls_fix[k][0]}/{per_cls_fix[k][1]}",
                    "per_class_thr": f"{per_cls_thr[k][0]}/{per_cls_thr[k][1]}",
                }
                for k in sorted(per_cls_thr.keys())
            },
            "depth_rel_drift_vs_clean": round(statistics.mean(dist_drifts_vs_clean), 4) if dist_drifts_vs_clean else 0.0,
        }

    # ---------- 子集 B：18 张真实巡检抓拍图 ----------
    patrol_clean_ref: dict[str, dict] = {}
    patrol_summary: dict[str, dict] = {}

    for m_idx, mode in enumerate(modes):
        fix_match = fix_tot = 0
        cls_match = cls_tot = 0
        fix_det_cnt = cls_det_cnt = 0
        depth_drifts: list[float] = []
        lat_ms = []
        luma_means = []

        for p_idx, row in enumerate(patrol_rows):
            bgr = cv2.imread(row["path"])
            deg = apply_degradation(bgr, mode, seed=2000 + m_idx * 100 + p_idx)
            luma_means.append(float(cv2.cvtColor(deg, cv2.COLOR_BGR2GRAY).mean()))
            fixed, per_cls, depth_np, ms = _detect_both_modes(_encode_jpg(deg), JOINT_PROMPT_PATROL, filter_bg=True)
            lat_ms.append(ms)
            fix_det_cnt += len(fixed)
            cls_det_cnt += len(per_cls)

            key = f"{row['source']}/{row['file']}"
            if mode == "clean":
                patrol_clean_ref[key] = {"fixed": fixed, "per_cls": per_cls, "depth": depth_np}
                fix_match += len(fixed)
                fix_tot += len(fixed)
                cls_match += len(per_cls)
                cls_tot += len(per_cls)
            else:
                ref = patrol_clean_ref[key]
                m1, t1 = _retention_rate(ref["fixed"], fixed)
                m2, t2 = _retention_rate(ref["per_cls"], per_cls)
                fix_match += m1
                fix_tot += t1
                cls_match += m2
                cls_tot += t2
                ref_d = ref["depth"]
                depth_drifts.append(float(np.mean(np.abs(depth_np - ref_d)) / (np.mean(np.abs(ref_d)) + 1e-6)))

        patrol_summary[mode] = {
            "n_frames": len(patrol_rows),
            "mean_luma_0_255": round(statistics.mean(luma_means), 1) if luma_means else 0.0,
            "mean_latency_ms": round(statistics.mean(lat_ms), 1) if lat_ms else 0.0,
            "fixed_0.30_foreground_dets": fix_det_cnt,
            "per_class_thr_foreground_dets": cls_det_cnt,
            "fixed_0.30_retention_vs_clean": round(fix_match / max(1, fix_tot), 4),
            "per_class_thr_retention_vs_clean": round(cls_match / max(1, cls_tot), 4),
            "depth_rel_drift_vs_clean": round(statistics.mean(depth_drifts), 4) if depth_drifts else 0.0,
        }

    # 释放显存
    with ml._lock:
        ml._cache.clear()
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    return {
        "eval_version": "lowlight_blur_robustness_5070_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
        "models": {"detector": "grounding-dino-tiny", "depth": "Depth-Anything-V2-Small"},
        "degradation_modes": modes,
        "ranging_gt9_ablation": ranging_summary,
        "patrol_real18_ablation": patrol_summary,
    }


def main():
    ap = argparse.ArgumentParser(description="RTX 5070 实拍图暗光与运动模糊退化鲁棒性消融")
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "lowlight_blur_robustness_5070.json"))
    args = ap.parse_args()

    rep = run_ablation()
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    print(f"=== RTX 5070 暗光/模糊退化消融完成 ({rep['device']}) -> {args.out_json} ===")
    print("  [子集 A: 9张测距真值实拍图 (水瓶×3 / 盒子×3 / 收纳包×3)]")
    for m, d in rep["ranging_gt9_ablation"].items():
        print(f"    {m:16s} | luma={d['mean_luma_0_255']:5.1f} | @0.30={d['fixed_0.30_hits']} ({d['fixed_0.30_recall']*100:5.1f}%) | "
              f"按类阈值={d['per_class_thr_hits']} ({d['per_class_thr_recall']*100:5.1f}%) | 深度漂移={d['depth_rel_drift_vs_clean']*100:4.1f}% | {d['mean_latency_ms']}ms")
    print("  [子集 B: 18张真实巡检抓拍图]")
    for m, d in rep["patrol_real18_ablation"].items():
        print(f"    {m:16s} | luma={d['mean_luma_0_255']:5.1f} | 前景保持(@0.30/按类)={d['fixed_0.30_retention_vs_clean']*100:5.1f}% / "
              f"{d['per_class_thr_retention_vs_clean']*100:5.1f}% | 深度漂移={d['depth_rel_drift_vs_clean']*100:4.1f}%")


if __name__ == "__main__":
    main()
