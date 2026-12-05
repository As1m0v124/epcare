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
  - 类别：默认类别无关（同图任意类别可配）；传 --by-class 时并列报告
          「类别无关定位 AP vs 类别感知 mAP」，输出每类 AP/P/R/F1 与跨类误命中统计
"""
import argparse
import json
import os
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 中英文及常见开放词汇同义短语归一化表（映射到标准中文 GT 类别）
LABEL_ALIASES = {
    "水瓶": "水瓶", "water bottle": "水瓶", "bottle": "水瓶",
    "plastic bottle": "水瓶", "drink bottle": "水瓶", "beverage bottle": "水瓶",
    "beverage carton": "水瓶", "drink carton": "水瓶",
    "收纳包": "收纳包", "storage bag": "收纳包", "pouch": "收纳包",
    "bag": "收纳包", "backpack": "收纳包", "handbag": "收纳包",
    "tote bag": "收纳包", "zipper bag": "收纳包", "zipper case": "收纳包",
    "zippered case": "收纳包", "cosmetic bag": "收纳包",
    "pencil case": "收纳包", "fabric bag": "收纳包", "cloth bag": "收纳包",
    "canvas bag": "收纳包", "small bag": "收纳包", "zippered pouch": "收纳包",
    "makeup bag": "收纳包", "clutch bag": "收纳包", "duffel bag": "收纳包",
    "纸箱": "纸箱", "cardboard box": "纸箱", "carton": "纸箱",
    "shipping box": "纸箱", "brown box": "纸箱", "box": "纸箱", "盒子": "盒子",
    "拖鞋": "拖鞋", "slippers": "拖鞋", "slipper": "拖鞋", "sandal": "拖鞋",
    "电线": "电线", "cable": "电线", "wire": "电线", "cord": "电线",
    "椅子": "椅子", "chair": "椅子",
    "水杯": "水杯", "cup": "水杯", "mug": "水杯",
    "药盒": "药盒", "pill box": "药盒",
    "眼镜": "眼镜", "glasses": "眼镜",
    "遥控器": "遥控器", "remote control": "遥控器",
    "其他": "其他", "other": "其他", "object": "其他",
}


def normalize_label(label, gt_classes=None):
    """把英文/同义短语归一化到标准中文类别；若 GT 用「盒子」而无「纸箱」，box 对齐到「盒子」。"""
    if not label:
        return ""
    raw = str(label).strip().lower()
    if raw in LABEL_ALIASES:
        mapped = LABEL_ALIASES[raw]
        if raw == "box" and gt_classes and "盒子" in gt_classes and "纸箱" not in gt_classes:
            return "盒子"
        return mapped
    # 处理 Grounding DINO 偶发拼接短语（按最先命中的长别名归并）
    for k in sorted(LABEL_ALIASES, key=len, reverse=True):
        if k in raw:
            mapped = LABEL_ALIASES[k]
            if k == "box" and gt_classes and "盒子" in gt_classes and "纸箱" not in gt_classes:
                return "盒子"
            return mapped
    return str(label).strip()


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


def eval_by_class(dets_labeled, gts_by_class, classes, thr, score_thr, ignores=None):
    """按类别分别统计 AP@IoU、最佳 F1 与固定阈值 P/R/F1，并算 mAP 与宏平均 F1。

    dets_labeled: [(score, img, box, canon_label)]
    gts_by_class: {cls: {img: [box]}}
    """
    per_class = {}
    aps, best_f1s = [], []
    tot_tp_fix = tot_fp_fix = tot_gt = 0
    for cls in classes:
        c_gts = gts_by_class.get(cls, {})
        c_dets = [(s, img, box) for s, img, box, lab in dets_labeled if lab == cls]
        n_gt = sum(len(v) for v in c_gts.values())
        ap_v, tp_all, fp_all = ap_at_iou(c_dets, c_gts, thr, ignores)
        bf = best_f1(c_dets, c_gts, thr, ignores) or {
            "tp": 0, "fp": 0, "fn": n_gt, "precision": 0.0, "recall": 0.0, "f1": 0.0, "score_thr": 0.0
        }
        fx = prf_at_thr(c_dets, c_gts, thr, score_thr, ignores)
        per_class[cls] = {
            "n_gt": n_gt,
            "n_det": len(c_dets),
            "ap": ap_v if ap_v is not None else 0.0,
            "best": bf,
            "fixed": fx,
        }
        if n_gt > 0:
            aps.append(per_class[cls]["ap"])
            best_f1s.append(bf["f1"])
            tot_tp_fix += fx["tp"]
            tot_fp_fix += fx["fp"]
            tot_gt += n_gt
    m_ap = round(sum(aps) / len(aps), 4) if aps else 0.0
    macro_f1 = round(sum(best_f1s) / len(best_f1s), 4) if best_f1s else 0.0
    micro_p = tot_tp_fix / max(tot_tp_fix + tot_fp_fix, 1)
    micro_r = tot_tp_fix / max(tot_gt, 1)
    micro_f1 = 2 * micro_p * micro_r / max(micro_p + micro_r, 1e-9)
    return {
        "mAP": m_ap,
        "macro_f1": macro_f1,
        "fixed_micro": {
            "tp": tot_tp_fix, "fp": tot_fp_fix, "fn": max(0, tot_gt - tot_tp_fix),
            "precision": round(micro_p, 4), "recall": round(micro_r, 4), "f1": round(micro_f1, 4),
        },
        "per_class": per_class,
    }


def diagnose_cross_class(dets_labeled, gts_labeled, thr, score_thr):
    """在指定分数阈值下，按类别无关贪心匹配统计「框对了但类别错了」的跨类误命中。"""
    used = defaultdict(set)
    same_cls = 0
    cross = Counter()
    for score, img, box, pred_cls in sorted(dets_labeled, key=lambda x: -x[0]):
        if score < score_thr:
            continue
        best, bi, gt_cls = 0.0, -1, None
        for i, (gbox, glab) in enumerate(gts_labeled.get(img, [])):
            if i in used[img]:
                continue
            v = iou(box, gbox)
            if v > best:
                best, bi, gt_cls = v, i, glab
        if best >= thr and bi >= 0:
            used[img].add(bi)
            if pred_cls == gt_cls:
                same_cls += 1
            else:
                cross[(pred_cls, gt_cls)] += 1
    return same_cls, cross


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gt", required=True)
    ap.add_argument("--det", nargs="+", required=True)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--score-thr", type=float, default=0.3)
    ap.add_argument("--out", default="")
    ap.add_argument("--by-class", action="store_true",
                    help="并列报告类别无关定位 AP 与类别感知 mAP，以及每类 AP/P/R/F1 与跨类误命中")
    ap.add_argument("--ignore-label", action="append", default=[],
                    help="这些 GT 类别不参与评分（预测命中它们既不算 TP 也不算 FP），可多次指定")
    args = ap.parse_args()

    gt_rows = load_jsonl(args.gt)
    ignore = set(args.ignore_label)
    gts, ignores = {}, {}
    gts_labeled = {}
    gts_by_class = defaultdict(lambda: defaultdict(list))
    class_counts = Counter()
    for r in gt_rows:
        keep, ign, kept_labeled = [], [], []
        for b in r["boxes"]:
            lab = b.get("label", "")
            if lab in ignore:
                ign.append(b["xyxy"])
            else:
                keep.append(b["xyxy"])
                kept_labeled.append((b["xyxy"], lab))
                gts_by_class[lab][r["file"]].append(b["xyxy"])
                class_counts[lab] += 1
        gts[r["file"]] = keep
        ignores[r["file"]] = ign
        gts_labeled[r["file"]] = kept_labeled
    classes = sorted(class_counts.keys(), key=lambda c: (-class_counts[c], c))
    n_gt = sum(len(v) for v in gts.values())
    n_ig = sum(len(v) for v in ignores.values())
    cls_desc = ", ".join(f"{c}:{class_counts[c]}" for c in classes)
    print(f"GT: {len(gts)} 张, 计分框 {n_gt}（{cls_desc}）, 忽略框 {n_ig}（{sorted(ignore) or '无'}）")

    if args.by_class:
        lines = [
            f"# 检测对比（GT {len(gts)} 张 / {n_gt} 框，IoU>={args.iou}）",
            "",
            "## 总表（类别无关定位 vs 类别感知 mAP）",
            "",
            f"| 模型 | 类别无关最佳F1阈值 | 定位 P | 定位 R | 定位 F1 | 定位 AP@{args.iou} | 类别感知 mAP@{args.iou} | 类别宏平均 F1 | 跨类误命中 | 平均耗时 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    else:
        lines = [f"# 检测对比（GT {len(gts)} 张 / {n_gt} 框，IoU>={args.iou}）", "",
                 "| 模型 | 最佳F1阈值 | P | R | F1 | AP@{} | FP | 平均耗时 |".format(args.iou),
                 "|---|---|---|---|---|---|---|---|"]

    per_model_sections = []
    for p in args.det:
        rows = load_jsonl(p)
        model = rows[0].get("model", os.path.basename(p)) if rows else "?"
        dets = [(it["score"], r["file"], it["box"]) for r in rows for it in r.get("items", [])]
        dets_labeled = [
            (it["score"], r["file"], it["box"], normalize_label(it.get("label", ""), classes))
            for r in rows for it in r.get("items", [])
        ]
        lat = [r.get("latency_ms") for r in rows if r.get("latency_ms") is not None]
        mean_lat = round(sum(lat) / len(lat), 1) if lat else None
        bf = best_f1(dets, gts, args.iou, ignores) or {}
        ap_v, _, _ = ap_at_iou(dets, gts, args.iou, ignores)
        fixed = prf_at_thr(dets, gts, args.iou, args.score_thr, ignores)

        if args.by_class:
            bc = eval_by_class(dets_labeled, gts_by_class, classes, args.iou, args.score_thr, ignores)
            same_cls, cross = diagnose_cross_class(
                dets_labeled, gts_labeled, args.iou, bf.get("score_thr", 0.0)
            )
            cross_n = sum(cross.values())
            cross_str = ", ".join(f"{pc}→{gc}:{cnt}" for (pc, gc), cnt in cross.most_common()) or "无"
            line = (
                f"| {model} | {bf.get('score_thr')} | {bf.get('precision')} | {bf.get('recall')} | "
                f"{bf.get('f1')} | {ap_v} | **{bc['mAP']}** | {bc['macro_f1']} | "
                f"{cross_n} ({cross_str}) | {mean_lat} ms |"
            )
            lines.append(line)
            print(
                f"\n{model}: 定位AP@{args.iou}={ap_v} (最佳F1={bf.get('f1')} @thr={bf.get('score_thr')}, "
                f"TP={bf.get('tp')}: 同类={same_cls} / 跨类误命中={cross_n} [{cross_str}])"
            )
            print(
                f"  类别感知 mAP@{args.iou}={bc['mAP']} 宏平均F1={bc['macro_f1']} "
                f"固定阈值({args.score_thr}) Micro P={bc['fixed_micro']['precision']} "
                f"R={bc['fixed_micro']['recall']} F1={bc['fixed_micro']['f1']} | 平均{mean_lat}ms"
            )
            sec = [
                f"### {model} 按类别明细（IoU>={args.iou}，固定阈值={args.score_thr}）",
                "",
                f"| 类别 | GT | 预测框 | AP@{args.iou} | 最佳F1阈值 | 最佳F1 (P / R) | @{args.score_thr} TP/FP | @{args.score_thr} R / F1 |",
                "|---|---|---|---|---|---|---|---|",
            ]
            for c in classes:
                st = bc["per_class"][c]
                cb, cf = st["best"], st["fixed"]
                sec.append(
                    f"| {c} | {st['n_gt']} | {st['n_det']} | {st['ap']} | {cb['score_thr']} | "
                    f"{cb['f1']} ({cb['precision']} / {cb['recall']}) | "
                    f"{cf['tp']}/{cf['fp']} | {cf['recall']} / {cf['f1']} |"
                )
                print(
                    f"    - {c} (GT={st['n_gt']}, det={st['n_det']}): AP@{args.iou}={st['ap']} | "
                    f"最佳F1={cb['f1']} @thr={cb['score_thr']} (TP={cb['tp']}/{st['n_gt']}, FP={cb['fp']}) | "
                    f"@{args.score_thr}: TP={cf['tp']}/{st['n_gt']} FP={cf['fp']} R={cf['recall']} F1={cf['f1']}"
                )
            if cross_n:
                sec += ["", f"- 类别无关最佳阈值 `{bf.get('score_thr')}` 下的跨类误命中（共 {cross_n} / {bf.get('tp')} 个 TP）：{cross_str}"]
            per_model_sections.append("\n".join(sec))
        else:
            line = (f"| {model} | {bf.get('score_thr')} | {bf.get('precision')} | {bf.get('recall')} | "
                    f"{bf.get('f1')} | {ap_v} | {bf.get('fp')} | {mean_lat} ms |")
            lines.append(line)
            print(f"\n{model}: 最佳F1阈值={bf.get('score_thr')} P={bf.get('precision')} "
                  f"R={bf.get('recall')} F1={bf.get('f1')} AP@{args.iou}={ap_v} "
                  f"FP={bf.get('fp')} 平均{mean_lat}ms")
            print(f"  固定阈值 {args.score_thr}: P={fixed['precision']} R={fixed['recall']} F1={fixed['f1']}")

    if per_model_sections:
        lines += ["", "## 按类别明细", ""] + [s + "\n" for s in per_model_sections]

    out = args.out or os.path.join(HERE, "results", "gt_eval.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(lines).rstrip() + "\n")
    print("\nsaved", out)


if __name__ == "__main__":
    main()
