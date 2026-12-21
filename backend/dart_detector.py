"""DART（Detect Anything in Real Time · 免训练 SAM3 实时多类检测）封装与 12GB 显存互斥槽位。

架构约束（RTX 5070 12GB VRAM 硬件红线）：
- DART 需在独立环境 `.venv-dart` 或已安装 `sam3`（mkturkcan/DART）且拥有 `sam3.pt` 权重时启用；
- 通过 VramSlotManager 在 ml.GPU_LOCK 保护下强制「单活跃重型检测器槽位互斥」：
  切换 gdino <-> dart 时先 del 旧模型 + gc.collect() + torch.cuda.empty_cache()，稳控峰值显存 <= 10.5 GB；
- 所有检测结果复用 backend/ml.py 的按类阈值、跨类 NMS 与 5 层前景/自爪门控，保证与 Grounding DINO 消融口径完全一致；
- 实例掩码底边接触点 extract_mask_ground_contact() 取掩码最底端 5% 像素的中位横坐标与 80 分位纵坐标，抗单像素毛刺并降低单目测距偏差。
"""
from __future__ import annotations

import gc
import io
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import torch
from PIL import Image

from . import ml, ranging_calib as rcal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DART_CKPT = os.path.join(ROOT, "models", "sam3", "sam3.pt")
VRAM_SOFT_CAP_GB = 10.5


@dataclass(frozen=True)
class DartDetItem:
    label: str
    score: float
    box: list[float]                         # [x1, y1, x2, y2]
    mask_bottom_xy: tuple[int, int] | None   # 实例掩码最底端 5% 像素的稳健中位接触点
    mask_area_px: int
    dist_m: float | None
    rel_depth: float | None


def extract_mask_ground_contact(mask_bool: np.ndarray | None, box: list[float]) -> tuple[int, int]:
    """从实例布尔掩码提取地面接触点，抗底部单像素毛刺；掩码为空或过小时回退至框底中点。"""
    if mask_bool is None or not isinstance(mask_bool, np.ndarray) or mask_bool.ndim != 2:
        x1, _, x2, y2 = box
        return int(round((float(x1) + float(x2)) * 0.5)), int(round(float(y2)))
    ys, xs = np.nonzero(mask_bool)
    if ys.size < 8:
        x1, _, x2, y2 = box
        return int(round((float(x1) + float(x2)) * 0.5)), int(round(float(y2)))
    y_cut = float(np.percentile(ys, 95))
    bottom_sel = ys >= y_cut
    bx = int(round(float(np.median(xs[bottom_sel]))))
    by = int(round(float(np.percentile(ys[bottom_sel], 80))))
    return bx, by


def extract_mask_lower_depth(mask_bool: np.ndarray | None, depth_np: np.ndarray | None,
                             box: list[float]) -> float | None:
    """提取实例掩码下三分之一区域的逆深度中位数（较单点采样更抗边缘空洞与噪点）。"""
    if depth_np is None or not isinstance(depth_np, np.ndarray) or depth_np.ndim != 2:
        return None
    h, w = depth_np.shape
    if mask_bool is not None and isinstance(mask_bool, np.ndarray) and mask_bool.shape == (h, w):
        ys, xs = np.nonzero(mask_bool)
        if ys.size >= 8:
            y_lo = float(np.percentile(ys, 67))
            sel = ys >= y_lo
            vals = depth_np[ys[sel], xs[sel]]
            if vals.size > 0:
                return round(float(np.median(vals)), 3)
    x1, _, x2, y2 = [float(v) for v in box]
    bx = int(max(0, min(round((x1 + x2) * 0.5), w - 1)))
    by = int(max(0, min(round(y2), h - 1)))
    return round(float(depth_np[by, bx]), 3)


def round_to_patch14(size_px: int) -> int:
    """SAM3 ViT-H/14 要求输入边长为 14 的整数倍（如 640->644、800->798）。"""
    n = max(224, min(1008, int(size_px)))
    return int(round(n / 14.0) * 14)


def cuda_vram_stats() -> dict[str, float | bool]:
    if not torch.cuda.is_available():
        return {"cuda": False, "allocated_gb": 0.0, "reserved_gb": 0.0, "peak_gb": 0.0}
    return {
        "cuda": True,
        "allocated_gb": round(torch.cuda.memory_allocated() / (1024 ** 3), 3),
        "reserved_gb": round(torch.cuda.memory_reserved() / (1024 ** 3), 3),
        "peak_gb": round(torch.cuda.max_memory_allocated() / (1024 ** 3), 3),
    }


def _release_cuda_memory():
    gc.collect()
    if torch.cuda.is_available():
        try:
            torch.cuda.synchronize()
        except Exception:
            pass
        torch.cuda.empty_cache()


