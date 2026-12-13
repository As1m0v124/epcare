"""顶会论文级 300 DPI 出图脚本（scripts/plot_paper_figures.py）。

参考 figures4papers 规范，直接从仓库真实评测 JSON/CSV 一键生成 300 DPI PNG + 矢量 PDF：
  - fig1_ranging_residuals.{png,pdf}: F1 跨材质单目测距残差箱线图与 Method A/B/C 对比
  - fig2_f2_pareto_frontier.{png,pdf}: F2 开放词汇检测延迟-mAP 帕累托前沿 + 按类阈值消融
  - fig3_return_and_ledger_map.{png,pdf}: 19m 自动返航误差收敛轨迹 + LEDGER 3D 物体记忆平面图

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
        ("la", "LocateAnything-3B\n(RTX 5070)", COLORS["red"], "s", (-132, -16)),
        ("gdino", "GDINO Single-Loop\n(Mac M6)", COLORS["slate"], "^", (-112, 18)),
        ("gdino_joint", "GDINO Joint+NMS\n(Mac M6)", COLORS["orange"], "D", (12, -26)),
        ("gdino_joint_5070", "GDINO Joint+NMS\n(RTX 5070)", COLORS["blue"], "o", (-10, -44)),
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
        ax1.scatter([dx], [dy], color=COLORS["green"], marker="*", s=190, edgecolor="#0F172A", linewidth=0.9, zorder=6)
        ax1.annotate(f"DART (RTX 5070)\n({dx:.1f} ms, {dy:.3f})", xy=(dx, dy), xytext=(10, -14),
                     textcoords="offset points", fontsize=8.0, fontweight="bold", color=COLORS["green"])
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
    ax1.set_xlim(18, 6200)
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
    print(f"论文级 300 DPI 图表生成完成 ({len(out_files)} 个文件) -> {args.out_dir}")
    for p in out_files:
        print(f"  - {os.path.relpath(p, ROOT)} ({os.path.getsize(p):,} bytes)")


if __name__ == "__main__":
    main()
