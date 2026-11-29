#!/usr/bin/env python3
"""用 30 张人工 GT 框评测检测模型：Precision / Recall / F1 / AP@0.5 / 单帧耗时。

输入:
  --gt  data/gt_patrol30/gt.jsonl        （annotate_gt.py 生成）
  --det results/det_gdino.jsonl results/det_la.jsonl
输出:
  results/gt_eval_<日期>.md（表格）+ 终端打印

口径:
  - 匹配：同一图内、IoU >= --iou 的预测与 GT 贪心配对（每个 GT 只配一次）
  - AP@0.5：把所有图的预测按分数排序，逐个判 TP/FP，算 PR 曲线面积（全点插值）
  - F1 取最佳阈值处的值；另报“固定阈值 0.3”的结果便于对照
  - 类别：默认类别无关（同图任意类别可配），--by-class 时按类别分别统计后取平均
"""
import argparse
import json
import os
from collections import defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def iou(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    ua = max(0.0, (ax2 - ax1)) * max(0.0, (ay2 - ay1)) + \
         max(0.0, (bx2 - bx1)) * max(0.0, (by2 - by1)) - inter
    return inter / ua if ua > 0 else 0.0


def _hits_ignore(box, ign_boxes, thr):
    return any(iou(box, g) >= thr for g in ign_boxes)


def load_jsonl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def ap_at_iou(dets, gts, thr, ignores=None):
    """dets: [(score, img, box)], gts: {img: [box]}; 返回 AP。"""
    dets = sorted(dets, key=lambda x: -x[0])
    used = defaultdict(list)
    tp, fp = [], []
    n_gt = sum(len(v) for v in gts.values())
    if n_gt == 0:
        return None, 0, 0
    for score, img, box in dets:
        best, bi = 0.0, -1
        for i, g in enumerate(gts.get(img, [])):
            if i in used[img]:
                continue
            v = iou(box, g)
            if v > best:
                best, bi = v, i
        if best >= thr and bi >= 0:
            used[img].append(bi)
            tp.append(1); fp.append(0)
        elif _hits_ignore(box, (ignores or {}).get(img, []), thr):
            continue  # 落在忽略区域，不计 FP
        else:
            tp.append(0); fp.append(1)
    # PR 曲线
    ctp = cfp = 0
    recalls, precisions = [], []
    for t, f in zip(tp, fp):
        ctp += t; cfp += f
        recalls.append(ctp / n_gt)
        precisions.append(ctp / max(ctp + cfp, 1))
    ap = 0.0
    prev_r = 0.0
    for r, p in zip(recalls, precisions):
        ap += (r - prev_r) * p
        prev_r = r
    return round(ap, 4), sum(tp), sum(fp)


def prf_at_thr(dets, gts, thr, score_thr, ignores=None):
    tp = fp = 0
    used = defaultdict(list)
    for score, img, box in sorted(dets, key=lambda x: -x[0]):
        if score < score_thr:
            continue
        best, bi = 0.0, -1
        for i, g in enumerate(gts.get(img, [])):
            if i in used[img]:
                continue
            v = iou(box, g)
            if v > best:
                best, bi = v, i
        if best >= thr and bi >= 0:
            used[img].append(bi); tp += 1
        elif _hits_ignore(box, (ignores or {}).get(img, []), thr):
            continue
        else:
            fp += 1
    n_gt = sum(len(v) for v in gts.values())
    fn = max(0, n_gt - tp)
    p = tp / max(tp + fp, 1)
    r = tp / max(n_gt, 1)
    f1 = 2 * p * r / max(p + r, 1e-9)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4),
            "recall": round(r, 4), "f1": round(f1, 4)}


def best_f1(dets, gts, thr, ignores=None):
    scores = sorted({d[0] for d in dets}, reverse=True) or [0.0]
    best = None
    for s in scores:
        m = prf_at_thr(dets, gts, thr, s, ignores)
        if best is None or m["f1"] > best["f1"]:
            best = {**m, "score_thr": round(s, 3)}
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gt", required=True)
    ap.add_argument("--det", nargs="+", required=True)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--score-thr", type=float, default=0.3)
    ap.add_argument("--out", default="")
    ap.add_argument("--ignore-label", action="append", default=[],
                    help="这些 GT 类别不参与评分（预测命中它们既不算 TP 也不算 FP），可多次指定")
    args = ap.parse_args()

    gt_rows = load_jsonl(args.gt)
    ignore = set(args.ignore_label)
    gts, ignores = {}, {}
    for r in gt_rows:
        keep, ign = [], []
        for b in r["boxes"]:
            (ign if b.get("label") in ignore else keep).append(b["xyxy"])
        gts[r["file"]] = keep
        ignores[r["file"]] = ign
    n_gt = sum(len(v) for v in gts.values())
    n_ig = sum(len(v) for v in ignores.values())
    print(f"GT: {len(gts)} 张, 计分框 {n_gt}, 忽略框 {n_ig}（{sorted(ignore) or '无'}）")

    lines = [f"# 检测对比（GT {len(gts)} 张 / {n_gt} 框，IoU>={args.iou}）", "",
             "| 模型 | 最佳F1阈值 | P | R | F1 | AP@{} | FP | 平均耗时 |".format(args.iou),
             "|---|---|---|---|---|---|---|---|"]
    for p in args.det:
        rows = load_jsonl(p)
        model = rows[0].get("model", os.path.basename(p)) if rows else "?"
        dets = [(it["score"], r["file"], it["box"]) for r in rows for it in r.get("items", [])]
        lat = [r.get("latency_ms") for r in rows if r.get("latency_ms") is not None]
        mean_lat = round(sum(lat) / len(lat), 1) if lat else None
        bf = best_f1(dets, gts, args.iou, ignores) or {}
        ap_v, _, _ = ap_at_iou(dets, gts, args.iou, ignores)
        fixed = prf_at_thr(dets, gts, args.iou, args.score_thr, ignores)
        line = (f"| {model} | {bf.get('score_thr')} | {bf.get('precision')} | {bf.get('recall')} | "
                f"{bf.get('f1')} | {ap_v} | {bf.get('fp')} | {mean_lat} ms |")
        lines.append(line)
        print(f"\n{model}: 最佳F1阈值={bf.get('score_thr')} P={bf.get('precision')} "
              f"R={bf.get('recall')} F1={bf.get('f1')} AP@{args.iou}={ap_v} "
              f"FP={bf.get('fp')} 平均{mean_lat}ms")
        print(f"  固定阈值 {args.score_thr}: P={fixed['precision']} R={fixed['recall']} F1={fixed['f1']}")

    out = args.out or os.path.join(HERE, "results", "gt_eval.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\nsaved", out)


if __name__ == "__main__":
    main()
