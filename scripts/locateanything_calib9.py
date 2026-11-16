#!/usr/bin/env python3
"""用 9 张 EP 测距标定图批量测试 LocateAnything-3B（F2 对照臂）。

输入: data/ep_ranging/measurements.csv（9 张正式图 + 物体 + 地面接触点）
输出: results/locateanything_calib9/
  - <序号>_<物体>.jpg   画框图（红框）+ 标定接触点（绿点）
  - <序号>_<物体>.json  原始输出、框、是否覆盖接触点、延迟、显存
  - summary.json/.md    汇总表

说明:
  - 模型只加载一次，逐图生成；图片最长边缩到 --max-side（默认 512，12GB 稳妥）。
  - 框输出按 0–1000 归一化，再换算到缩放后的像素坐标。
  - 没有 GT 框，这里用「框是否覆盖地面接触点」做弱校验，只作定性测试，不作精度结论。
  - 中文 query 不作为正式结果，物体名先映射成英文。

用法:
  .venv-la\\Scripts\\python.exe scripts/locateanything_calib9.py \
    --model models/LocateAnything-3B --data data/ep_ranging --max-side 512
"""
import argparse
import csv
import json
import os
import re
import time

BOX_RE = re.compile(r"<box><(\d+)><(\d+)><(\d+)><(\d+)></box>")

QUERY_MAP = {
    "水瓶": "water bottle",
    "盒子": "brown box",
    "收纳包": "black bag",
}


def parse_boxes(text, w, h):
    boxes = []
    for x1, y1, x2, y2 in BOX_RE.findall(text):
        x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
        boxes.append({
            "norm": [x1, y1, x2, y2],
            "box_px": [round(x1 / 1000 * w, 1), round(y1 / 1000 * h, 1),
                       round(x2 / 1000 * w, 1), round(y2 / 1000 * h, 1)],
        })
    return boxes


def valid_box(b):
    x1, y1, x2, y2 = b["norm"]
    return x2 > x1 + 5 and y2 > y1 + 5


def iou_norm(a, b):
    ax1, ay1, ax2, ay2 = a["norm"]
    bx1, by1, bx2, by2 = b["norm"]
    x1, y1 = max(ax1, bx1), max(ay1, by1)
    x2, y2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    ua = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / ua if ua > 0 else 0.0


def dedupe_boxes(boxes, iou_thr=0.5):
    """过滤无效框，并按 IoU 做 NMS（保留面积大的框）。"""
    keep = []
    for b in sorted((b for b in boxes if valid_box(b)),
                    key=lambda x: -((x["norm"][2] - x["norm"][0]) * (x["norm"][3] - x["norm"][1]))):
        if all(iou_norm(b, o) < iou_thr for o in keep):
            keep.append(b)
    return keep