class VramSlotManager:
    """单活跃重型检测器显存槽位互斥管理器（RTX 5070 12GB 显存铁律）。

    任意时刻只允许 1 个重型视觉检测器（gdino / dart / la）常驻显存；
    切换槽位时先调用旧槽位 unloader + gc.collect() + torch.cuda.empty_cache()，再加载新模型。
    """

    def __init__(self, lock: threading.Lock | None = None, vram_cap_gb: float = VRAM_SOFT_CAP_GB):
        self._lock = lock or threading.Lock()
        self.vram_cap_gb = float(vram_cap_gb)
        self._active_name: str | None = None
        self._active_obj: Any = None
        self._active_unloader: Callable[[Any], None] | None = None
        self.switch_count: int = 0
        self.unload_history: list[str] = []

    @property
    def active_name(self) -> str | None:
        return self._active_name

    def acquire(self, name: str, loader: Callable[[], Any],
                unloader: Callable[[Any], None] | None = None) -> Any:
        with self._lock:
            if self._active_name == name and self._active_obj is not None:
                return self._active_obj
            if self._active_name is not None:
                self._unload_locked()
                self.switch_count += 1
            obj = loader()
            self._active_name = name
            self._active_obj = obj
            self._active_unloader = unloader
            return obj

    def _unload_locked(self):
        old_name = self._active_name
        old_obj = self._active_obj
        old_unloader = self._active_unloader
        self._active_name = None
        self._active_obj = None
        self._active_unloader = None
        if old_unloader is not None and old_obj is not None:
            try:
                old_unloader(old_obj)
            except Exception:
                pass
        del old_obj
        _release_cuda_memory()
        if old_name:
            self.unload_history.append(old_name)

    def unload(self):
        with self._lock:
            if self._active_name is not None:
                self._unload_locked()

    def status(self) -> dict[str, Any]:
        return {
            "active_detector": self._active_name,
            "switch_count": self.switch_count,
            "unload_history": list(self.unload_history[-10:]),
            "vram_cap_gb": self.vram_cap_gb,
            "vram": cuda_vram_stats(),
        }


def unload_gdino_from_ml_cache(_obj: Any = None):
    """从 backend.ml 全局缓存卸载 Grounding DINO 权重，释放显存给 DART/LLM。"""
    with ml._lock:
        old = ml._cache.pop("gdino", None)
    del old
    _release_cuda_memory()


def unload_qwen_from_ml_cache(_obj: Any = None):
    """从 backend.ml 全局缓存卸载 Qwen2.5-3B LLM 权重，释放显存给视觉检测器。"""
    with ml._lock:
        old = ml._cache.pop("qwen", None)
    del old
    _release_cuda_memory()


def is_dart_available(checkpoint_path: str | None = None) -> dict[str, Any]:
    """检测当前 Python 环境是否已安装 DART (sam3) 及 sam3.pt 权重。"""
    ckpt = checkpoint_path or os.environ.get("DART_CHECKPOINT", DEFAULT_DART_CKPT)
    has_sam3 = False
    err = ""
    try:
        import sam3  # noqa: F401
        has_sam3 = True
    except Exception as e:
        err = repr(e)
    has_ckpt = bool(ckpt and os.path.exists(ckpt))
    return {
        "available": has_sam3 and has_ckpt,
        "has_sam3_pkg": has_sam3,
        "has_checkpoint": has_ckpt,
        "checkpoint": ckpt,
        "error": "" if (has_sam3 and has_ckpt) else (
            err or f"缺少 SAM3 权重 {ckpt}（facebook/sam3 为 HF 手动审批仓库，需先申请访问并运行 scripts/setup_dart_env.ps1）"
        ),
    }


