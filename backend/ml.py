"""模型封装：深度估计（F1）、开放词汇检测（F2）、收纳规则归纳（F3，可选 LLM）。

全部懒加载 + 单例；模型权重来自本机 HF 缓存（离线）。
"""
import io
import os
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HF_HOME", os.path.join(ROOT, "cache", "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import numpy as np
import torch
from PIL import Image
from transformers import (
    AutoImageProcessor, AutoModelForDepthEstimation,
    AutoProcessor, AutoModelForZeroShotObjectDetection,
)

# 优先用本机 models/ 目录（跨主机离线迁移），没有则回退到 HF model id
_DEPTH_LOCAL = os.path.join(ROOT, "models", "Depth-Anything-V2-Small")
_GDINO_LOCAL = os.path.join(ROOT, "models", "grounding-dino-tiny")
DEPTH_ID = _DEPTH_LOCAL if os.path.isdir(_DEPTH_LOCAL) else "depth-anything/Depth-Anything-V2-Small-hf"
GDINO_ID = _GDINO_LOCAL if os.path.isdir(_GDINO_LOCAL) else "IDEA-Research/grounding-dino-tiny"
QWEN_DIR = os.path.join(ROOT, "models", "qwen2.5-3b")

if torch.cuda.is_available():
    DEVICE = "cuda"
elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
    DEVICE = "mps"
else:
    DEVICE = "cpu"
GPU_LOCK = threading.Lock()  # 单设备推理串行化（MPS 非线程安全）
_lock = threading.Lock()
_cache = {}

# 距离估计：改用真机标定（data/ep_ranging/calibration_lock.json，方法 B/C 融合）
from . import ranging_calib as rcal  # noqa: E402

F_PX_640 = 212.0   # 仅作旧公式参考；在线测距已走 rcal
CAM_H = 0.25


def _depth_model():
    with _lock:
        if "depth" not in _cache:
            proc = AutoImageProcessor.from_pretrained(DEPTH_ID)
            model = AutoModelForDepthEstimation.from_pretrained(DEPTH_ID).to(DEVICE).eval()
            _cache["depth"] = (proc, model)
        return _cache["depth"]


def _gdino_model():
    with _lock:
        if "gdino" not in _cache:
            proc = AutoProcessor.from_pretrained(GDINO_ID)
            model = AutoModelForZeroShotObjectDetection.from_pretrained(GDINO_ID).to(DEVICE).eval()
            _cache["gdino"] = (proc, model)
        return _cache["gdino"]


def _pil(jpeg_bytes):
    return Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")


