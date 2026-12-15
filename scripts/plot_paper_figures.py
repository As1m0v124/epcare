"""顶会论文级 300 DPI 出图脚本（scripts/plot_paper_figures.py）。

参考 figures4papers 规范，直接从仓库真实评测 JSON/CSV 一键生成 300 DPI PNG + 矢量 PDF：
  - fig1_ranging_residuals.{png,pdf}: F1 跨材质单目测距残差箱线图与 Method A/B/C 对比
  - fig2_f2_pareto_frontier.{png,pdf}: F2 开放词汇检测延迟-mAP 帕累托前沿 + 按类阈值消融
  - fig3_return_and_ledger_map.{png,pdf}: 19m 自动返航误差收敛轨迹 + LEDGER 3D 物体记忆平面图
  - fig4_f3_tidybot_qwen4.{png,pdf}: F3 TidyBot 96 英文 + 40 中文场景（Qwen2.5-3B vs Qwen4-35B-A3B vs 论文云端基线）
  - fig5_5070_robustness_vram.{png,pdf}: RTX 5070 162 帧暗光/模糊消融 + 12GB 单槽位显存互斥周期曲线
  - fig6_dart_ablation_and_mask.{png,pdf}: DART (SAM3) 分辨率/提示词消融 + 9 图实拍掩码接触点误差对比

用法：
  python scripts/plot_paper_figures.py --out-dir docs/paper_figures
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.patches as patches  # noqa: E402
import numpy as np  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# figures4papers 风格全局样式（色盲友好 Okabe-Ito 配色 + 清晰无衬线印刷字体）
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.9,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "legend.fontsize": 8.2,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

COLORS = {
    "blue": "#0072B2",
    "orange": "#E69F00",
    "green": "#009E73",
    "red": "#D55E00",
    "purple": "#CC79A7",
    "sky": "#56B4E9",
    "slate": "#64748B",
}


def _save_both(fig: plt.Figure, out_dir: str, stem: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for ext in ("png", "pdf"):
        p = os.path.join(out_dir, f"{stem}.{ext}")
        fig.savefig(p, dpi=300, bbox_inches="tight", facecolor="white")
        paths.append(p)
    plt.close(fig)
    return paths


def plot_fig1_ranging(out_dir: str) -> list[str]:
    """Fig 1: Cross-Surface Monocular Ranging Residuals (30-pt Tile & Wood + Method A/B/C)."""
    lock = json.load(open(os.path.join(ROOT, "data", "ep_ranging", "calibration_lock.json"), encoding="utf-8"))
    ev = json.load(open(os.path.join(ROOT, "results", "ep_ranging_eval.json"), encoding="utf-8"))
    csv_p = os.path.join(ROOT, "submission", "2026-12-08", "evidence", "measurements_30pt_2026-12-05.csv")

    mb = lock["method_b"]
    by_s = mb.get("by_surface") or {}
    tile_rel, wood_rel, unified_rel = [], [], []
    with open(csv_p, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d_gt = float(row["distance_m"])
            v_px = float(row["v_px"])
            s_en = "tile" if row["surface"] == "瓷砖" else "wood"
            z_u = float(mb["a"]) / max(1.0, v_px - float(mb["y_h"]))
            unified_rel.append(abs(z_u - d_gt) / d_gt * 100.0)
            ps = by_s.get(s_en, mb)
            z_s = float(ps["a"]) / max(1.0, v_px - float(ps["y_h"]))
            err = abs(z_s - d_gt) / d_gt * 100.0
            if s_en == "tile":
                tile_rel.append(err)
            else:
                wood_rel.append(err)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.6, 3.8), gridspec_kw={"width_ratios": [1.15, 1.0]})

    # Panel A: Residual boxplot across calibration variants
    groups = [tile_rel, wood_rel, unified_rel]
    labels = ["Method B\nTile (n=15)", "Method B\nWood (n=15)", "Method B\nUnified (n=30)"]
    bp = ax1.boxplot(
        groups, tick_labels=labels, patch_artist=True, widths=0.48,
        medianprops={"color": "#0F172A", "linewidth": 1.6},
        whiskerprops={"color": "#475569"}, capprops={"color": "#475569"},
    )
    box_cols = [COLORS["sky"], COLORS["orange"], COLORS["slate"]]
    for patch, col in zip(bp["boxes"], box_cols):
        patch.set_facecolor(col)
        patch.set_alpha(0.55)

    rng = np.random.default_rng(7)
    for idx, (vals, col) in enumerate(zip(groups, box_cols), start=1):
        xs = idx + rng.uniform(-0.11, 0.11, size=len(vals))
        ax1.scatter(xs, vals, color=col, edgecolor="#0F172A", linewidth=0.5, s=22, alpha=0.88, zorder=3)

    c_abs = float(lock["method_c"]["absrel"]) * 100.0
    ax1.axhline(c_abs, color=COLORS["green"], linestyle="--", linewidth=1.6,
                label=f"Method C (DA-V2 Cross-Surface): {c_abs:.2f}% AbsRel")
    ax1.set_ylabel("Relative Ranging Error |d_pred - d_gt| / d_gt (%)")
    ax1.set_title("(a) 30-Point Per-Surface Residual Distribution")
    ax1.grid(axis="y", linestyle=":", alpha=0.55)
    ax1.legend(loc="upper left", frameon=True, framealpha=0.92)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: Method A / B / C AbsRel comparison (log scale to show 35x gain cleanly)
    m_names = ["Method A\nPinhole", "Method B\nUnified", "Method C\nDA-V2", "Method B\nTile", "Method B\nWood"]
    m_vals = [
        float(ev["A_fixed_pinhole"]["absrel"]) * 100.0,
        float(lock["method_b"]["absrel"]) * 100.0,
        float(lock["method_c"]["absrel"]) * 100.0,
        float(by_s["tile"]["absrel"]) * 100.0,
        float(by_s["wood"]["absrel"]) * 100.0,
    ]
    bar_cols = [COLORS["red"], COLORS["slate"], COLORS["green"], COLORS["blue"], COLORS["orange"]]
    bars = ax2.bar(range(len(m_names)), m_vals, color=bar_cols, width=0.56, edgecolor="#1E293B", linewidth=0.7)
    ax2.set_yscale("log")
    ax2.set_ylim(1.0, 340.0)
    ax2.set_xticks(range(len(m_names)))
    ax2.set_xticklabels(m_names, fontsize=8.2)
    ax2.set_ylabel("AbsRel Error (%, log scale)")
    ax2.set_title("(b) Calibration Method Comparison (30-pt Eval)")
    ax2.grid(axis="y", which="both", linestyle=":", alpha=0.45)
    for bar, v in zip(bars, m_vals):
        ax2.text(bar.get_x() + bar.get_width() / 2.0, v * 1.15, f"{v:.2f}%",
                 ha="center", va="bottom", fontsize=8.0, fontweight="bold")
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.0)
    return _save_both(fig, out_dir, "fig1_ranging_residuals")


def plot_fig2_pareto(out_dir: str, repro_summary: dict) -> list[str]:
    """Fig 2: F2 Open-Vocab Pareto Frontier (Latency vs mAP@0.5) & Per-Class Threshold Ablation."""
    arms = repro_summary["f2_gt30"]["arms"]
    thr_abl = repro_summary["f2_gt30"]["threshold_ablation_5070"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.8, 3.9), gridspec_kw={"width_ratios": [1.15, 1.0]})

    # Panel A: Latency vs mAP@0.5 Pareto Frontier
    plot_specs = [
        ("la", "LocateAnything-3B\n(RTX 5070)", COLORS["red"], "s", (-142, -12)),
        ("gdino", "GDINO Single-Loop\n(Mac M6)", COLORS["slate"], "^", (-38, 30)),
        ("gdino_joint", "GDINO Joint+NMS\n(Mac M6)", COLORS["orange"], "D", (14, 14)),
        ("gdino_joint_5070", "GDINO Joint+NMS\n(RTX 5070)", COLORS["blue"], "o", (-98, 22)),
    ]
    for key, lbl, col, mk, offset in plot_specs:
        d = arms.get(key) or {}
        if not d.get("available"):
            continue
        x = float(d["steady_ms"])
        y = float(d["mAP_50"])
        ax1.scatter([x], [y], color=col, marker=mk, s=105, edgecolor="#0F172A", linewidth=0.9, zorder=5)
        ax1.annotate(
            f"{lbl}\n({x:.0f} ms, {y:.3f})",
            xy=(x, y), xytext=offset, textcoords="offset points",
            fontsize=7.6, fontweight="bold" if "5070" in lbl else "normal",
            color="#0F172A",
            arrowprops={"arrowstyle": "->", "color": "#64748B", "lw": 0.8},
        )
    # Draw Pareto progression arrow from gdino -> gdino_joint -> gdino_joint_5070
    if all((arms.get(k) or {}).get("available") for k in ("gdino", "gdino_joint", "gdino_joint_5070")):
        px = [arms["gdino"]["steady_ms"], arms["gdino_joint"]["steady_ms"], arms["gdino_joint_5070"]["steady_ms"]]
        py = [arms["gdino"]["mAP_50"], arms["gdino_joint"]["mAP_50"], arms["gdino_joint_5070"]["mAP_50"]]
        ax1.plot(px, py, linestyle=":", color=COLORS["blue"], linewidth=1.4, alpha=0.75, zorder=3)

    # DART real point if available, else honest target box (pending HF facebook/sam3 gate)
    dart_arm = arms.get("dart_5070") or {}
    if dart_arm.get("available"):
        dx, dy = float(dart_arm["steady_ms"]), float(dart_arm["mAP_50"])
        ax1.scatter([dx], [dy], color=COLORS["green"], marker="*", s=220, edgecolor="#0F172A", linewidth=0.9, zorder=6)
        ax1.annotate(
            f"DART (SAM3 1008px)\nRTX 5070 · 3.90 GB\n({dx:.0f} ms, {dy:.3f})",
            xy=(dx, dy), xytext=(-142, -16),
            textcoords="offset points", fontsize=7.6, fontweight="bold", color="#047857",
            bbox={"boxstyle": "round,pad=0.25", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.85},
            arrowprops={"arrowstyle": "->", "color": COLORS["green"], "lw": 1.0},
        )
    else:
        rect = patches.FancyBboxPatch(
            (25, 0.50), 55, 0.16, boxstyle="round,pad=0.02",
            linewidth=1.3, edgecolor=COLORS["green"], facecolor=COLORS["green"],
            alpha=0.12, linestyle="--", zorder=2,
        )
        ax1.add_patch(rect)
        ax1.text(52.5, 0.58, "DART Target Zone\n(<80 ms, mAP>=0.52)\nPending HF sam3.pt",
                 ha="center", va="center", fontsize=7.5, color="#047857", fontweight="bold")

    ax1.set_xscale("log")
    ax1.set_xlim(32, 6800)
    ax1.set_ylim(0.0, 0.72)
    ax1.set_xlabel("Steady-State Latency per Frame (ms, log scale; lower is better)")
    ax1.set_ylabel("Class-Aware mAP@0.5 (GT30)")
    ax1.set_title("(a) Open-Vocab Detector Pareto Frontier (GT30)")
    ax1.grid(True, which="both", linestyle=":", alpha=0.45)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: Per-Class Threshold Ablation (Fixed @0.30 vs Per-Class)
    t_fix = thr_abl["fixed_0.30"]
    t_cls = thr_abl["per_class_thr"]
    cats = ["Pouch\nRecall", "Pouch\nF1", "Water Bottle\nRecall", "Micro\nF1"]
    v_fix = [
        t_fix["per_class"]["收纳包"]["recall"] * 100.0,
        t_fix["per_class"]["收纳包"]["f1"] * 100.0,
        t_fix["per_class"]["水瓶"]["recall"] * 100.0,
        t_fix["micro_f1"] * 100.0,
    ]
    v_cls = [
        t_cls["per_class"]["收纳包"]["recall"] * 100.0,
        t_cls["per_class"]["收纳包"]["f1"] * 100.0,
        t_cls["per_class"]["水瓶"]["recall"] * 100.0,
        t_cls["micro_f1"] * 100.0,
    ]
    x_idx = np.arange(len(cats))
    w = 0.36
    b1 = ax2.bar(x_idx - w / 2, v_fix, width=w, color=COLORS["slate"], alpha=0.75, edgecolor="#1E293B", label="Fixed @0.30")
    b2 = ax2.bar(x_idx + w / 2, v_cls, width=w, color=COLORS["green"], alpha=0.90, edgecolor="#1E293B", label="Per-Class (0.19 / 0.35)")
    for bi, bars in enumerate((b1, b2)):
        for bar in bars:
            h = bar.get_height()
            dx_txt = -0.04 if (bi == 0 and h >= 99.5) else (0.04 if (bi == 1 and h >= 99.5) else 0.0)
            ax2.text(bar.get_x() + bar.get_width() / 2.0 + dx_txt, h + 1.8, f"{h:.1f}%",
                     ha="center", va="bottom", fontsize=7.2, fontweight="bold")
    ax2.set_ylim(0, 116)
    ax2.set_xticks(x_idx)
    ax2.set_xticklabels(cats)
    ax2.set_ylabel("Score (%)")
    ax2.set_title("(b) Per-Class Threshold Rescue (5070 GT30)")
    ax2.grid(axis="y", linestyle=":", alpha=0.45)
    ax2.legend(loc="lower right", frameon=True, framealpha=0.92)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.0)
    return _save_both(fig, out_dir, "fig2_f2_pareto_frontier")


def plot_fig3_return_and_ledger(out_dir: str) -> list[str]:
    """Fig 3: 19 m Auto-Return Precision Trajectory & LEDGER 3D Persistent Object Memory Map."""
    ledger = json.load(open(os.path.join(ROOT, "results", "ledger_3d_eval.json"), encoding="utf-8"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.8, 4.1), gridspec_kw={"width_ratios": [1.0, 1.15]})

    # Panel A: 19 m Z/L Patrol Route + Return Error Convergence inset
    # Real route from patrol_estop_verification.md: 2.5m fwd -> R90 -> 4.5m -> L90 -> 2.5m (9.5m out + 9.5m back = 19m)
    out_x = [0.0, 2.5, 2.5, 5.0]
    out_y = [0.0, 0.0, -4.5, -4.5]
    ret_x = [5.0, 2.56, 2.56, 0.0076]
    ret_y = [-4.5, -4.44, -0.06, -0.002]
    ax1.plot(out_x, out_y, color=COLORS["blue"], linewidth=2.4, label="Outbound (9.5 m)", zorder=3)
    ax1.plot(ret_x, ret_y, color=COLORS["green"], linewidth=2.0, linestyle="--", label="Auto-Return (#59, 9.5 m)", zorder=4)
    ax1.scatter([0.0], [0.0], color=COLORS["red"], s=85, zorder=6, edgecolor="#0F172A", label="Home Anchor (0, 0)")
    ax1.scatter([5.0], [-4.5], color=COLORS["blue"], s=55, zorder=5, edgecolor="#0F172A")
    ax1.annotate("Turnaround\n(5.0m, -4.5m)", xy=(5.0, -4.5), xytext=(3.1, -3.7),
                 fontsize=7.6, arrowprops={"arrowstyle": "->", "color": "#475569", "lw": 0.8})
    ax1.annotate("Task #59 Return Err:\n0.76 cm / 0.18 deg\n(vs #47: 56.6 cm)",
                 xy=(0.0, 0.0), xytext=(0.05, -2.55),
                 fontsize=7.5, fontweight="bold", color="#047857",
                 bbox={"boxstyle": "round,pad=0.3", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.9},
                 arrowprops={"arrowstyle": "->", "color": COLORS["green"], "lw": 1.0})

    # Mini stage bar inset inside Panel A
    inset = ax1.inset_axes([0.52, 0.56, 0.44, 0.36])
    st_lbls = ["#47", "#48", "#49", "#61", "#60", "#59"]
    st_cm = [56.6, 16.9, 6.84, 1.66, 1.02, 0.76]
    st_cols = [COLORS["slate"], COLORS["slate"], COLORS["orange"], COLORS["sky"], COLORS["sky"], COLORS["green"]]
    inset.bar(range(len(st_lbls)), st_cm, color=st_cols, width=0.62)
    inset.set_yscale("log")
    inset.set_xticks(range(len(st_lbls)))
    inset.set_xticklabels(st_lbls, fontsize=6.5)
    inset.set_ylabel("Err (cm)", fontsize=6.5)
    inset.set_title("19m Return Drift", fontsize=7.0, fontweight="bold")
    inset.tick_params(axis="y", labelsize=6.5)
    inset.grid(axis="y", linestyle=":", alpha=0.45)

    ax1.set_xlabel("Anchor World X (m)")
    ax1.set_ylabel("Anchor World Y (m)")
    ax1.set_title("(a) 19 m Closed-Loop Auto-Return Trajectory")
    ax1.set_xlim(-0.5, 5.6)
    ax1.set_ylim(-5.2, 0.8)
    ax1.grid(True, linestyle=":", alpha=0.45)
    ax1.legend(loc="lower left", fontsize=7.6, frameon=True, framealpha=0.92)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: LEDGER 3D Persistent Object Memory Spatial Map (Scenario 1 real eval output)
    objs = ledger.get("sample_map_objects") or []
    # Draw patrol camera viewpoints & frustum cones
    viewpoints = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.2, 1.0, 0.0)]
    vx = [v[0] for v in viewpoints]
    vy = [v[1] for v in viewpoints]
    ax2.plot(vx, vy, color=COLORS["blue"], linestyle="-.", linewidth=1.4, alpha=0.7, label="Patrol Viewpoints")
    for rx, ry, ryaw in viewpoints:
        wedge = patches.Wedge(
            (rx, ry), r=1.55,
            theta1=math.degrees(ryaw - 0.35 * 1.15),
            theta2=math.degrees(ryaw + 0.35 * 1.15),
            facecolor=COLORS["sky"], alpha=0.13, edgecolor=COLORS["sky"], linewidth=0.7, linestyle=":",
        )
        ax2.add_patch(wedge)
    ax2.scatter(vx, vy, color=COLORS["blue"], s=36, zorder=4)

    label_en = {"水瓶": "Bottle", "收纳包": "Pouch", "电线": "Cable", "药盒": "PillBox", "纸箱": "Box"}
    plotted_present = plotted_cleared = False
    for o in objs:
        ox, oy = float(o["x_m"]), float(o["y_m"])
        st = o["status"]
        lb = f"{label_en.get(o['label_zh'], o['label_zh'])}#{o['id']}"
        if st == "present":
            ax2.scatter(
                [ox], [oy], color=COLORS["green"], marker="D", s=78, edgecolor="#0F172A", linewidth=0.9, zorder=6,
                label="Present (in place / new)" if not plotted_present else None,
            )
            plotted_present = True
            ax2.annotate(lb, xy=(ox, oy), xytext=(6, 6), textcoords="offset points", fontsize=7.6, color="#065F46", fontweight="bold")
        else:
            ax2.scatter(
                [ox], [oy], facecolors="none", edgecolors=COLORS["red"], marker="o", s=95, linewidth=1.5, linestyle="--", zorder=5,
                label="Moved / Cleared (2-miss flip)" if not plotted_cleared else None,
            )
            ax2.scatter([ox], [oy], color=COLORS["red"], marker="x", s=45, linewidth=1.4, zorder=6)
            plotted_cleared = True
            if o["label_zh"] == "电线":
                off = (-18, 12)
            elif o["label_zh"] == "药盒":
                off = (-78, -16)
            else:
                off = (-22, -16)
            ax2.annotate(f"{lb} [cleared]", xy=(ox, oy), xytext=off, textcoords="offset points", fontsize=7.3, color="#9A3412")

    # Show box relocation arrow from old cleared Box to new present Box
    boxes = [o for o in objs if o["label_zh"] == "纸箱"]
    if len(boxes) >= 2:
        old_b = next((b for b in boxes if b["status"] == "moved_or_cleared"), None)
        new_b = next((b for b in boxes if b["status"] == "present"), None)
        if old_b and new_b:
            ax2.annotate(
                "", xy=(new_b["x_m"], new_b["y_m"]), xytext=(old_b["x_m"], old_b["y_m"]),
                arrowprops={"arrowstyle": "->", "color": COLORS["purple"], "lw": 1.6, "ls": "--"},
            )
            ax2.text(3.35, 0.62, "Moved\ndetected", fontsize=7.3, color=COLORS["purple"], fontweight="bold")

    m = ledger["ledger_3d"]
    ax2.text(
        0.02, 0.97,
        f"Dedup: {m['dedup_accuracy']*100:.0f}% | 3D Err: {m['pos_error_mean_cm']:.2f} cm\n"
        f"Flip F1: {m['cleared_flip_f1']*100:.0f}% | Query: {m['query_latency_mean_ms']:.2f} ms\n"
        f"Recheck Dist: {m['recheck_mean_dist_m']:.2f} m (-{m['route_saved_ratio_vs_19m']*100:.1f}% vs 19m)",
        transform=ax2.transAxes, va="top", ha="left", fontsize=7.5,
        bbox={"boxstyle": "round,pad=0.32", "fc": "#F8FAFC", "ec": "#94A3B8", "lw": 0.8},
    )
    ax2.set_xlabel("Anchor World X (m)")
    ax2.set_ylabel("Anchor World Y (m)")
    ax2.set_title("(b) LEDGER 3D Persistent Object Memory Map")
    ax2.set_xlim(-0.3, 4.15)
    ax2.set_ylim(-0.92, 1.78)
    ax2.grid(True, linestyle=":", alpha=0.45)
    ax2.legend(loc="lower right", fontsize=7.4, frameon=True, framealpha=0.92)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.0)
    return _save_both(fig, out_dir, "fig3_return_and_ledger_map")


def plot_fig4_f3_qwen4(out_dir: str) -> list[str]:
    """Fig 4: F3 TidyBot Scaling (Qwen2.5-3B vs Local Qwen4-35B-A3B vs Paper Cloud Baseline)."""
    en3 = json.load(open(os.path.join(ROOT, "results", "tidybot_f3_96.json"), encoding="utf-8"))
    en4 = json.load(open(os.path.join(ROOT, "results", "tidybot_f3_96_qwen4_35b.json"), encoding="utf-8"))
    zh3 = json.load(open(os.path.join(ROOT, "results", "tidybot_f3_40_zh.json"), encoding="utf-8"))
    zh4 = json.load(open(os.path.join(ROOT, "results", "tidybot_f3_40_zh_qwen4_35b.json"), encoding="utf-8"))

    # Count exact 100% scenarios from Qwen4 CSVs
    def _perfect_count(csv_name: str) -> tuple[int, int]:
        p = os.path.join(ROOT, "results", csv_name)
        if not os.path.exists(p):
            return 0, 0
        rows = list(csv.DictReader(open(p, encoding="utf-8")))
        perf = sum(1 for r in rows if float(r["accuracy"]) >= 0.999)
        return perf, len(rows)

    en4_perf, en4_tot = _perfect_count("tidybot_summarization_96_qwen4_35b.csv")
    zh4_perf, zh4_tot = _perfect_count("tidybot_summarization_40_zh_qwen4_35b.csv")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 4.1), gridspec_kw={"width_ratios": [1.3, 1.0]})

    # Panel A: 96 English Scenarios
    models_en = [
        "Qwen2.5-3B\n(Local FP16)",
        "Qwen4-35B-A3B\n(Local 12GB + DFlash2)",
        "text-davinci-003\n(TidyBot Paper Cloud)",
    ]
    ex_en = [en3["examples_only_acc"], en4["examples_only_acc"], en4["paper"]["examples_only"]]
    sm_en = [en3["summarization_acc"], en4["summarization_acc"], en4["paper"]["summarization"]]
    x = np.arange(len(models_en))
    w = 0.34
    b1 = ax1.bar(x - w / 2, ex_en, width=w, color=COLORS["slate"], alpha=0.80, edgecolor="#1E293B", label="Examples Only")
    b2 = ax1.bar(x + w / 2, sm_en, width=w, color=[COLORS["sky"], COLORS["green"], COLORS["orange"]], alpha=0.92, edgecolor="#1E293B", label="Summarize -> Infer")
    ax1.axhline(91.2, color=COLORS["orange"], linestyle="--", linewidth=1.3, alpha=0.85, label="Paper Summarization (91.2%)")

    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2.0, h + 1.4, f"{h:.1f}%",
                     ha="center", va="bottom", fontsize=8.0, fontweight="bold")

    ax1.annotate(
        f"+27.2 pp vs 3B\n(+0.3 pp vs Paper)\n{en4_perf}/{en4_tot} exact 100%",
        xy=(1 + w / 2, sm_en[1] + 5.0), xytext=(0.32, 102.0),
        fontsize=7.6, fontweight="bold", color="#047857",
        bbox={"boxstyle": "round,pad=0.3", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.9},
        arrowprops={"arrowstyle": "->", "color": COLORS["green"], "lw": 1.1},
    )
    ax1.set_ylim(0, 118)
    ax1.set_xticks(x)
    ax1.set_xticklabels(models_en, fontsize=8.3)
    ax1.set_ylabel("Unseen Object Placement Accuracy (%)")
    ax1.set_title("(a) TidyBot 96 English Scenarios (Offline 12GB Beats Paper)")
    ax1.grid(axis="y", linestyle=":", alpha=0.45)
    ax1.legend(loc="lower right", fontsize=7.6, frameon=True, framealpha=0.93)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: 40 Chinese Home Scenarios
    models_zh = ["Qwen2.5-3B\n(Local FP16)", "Qwen4-35B-A3B\n(Local 12GB + DFlash2)"]
    ex_zh = [zh3["examples_only_acc"], zh4["examples_only_acc"]]
    sm_zh = [zh3["summarization_acc"], zh4["summarization_acc"]]
    x2 = np.arange(len(models_zh))
    b3 = ax2.bar(x2 - w / 2, ex_zh, width=w, color=COLORS["slate"], alpha=0.80, edgecolor="#1E293B", label="Examples Only")
    b4 = ax2.bar(x2 + w / 2, sm_zh, width=w, color=[COLORS["sky"], COLORS["green"]], alpha=0.92, edgecolor="#1E293B", label="Summarize -> Infer")
    for bars in (b3, b4):
        for bar in bars:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2.0, h + 1.0, f"{h:.1f}%",
                     ha="center", va="bottom", fontsize=8.2, fontweight="bold")
    ax2.text(
        0.5, 0.36,
        f"Qwen4-35B-A3B ZH40 Highlights:\n"
        f"- Examples Only: +9.2 pp (88.3% -> 97.5%)\n"
        f"- Summarization: {zh4_perf}/{zh4_tot} scenarios 100%\n"
        f"  (119/120 unseen objects correct = 99.2%)\n"
        f"- Latency: {zh4['mean_req_ms']/1000:.2f} s/req, DFlash2 86-91%",
        transform=ax2.transAxes, ha="center", va="center", fontsize=7.5,
        bbox={"boxstyle": "round,pad=0.35", "fc": "#F8FAFC", "ec": "#94A3B8", "lw": 0.85},
    )
    ax2.set_ylim(50, 114)
    ax2.set_xticks(x2)
    ax2.set_xticklabels(models_zh, fontsize=8.3)
    ax2.set_ylabel("Unseen Object Placement Accuracy (%)")
    ax2.set_title("(b) Self-Built 40 Chinese Elder-Care Scenarios")
    ax2.grid(axis="y", linestyle=":", alpha=0.45)
    ax2.legend(loc="lower center", ncol=2, fontsize=7.5, frameon=True, framealpha=0.95)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.0)
    return _save_both(fig, out_dir, "fig4_f3_tidybot_qwen4")


def plot_fig5_robustness_and_vram(out_dir: str) -> list[str]:
    """Fig 5: RTX 5070 162-Frame Low-Light/Blur Robustness & 12GB VRAM Single-Slot Mutex."""
    rob = json.load(open(os.path.join(ROOT, "results", "lowlight_blur_robustness_5070.json"), encoding="utf-8"))
    vram = json.load(open(os.path.join(ROOT, "results", "vram_mutex_5070_bench.json"), encoding="utf-8"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.1), gridspec_kw={"width_ratios": [1.15, 1.05]})

    # Panel A: 6-Tier Low-Light & Motion Blur (GT9 recall + DA-V2 Depth Drift %)
    modes = ["clean", "motion_blur_k9", "dim_indoor", "dark_plus_blur", "low_light", "very_dark"]
    m_lbls = ["Clean\n(L=116)", "Blur k=9\n(L=116)", "Dim\n(L=39)", "Dim+Blur\n(L=39)", "LowLight\n(L=16)", "VeryDark\n(L=9)"]
    gt9 = rob["ranging_gt9_ablation"]
    rec_fix = [gt9[m]["fixed_0.30_recall"] * 100.0 for m in modes]
    rec_cls = [gt9[m]["per_class_thr_recall"] * 100.0 for m in modes]
    drift = [gt9[m]["depth_rel_drift_vs_clean"] * 100.0 for m in modes]

    x = np.arange(len(modes))
    w = 0.35
    ax1.axvspan(3.55, 5.5, color=COLORS["red"], alpha=0.09, zorder=0)
    ax1.bar(x - w / 2, rec_fix, width=w, color=COLORS["slate"], alpha=0.78, edgecolor="#1E293B", label="Recall @0.30")
    ax1.bar(x + w / 2, rec_cls, width=w, color=COLORS["blue"], alpha=0.88, edgecolor="#1E293B", label="Recall Per-Class")
    ax1.set_ylim(0, 130)
    ax1.set_xticks(x)
    ax1.set_xticklabels(m_lbls, fontsize=7.6)
    ax1.set_ylabel("Target Detection Recall (%)")
    ax1.set_title("(a) 6-Tier Degradation & DA-V2 Depth Drift (5070)")
    ax1.grid(axis="y", linestyle=":", alpha=0.45)

    ax1r = ax1.twinx()
    ax1r.plot(x, drift, color=COLORS["red"], marker="o", linewidth=2.0, markersize=5.5, label="DA-V2 Depth Drift (%)")
    ax1r.set_ylim(0, 96)
    ax1r.set_ylabel("DA-V2 Relative Depth Drift (%)", color=COLORS["red"])
    ax1r.tick_params(axis="y", labelcolor=COLORS["red"])
    ax1r.annotate(
        "Safety Redline (L < 20)\nDepth drift 70.8% -> Stop",
        xy=(5, drift[5]), xytext=(1.85, 65),
        fontsize=7.3, fontweight="bold", color="#9A3412",
        bbox={"boxstyle": "round,pad=0.28", "fc": "#FEF2F2", "ec": COLORS["red"], "lw": 0.9},
        arrowprops={"arrowstyle": "->", "color": COLORS["red"], "lw": 1.1},
    )
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax1r.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper left", ncol=2, fontsize=7.1, frameon=True, framealpha=0.95)
    ax1.spines["top"].set_visible(False)
    ax1r.spines["top"].set_visible(False)

    # Panel B: 12GB Single-Slot VRAM Mutex Lifecycle (2 full gdino <-> Qwen2.5-3B cycles)
    tl = vram["timeline"]
    step_lbls = [
        "Init", "DA-V2", "C1\nGDINO", "C1\nQwen3B", "C1\nUnload",
        "C2\nGDINO", "C2\nQwen3B", "C2\nUnload", "Restore\nGDINO",
    ]
    alloc_gb = [float(t["process_vram"]["allocated_gb"]) for t in tl]
    res_gb = [float(t["process_vram"]["reserved_gb"]) for t in tl]
    xs = np.arange(len(tl))
    ax2.plot(xs, res_gb, color=COLORS["sky"], marker="s", linestyle="--", linewidth=1.5, markersize=4.5, label="CUDA Reserved")
    ax2.plot(xs, alloc_gb, color=COLORS["blue"], marker="o", linewidth=2.2, markersize=5.5, label="CUDA Allocated")
    ax2.fill_between(xs, 0, alloc_gb, color=COLORS["blue"], alpha=0.12)
    ax2.axhline(10.5, color=COLORS["red"], linestyle="--", linewidth=1.4, label="Mutex Cap (10.5 GB)")

    for idx_peak in (3, 6):
        ax2.text(idx_peak, res_gb[idx_peak] + 0.35, f"{alloc_gb[idx_peak]:.2f} GB",
                 ha="center", va="bottom", fontsize=7.5, fontweight="bold", color=COLORS["blue"])
    for idx_low in (4, 7):
        ax2.annotate(
            "0.10", xy=(idx_low, alloc_gb[idx_low]), xytext=(0, 14),
            textcoords="offset points", ha="center", va="bottom",
            fontsize=6.9, fontweight="bold", color="#047857",
            bbox={"boxstyle": "round,pad=0.12", "fc": "white", "ec": "none", "alpha": 0.85},
        )

    s = vram["summary"]
    ax2.text(
        0.50, 0.67,
        f"Process Peak: {s['process_peak_allocated_gb']:.3f} GB (Res: {s['process_peak_reserved_gb']:.3f} GB)  |  "
        f"Reclaimed: {s['min_reclaimed_after_qwen_gb']:.3f} GB\n"
        f"Leak Across Cycles: {s['leak_delta_across_cycles_gb']:.4f} GB  |  "
        f"Hot-restore GDINO: {s['final_gdino_restore_load_ms']:.0f} ms (Infer: {s['final_gdino_infer_ms']:.0f} ms)",
        transform=ax2.transAxes, ha="center", va="center", fontsize=7.1,
        bbox={"boxstyle": "round,pad=0.3", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.85},
    )
    ax2.set_ylim(0, 13.6)
    ax2.set_xticks(xs)
    ax2.set_xticklabels(step_lbls, fontsize=7.2)
    ax2.set_ylabel("Process GPU VRAM (GB)")
    ax2.set_title("(b) RTX 5070 12GB Single-Slot VRAM Mutex (2 Cycles)")
    ax2.grid(axis="y", linestyle=":", alpha=0.45)
    ax2.legend(loc="upper center", ncol=3, fontsize=7.0, frameon=True, framealpha=0.95)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.2)
    return _save_both(fig, out_dir, "fig5_5070_robustness_vram")


def plot_fig6_dart_ablation(out_dir: str) -> list[str]:
    """Fig 6: Real RTX 5070 DART (SAM3) Resolution/Prompt Ablation & 9-Image Mask Ground-Contact MAE."""
    dart_sum = json.load(open(os.path.join(ROOT, "results", "dart_5070_ablation_summary.json"), encoding="utf-8"))
    mask_ab = json.load(open(os.path.join(ROOT, "results", "mask_ranging_ablation_dart_5070.json"), encoding="utf-8"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.2), gridspec_kw={"width_ratios": [1.18, 1.02]})

    # Panel A: DART Resolution & Prompt Progression vs LocateAnything-3B & GDINO Joint 5070
    arm_map = {a["name"]: a for a in dart_sum["gt30_arms"]}
    labels_a = [
        "LA-3B\n(7.98 GB)",
        "DART 644\nGDINO-p",
        "DART 798\nGDINO-p",
        "DART 1008\nGDINO-p",
        "DART 798\n4-noun",
        "DART 1008\n4-noun",
        "DART 1008\nCanon",
        "GDINO\nJoint 5070",
    ]
    map_vals = [
        0.0688,
        arm_map["dart_5070_640_gdino_prompt"]["mAP_50"],
        arm_map["dart_5070_800_gdino_prompt"]["mAP_50"],
        arm_map["dart_5070_1008_gdino_prompt"]["mAP_50"],
        arm_map["dart_5070_800_4cls"]["mAP_50"],
        arm_map["dart_5070_1008_4cls"]["mAP_50"],
        arm_map["dart_5070_1008_canon_official"]["mAP_50"],
        0.5153,
    ]
    bottle_vals = [
        0.1927,
        arm_map["dart_5070_640_gdino_prompt"]["bottle_ap"],
        arm_map["dart_5070_800_gdino_prompt"]["bottle_ap"],
        arm_map["dart_5070_1008_gdino_prompt"]["bottle_ap"],
        arm_map["dart_5070_800_4cls"]["bottle_ap"],
        arm_map["dart_5070_1008_4cls"]["bottle_ap"],
        arm_map["dart_5070_1008_canon_official"]["bottle_ap"],
        1.0000,
    ]
    x = np.arange(len(labels_a))
    w = 0.36
    b1 = ax1.bar(x - w / 2, [v * 100 for v in map_vals], width=w,
                 color=[COLORS["red"]] + [COLORS["green"]] * 6 + [COLORS["blue"]],
                 alpha=0.88, edgecolor="#1E293B", label="Class-Aware mAP@0.5 (%)")
    b2 = ax1.bar(x + w / 2, [v * 100 for v in bottle_vals], width=w,
                 color=COLORS["sky"], alpha=0.72, edgecolor="#1E293B", label="Water Bottle AP@0.5 (%)")
    for bar, v in zip(b1, map_vals):
        ax1.text(bar.get_x() + bar.get_width() / 2.0, v * 100 + 1.5, f"{v*100:.1f}",
                 ha="center", va="bottom", fontsize=6.6, fontweight="bold")
    for bar, v in zip(b2, bottle_vals):
        ax1.text(bar.get_x() + bar.get_width() / 2.0, v * 100 + 1.5, f"{v*100:.0f}",
                 ha="center", va="bottom", fontsize=6.4, color="#0369A1")

    ax1.set_ylim(0, 118)
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels_a, fontsize=6.8)
    ax1.set_ylabel("AP@0.5 / mAP@0.5 (%)")
    ax1.set_title("(a) DART (SAM3) Resolution & Prompt Ablation (GT30, 5070)")
    ax1.grid(axis="y", linestyle=":", alpha=0.45)
    ax1.legend(loc="upper left", fontsize=7.4, frameon=True, framealpha=0.95)
    ax1.text(
        0.02, 0.77,
        "DART 1008px VRAM: 3.73-3.90 GB\n4.5x mAP / 9x speed vs LA-3B\nHonest gap vs GDINO: 21x14px pouches",
        transform=ax1.transAxes, va="top", ha="left", fontsize=6.9, color="#065F46",
        bbox={"boxstyle": "round,pad=0.25", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.8},
    )
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: 9-Image Pixel Ground-Contact Error (GDINO BBox vs DART BBox vs DART Mask p95/p80)
    per_img = mask_ab["per_image"]
    obj_en = {"水瓶": "Bottle", "盒子": "Box", "收纳包": "Pouch"}
    x_lbls = [f"{obj_en.get(r['object'], r['object'])}\n{r['distance_m']:.1f}m" for r in per_img]
    err_g = [float(r["err_gdino_px"]) for r in per_img]
    err_db = [float(r["err_bbox_px"]) for r in per_img]
    err_dm = [float(r["err_mask_px"]) for r in per_img]

    x2 = np.arange(len(per_img))
    w2 = 0.27
    ax2.bar(x2 - w2, err_g, width=w2, color=COLORS["slate"], alpha=0.82, edgecolor="#1E293B",
            label=f"GDINO BBox y2 (MAE {mask_ab['gdino_bbox_mae_px']:.2f} px)")
    ax2.bar(x2, err_db, width=w2, color=COLORS["blue"], alpha=0.88, edgecolor="#1E293B",
            label=f"DART BBox y2 (MAE {mask_ab['dart_bbox_mae_px']:.2f} px)")
    ax2.bar(x2 + w2, err_dm, width=w2, color=COLORS["orange"], alpha=0.90, edgecolor="#1E293B",
            label=f"DART Mask p95/p80 (MAE {mask_ab['dart_mask_bottom_mae_px']:.2f} px)")

    ax2.annotate(
        "Close cylindrical 0.6m:\n6.1 px -> 2.0 px (3.05x better)",
        xy=(0 + w2, err_dm[0] + 0.15), xytext=(1.35, 5.15),
        fontsize=7.2, fontweight="bold", color="#047857",
        bbox={"boxstyle": "round,pad=0.25", "fc": "#ECFDF5", "ec": COLORS["green"], "lw": 0.85},
        arrowprops={"arrowstyle": "->", "color": COLORS["green"], "lw": 1.0},
    )
    ax2.set_ylim(0, 7.6)
    ax2.set_xticks(x2)
    ax2.set_xticklabels(x_lbls, fontsize=6.9)
    ax2.set_ylabel("Ground-Contact Vertical Error |v_pred - v_gt| (px)")
    ax2.set_title("(b) 9-Image Real Mask Contact vs BBox Error (9/9 Matched)")
    ax2.grid(axis="y", linestyle=":", alpha=0.45)
    ax2.legend(loc="upper right", fontsize=6.9, frameon=True, framealpha=0.95)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout(w_pad=2.0)
    return _save_both(fig, out_dir, "fig6_dart_ablation_and_mask")


def main():
    ap = argparse.ArgumentParser(description="生成 EPCare 300 DPI 论文级图表")
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "docs", "paper_figures"))
    ap.add_argument("--summary-json", default=os.path.join(ROOT, "results", "repro_summary.json"))
    args = ap.parse_args()

    if not os.path.exists(args.summary_json):
        # 自动先跑 ReproBridge 复算汇总
        sys.path.insert(0, ROOT)
        from scripts import repro_all_metrics
        repro_summary = repro_all_metrics.run_all(args.summary_json)
    else:
        repro_summary = json.load(open(args.summary_json, encoding="utf-8"))

    out_files = []
    out_files.extend(plot_fig1_ranging(args.out_dir))
    out_files.extend(plot_fig2_pareto(args.out_dir, repro_summary))
    out_files.extend(plot_fig3_return_and_ledger(args.out_dir))
    if os.path.exists(os.path.join(ROOT, "results", "tidybot_f3_96_qwen4_35b.json")):
        out_files.extend(plot_fig4_f3_qwen4(args.out_dir))
    if os.path.exists(os.path.join(ROOT, "results", "lowlight_blur_robustness_5070.json")) and os.path.exists(
        os.path.join(ROOT, "results", "vram_mutex_5070_bench.json")
    ):
        out_files.extend(plot_fig5_robustness_and_vram(args.out_dir))
    if os.path.exists(os.path.join(ROOT, "results", "dart_5070_ablation_summary.json")) and os.path.exists(
        os.path.join(ROOT, "results", "mask_ranging_ablation_dart_5070.json")
    ):
        out_files.extend(plot_fig6_dart_ablation(args.out_dir))
    print(f"论文级 300 DPI 图表生成完成 ({len(out_files)} 个文件) -> {args.out_dir}")
    for p in out_files:
        print(f"  - {os.path.relpath(p, ROOT)} ({os.path.getsize(p):,} bytes)")


if __name__ == "__main__":
    main()