class DartDetector:
    """DART（mkturkcan/DART · SAM3 ViT-H/14）多类实时检测与实例掩码提取封装。"""

    def __init__(self, checkpoint_path: str | None = None, input_size: int = 640,
                 use_fast: bool = True, device: str | None = None):
        self.checkpoint_path = checkpoint_path or os.environ.get("DART_CHECKPOINT", DEFAULT_DART_CKPT)
        self.input_size = round_to_patch14(input_size)
        self.use_fast = bool(use_fast)
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self._model = None
        self._predictor = None
        self._cached_classes: tuple[str, ...] | None = None

    def load(self):
        if self._predictor is not None:
            return self
        avail = is_dart_available(self.checkpoint_path)
        if not avail["has_sam3_pkg"]:
            raise RuntimeError(
                "当前环境未安装 DART (sam3)。请在独立虚拟环境运行 scripts/setup_dart_env.ps1 安装 mkturkcan/DART。"
            )
        if not avail["has_checkpoint"]:
            raise FileNotFoundError(
                f"未找到 SAM3 权重：{self.checkpoint_path}。"
                "facebook/sam3 为 HuggingFace 审批仓库，请先申请授权并用 HF_TOKEN 下载 sam3.pt 到 models/sam3/sam3.pt。"
            )
        from sam3.model_builder import build_sam3_image_model
        from sam3.model.sam3_multiclass import Sam3MultiClassPredictor
        from sam3.model.sam3_multiclass_fast import Sam3MultiClassPredictorFast

        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        self._model = build_sam3_image_model(checkpoint_path=self.checkpoint_path, device=self.device)
        if self.input_size != 1008:
            pos_enc = getattr(getattr(getattr(self._model, "backbone", None), "vision_backbone", None), "position_encoding", None)
            if pos_enc is not None and hasattr(pos_enc, "precompute_for_resolution"):
                pos_enc.precompute_for_resolution(self.input_size)
        if self.use_fast:
            self._predictor = Sam3MultiClassPredictorFast(
                self._model,
                resolution=self.input_size,
                device=self.device,
                use_fp16=(str(self.device).startswith("cuda")),
            )
        else:
            self._predictor = Sam3MultiClassPredictor(self._model, resolution=self.input_size, device=self.device)
        self._cached_classes = None
        return self

    def unload(self):
        self._predictor = None
        self._model = None
        self._cached_classes = None
        _release_cuda_memory()

    def detect(self, jpeg_bytes: bytes, text: str, box_threshold: float | None = None,
               with_depth: bool = True, nms_iou: float = 0.5, filter_bg: bool = False,
               max_dist_m: float = 2.2, return_filtered: bool = False,
               return_mask_contact: bool = True,
               class_thresholds: dict[str, float] | None = None):
        """执行 DART 多类实时检测，返回与 backend.ml.detect() 100% 同构的字典列表。"""
        if self._predictor is None:
            self.load()
        phrases = [p.strip() for p in str(text or "").split(".") if p.strip()]
        if not phrases:
            return ([], []) if return_filtered else []

        img = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
        w, h = img.size
        apply_per_class = box_threshold is None or class_thresholds is not None
        base_thr = ml.DEFAULT_BOX_THRESHOLD if box_threshold is None else float(box_threshold)
        raw_thr, _ = (
            ml.effective_decode_thresholds(text, default_box=base_thr, class_thresholds=class_thresholds)
            if apply_per_class else (base_thr, base_thr)
        )

        with ml.GPU_LOCK:
            key_cls = tuple(phrases)
            if self._cached_classes != key_cls:
                self._predictor.set_classes(phrases)
                self._cached_classes = key_cls
            state = self._predictor.set_image(img)
            out = self._predictor.predict(state, confidence_threshold=raw_thr)

        depth_np = ml.depth_map(jpeg_bytes, colorize=False)[1] if with_depth else None
        boxes = out.get("boxes", [])
        scores = out.get("scores", [])
        class_ids = out.get("class_ids", [])
        masks = out.get("masks", None)

        if hasattr(boxes, "detach"):
            boxes = boxes.detach().cpu().numpy()
        if hasattr(scores, "detach"):
            scores = scores.detach().cpu().numpy()
        if hasattr(class_ids, "detach"):
            class_ids = class_ids.detach().cpu().numpy()
        if masks is not None and hasattr(masks, "detach"):
            masks = masks.detach().cpu().numpy()

        items: list[dict[str, Any]] = []
        for idx, (box, score, cid) in enumerate(zip(boxes, scores, class_ids)):
            x1, y1, x2, y2 = [float(v) for v in box]
            lab = phrases[int(cid)] if 0 <= int(cid) < len(phrases) else str(cid)
            mask_bool = None
            mask_area = 0
            if masks is not None and idx < len(masks):
                m = masks[idx]
                if m.ndim == 3:
                    m = m[0]
                mask_bool = np.asarray(m > 0.5, dtype=bool)
                mask_area = int(mask_bool.sum())

            bx, by = extract_mask_ground_contact(mask_bool, [x1, y1, x2, y2]) if return_mask_contact else (
                int(round((x1 + x2) * 0.5)), int(round(y2))
            )
            bx = int(max(0, min(bx, w - 1)))
            by = int(max(0, min(by, h - 1)))
            rel_d = extract_mask_lower_depth(mask_bool, depth_np, [x1, y1, x2, y2]) if with_depth else None
            dist_m = ml.rough_distance_m(by, h, rel_d) if with_depth else None

            det_obj = DartDetItem(
                label=lab,
                score=round(float(score), 3),
                box=[round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
                mask_bottom_xy=(bx, by) if return_mask_contact else None,
                mask_area_px=mask_area,
                dist_m=dist_m,
                rel_depth=rel_d,
            )
            items.append({
                "label": det_obj.label,
                "score": det_obj.score,
                "box": det_obj.box,
                "mask_bottom_xy": list(det_obj.mask_bottom_xy) if det_obj.mask_bottom_xy else None,
                "mask_area_px": det_obj.mask_area_px,
                "dist_m": det_obj.dist_m,
                "rel_depth": det_obj.rel_depth,
                "detector": "dart",
            })

        if apply_per_class:
            items = ml.filter_by_class_threshold(items, default_thr=base_thr, class_thresholds=class_thresholds)
        items.sort(key=lambda x: -x["score"])
        items = ml.cross_class_nms(items, nms_iou)
        if with_depth:
            kept, filtered = ml.classify_and_filter_detections(
                items, img_w=w, img_h=h, max_dist_m=max_dist_m, filter_bg=filter_bg
            )
            return (kept, filtered) if return_filtered else kept
        return (items, []) if return_filtered else items


# 全局单活跃重型检测器显存槽位（供 services/infer/server.py 共用）
VRAM_SLOT_MANAGER = VramSlotManager(lock=ml.GPU_LOCK, vram_cap_gb=VRAM_SOFT_CAP_GB)
