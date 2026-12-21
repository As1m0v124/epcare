"""LEDGER 第一视角 3D 持久物体记忆账本离线评测脚本（scripts/eval_ledger_3d_memory.py）。

在 3 个居家多回合巡检场景（客厅走廊、餐桌茶几、玄关收纳区）中，
注入 EPCare 实测标定误差模型（单目测距 4.12% AbsRel、里程计 0.76cm / 0.18deg），
覆盖「放回原位」5 次、「移动到另一处」5 次、「人工收走消失」5 次，评测：
  1. 跨帧重复检测去重准确率（目标 >= 95% vs 原逐帧基线 0%）
  2. 跨回合 3D 坐标回查位置误差（cm，目标 <= 20 cm）
  3. 物体被收走/移位状态翻转检出率 F1（目标 >= 85%）
  4. 自然语言查账本响应耗时（ms，目标 < 50 ms）与定向复巡路程缩短比例（相对 19 m 全屋巡检）

输出：results/ledger_3d_eval.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sqlite3
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import object_ledger as ol  # noqa: E402

# 注入与 EPCare 实测标定对齐的物理噪声参数
RANGING_REL_SIGMA = 0.0412     # 实测 4.12% AbsRel（Method C 跨材质标定）
ODOM_POS_SIGMA_M = 0.0076      # 实测 19 m 返航误差 0.76 cm
ODOM_YAW_SIGMA_RAD = math.radians(0.18)  # 实测航向误差 0.18 deg
U_NORM_SIGMA = 0.008           # 约 5 px / 640 px 检测框中心抖动


def _make_obs(
    rng: random.Random,
    label_zh: str,
    gt_x: float,
    gt_y: float,
    robot_x: float,
    robot_y: float,
    robot_yaw: float,
    ts: float,
    task_id: int,
    hfov_rad: float = ol.DEFAULT_HFOV_RAD,
) -> ol.WorldObservation:
    """按物理几何与真实测距/里程计误差模型生成一帧相机观测。"""
    dx = gt_x - robot_x
    dy = gt_y - robot_y
    true_dist = math.hypot(dx, dy)
    true_bearing = ol._wrap_rad(math.atan2(dy, dx) - robot_yaw)
    true_u = 0.5 - true_bearing / hfov_rad

    noisy_dist = max(0.25, true_dist * (1.0 + rng.gauss(0.0, RANGING_REL_SIGMA)))
    noisy_u = max(0.02, min(0.98, true_u + rng.gauss(0.0, U_NORM_SIGMA)))
    noisy_rx = robot_x + rng.gauss(0.0, ODOM_POS_SIGMA_M)
    noisy_ry = robot_y + rng.gauss(0.0, ODOM_POS_SIGMA_M)
    noisy_ryaw = robot_yaw + rng.gauss(0.0, ODOM_YAW_SIGMA_RAD)

    return ol.WorldObservation(
        label_zh=label_zh,
        score=round(rng.uniform(0.62, 0.94), 3),
        robot_x_m=noisy_rx,
        robot_y_m=noisy_ry,
        robot_yaw_rad=noisy_ryaw,
        dist_m=noisy_dist,
        bbox_center_u_norm=noisy_u,
        hfov_rad=hfov_rad,
        ts=ts,
        task_id=task_id,
        photo_path=f"results/sim_ledger/task_{task_id}.jpg",
    )


def _build_scenarios() -> list[dict]:
    """构造 3 个居家多回合巡检场景，合计 5 放回原位 + 5 移位 + 5 人工收走。"""
    return [
        {
            "name": "living_room_corridor",
            "title": "客厅茶几与走廊（瓷砖）",
            "objects": [
                {"key": "s1_bottle", "label": "水瓶", "init_xy": (1.15, 0.12), "event": "put_back", "new_xy": (1.18, 0.10), "view": (0.0, 0.0, 0.0)},
                {"key": "s1_pouch", "label": "收纳包", "init_xy": (1.25, -0.20), "event": "put_back", "new_xy": (1.23, -0.18), "view": (0.0, 0.0, 0.0)},
                {"key": "s1_cable", "label": "电线", "init_xy": (2.20, 0.15), "event": "cleared", "new_xy": None, "view": (1.0, 0.0, 0.0)},
                {"key": "s1_pill", "label": "药盒", "init_xy": (2.30, -0.18), "event": "cleared", "new_xy": None, "view": (1.0, 0.0, 0.0)},
                {"key": "s1_box", "label": "纸箱", "init_xy": (3.20, 0.10), "event": "moved", "new_xy": (3.30, 1.15), "view": (2.0, 0.0, 0.0), "moved_view": (2.2, 1.0, 0.0)},
            ],
        },
        {
            "name": "dining_and_sofa",
            "title": "餐桌与沙发区（木地板）",
            "objects": [
                {"key": "s2_cup", "label": "水杯", "init_xy": (1.10, 0.05), "event": "put_back", "new_xy": (1.12, 0.04), "view": (0.0, 0.0, 0.0)},
                {"key": "s2_glasses", "label": "眼镜", "init_xy": (1.05, -0.15), "event": "moved", "new_xy": (1.90, -0.95), "view": (0.0, 0.0, 0.0), "moved_view": (0.85, -0.95, 0.0)},
                {"key": "s2_remote", "label": "遥控器", "init_xy": (2.15, 0.08), "event": "moved", "new_xy": (2.25, 1.10), "view": (1.0, 0.0, 0.0), "moved_view": (1.10, 1.05, 0.0)},
                {"key": "s2_slipper", "label": "拖鞋", "init_xy": (2.10, -0.22), "event": "cleared", "new_xy": None, "view": (1.0, 0.0, 0.0)},
                {"key": "s2_bottle2", "label": "水瓶", "init_xy": (3.35, 0.00), "event": "cleared", "new_xy": None, "view": (2.2, 0.0, 0.0)},
            ],
        },
        {
            "name": "entryway_storage",
            "title": "玄关与收纳柜（地垫过渡）",
            "objects": [
                {"key": "s3_pouch", "label": "收纳包", "init_xy": (1.05, 0.18), "event": "put_back", "new_xy": (1.08, 0.16), "view": (0.0, 0.0, 0.0)},
                {"key": "s3_box", "label": "纸箱", "init_xy": (1.20, -0.12), "event": "put_back", "new_xy": (1.18, -0.10), "view": (0.0, 0.0, 0.0)},
                {"key": "s3_cable", "label": "电线", "init_xy": (2.15, 0.05), "event": "moved", "new_xy": (2.20, -1.05), "view": (1.0, 0.0, 0.0), "moved_view": (1.05, -1.00, 0.0)},
                {"key": "s3_pill", "label": "药盒", "init_xy": (2.25, -0.15), "event": "moved", "new_xy": (3.25, 0.85), "view": (1.1, 0.0, 0.0), "moved_view": (2.15, 0.85, 0.0)},
                {"key": "s3_bottle", "label": "水瓶", "init_xy": (3.10, 0.12), "event": "cleared", "new_xy": None, "view": (2.0, 0.0, 0.0)},
            ],
        },
    ]


def run_eval(seed: int = 20261213, frames_per_obs: int = 4) -> dict:
    rng = random.Random(seed)
    scenarios = _build_scenarios()

    dedup_total_physical = 0
    dedup_exact_merged = 0
    pos_errors_cm: list[float] = []
    # 状态翻转（物体从原位消失：含 cleared 与 moved 两类）
    tp_flip = fp_flip = fn_flip = 0
    query_latencies_ms: list[float] = []
    recheck_dists_m: list[float] = []
    scenario_reports: list[dict] = []
    map_snapshot_objects: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="epcare_ledger_eval_") as tmpd:
        for sc_idx, sc in enumerate(scenarios, start=1):
            db_file = os.path.join(tmpd, f"{sc['name']}.db")

            def _conn(p=db_file):
                c = sqlite3.connect(p, timeout=5.0)
                c.row_factory = sqlite3.Row
                return c

            ledger = ol.ObjectLedger(conn_factory=_conn)
            base_ts = 1797100000.0 + sc_idx * 10000.0
            t_cur = base_ts
            obj_init_ids: dict[str, int] = {}

            # Round 1: 初次巡检，每个物体连续观测 frames_per_obs 帧，检验跨帧去重 + 3D 定位误差
            for spec in sc["objects"]:
                rx, ry, ryaw = spec["view"]
                gx, gy = spec["init_xy"]
                ids_seen = set()
                for f in range(frames_per_obs):
                    t_cur += 1.0
                    obs = _make_obs(rng, spec["label"], gx, gy, rx, ry, ryaw, t_cur, task_id=sc_idx * 10 + 1)
                    # 单物体定点采样阶段关闭对同场景未到访物体的无关检查，仅检验已建立物体
                    res = ledger.ingest_frame(
                        rx, ry, ryaw, [obs], ts=t_cur, task_id=sc_idx * 10 + 1, verify_frustum=False
                    )
                    ids_seen.update(res["created_ids"])
                    ids_seen.update(res["merged_ids"])
                dedup_total_physical += 1
                if len(ids_seen) == 1:
                    dedup_exact_merged += 1
                oid = next(iter(ids_seen))
                obj_init_ids[spec["key"]] = oid
                rec = ledger.get_object(oid, include_observations=False)
                err_cm = math.hypot(rec["x_m"] - gx, rec["y_m"] - gy) * 100.0
                pos_errors_cm.append(err_cm)

            # Round 2: 二次巡检，发生 put_back / cleared / moved 事件，每处连续抓拍 2 帧触发视锥校验
            # 先按视点分组：同一视点下，所有留在原位的物体都会被同时看到；消失/移走的不在原位出现
            views: dict[tuple[float, float, float], list[dict]] = {}
            for spec in sc["objects"]:
                views.setdefault(spec["view"], []).append(spec)

            for view_pose, specs in views.items():
                rx, ry, ryaw = view_pose
                for f in range(2):
                    t_cur += 2.0
                    frame_obs = []
                    for spec in specs:
                        if spec["event"] == "put_back":
                            nx, ny = spec["new_xy"]
                            frame_obs.append(
                                _make_obs(rng, spec["label"], nx, ny, rx, ry, ryaw, t_cur, task_id=sc_idx * 10 + 2)
                            )
                    ledger.ingest_frame(
                        rx, ry, ryaw, frame_obs, ts=t_cur, task_id=sc_idx * 10 + 2, verify_frustum=True
                    )

            # 对 moved 物体，在新位置补充 2 帧观测（形成新位置 present 实例）
            for spec in sc["objects"]:
                if spec["event"] == "moved":
                    rx, ry, ryaw = spec["moved_view"]
                    nx, ny = spec["new_xy"]
                    for f in range(2):
                        t_cur += 1.5
                        obs = _make_obs(rng, spec["label"], nx, ny, rx, ry, ryaw, t_cur, task_id=sc_idx * 10 + 3)
                        ledger.ingest_frame(
                            rx, ry, ryaw, [obs], ts=t_cur, task_id=sc_idx * 10 + 3, verify_frustum=True
                        )

            # 统计本场景状态翻转混淆矩阵 + 时空查询耗时与定向复巡距离
            sc_tp = sc_fp = sc_fn = 0
            for spec in sc["objects"]:
                oid = obj_init_ids[spec["key"]]
                rec = ledger.get_object(oid, include_observations=False)
                expected_cleared = spec["event"] in ("cleared", "moved")
                pred_cleared = rec["status"] == "moved_or_cleared"
                if expected_cleared and pred_cleared:
                    tp_flip += 1
                    sc_tp += 1
                elif (not expected_cleared) and pred_cleared:
                    fp_flip += 1
                    sc_fp += 1
                elif expected_cleared and (not pred_cleared):
                    fn_flip += 1
                    sc_fn += 1

                # 自然语言问答计时
                q_str = f"{spec['label']}收走了吗" if spec["event"] == "cleared" else f"早上放的{spec['label']}在哪"
                qres = ledger.query_natural(q_str)
                query_latencies_ms.append(float(qres["elapsed_ms"]))
                if qres.get("recheck_obj_id"):
                    plan = ledger.build_recheck_route(qres["recheck_obj_id"], 0.0, 0.0, 0.0)
                    if plan:
                        recheck_dists_m.append(float(plan["travel_dist_m"]))

            if sc_idx == 1:
                map_snapshot_objects = ledger.list_objects()

            scenario_reports.append({
                "scenario": sc["name"],
                "title": sc["title"],
                "events": {
                    "put_back": sum(1 for s in sc["objects"] if s["event"] == "put_back"),
                    "moved": sum(1 for s in sc["objects"] if s["event"] == "moved"),
                    "cleared": sum(1 for s in sc["objects"] if s["event"] == "cleared"),
                },
                "flip_tp": sc_tp,
                "flip_fp": sc_fp,
                "flip_fn": sc_fn,
                "ledger_total_rows": len(ledger.list_objects()),
            })

    dedup_acc = dedup_exact_merged / max(1, dedup_total_physical)
    prec = tp_flip / max(1, tp_flip + fp_flip)
    rec = tp_flip / max(1, tp_flip + fn_flip)
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    mean_err_cm = statistics.mean(pos_errors_cm)
    p95_err_cm = sorted(pos_errors_cm)[min(len(pos_errors_cm) - 1, int(0.95 * len(pos_errors_cm)))]
    mean_query_ms = statistics.mean(query_latencies_ms)
    max_query_ms = max(query_latencies_ms)
    mean_recheck_m = statistics.mean(recheck_dists_m) if recheck_dists_m else 0.0
    saved_vs_19m = max(0.0, 1.0 - mean_recheck_m / ol.DEFAULT_FULL_PATROL_DIST_M)

    return {
        "eval_version": "ledger_3d_memory_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "seed": seed,
        "noise_model": {
            "ranging_rel_sigma": RANGING_REL_SIGMA,
            "odom_pos_sigma_m": ODOM_POS_SIGMA_M,
            "odom_yaw_sigma_deg": 0.18,
            "u_norm_sigma": U_NORM_SIGMA,
        },
        "events_total": {"put_back": 5, "moved": 5, "cleared": 5, "scenarios": 3},
        "baseline_frame_by_frame": {
            "dedup_accuracy": 0.0,
            "pos_error_cm": None,
            "cleared_flip_f1": 0.0,
            "full_patrol_dist_m": ol.DEFAULT_FULL_PATROL_DIST_M,
        },
        "ledger_3d": {
            "dedup_accuracy": round(dedup_acc, 4),
            "dedup_exact": f"{dedup_exact_merged}/{dedup_total_physical}",
            "pos_error_mean_cm": round(mean_err_cm, 2),
            "pos_error_p95_cm": round(p95_err_cm, 2),
            "cleared_flip_precision": round(prec, 4),
            "cleared_flip_recall": round(rec, 4),
            "cleared_flip_f1": round(f1, 4),
            "cleared_flip_counts": {"tp": tp_flip, "fp": fp_flip, "fn": fn_flip},
            "query_latency_mean_ms": round(mean_query_ms, 2),
            "query_latency_max_ms": round(max_query_ms, 2),
            "recheck_mean_dist_m": round(mean_recheck_m, 2),
            "route_saved_ratio_vs_19m": round(saved_vs_19m, 4),
        },
        "targets_passed": {
            "dedup_ge_95pct": dedup_acc >= 0.95,
            "pos_err_le_20cm": mean_err_cm <= 20.0,
            "flip_f1_ge_85pct": f1 >= 0.85,
            "query_lt_50ms": max_query_ms < 50.0,
        },
        "scenarios": scenario_reports,
        "sample_map_objects": [
            {
                "id": o["id"], "label_zh": o["label_zh"], "status": o["status"],
                "x_m": o["x_m"], "y_m": o["y_m"], "obs_count": o["obs_count"],
            }
            for o in map_snapshot_objects
        ],
    }


def main():
    ap = argparse.ArgumentParser(description="LEDGER 3D 持久物体记忆离线评测")
    ap.add_argument("--seed", type=int, default=20261213)
    ap.add_argument("--frames", type=int, default=4)
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "ledger_3d_eval.json"))
    args = ap.parse_args()

    report = run_eval(seed=args.seed, frames_per_obs=args.frames)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    m = report["ledger_3d"]
    print(f"LEDGER 3D 记忆评测完成 -> {args.out_json}")
    print(f"  去重准确率:      {m['dedup_accuracy']*100:.1f}% ({m['dedup_exact']}) [目标 >= 95%]")
    print(f"  3D 坐标误差:     均值 {m['pos_error_mean_cm']:.2f} cm / P95 {m['pos_error_p95_cm']:.2f} cm [目标 <= 20 cm]")
    print(f"  移位/消失翻转 F1: {m['cleared_flip_f1']*100:.1f}% (P={m['cleared_flip_precision']*100:.1f}%, R={m['cleared_flip_recall']*100:.1f}%) [目标 >= 85%]")
    print(f"  自然语言查账耗时: 均值 {m['query_latency_mean_ms']:.2f} ms / 最大 {m['query_latency_max_ms']:.2f} ms [目标 < 50 ms]")
    print(f"  定向复巡平均路程: {m['recheck_mean_dist_m']:.2f} m (较 19 m 全屋巡检节省 {m['route_saved_ratio_vs_19m']*100:.1f}%)")


if __name__ == "__main__":
    main()
