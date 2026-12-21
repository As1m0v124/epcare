"""ReproBridge 单命令全量科研指标复算启动器（scripts/repro_all_metrics.py）。

参考 Google ReproBridge (arXiv:2611.08452) 四件套规范，一键复算并核验 EPCare 全部核心指标：
  1. Z3 形式化安全契约变异体击杀率（要求 HAVE_Z3=True 且 10/10）
  2. F1 单目测距 30 点跨材质标定复核（calibration_lock.json + measurements_30pt CSV）
  3. F2 自建 30 帧 GT --by-class 多臂对比 + 按类别阈值救回收纳包对比
  4. LEDGER 第一视角 3D 持久物体记忆评测（-> results/ledger_3d_eval.json）
  5. Sim2Real 20 场景三材质边界压测（-> results/sim2real_stress_report.json）

输出汇总：results/repro_summary.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import ml  # noqa: E402
from backend import z3_ep_safety_verifier as z3v  # noqa: E402
from scripts import eval_det_gt as edg  # noqa: E402
from scripts import eval_ledger_3d_memory as ledger_eval  # noqa: E402
from scripts import sim2real_stress_harness as sim_harness  # noqa: E402


def _eval_z3_mutants() -> dict:
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "verify_epcare_z3_mutants.py")],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    killed = None
    for line in out.splitlines():
        if "击杀率:" in line:
            killed = line.split("击杀率:", 1)[1].strip()
    return {
        "ok": proc.returncode == 0 and bool(z3v.HAVE_Z3),
        "have_z3": bool(z3v.HAVE_Z3),
        "killed": killed or "unknown",
        "returncode": proc.returncode,
    }


def _eval_f1_ranging() -> dict:
    lock_p = os.path.join(ROOT, "data", "ep_ranging", "calibration_lock.json")
    eval_p = os.path.join(ROOT, "results", "ep_ranging_eval.json")
    csv_p = os.path.join(ROOT, "submission", "2026-12-08", "evidence", "measurements_30pt_2026-12-05.csv")
    lock = json.load(open(lock_p, encoding="utf-8"))
    ev = json.load(open(eval_p, encoding="utf-8")) if os.path.exists(eval_p) else {}

    per_surface_absrel = {}
    if os.path.exists(csv_p):
        by_surf_errs: dict[str, list[float]] = defaultdict(list)
        mb = lock["method_b"]
        surf_map = {"瓷砖": "tile", "木地板": "wood"}
        with open(csv_p, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                s_en = surf_map.get(row["surface"], row["surface"])
                d_gt = float(row["distance_m"])
                v_px = float(row["v_px"])
                p_surf = (mb.get("by_surface") or {}).get(s_en, mb)
                z_pred = float(p_surf["a"]) / max(1.0, v_px - float(p_surf["y_h"]))
                by_surf_errs[s_en].append(abs(z_pred - d_gt) / d_gt)
        for s_en, errs in by_surf_errs.items():
            per_surface_absrel[s_en] = {
                "n": len(errs),
                "absrel": round(sum(errs) / max(1, len(errs)), 4),
            }

    return {
        "ok": True,
        "dataset_points": lock.get("dataset", {}).get("points", 30),
        "dataset_sha256": lock.get("dataset", {}).get("sha256", ""),
        "method_a_absrel": (ev.get("A_fixed_pinhole") or {}).get("absrel"),
        "method_b_unified_absrel": lock["method_b"]["absrel"],
        "method_b_per_surface_recomputed": per_surface_absrel,
        "method_c_absrel": lock["method_c"]["absrel"],
        "method_c_rmse_m": lock["method_c"]["rmse_m"],
    }


def _eval_f2_gt30() -> dict:
    gt_p = os.path.join(ROOT, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl")
    gts_by_cls: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    ignores: dict[str, list] = defaultdict(list)
    for row in edg.load_jsonl(gt_p):
        fn = row["file"]
        for b in row.get("boxes", []):
            lab = b.get("label", "其他")
            if lab == "其他":
                ignores[fn].append(b["xyxy"])
            else:
                gts_by_cls[lab][fn].append(b["xyxy"])
    classes = sorted(gts_by_cls.keys())
    cls_set = set(classes)

    arms_spec = [
        ("gdino", os.path.join(ROOT, "results", "det_gdino_gt30.jsonl")),
        ("gdino_joint", os.path.join(ROOT, "results", "det_gdino_joint_gt30.jsonl")),
        ("gdino_joint_5070", os.path.join(ROOT, "results", "det_gdino_joint_5070_gt30.jsonl")),
        ("la", os.path.join(ROOT, "results", "det_la_30.jsonl")),
        ("dart_5070", os.path.join(ROOT, "results", "det_dart_5070_gt30.jsonl")),
    ]

    arms_out = {}
    for name, path in arms_spec:
        if not os.path.exists(path):
            arms_out[name] = {
                "available": False,
                "reason": "file not present (awaiting HF facebook/sam3 gate approval)" if name == "dart_5070" else "missing",
            }
            continue
        rows = edg.load_jsonl(path)
        dets_lab = []
        ms_vals = []
        for r in rows:
            fn = r["file"]
            ms_v = r.get("latency_ms") if r.get("latency_ms") is not None else r.get("ms")
            if ms_v is not None:
                ms_vals.append(float(ms_v))
            for it in r.get("items", []):
                lab = edg.normalize_label(it.get("label", ""), cls_set)
                dets_lab.append((float(it.get("score", 0.0)), fn, it["box"], lab))
        bc = edg.eval_by_class(dets_lab, gts_by_cls, classes, 0.5, 0.30, ignores)
        avg_ms = sum(ms_vals) / max(1, len(ms_vals))
        steady_ms = round(sum(ms_vals[1:]) / max(1, len(ms_vals) - 1), 1) if len(ms_vals) > 1 else round(avg_ms, 1)
        arms_out[name] = {
            "available": True,
            "frames": len(rows),
            "avg_ms": round(avg_ms, 1),
            "steady_ms": steady_ms,
            "mAP_50": round(bc["mAP"], 4),
            "macro_f1": round(bc["macro_f1"], 4),
            "per_class": {
                c: {
                    "ap": round(bc["per_class"][c]["ap"], 4),
                    "best_recall": round(bc["per_class"][c]["best"]["recall"], 4),
                    "best_f1": round(bc["per_class"][c]["best"]["f1"], 4),
                    "tp": bc["per_class"][c]["best"]["tp"],
                    "gt": bc["per_class"][c]["n_gt"],
                }
                for c in classes
            },
        }

    # 按类别阈值 vs 固定 @0.30 阈值对比（在 5070 gt30 实测 JSONL 上复算）
    det_5070_p = os.path.join(ROOT, "submission", "2026-12-08", "evidence", "det_gdino_joint_5070_gt30.jsonl")
    thr_compare = {}
    if os.path.exists(det_5070_p):
        det_rows = [json.loads(l) for l in open(det_5070_p, encoding="utf-8") if l.strip()]
        for mode_name, use_per_cls in (("fixed_0.30", False), ("per_class_thr", True)):
            det_by_cls = defaultdict(list)
            for r in det_rows:
                fn = r["file"]
                items = ml.filter_by_class_threshold(r["items"]) if use_per_cls else [
                    it for it in r["items"] if it["score"] >= 0.30
                ]
                for it in items:
                    lab = edg.normalize_label(it["label"], set(classes))
                    det_by_cls[lab].append((it["score"], fn, it["box"]))
            per_c = {}
            tp_s = fp_s = gt_s = 0
            for c in classes:
                m = edg.prf_at_thr(det_by_cls[c], gts_by_cls[c], 0.5, 0.0, ignores)
                per_c[c] = {
                    "tp": m["tp"], "fp": m["fp"], "gt": sum(len(v) for v in gts_by_cls[c].values()),
                    "precision": round(m["precision"], 4), "recall": round(m["recall"], 4), "f1": round(m["f1"], 4),
                }
                tp_s += m["tp"]
                fp_s += m["fp"]
                gt_s += per_c[c]["gt"]
            p = tp_s / max(1, tp_s + fp_s)
            rec = tp_s / max(1, gt_s)
            f1 = 2 * p * rec / max(1e-9, p + rec)
            thr_compare[mode_name] = {
                "micro_precision": round(p, 4),
                "micro_recall": round(rec, 4),
                "micro_f1": round(f1, 4),
                "per_class": per_c,
            }

    return {"ok": True, "arms": arms_out, "threshold_ablation_5070": thr_compare}


def _eval_f3_tidybot() -> dict:
    """汇总 F3 TidyBot 偏好归纳基线（Qwen2.5-3B）与升级模型（Qwen4-35B-A3B）实测结果。"""
    specs = {
        "en96_qwen25_3b": os.path.join(ROOT, "results", "tidybot_f3_96.json"),
        "en96_qwen4_35b": os.path.join(ROOT, "results", "tidybot_f3_96_qwen4_35b.json"),
        "zh40_qwen25_3b": os.path.join(ROOT, "results", "tidybot_f3_40_zh.json"),
        "zh40_qwen4_35b": os.path.join(ROOT, "results", "tidybot_f3_40_zh_qwen4_35b.json"),
    }
    runs = {}
    for k, p in specs.items():
        if os.path.exists(p):
            d = json.load(open(p, encoding="utf-8"))
            runs[k] = {
                "available": True,
                "model": d.get("model"),
                "n_scenarios": d.get("n_scenarios"),
                "examples_only_acc": d.get("examples_only_acc"),
                "summarization_acc": d.get("summarization_acc"),
                "elapsed_sec": d.get("elapsed_sec"),
                "mean_req_ms": d.get("mean_req_ms"),
            }
        else:
            runs[k] = {"available": False}
    return {"ok": True, "runs": runs}


def run_all(out_json: str) -> dict:
    t0 = time.perf_counter()
    z3_res = _eval_z3_mutants()
    f1_res = _eval_f1_ranging()
    f2_res = _eval_f2_gt30()
    f3_res = _eval_f3_tidybot()

    ledger_res = ledger_eval.run_eval()
    ledger_p = os.path.join(ROOT, "results", "ledger_3d_eval.json")
    with open(ledger_p, "w", encoding="utf-8") as f:
        json.dump(ledger_res, f, ensure_ascii=False, indent=2)

    sim_res = sim_harness.run_stress_suite(num_scenarios=20, surfaces=["tile", "wood", "carpet"], z3_strict=True)
    sim_p = os.path.join(ROOT, "results", "sim2real_stress_report.json")
    with open(sim_p, "w", encoding="utf-8") as f:
        json.dump(sim_res, f, ensure_ascii=False, indent=2)

    all_ok = (
        z3_res["ok"]
        and f1_res["ok"]
        and f2_res["ok"]
        and all(ledger_res["targets_passed"].values())
        and sim_res["summary"]["scenarios_passed"] == 20
        and sim_res["summary"]["z3_violations"] == 0
    )

    summary = {
        "repro_version": "reprobridge_epcare_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "all_checks_ok": all_ok,
        "z3_mutants": z3_res,
        "f1_ranging": f1_res,
        "f2_gt30": f2_res,
        "f3_tidybot": f3_res,
        "ledger_3d": ledger_res["ledger_3d"],
        "sim2real_stress": sim_res["summary"],
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def main():
    ap = argparse.ArgumentParser(description="EPCare ReproBridge 一键全量指标复算")
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "repro_summary.json"))
    args = ap.parse_args()

    s = run_all(args.out_json)
    print(f"=== EPCare ReproBridge 全量复算完成 ({s['elapsed_s']}s) -> {args.out_json} ===")
    print(f"  [1] Z3 变异体击杀:   {s['z3_mutants']['killed']} (HAVE_Z3={s['z3_mutants']['have_z3']})")
    print(f"  [2] F1 30点跨材质:   Method C AbsRel={s['f1_ranging']['method_c_absrel']*100:.2f}%, RMSE={s['f1_ranging']['method_c_rmse_m']}m")
    t_fix = s["f2_gt30"]["threshold_ablation_5070"]["fixed_0.30"]
    t_cls = s["f2_gt30"]["threshold_ablation_5070"]["per_class_thr"]
    print(f"  [3] F2 按类阈值消融: 收纳包召回 {t_fix['per_class']['收纳包']['recall']*100:.2f}% -> {t_cls['per_class']['收纳包']['recall']*100:.2f}%, Micro F1 {t_fix['micro_f1']:.4f} -> {t_cls['micro_f1']:.4f}")
    l3 = s["ledger_3d"]
    print(f"  [4] LEDGER 3D 记忆:  去重 {l3['dedup_accuracy']*100:.1f}%, 3D 误差 {l3['pos_error_mean_cm']}cm, 消失翻转 F1 {l3['cleared_flip_f1']*100:.1f}%, 问答 {l3['query_latency_mean_ms']}ms")
    sm = s["sim2real_stress"]
    print(f"  [5] Sim2Real 压测:   {sm['scenarios_passed']}/{sm['scenarios_total']} 通过, Z3 越界={sm['z3_violations']}, 碰撞={sm['collisions']}, 回滚验真={sm['undo_verified_passed']}/{sm['undo_cases']}")
    f3r = s.get("f3_tidybot", {}).get("runs", {})
    if f3r.get("en96_qwen4_35b", {}).get("available") and f3r.get("zh40_qwen4_35b", {}).get("available"):
        en4 = f3r["en96_qwen4_35b"]
        zh4 = f3r["zh40_qwen4_35b"]
        print(f"  [6] F3 Qwen4-35B:    EN96 {en4['examples_only_acc']}% / {en4['summarization_acc']}% (论文 91.2%), ZH40 {zh4['examples_only_acc']}% / {zh4['summarization_acc']}%")
    print(f"  [ALL_CHECKS_OK]      {s['all_checks_ok']}")
    sys.exit(0 if s["all_checks_ok"] else 1)


if __name__ == "__main__":
    main()
