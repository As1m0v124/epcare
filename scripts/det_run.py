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


def to_en(labels):
    out = []
    for x in labels:
        out.append(ZH2EN.get(x, x))
    return out


def run_gdino(files, images, labels, box_thr, text_thr):
    """逐类别提问（与 LocateAnything 口径一致），避免多短语被拼接成怪标签。"""
    from backend import ml
    en_labels = to_en(labels)
    rows = []
    for fn in files:
        raw = open(os.path.join(images, fn), "rb").read()
        items, t_total = [], 0.0
        for lab in en_labels:
            t0 = time.perf_counter()
            hits = ml.detect(raw, f"{lab} .", box_threshold=box_thr, text_threshold=text_thr)
            t_total += time.perf_counter() - t0
            for it in hits:
                items.append({"label": lab, "score": it["score"], "box": it["box"]})
        dt = round(t_total * 1000, 1)
        rows.append({"file": fn, "model": "gdino", "latency_ms": dt, "items": items})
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["gdino", "la"], required=True)
    ap.add_argument("--images", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--labels", required=True, help="逗号分隔，可中文")
    ap.add_argument("--model-path", default="models/LocateAnything-3B")
    ap.add_argument("--max-side", type=int, default=512)
    ap.add_argument("--max-new-tokens", type=int, default=96)
    ap.add_argument("--box-thr", type=float, default=0.3)
    ap.add_argument("--text-thr", type=float, default=0.25)
    args = ap.parse_args()

    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    files = sorted(f for f in os.listdir(args.images)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if not files:
        sys.exit("目录里没有图片")
    print(f"{args.model}: {len(files)} 张, labels={labels}")

    if args.model == "gdino":
        rows = run_gdino(files, args.images, labels, args.box_thr, args.text_thr)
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
