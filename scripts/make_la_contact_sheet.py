#!/usr/bin/env python3
"""把 LocateAnything 9 张测试图拼成带中文标题的 3×3 对比图（报告用）。

用法:
  ai312/bin/python scripts/make_la_contact_sheet.py \
    --dir submission/2026-11-17/evidence/la_calib9
输出:
  <dir>/contact_sheet_cn.jpg
"""
import argparse
import json
import os

from PIL import Image, ImageDraw, ImageFont

FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
COLS, TILE_W, TILE_H, CAP_H, PAD = 3, 480, 270, 34, 8


def font(size):
    for p in (FONT, "/System/Library/Fonts/STHeiti Medium.ttc",
              "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"):
        try:
            return ImageFont.truetype(p, size, index=0)
        except Exception:
            continue
    return ImageFont.load_default()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="submission/2026-11-17/evidence/la_calib9")
    args = ap.parse_args()
    data = json.load(open(os.path.join(args.dir, "summary.json")))
    rows = data["results"]
    n = len(rows)
    rows_n = (n + COLS - 1) // COLS
    W = COLS * TILE_W + (COLS + 1) * PAD
    H = rows_n * (TILE_H + CAP_H) + (rows_n + 1) * PAD + 40
    canvas = Image.new("RGB", (W, H), (250, 250, 252))
    d = ImageDraw.Draw(canvas)
    f_title, f_cap = font(20), font(15)

    d.text((PAD, 10), f"NVIDIA LocateAnything-3B · 9 张标定图测试（红框=模型输出，绿点=人工标的接触点）",
           font=f_title, fill=(20, 20, 20))

    for i, r in enumerate(rows):
        col, row = i % COLS, i // COLS
        x = PAD + col * (TILE_W + PAD)
        y = 40 + PAD + row * (TILE_H + CAP_H + PAD)
        name = f"{r['index']:02d}_{r['object']}.jpg"
        img_path = os.path.join(args.dir, name)
        if os.path.exists(img_path):
            im = Image.open(img_path).convert("RGB").resize((TILE_W, TILE_H), Image.LANCZOS)
            canvas.paste(im, (x, y))
        hit = "命中" if r.get("box_contains_point") else ("容差内" if r.get("box_near_point_12px") else "未命中")
        cap = (f"{r['index']}. {r['object']} · {r['query']} · 框 {len(r.get('boxes', []))} · "
               f"接触点 {hit} · {r['infer_sec']}s")
        d.rectangle([x, y + TILE_H, x + TILE_W, y + TILE_H + CAP_H], fill=(235, 238, 242))
        d.text((x + 8, y + TILE_H + 8), cap, font=f_cap, fill=(30, 30, 30))

    out = os.path.join(args.dir, "contact_sheet_cn.jpg")
    canvas.save(out, quality=90)
    print("saved", out, canvas.size)


if __name__ == "__main__":
    main()
