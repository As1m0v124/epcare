"""Shared, model-free visibility policy for the web and control processes (Python 3.8+)."""
import io

import numpy as np
from PIL import Image


# 暗光照度安全红线（源自 5070 162 帧暗光/模糊消融：luma < 11 时 DA-V2 相对深度漂移 26.4%-70.8%）
LOW_LIGHT_LUMA_REDLINE = 20.0
DIM_LIGHT_LUMA_WARN = 45.0
MAX_AUTONOMOUS_FRAME_AGE_S = 1.0


def assess_luma(mean_luma, redline=LOW_LIGHT_LUMA_REDLINE, dim_warn=DIM_LIGHT_LUMA_WARN):
    """评估帧平均亮度（0-255），低于安全红线时提示测距退化与停行/补光建议。"""
    if mean_luma < float(redline):
        status = "very_dark_stop"
        warn = True
        advice = f"画面照度过低（luma={mean_luma:.1f} < {redline:.0f}），请补光并检查现场，自主动作受限，手动接管可用"
    elif mean_luma < float(dim_warn):
        status = "dim"
        warn = False
        advice = f"室内弱光（luma={mean_luma:.1f}），按类别阈值保持召回优势"
    else:
        status = "ok"
        warn = False
        advice = "照度正常"
    return {
        "mean_luma": round(mean_luma, 1),
        "low_light_warning": warn,
        "redline_luma": float(redline),
        "status": status,
        "advice": advice,
    }


def assess_frame_illumination(jpeg_bytes, redline=LOW_LIGHT_LUMA_REDLINE, dim_warn=DIM_LIGHT_LUMA_WARN):
    with Image.open(io.BytesIO(jpeg_bytes)) as image:
        gray = image.convert("RGB").convert("L")
        return assess_luma(float(np.asarray(gray, dtype=np.float32).mean()), redline, dim_warn)


class AutonomyBlocked(Exception):
    """End this task without setting the global emergency stop or opening the gripper."""

    def __init__(self, illumination=None, motion_interrupted=False):
        self.motion_interrupted = motion_interrupted
        self.progress = None
        self.illumination = illumination
        self.code = "very_dark_stop" if illumination else "frame_unavailable"
        why = ("画面过暗（亮度 %.1f）" % illumination["mean_luma"] if illumination
               else "相机画面不可用或已过期")
        super().__init__(why + "，自主任务已中止。请补光后重新感知并确认，或手动接管。")

    def result(self):
        return {"ok": False, "status": "aborted", "reason_code": self.code,
                "message": str(self), "illumination": self.illumination,
                "motion_interrupted": self.motion_interrupted, "progress": self.progress}


def require_visible(illumination):
    if not illumination or illumination["low_light_warning"]:
        raise AutonomyBlocked(illumination)
