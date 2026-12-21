"""纯 CPU 巡检 12 宫格图鉴生成器（backend/contact_sheet.py）。

将一次巡检/找物/实拍目录中的关键帧先经纯 CPU dHash 去重，再按 4x3 网格拼装为高可读性
12 宫格图鉴（JPEG），逐格标注编号、文件名、亮度值与暗光红线（luma < 20）状态徽章。
"""
from __future__ import annotations

import io
import os
import time
from typing import Sequence

from PIL import Image, ImageDraw, ImageOps

from . import frame_dedup, ml


def _status_badge(luma: float) -> tuple[str, tuple[int, int, int]]:
    if luma < ml.LOW_LIGHT_LUMA_REDLINE:
        return f"DARK {luma:.0f} STOP", (220, 38, 38)
    if luma < 45.0:
        return f"DIM {luma:.0f}", (217, 119, 6)
    return f"OK {luma:.0f}", (5, 150, 105)


def build_12grid_contact_sheet(
    image_paths: Sequence[str],
    title: str = "EPCare Patrol 12-Grid Visual Digest",
    dedup: bool = True,
    max_hamming: int = 6,
    cols: int = 4,
    rows: int = 3,
    tile_w: int = 320,
    tile_h: int = 180,
) -> tuple[bytes, dict]:
    """生成 4x3（默认 12 宫格）巡检视觉摘要图，返回 (jpeg_bytes, meta)。"""
    slots = max(1, int(cols) * int(rows))
    valid_paths = [p for p in image_paths if os.path.isfile(p)]

    if dedup and valid_paths:
        dres = frame_dedup.deduplicate_image_paths(
            valid_paths, max_hamming=max_hamming, max_keep=slots
        )
        selected = dres["kept"]
        total_in = dres["total"]
        kept_before_sample = dres["kept_count"]
        dropped_dup = dres["dropped_count"]
        dedup_ratio = dres["dedup_ratio"]
    else:
        total_in = len(valid_paths)
        picked = valid_paths[:slots]
        selected = []
        for p in picked:
            try:
                _, luma = frame_dedup.compute_dhash64(p)
            except Exception:
                luma = 0.0
            selected.append({"path": p, "file": os.path.basename(p), "luma": luma})
        kept_before_sample = len(valid_paths)
        dropped_dup = 0
        dedup_ratio = 0.0

    pad = 12
    header_h = 54
    canvas_w = cols * tile_w + (cols + 1) * pad
    canvas_h = header_h + rows * tile_h + (rows + 1) * pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), (11, 18, 32))
    draw = ImageDraw.Draw(canvas)

    # 顶栏背景
    draw.rectangle([0, 0, canvas_w, header_h], fill=(17, 27, 48))
    draw.line([0, header_h - 1, canvas_w, header_h - 1], fill=(44, 66, 108), width=2)

    dark_count = 0
    lumas = []
    tiles_meta = []

    for idx in range(slots):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (tile_w + pad)
        y0 = header_h + pad + r * (tile_h + pad)
        x1 = x0 + tile_w
        y1 = y0 + tile_h

        if idx >= len(selected):
            draw.rectangle([x0, y0, x1, y1], fill=(16, 25, 44), outline=(38, 56, 90), width=1)
            draw.text((x0 + 14, y0 + tile_h // 2 - 6), f"#{idx + 1:02d}  (Empty slot)", fill=(100, 116, 139))
            continue

        item = selected[idx]
        p = item["path"]
        fn = item["file"]
        try:
            raw = open(p, "rb").read()
            illum = ml.assess_frame_illumination(raw)
            luma = float(illum["mean_luma"])
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            thumb = ImageOps.fit(im, (tile_w, tile_h), method=Image.Resampling.BILINEAR)
            canvas.paste(thumb, (x0, y0))
        except Exception:
            luma = float(item.get("luma", 0.0))
            draw.rectangle([x0, y0, x1, y1], fill=(30, 41, 59))

        lumas.append(luma)
        if luma < ml.LOW_LIGHT_LUMA_REDLINE:
            dark_count += 1

        # 边框
        badge_txt, badge_col = _status_badge(luma)
        draw.rectangle([x0, y0, x1, y1], outline=badge_col if luma < ml.LOW_LIGHT_LUMA_REDLINE else (54, 82, 130), width=2)

        # 左上角序号牌
        draw.rectangle([x0 + 4, y0 + 4, x0 + 40, y0 + 22], fill=(11, 18, 32))
        draw.text((x0 + 10, y0 + 8), f"#{idx + 1:02d}", fill=(226, 232, 240))

        # 右上角照度状态牌
        bw = max(72, len(badge_txt) * 7 + 12)
        draw.rectangle([x1 - bw - 4, y0 + 4, x1 - 4, y0 + 22], fill=badge_col)
        draw.text((x1 - bw + 2, y0 + 8), badge_txt, fill=(255, 255, 255))

        # 底部文件名与时间条
        try:
            mtime_str = time.strftime("%H:%M:%S", time.localtime(os.path.getmtime(p)))
        except OSError:
            mtime_str = ""
        cap = f"{fn[:26]}  {mtime_str}".strip()
        draw.rectangle([x0, y1 - 22, x1, y1], fill=(9, 15, 28))
        draw.text((x0 + 6, y1 - 17), cap, fill=(203, 213, 225))
        tiles_meta.append({"slot": idx + 1, "file": fn, "luma": round(luma, 1), "badge": badge_txt})

    # 顶栏文字（汇总去重压缩与暗光统计）
    draw.text((pad, 10), title[:80], fill=(235, 241, 252))
    sub = (
        f"Frames: {total_in} -> Deduped: {kept_before_sample} "
        f"(Dropped {dropped_dup}, {dedup_ratio * 100:.1f}% saved)  |  "
        f"Displayed: {len(selected)}/{slots}  |  Dark(<20): {dark_count}"
    )
    draw.text((pad, 31), sub, fill=(142, 164, 200))

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    meta = {
        "title": title,
        "total_input": total_in,
        "kept_after_dedup": kept_before_sample,
        "dropped_duplicates": dropped_dup,
        "dedup_ratio": dedup_ratio,
        "displayed": len(selected),
        "slots": slots,
        "dark_frames": dark_count,
        "mean_luma_range": [round(min(lumas), 1), round(max(lumas), 1)] if lumas else None,
        "tiles": tiles_meta,
    }
    return buf.getvalue(), meta
