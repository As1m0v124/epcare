"""纯 CPU 多帧视觉去重模块（backend/frame_dedup.py）。

基于 64-bit 差异感知哈希（dHash, 9x8 灰度梯度）+ 平均亮度变化守卫：
- 单帧耗时 < 0.5 ms（纯 CPU，无 GPU / 重模型依赖）；
- 巡检自动定时抓拍期间自动跳过静止/高度重复帧，避免无效磁盘堆积与 5070 推理浪费；
- 支持批处理对相册/历史帧目录做去重统计，为 12 宫格图鉴提供多样化关键帧。
"""
from __future__ import annotations

import io
import os
from typing import Iterable, Sequence

from PIL import Image


def compute_dhash64(image_input: bytes | str | os.PathLike | Image.Image) -> tuple[int, float]:
    """计算图像 64-bit dHash 与均值亮度（0..255）。"""
    if isinstance(image_input, Image.Image):
        img = image_input.convert("L")
    elif isinstance(image_input, (bytes, bytearray, memoryview)):
        img = Image.open(io.BytesIO(bytes(image_input))).convert("L")
    else:
        with Image.open(image_input) as im:
            img = im.convert("L")

    small = img.resize((9, 8), Image.Resampling.BILINEAR)
    px = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
    mean_luma = round(sum(px) / max(1, len(px)), 2)

    bits = 0
    for row in range(8):
        off = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if px[off + col] > px[off + col + 1] else 0)
    return bits, mean_luma


def hamming_distance64(h1: int, h2: int) -> int:
    """计算两个 64-bit 感知哈希的汉明距离（0..64）。"""
    return int((int(h1) ^ int(h2)).bit_count())


class FrameDeduplicator:
    """流式纯 CPU 多帧去重器（用于巡检自动抓拍与关键帧筛选）。

    判定逻辑：
      - 首帧必留；
      - 与上一保留帧汉明距离 > max_hamming（画面结构变化）→ 保留；
      - 或亮度变化 >= min_luma_delta（光照突变/暗光拦截场景）→ 保留；
      - 或连续跳过达到 max_skip_streak（心跳保底留证）→ 保留；
      - 否则判定为冗余重复帧，跳过落盘。
    """

    def __init__(
        self,
        max_hamming: int = 6,
        min_luma_delta: float = 4.5,
        max_skip_streak: int = 10,
    ):
        self.max_hamming = int(max(0, max_hamming))
        self.min_luma_delta = float(max(0.0, min_luma_delta))
        self.max_skip_streak = int(max(1, max_skip_streak))
        self._last_hash: int | None = None
        self._last_luma: float | None = None
        self._skip_streak = 0
        self.seen = 0
        self.kept = 0
        self.skipped = 0

    def check(self, image_input: bytes | str | os.PathLike | Image.Image) -> dict:
        """评估当前帧是否应保留，返回 {keep, reason, hamming, luma, dhash}。"""
        h, luma = compute_dhash64(image_input)
        self.seen += 1

        if self._last_hash is None:
            self._last_hash = h
            self._last_luma = luma
            self._skip_streak = 0
            self.kept += 1
            return {"keep": True, "reason": "first_frame", "hamming": 64, "luma": luma, "dhash": f"{h:016x}"}

        dist = hamming_distance64(h, self._last_hash)
        dluma = abs(luma - (self._last_luma or 0.0))

        if dist > self.max_hamming:
            reason = "visual_change"
            keep = True
        elif dluma >= self.min_luma_delta:
            reason = "luma_shift"
            keep = True
        elif self._skip_streak >= self.max_skip_streak:
            reason = "heartbeat_keep"
            keep = True
        else:
            reason = "duplicate_skip"
            keep = False

        if keep:
            self._last_hash = h
            self._last_luma = luma
            self._skip_streak = 0
            self.kept += 1
        else:
            self._skip_streak += 1
            self.skipped += 1

        return {
            "keep": keep,
            "reason": reason,
            "hamming": dist,
            "luma": luma,
            "luma_delta": round(dluma, 2),
            "dhash": f"{h:016x}",
        }

    def stats(self) -> dict:
        ratio = round(self.skipped / self.seen, 4) if self.seen > 0 else 0.0
        return {
            "seen": self.seen,
            "kept": self.kept,
            "skipped": self.skipped,
            "dedup_ratio": ratio,
            "max_hamming": self.max_hamming,
        }


def deduplicate_image_paths(
    paths: Sequence[str],
    max_hamming: int = 6,
    min_luma_delta: float = 4.5,
    max_keep: int | None = None,
) -> dict:
    """对有序图片路径列表执行纯 CPU 批处理去重，可选均匀抽样至 max_keep 张。"""
    dedup = FrameDeduplicator(max_hamming=max_hamming, min_luma_delta=min_luma_delta, max_skip_streak=9999)
    kept_items: list[dict] = []
    dropped_items: list[dict] = []

    for p in paths:
        if not os.path.isfile(p):
            continue
        try:
            res = dedup.check(p)
        except Exception:
            continue
        entry = {"path": p, "file": os.path.basename(p), **res}
        if res["keep"]:
            kept_items.append(entry)
        else:
            dropped_items.append(entry)

    sampled = kept_items
    if max_keep is not None and len(kept_items) > max_keep > 0:
        if max_keep == 1:
            sampled = [kept_items[0]]
        else:
            step = (len(kept_items) - 1) / (max_keep - 1)
            idxs = [int(round(i * step)) for i in range(max_keep)]
            sampled = [kept_items[idx] for idx in idxs]

    total = len(kept_items) + len(dropped_items)
    return {
        "total": total,
        "kept_count": len(kept_items),
        "dropped_count": len(dropped_items),
        "sampled_count": len(sampled),
        "dedup_ratio": round(len(dropped_items) / total, 4) if total > 0 else 0.0,
        "kept": sampled,
        "all_kept": kept_items,
        "dropped": dropped_items,
    }
