#!/usr/bin/env python3
"""对一个目录的图片跑单一检测模型，输出统一 JSONL（供 eval_det_gt.py 用）。

模型:
  gdino : Grounding DINO tiny（backend/ml.py，Mac MPS 或 5070 CUDA 都能跑）
  la    : NVIDIA LocateAnything-3B（必须在装了 transformers 4.57.1 的 .venv-la 里跑）

用法:
  ai312/bin/python scripts/det_run.py --model gdino --images data/patrol_frames_30 \
      --out results/det_gdino.jsonl --labels "水瓶,盒子,收纳包,拖鞋,电线"
  .venv-la/bin/python scripts/det_run.py --model la --model-path models/LocateAnything-3B \
      --images data/patrol_frames_30 --out results/det_la.jsonl --labels "water bottle,box,bag"

输出每行: {"file", "model", "latency_ms", "items":[{"label","score","box"}]}
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

ZH2EN = {
    "水瓶": "water bottle", "盒子": "box", "收纳包": "storage bag", "拖鞋": "slippers",
    "电线": "cable", "其他": "object", "纸箱": "cardboard box", "椅子": "chair",
    "水杯": "cup", "药盒": "pill box", "眼镜": "glasses", "遥控器": "remote control",
}

# 多类别同句竞争用的 Grounding DINO 友好同义短语（每个目标类对应若干自然英文表达）
ZH2EN_MULTI = {
    "水瓶": ["water bottle", "beverage carton"],
    "收纳包": ["pouch", "zipper case", "backpack"],
    "纸箱": ["cardboard box"],
    "盒子": ["box"],
    "拖鞋": ["slippers"],
    "电线": ["cable"],
    "其他": ["object"],
    "椅子": ["chair"],
    "水杯": ["cup"],
    "药盒": ["pill box"],
    "眼镜": ["glasses"],
    "遥控器": ["remote control"],
}


def to_en(labels):
    out = []
    for x in labels:
        out.append(ZH2EN.get(x, x))
    return out


def box_iou(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    ua = (max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
          + max(0.0, bx2 - bx1) * max(0.0, by2 - by1) - inter)
    return inter / ua if ua > 0 else 0.0


def cross_class_nms(items, iou_thr=0.5):
    """跨类 NMS：按 score 降序保留，IoU >= iou_thr 的低分重叠框一律抑制。"""
    if iou_thr is None or iou_thr <= 0:
        return items
    kept = []
    for it in sorted(items, key=lambda x: -x["score"]):
        if any(box_iou(it["box"], k["box"]) >= iou_thr for k in kept):
            continue
        kept.append(it)
    return kept


def build_joint_prompt(labels, prompt_map=None):
    """构造多类别同句竞争 Prompt，并返回 (prompt_str, phrase_to_canon)。"""
    pmap = prompt_map or ZH2EN_MULTI
    phrases = []
    phrase_to_canon = {}
    for lab in labels:
        canon = ZH2EN.get(lab, lab)
        cands = pmap.get(lab) or pmap.get(canon) or [canon]
        for p in cands:
            pl = p.strip().lower()
            if pl and pl not in phrase_to_canon:
                phrases.append(pl)
                phrase_to_canon[pl] = canon
    prompt = " . ".join(phrases) + " ."
    return prompt, phrase_to_canon


def resolve_joint_label(raw_label, phrase_to_canon):
    """把 Grounding DINO 返回的短语映射回标准类别名（处理拼接短语，如 'pouch small bag'）。"""
    low = str(raw_label or "").strip().lower()
    if not low:
        return None
    if low in phrase_to_canon:
        return phrase_to_canon[low]
    # 按短语长度降序子串匹配，避免短词误抢长词
    for p in sorted(phrase_to_canon, key=len, reverse=True):
        if p in low:
            return phrase_to_canon[p]
    return None


def run_gdino(files, images, labels, box_thr, text_thr, mode="joint", nms_iou=0.5,
              prompt_map=None, model_name=None):
    """运行 Grounding DINO。

    mode='joint' : 多类别同句竞争（一次前向传播）+ 短语归并 + 跨类 NMS（推荐）
    mode='single': 逐类别单独提问（旧基线口径，可选叠加跨类 NMS）
    """
    from backend import ml
    en_labels = to_en(labels)
    prompt, phrase_to_canon = build_joint_prompt(labels, prompt_map)
    tag = model_name or ("gdino_joint" if mode == "joint" else "gdino")
    if mode == "joint":
        print(f"  [joint prompt] {prompt} (nms_iou={nms_iou})", flush=True)
    rows = []
    for fn in files:
        raw = open(os.path.join(images, fn), "rb").read()
        items, t_total = [], 0.0
        if mode == "joint":
            t0 = time.perf_counter()
            hits = ml.detect(raw, prompt, box_threshold=box_thr, text_threshold=text_thr,
                             with_depth=False)
            t_total = time.perf_counter() - t0
            for it in hits:
                canon = resolve_joint_label(it["label"], phrase_to_canon)
                if canon:
                    items.append({"label": canon, "raw_label": it["label"],
                                  "score": it["score"], "box": it["box"]})
        else:
            for lab in en_labels:
                t0 = time.perf_counter()
                hits = ml.detect(raw, f"{lab} .", box_threshold=box_thr, text_threshold=text_thr,
                                 with_depth=False)
                t_total += time.perf_counter() - t0
                for it in hits:
                    items.append({"label": lab, "score": it["score"], "box": it["box"]})
        items = cross_class_nms(items, nms_iou)
        dt = round(t_total * 1000, 1)
        row = {"file": fn, "model": tag, "mode": mode, "nms_iou": nms_iou,
               "latency_ms": dt, "items": items}
        if mode == "joint":
            row["prompt"] = prompt
        rows.append(row)
        print(f"  {fn}: {len(items)} 框, {dt}ms", flush=True)
    return rows


def run_la(files, images, labels, model_path, max_side, max_new_tokens):
    import re
    import torch
    from PIL import Image
    from transformers import AutoModel, AutoProcessor, AutoTokenizer

    BOX_RE = re.compile(r"<box><(\d+)><(\d+)><(\d+)><(\d+)></box>")
    tok = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    proc = AutoProcessor.from_pretrained(model_path, trust_remote_code=True)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModel.from_pretrained(model_path, trust_remote_code=True,
                                      torch_dtype=torch.bfloat16 if dev == "cuda" else torch.float32,
                                      device_map=dev).eval()

    rows = []
    for fn in files:
        img = Image.open(os.path.join(images, fn)).convert("RGB")
        orig_w, orig_h = img.size
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.LANCZOS)
        w, h = img.size
        # 每个类别单独问一次，便于对齐 GT 类别
        items, t_total = [], 0.0
        for lab in labels:
            prompt_text = f"Locate all the instances that matches the following description: {lab}."
            msgs = [{"role": "user", "content": [{"type": "image", "image": img},
                                                 {"type": "text", "text": prompt_text}]}]
            txt = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            inp = proc(images=[img], text=txt, return_tensors="pt")
            gi = {}
            for k, v in inp.items():
                if torch.is_tensor(v):
                    gi[k] = v.to(dev)
                elif k == "image_grid_hws":
                    gi[k] = torch.tensor(v).to(dev)
            t0 = time.perf_counter()
            with torch.inference_mode():
                out = model.generate(**gi, tokenizer=tok, use_cache=True,
                                     max_new_tokens=max_new_tokens, generation_mode="hybrid")
            t_total += time.perf_counter() - t0
            text = out[0] if isinstance(out, (list, tuple)) else out
            text = text if isinstance(text, str) else tok.batch_decode(text, skip_special_tokens=True)[0]
            seen = set()
            for x1, y1, x2, y2 in BOX_RE.findall(text):
                # 模型输出 0–1000 归一化坐标，换算回原图尺寸（GT 在原图坐标系）
                box = [round(int(x1) / 1000 * orig_w, 1), round(int(y1) / 1000 * orig_h, 1),
                       round(int(x2) / 1000 * orig_w, 1), round(int(y2) / 1000 * orig_h, 1)]
                key = tuple(round(v / 5) for v in box)
                if key in seen:
                    continue
                seen.add(key)
                items.append({"label": lab, "score": 1.0, "box": box})
        dt = round(t_total * 1000, 1)
        rows.append({"file": fn, "model": "la", "latency_ms": dt, "items": items})
        print(f"  {fn}: {len(items)} 框, {dt}ms", flush=True)
    return rows


def run_dart(files, images, labels, box_thr, nms_iou=0.5, prompt_map=None,
             input_size=640, checkpoint=None, model_name=None):
    """运行 DART（mkturkcan/DART · 免训练 SAM3 多类实时检测），输出与 eval_det_gt.py 完全同构 JSONL。"""
    from backend import dart_detector as dd

    prompt, phrase_to_canon = build_joint_prompt(labels, prompt_map)
    tag = model_name or f"dart_{dd.round_to_patch14(input_size)}"
    print(f"  [dart prompt] {prompt} (input_size={dd.round_to_patch14(input_size)}, nms_iou={nms_iou})", flush=True)
    det = dd.DartDetector(checkpoint_path=checkpoint, input_size=input_size).load()
    rows = []
    try:
        # 1 帧预热（不计入均值统计，避免把 CUDA graph / kernel 编译算进单帧延迟）
        if files:
            det.detect(open(os.path.join(images, files[0]), "rb").read(),
                       prompt, box_threshold=box_thr, with_depth=False,
                       nms_iou=nms_iou, return_mask_contact=True)
        for fn in files:
            raw = open(os.path.join(images, fn), "rb").read()
            t0 = time.perf_counter()
            hits = det.detect(raw, prompt, box_threshold=box_thr, with_depth=False,
                              nms_iou=nms_iou, return_mask_contact=True)
            dt = round((time.perf_counter() - t0) * 1000, 1)
            items = []
            for it in hits:
                canon = resolve_joint_label(it["label"], phrase_to_canon)
                if canon:
                    items.append({
                        "label": canon,
                        "raw_label": it["label"],
                        "score": it["score"],
                        "box": it["box"],
                        "mask_bottom_xy": it.get("mask_bottom_xy"),
                        "mask_area_px": it.get("mask_area_px", 0),
                    })
            items = cross_class_nms(items, nms_iou)
            vram = dd.cuda_vram_stats()
            rows.append({
                "file": fn, "model": tag, "mode": "dart", "input_size": det.input_size,
                "nms_iou": nms_iou, "latency_ms": dt, "vram_peak_gb": vram.get("peak_gb"),
                "prompt": prompt, "items": items,
            })
            print(f"  {fn}: {len(items)} 框, {dt}ms, peak_vram={vram.get('peak_gb')}GB", flush=True)
    finally:
        det.unload()
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["gdino", "la", "dart"], required=True)
    ap.add_argument("--images", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--labels", required=True, help="逗号分隔，可中文")
    ap.add_argument("--mode", choices=["joint", "single"], default="joint",
                    help="GDINO 推理模式：joint=多类别同句竞争（默认），single=逐类别循环")
    ap.add_argument("--nms-iou", type=float, default=0.5,
                    help="跨类 NMS IoU 阈值（<=0 关闭）")
    ap.add_argument("--prompt-map-json", default="",
                    help="可选 JSON 字符串，覆盖每类多短语映射，如 '{\"收纳包\":[\"pouch\",\"backpack\"]}'")
    ap.add_argument("--model-name", default="", help="输出 JSONL 的 model 字段名（默认自动）")
    ap.add_argument("--model-path", default="models/LocateAnything-3B")
    ap.add_argument("--dart-checkpoint", default=None, help="DART SAM3 权重路径（默认 models/sam3/sam3.pt）")
    ap.add_argument("--input-size", type=int, default=640, help="DART 输入分辨率（自动对齐 14 倍数，如 640/800）")
    ap.add_argument("--max-side", type=int, default=512)
    ap.add_argument("--max-new-tokens", type=int, default=96)
    ap.add_argument("--box-thr", type=float, default=0.16)
    ap.add_argument("--text-thr", type=float, default=0.15)
    args = ap.parse_args()

    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    files = sorted(f for f in os.listdir(args.images)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if not files:
        sys.exit("目录里没有图片")
    prompt_map = None
    if args.prompt_map_json:
        prompt_map = {**ZH2EN_MULTI, **json.loads(args.prompt_map_json)}
    print(f"{args.model}: {len(files)} 张, labels={labels}, mode={args.mode}, nms_iou={args.nms_iou}")

    if args.model == "gdino":
        rows = run_gdino(files, args.images, labels, args.box_thr, args.text_thr,
                         mode=args.mode, nms_iou=args.nms_iou,
                         prompt_map=prompt_map, model_name=args.model_name or None)
    elif args.model == "dart":
        rows = run_dart(files, args.images, labels, args.box_thr,
                        nms_iou=args.nms_iou, prompt_map=prompt_map,
                        input_size=args.input_size, checkpoint=args.dart_checkpoint,
                        model_name=args.model_name or None)
    else:
        rows = run_la(files, args.images, to_en(labels), args.model_path,
                      args.max_side, args.max_new_tokens)

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("saved", args.out)


if __name__ == "__main__":
    main()