def depth_map(jpeg_bytes, colorize=True):
    """返回 (vis_png_bytes, depth_np)。vis 用 INFERNO 配色（亮=近）。"""
    proc, model = _depth_model()
    img = _pil(jpeg_bytes)
    w, h = img.size
    with GPU_LOCK:
        inp = proc(images=img, return_tensors="pt").to(DEVICE)
        with torch.no_grad():
            out = model(**inp)
    d = torch.nn.functional.interpolate(
        out.predicted_depth[:, None].float(), (h, w), mode="bilinear", align_corners=True
    )[0, 0].cpu().numpy()
    if not colorize:
        return None, d
    import cv2
    norm = (d - d.min()) / (d.max() - d.min() + 1e-6)
    vis = cv2.applyColorMap((norm * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    ok, buf = cv2.imencode(".png", vis)
    return (buf.tobytes() if ok else None), d


def rough_distance_m(row_px, img_h=None, disp=None):
    """标定后的距离估计：B 地平面 Z=a/(v-y_h)，可选与 C 逆深度融合。"""
    z_b = rcal.row_to_distance(row_px)
    z_c = rcal.depth_to_distance(disp) if disp is not None else None
    z = rcal.fuse(z_b, z_c)
    return round(z, 2) if z else None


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


ZONE_PRIORITY = {"grasp_ready": 0, "ground_target": 1, "alert_large": 2, "background": 3}
NON_GRASP_HINTS = ("chair", "table", "desk", "sofa", "shelf", "cable", "wire", "trash", "bin", "wall")


def classify_and_filter_detections(items, img_w=640, img_h=360, lock=None,
                                   max_dist_m=2.2, grasp_max_m=0.75,
                                   horizon_margin_px=15.0, max_grasp_width_cm=16.0,
                                   filter_bg=True):
    """结合地平线 y_h、F1 融合深度 dist_m 与物理宽度，将检测框分为前景可抓/地面目标/大件告警/背景。

    返回 (kept, filtered_bg)，并按「可抓优先 → 距离最近 → 居中度 → 置信度」排序。
    """
    lk = lock or rcal.load_lock()
    y_h = float((lk.get("method_b") or {}).get("y_h", 76.0))
    f_px = 212.0 * (float(img_w) / 640.0)
    kept, filtered = [], []

    for raw in items:
        it = dict(raw)
        x1, y1, x2, y2 = [float(v) for v in it["box"]]
        bw = max(1.0, x2 - x1)
        bh = max(1.0, y2 - y1)
        cx = (x1 + x2) / 2.0
        by = y2
        dist = it.get("dist_m")
        center_offset = round(abs(cx - img_w / 2.0) / max(float(img_w), 1.0), 3)
        area_ratio = (bw * bh) / max(float(img_w * img_h), 1.0)
        est_w_cm = round((bw * float(dist) / max(f_px, 1.0)) * 100.0, 1) if dist is not None else None
        low_label = str(it.get("label", "")).lower()

        # 0) 车身/机械爪自遮挡区（画面底边居中窄带，防把自身黑爪误识为 shoe/object）
        if y1 >= float(img_h) * 0.78 and by >= float(img_h) * 0.95 and center_offset <= 0.30:
            zone, graspable, reason = "background", False, "车身/机械爪自遮挡区"
        # 1) 地平线 / 距离 / 超大背景门控
        elif by <= y_h + float(horizon_margin_px):
            zone, graspable, reason = "background", False, "地平线以上/非地面"
        elif dist is not None and float(dist) > float(max_dist_m):
            zone, graspable, reason = "background", False, f"超出巡检距离(>{max_dist_m}m)"
        elif area_ratio > 0.45:
            zone, graspable, reason = "background", False, "超大背景框"
        # 2) 前景大件/不可抓（仅拍照告警，不伸爪）
        elif (est_w_cm is not None and est_w_cm > float(max_grasp_width_cm)) or any(k in low_label for k in NON_GRASP_HINTS):
            zone, graspable, reason = "alert_large", False, "大件/不可抓(仅告警)"
        # 3) 机械爪直接可抓区（近距 + 居中）
        elif dist is not None and 0.15 <= float(dist) <= float(grasp_max_m) and center_offset <= 0.28:
            zone, graspable, reason = "grasp_ready", True, "可夹取区"
        # 4) 前方地面待靠近目标
        else:
            zone, graspable, reason = "ground_target", True, "前方地面目标"

        it["zone"] = zone
        it["graspable"] = graspable
        it["center_offset"] = center_offset
        it["est_width_cm"] = est_w_cm
        it["filter_reason"] = reason

        if zone == "background" and filter_bg:
            filtered.append(it)
        else:
            kept.append(it)

    def _sort_key(x):
        d = float(x["dist_m"]) if x.get("dist_m") is not None else 99.0
        return (ZONE_PRIORITY.get(x["zone"], 9), d, x.get("center_offset", 1.0), -float(x.get("score", 0.0)))

    kept.sort(key=_sort_key)
    filtered.sort(key=lambda x: -float(x.get("score", 0.0)))
    return kept, filtered


def detect(jpeg_bytes, text, box_threshold=0.3, text_threshold=0.25, with_depth=True,
           nms_iou=0.5, filter_bg=False, max_dist_m=2.2, return_filtered=False):
    """开放词汇检测：text 为英文短语（多个用 ' . ' 连接）。返回框/分数/粗估距离及可选前景过滤结果。"""
    proc, model = _gdino_model()
    img = _pil(jpeg_bytes)
    w, h = img.size
    with GPU_LOCK:
        inp = proc(images=img, text=text, return_tensors="pt").to(DEVICE)
        with torch.no_grad():
            out = model(**inp)
        res = proc.post_process_grounded_object_detection(
            out, inp.input_ids, threshold=box_threshold, text_threshold=text_threshold,
            target_sizes=[(h, w)],
        )[0]
    d = depth_map(jpeg_bytes, colorize=False)[1] if with_depth else None
    raw_labels = res.get("text_labels") if "text_labels" in res else res.get("labels", [])
    items = []
    for box, score, label in zip(res["boxes"], res["scores"], raw_labels):
        x1, y1, x2, y2 = [float(v) for v in box]
        bx = int(max(0, min((x1 + x2) / 2, w - 1)))
        by = int(max(0, min(y2, h - 1)))
        rel = round(float(d[by, bx]), 3) if d is not None else None
        items.append({
            "label": str(label), "score": round(float(score), 3),
            "box": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
            "dist_m": rough_distance_m(by, h, rel) if with_depth else None,
            "rel_depth": rel,
        })
    items.sort(key=lambda x: -x["score"])
    items = cross_class_nms(items, nms_iou)
    if with_depth:
        kept, filtered = classify_and_filter_detections(
            items, img_w=w, img_h=h, max_dist_m=max_dist_m, filter_bg=filter_bg
        )
        return (kept, filtered) if return_filtered else kept
    return (items, []) if return_filtered else items


# ---------- F3 规则归纳（可选本地 LLM，懒加载） ----------
def tidy_rules(examples):
    """examples: [(object, place), ...]。ENABLE_LLM=1 时用本地 Qwen 归纳，否则用规则回退。"""
    if os.environ.get("ENABLE_LLM") == "1":
        try:
            return _llm_rules(examples)
        except Exception as e:
            return _fallback_rules(examples, note=f"LLM 不可用，已用规则回退（{e!r}）")
    return _fallback_rules(examples)


def _fallback_rules(examples, note=""):
    lines = "\n".join(f"- {o} → {p}" for o, p in examples)
    places = sorted({p for _, p in examples})
    text = (f"依据 {len(examples)} 条示例归纳的收纳规则：\n"
            f"把同类物品按示例放回对应位置；已知常用位置：{('、'.join(places))}。\n"
            f"示例明细：\n{lines}")
    if note:
        text += f"\n（{note}）"
    return {"rules": text, "model": "规则回退"}


def _llm_rules(examples):
    from transformers import AutoModelForCausalLM, AutoTokenizer
    with _lock:
        if "qwen" not in _cache:
            tok = AutoTokenizer.from_pretrained(QWEN_DIR)
            model = AutoModelForCausalLM.from_pretrained(
                QWEN_DIR, torch_dtype=torch.float16, low_cpu_mem_usage=True).to(DEVICE).eval()
            _cache["qwen"] = (tok, model)
    tok, model = _cache["qwen"]
    prompt = ("你是家庭收纳助手。根据下面的示例，用一句中文总结这户人家的收纳规律，"
              "只输出一句总结。\n" + "\n".join(f"{o}放{p}" for o, p in examples) + "\n总结：")
    ids = tok(prompt, return_tensors="pt", truncation=True, max_length=512).to(DEVICE)
    with GPU_LOCK:
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=60, do_sample=False,
                                 pad_token_id=tok.eos_token_id)
    text = tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()
    return {"rules": text.split("\n")[0], "model": "Qwen2.5-3B-Instruct（本地）"}
