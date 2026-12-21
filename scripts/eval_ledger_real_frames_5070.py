"""RTX 5070 真实巡检图像序列 LEDGER 3D 持久记忆评测（scripts/eval_ledger_real_frames_5070.py）。

直接用本机仓库中 18 张真实 RoboMaster EP 巡检抓拍照片，在 RTX 5070 CUDA 上实跑
Grounding DINO（按类别阈值 + 5 层前景门控）+ Depth Anything V2 标定融合测距，
把真实检测框与标定距离喂入 backend/object_ledger.py，验证：
  1. 序列 1（4 轮连续方形巡检真图 loop_25..28，共 14 帧）：
     同一物理房间四角重复观测下的跨轮去重压缩率、合并后 3D 实例稳定性；
  2. 序列 2（走廊行进定时抓拍真图 snap_001..022，共 4 帧）：
     沿走廊推进时的 3D 世界坐标映射与空间分布；
  3. 视锥消失复核 + 自然语言问答实测：
     在真实沉淀的账本上验证「在位问答 (<1ms)」「定向复巡航点规划（较 19m 省路程）」
     以及「复访空视野 2 帧后精准翻转 moved_or_cleared」。

输出：results/ledger_real_frames_5070.json
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import os
import sqlite3
import statistics
import sys
import tempfile
import time

import cv2
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import ml  # noqa: E402
from backend import object_ledger as ol  # noqa: E402
from backend import ranging_calib as rcal  # noqa: E402

PATROL_PROMPT = (
    "water bottle . pouch . zipper case . backpack . cardboard box . storage box . "
    "chair . table . desk . trash can . slippers . cable ."
)

# 方形巡检每边 0.30m、右转 90°×4 对应的 4 个角位姿（右手系 +x前/+y左/+yaw逆时针）
SQUARE_CORNER_POSES = {
    1: (0.0, 0.0, 0.0),
    2: (0.30, 0.0, -math.pi / 2.0),
    3: (0.30, -0.30, -math.pi),
    4: (0.0, -0.30, math.pi / 2.0),
}

# 走廊前向定时抓拍（每 7s 拍一帧，约 0.30m/s 缓行估算步进）
CORRIDOR_SNAP_POSES = [
    ("snap_001_153150.jpg", (0.0, 0.0, 0.0)),
    ("snap_008_153157.jpg", (0.85, 0.0, 0.0)),
    ("snap_015_153204.jpg", (1.70, 0.0, 0.0)),
    ("snap_022_153211.jpg", (2.55, 0.0, 0.0)),
]


def _run_sequence_real(ledger: ol.ObjectLedger, frames: list[dict], task_base: int) -> dict:
    raw_fg_total = 0
    raw_bg_total = 0
    merged_events = 0
    created_events = 0
    lat_ms_list: list[float] = []
    frame_logs: list[dict] = []

    t_sim = 1797200000.0 + task_base * 1000.0
    for idx, fspec in enumerate(frames, start=1):
        jpg = open(fspec["path"], "rb").read()
        arr = cv2.imread(fspec["path"])
        h, w = (arr.shape[:2] if arr is not None else (360, 640))
        t0 = time.perf_counter()
        kept, filtered = ml.detect(
            jpg, PATROL_PROMPT, with_depth=True, nms_iou=0.5,
            filter_bg=True, max_dist_m=2.2, return_filtered=True,
        )
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        lat_ms_list.append(ms)
        raw_fg_total += len(kept)
        raw_bg_total += len(filtered)

        rx, ry, ryaw = fspec["pose"]
        t_sim += 5.0
        obs = ol.observations_from_detections(
            kept, robot_x_m=rx, robot_y_m=ry, robot_yaw_rad=ryaw,
            img_w=w, img_h=h, ts=t_sim, task_id=task_base + idx,
            photo_path=fspec["rel_path"], row_to_dist_fn=rcal.row_to_distance,
        )
        ing = ledger.ingest_frame(
            rx, ry, ryaw, obs, ts=t_sim, task_id=task_base + idx,
            photo_path=fspec["rel_path"], verify_frustum=False,
        )
        created_events += len(ing["created_ids"])
        merged_events += len(ing["merged_ids"])
        frame_logs.append({
            "file": fspec["file"],
            "pose": [round(rx, 2), round(ry, 2), round(math.degrees(ryaw), 1)],
            "infer_ms": ms,
            "foreground_dets": len(kept),
            "background_filtered": len(filtered),
            "obs_ingested": ing["ingested"],
            "created_ids": ing["created_ids"],
            "merged_ids": ing["merged_ids"],
            "labels": [o.label_zh for o in obs],
        })

    objs = ledger.list_objects()
    unique_cnt = len(objs)
    dedup_compression = round(1.0 - (unique_cnt / max(1, raw_fg_total)), 4) if raw_fg_total > 0 else 0.0
    avg_obs = round(sum(o["obs_count"] for o in objs) / max(1, unique_cnt), 2) if unique_cnt > 0 else 0.0

    # 选一个观测最多的物体，实测自然语言查账 + 定向复巡 + 复访空视野 2 帧翻转 moved_or_cleared
    query_probe = None
    flip_probe = None
    if objs:
        top_obj = max(objs, key=lambda o: (o["obs_count"], o["score"]))
        qres = ledger.query_natural(f"{top_obj['label_zh']}在哪？")
        plan = ledger.build_recheck_route(top_obj["id"], 0.0, 0.0, 0.0)
        query_probe = {
            "query": qres["query"],
            "matched": qres["matched"],
            "elapsed_ms": qres["elapsed_ms"],
            "reply": qres["reply"],
            "recheck_travel_m": plan["travel_dist_m"] if plan else None,
            "saved_vs_19m_ratio": plan["saved_vs_full_patrol_ratio"] if plan else None,
        }
        # 构造面对该物体约 1.0m 的复访视角，连续输入 2 帧空检测验证真实账本翻转
        tx, ty = float(top_obj["x_m"]), float(top_obj["y_m"])
        vx, vy, vyaw = tx - 1.0, ty, 0.0
        ledger.ingest_frame(vx, vy, vyaw, [], ts=t_sim + 30.0, verify_frustum=True)
        r2 = ledger.ingest_frame(vx, vy, vyaw, [], ts=t_sim + 35.0, verify_frustum=True)
        after = ledger.get_object(top_obj["id"], include_observations=False)
        flip_probe = {
            "target_id": top_obj["id"],
            "target_label": top_obj["label_zh"],
            "cleared_ids_on_2nd_empty": r2["cleared_ids"],
            "status_after_2_empty_frames": after["status"] if after else None,
            "flip_verified": bool(after and after["status"] == "moved_or_cleared"),
        }

    return {
        "frames_count": len(frames),
        "mean_infer_ms": round(statistics.mean(lat_ms_list), 1) if lat_ms_list else 0.0,
        "raw_foreground_detections": raw_fg_total,
        "raw_background_filtered": raw_bg_total,
        "unique_ledger_objects": unique_cnt,
        "created_events": created_events,
        "merged_events": merged_events,
        "dedup_compression_ratio": dedup_compression,
        "avg_obs_per_object": avg_obs,
        "query_probe": query_probe,
        "frustum_flip_probe": flip_probe,
        "objects": [
            {
                "id": o["id"], "label_zh": o["label_zh"], "status": o["status"],
                "x_m": o["x_m"], "y_m": o["y_m"], "obs_count": o["obs_count"], "score": o["score"],
            }
            for o in objs
        ],
        "frames": frame_logs,
    }


def run_real_frames_eval() -> dict:
    # 组装序列 1：4 轮方形巡检 14 张真图
    p1_dir = os.path.join(ROOT, "submission", "2026-12-01", "evidence", "patrol")
    seq1_frames = []
    for fn in sorted(os.listdir(p1_dir)):
        if not fn.lower().endswith(".jpg"):
            continue
        # loop_25_1.jpg -> corner=1
        try:
            corner = int(fn.rsplit("_", 1)[1].split(".")[0])
        except Exception:
            corner = 1
        p = os.path.join(p1_dir, fn)
        seq1_frames.append({
            "file": fn, "path": p, "rel_path": os.path.relpath(p, ROOT).replace("\\", "/"),
            "pose": SQUARE_CORNER_POSES.get(corner, (0.0, 0.0, 0.0)),
        })

    # 组装序列 2：走廊行进抓拍 4 张真图
    p2_dir = os.path.join(ROOT, "submission", "2026-12-08", "evidence", "patrol_samples")
    seq2_frames = []
    for fn, pose in CORRIDOR_SNAP_POSES:
        p = os.path.join(p2_dir, fn)
        if os.path.exists(p):
            seq2_frames.append({
                "file": fn, "path": p, "rel_path": os.path.relpath(p, ROOT).replace("\\", "/"),
                "pose": pose,
            })

    # 预热 GPU
    if seq1_frames:
        ml.detect(open(seq1_frames[0]["path"], "rb").read(), PATROL_PROMPT, with_depth=True, filter_bg=True)

    with tempfile.TemporaryDirectory(prefix="epcare_ledger_real_") as tmpd:
        def _mk_ledger(name: str) -> ol.ObjectLedger:
            db_p = os.path.join(tmpd, f"{name}.db")

            def _conn(p=db_p):
                c = sqlite3.connect(p, timeout=5.0)
                c.row_factory = sqlite3.Row
                return c

            return ol.ObjectLedger(conn_factory=_conn)

        seq1_res = _run_sequence_real(_mk_ledger("square_4laps"), seq1_frames, task_base=100)
        seq2_res = _run_sequence_real(_mk_ledger("corridor_4snaps"), seq2_frames, task_base=200)

    with ml._lock:
        ml._cache.clear()
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    return {
        "eval_version": "ledger_real_frames_5070_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
        "models": {"detector": "grounding-dino-tiny (per-class thr + 5-layer bg filter)", "depth": "Depth-Anything-V2-Small"},
        "sequence_1_square_4laps_14frames": seq1_res,
        "sequence_2_corridor_4snaps": seq2_res,
    }


def main():
    ap = argparse.ArgumentParser(description="RTX 5070 真实巡检图像序列 LEDGER 3D 评测")
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "ledger_real_frames_5070.json"))
    args = ap.parse_args()

    rep = run_real_frames_eval()
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    s1 = rep["sequence_1_square_4laps_14frames"]
    s2 = rep["sequence_2_corridor_4snaps"]
    print(f"=== RTX 5070 真实巡检图像 LEDGER 3D 评测完成 ({rep['device']}) -> {args.out_json} ===")
    print(f"  [序列1: 4圈方形巡检 14真图] 前景检出 {s1['raw_foreground_detections']} (滤除背景 {s1['raw_background_filtered']}) "
          f"-> 去重合并为 {s1['unique_ledger_objects']} 个 3D 实例 (去重压缩 {s1['dedup_compression_ratio']*100:.1f}%, 均观测 {s1['avg_obs_per_object']} 次, {s1['mean_infer_ms']}ms/帧)")
    if s1["query_probe"]:
        print(f"    问答探针: {s1['query_probe']['elapsed_ms']}ms | 复巡 {s1['query_probe']['recheck_travel_m']}m | 视锥翻转={s1['frustum_flip_probe']['flip_verified']}")
    print(f"  [序列2: 走廊定时抓拍 4真图] 前景检出 {s2['raw_foreground_detections']} (滤除背景 {s2['raw_background_filtered']}) "
          f"-> 去重合并为 {s2['unique_ledger_objects']} 个 3D 实例 (去重压缩 {s2['dedup_compression_ratio']*100:.1f}%, {s2['mean_infer_ms']}ms/帧)")
    if s2["query_probe"]:
        print(f"    问答探针: {s2['query_probe']['elapsed_ms']}ms | 复巡 {s2['query_probe']['recheck_travel_m']}m | 视锥翻转={s2['frustum_flip_probe']['flip_verified']}")


if __name__ == "__main__":
    main()