def contains(box, x, y, margin=0.0):
    x1, y1, x2, y2 = box
    return (x1 - margin) <= x <= (x2 + margin) and (y1 - margin) <= y <= (y2 + margin)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models/LocateAnything-3B")
    ap.add_argument("--data", default=os.path.join("data", "ep_ranging"))
    ap.add_argument("--csv", default=os.path.join("data", "ep_ranging", "measurements.csv"))
    ap.add_argument("--max-side", type=int, default=512)
    ap.add_argument("--max-new-tokens", type=int, default=96)
    ap.add_argument("--out", default=os.path.join("results", "locateanything_calib9"))
    args = ap.parse_args()

    import torch
    if not torch.cuda.is_available():
        raise SystemExit("未检测到 CUDA：确认装的是 cu128 torch，且 nvidia-smi 正常。")
    print("torch", torch.__version__, "| GPU", torch.cuda.get_device_name(0),
          "| capability", torch.cuda.get_device_capability(0))

    from PIL import Image, ImageDraw
    from transformers import AutoModel, AutoProcessor, AutoTokenizer

    os.makedirs(args.out, exist_ok=True)
    rows = list(csv.DictReader(open(args.csv, encoding="utf-8")))
    if not rows:
        raise SystemExit(f"CSV 为空: {args.csv}")

    print(f"加载模型 {args.model} ...")
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    proc = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    kwargs = dict(trust_remote_code=True, torch_dtype=torch.bfloat16, device_map="cuda")
    try:
        model = AutoModel.from_pretrained(args.model, attn_implementation="sdpa", **kwargs).eval()
    except TypeError:
        model = AutoModel.from_pretrained(args.model, **kwargs).eval()
    load_sec = time.time() - t0
    print(f"模型加载完成 {load_sec:.1f}s")

    results = []
    for i, r in enumerate(rows, 1):
        name = os.path.splitext(r["file"])[0]
        obj_cn = r.get("object", "")
        query = QUERY_MAP.get(obj_cn, obj_cn or "object")
        img_path = os.path.join(args.data, "images", r["file"])
        img = Image.open(img_path).convert("RGB")
        orig_w, orig_h = img.size
        if max(img.size) > args.max_side:
            img.thumbnail((args.max_side, args.max_side), Image.LANCZOS)
        w, h = img.size
        sx, sy = w / orig_w, h / orig_h
        u, v = float(r["u_px"]) * sx, float(r["v_px"]) * sy

        prompt_text = f"Locate all the instances that matches the following description: {query}."
        messages = [{"role": "user", "content": [
            {"type": "image", "image": img},
            {"type": "text", "text": prompt_text},
        ]}]
        prompt = proc.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = proc(images=[img], text=prompt, return_tensors="pt")
        gen_inputs = {}
        for k, val in inputs.items():
            if torch.is_tensor(val):
                gen_inputs[k] = val.to("cuda")
            elif k == "image_grid_hws":
                gen_inputs[k] = torch.tensor(val).to("cuda")

        torch.cuda.reset_peak_memory_stats()
        t1 = time.time()
        with torch.inference_mode():
            out = model.generate(**gen_inputs, tokenizer=tok, use_cache=True,
                                 max_new_tokens=args.max_new_tokens,
                                 generation_mode="hybrid",
                                 repetition_penalty=1.1, do_sample=False)
        # LocateAnything 的 generate 直接返回已解码字符串；兼容普通 tensor 返回
        if isinstance(out, str):
            text = out
        elif torch.is_tensor(out):
            text = tok.batch_decode(out, skip_special_tokens=True)[0]
        elif isinstance(out, (list, tuple)) and out and isinstance(out[0], str):
            text = out[0]
        else:
            text = str(out)
        infer_sec = time.time() - t1
        boxes = dedupe_boxes(parse_boxes(text, w, h))
        hits = [b["box_px"] for b in boxes if contains(b["box_px"], u, v)]
        near = [b["box_px"] for b in boxes if contains(b["box_px"], u, v, margin=12)]

        draw = ImageDraw.Draw(img)
        for b in boxes:
            draw.rectangle(b["box_px"], outline="red", width=3)
        draw.ellipse([u - 4, v - 4, u + 4, v + 4], outline="lime", width=2)
        out_base = os.path.join(args.out, f"{i:02d}_{obj_cn or 'obj'}")
        img.save(out_base + ".jpg", quality=92)

        meta = {
            "index": i, "file": r["file"], "object": obj_cn, "query": query,
            "image_size_original": [orig_w, orig_h], "image_size_input": [w, h],
            "contact_point_px": [round(u, 1), round(v, 1)],
            "gt_distance_m": float(r["distance_m"]),
            "raw_output": text, "boxes": boxes,
            "box_contains_point": bool(hits),
            "box_near_point_12px": bool(near),
            "infer_sec": round(infer_sec, 2),
            "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        }
        json.dump(meta, open(out_base + ".json", "w"), ensure_ascii=False, indent=2)
        results.append(meta)
        print(f"[{i}/{len(rows)}] {r['file']} {obj_cn} -> {query}: "
              f"{len(boxes)} 框, 接触点命中={bool(hits)}, {infer_sec:.2f}s")

    summary = {
        "model": args.model,
        "gpu": torch.cuda.get_device_name(0),
        "max_side": args.max_side,
        "load_sec": round(load_sec, 1),
        "n_images": len(results),
        "n_with_boxes": sum(1 for r in results if r["boxes"]),
        "n_point_hit": sum(1 for r in results if r["box_contains_point"]),
        "n_point_near": sum(1 for r in results if r["box_near_point_12px"]),
        "mean_infer_sec": round(sum(r["infer_sec"] for r in results) / len(results), 2),
        "peak_vram_gb": max(r["peak_vram_gb"] for r in results),
        "results": results,
    }
    json.dump(summary, open(os.path.join(args.out, "summary.json"), "w"),
              ensure_ascii=False, indent=2)

    md = [f"# LocateAnything-3B · 9 张测距标定图测试（{time.strftime('%Y-%m-%d')}）", "",
          f"- GPU: {summary['gpu']}｜max-side {args.max_side}｜BF16",
          f"- 模型加载 {summary['load_sec']}s；平均单图 {summary['mean_infer_sec']}s；显存峰值 {summary['peak_vram_gb']} GB",
          f"- 出框 {summary['n_with_boxes']}/{summary['n_images']}；框覆盖接触点 {summary['n_point_hit']}/{summary['n_images']}（12px 容差 {summary['n_point_near']}/{summary['n_images']}）", "",
          "| # | 图片 | 物体 | query | 框数 | 覆盖接触点 | 延迟(s) | 显存(GB) |",
          "|---|---|---|---|---|---|---|---|"]
    for r in results:
        md.append(f"| {r['index']} | {r['file']} | {r['object']} | {r['query']} | "
                  f"{len(r['boxes'])} | {'✅' if r['box_contains_point'] else '—'} | "
                  f"{r['infer_sec']} | {r['peak_vram_gb']} |")
    md += ["", "> 本测试只验证「能加载、能出框、框大致对得上物体」，没有 GT 框，不作精度结论。"]
    open(os.path.join(args.out, "summary.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print(f"\n汇总: {os.path.join(args.out, 'summary.json')} / summary.md")


if __name__ == "__main__":
    main()
