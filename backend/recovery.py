"""One robot, one volatile interruption point. Never accept motion plans from a resume request."""
import base64
import math
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

from fastapi import HTTPException

from services.illumination import (
    AutonomyBlocked, MAX_AUTONOMOUS_FRAME_AGE_S, assess_frame_illumination, require_visible,
)

REVIEW_TTL_S = 30


@dataclass
class Checkpoint:
    task_id: int
    mode: str
    revision: str | None
    summary: str
    resume: Callable | None
    inspect: Callable | None
    end_pose: list | None = None
    ticket: str = ""
    reviewer: str = ""
    expires: float = 0.0
    reviewed_revision: tuple | None = None
    generation: int = 0

    def public(self):
        return {"task_id": self.task_id, "mode": self.mode, "summary": self.summary,
                "can_resume": self.resume is not None}


class Recovery:
    def __init__(self, state_fn, frame_fn):
        self.state = state_fn
        self.frame = frame_fn
        self.lock = threading.Lock()
        self.point = None

    def remember(self, task_id, result, mode, summary, resume, inspect=None):
        if result.get("reason_code") not in ("very_dark_stop", "frame_unavailable"):
            return
        try:
            st = self.state()
        except Exception:
            st = {}
        progress = result.get("progress")
        if result.get("motion_interrupted") and not progress:
            resume = None
            summary = "底盘移动中断，最后一段的实际位移未核实。请手动接管并重新定位。"
        if not st.get("control_revision") or not st.get("connected") or mode != st.get("mode"):
            resume = None
            summary = "控制连接无法核实，请手动接管。"
        pose = progress.get("end_pose") if progress else st.get("odom_pose")
        if mode == "real" and not pose and resume:
            summary += " 缺少有效的停车位姿，请手动接管。"
            resume = None
        if progress:
            unit = "米" if progress["unit"] == "m" else "度"
            summary += f" 中断段估计已走 {progress['completed']}{unit}，剩余 {progress['remaining']}{unit}。"
        point = Checkpoint(task_id, mode, st.get("control_revision"), summary, resume, inspect, pose)
        with self.lock:
            self.point = point
        result["checkpoint"] = point.public()

    def _get(self, task_id):
        if not self.point or self.point.task_id != task_id:
            raise HTTPException(409, "此断点已失效，请核实现场后重新发起任务")
        return self.point

    def _sense(self, point):
        st = self.state()
        if st.get("estop"):
            raise HTTPException(423, "急停中，不能继续")
        if not st.get("connected") or st.get("mode") != point.mode:
            raise HTTPException(409, "连接已变化，请手动接管")
        if point.resume and st.get("control_revision") != point.revision:
            raise HTTPException(409, "手动接管、其他操作或重连后原断点失效，请重新规划")
        if point.mode == "real" and (st.get("frame_age_s") is None or
                                     st["frame_age_s"] > MAX_AUTONOMOUS_FRAME_AGE_S):
            raise HTTPException(409, "未收到最新相机画面，请检查视频流")
        try:
            jpg = self.frame()
            light = assess_frame_illumination(jpg)
            require_visible(light)
        except AutonomyBlocked as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(409, "无法读取最新画面，请检查相机") from exc

        allowed, message, revision = True, "", None
        if point.inspect:
            try:
                allowed, message, *evidence = point.inspect(jpg)
                revision = evidence[0] if evidence else None
            except Exception:
                allowed, message = False, "重新感知失败，请检查推理服务后重试"
        current = self.state()
        if (current.get("control_revision") != st.get("control_revision")
                or current.get("estop") or not current.get("connected") or current.get("mode") != point.mode):
            raise HTTPException(409, "感知过程中设备状态变化，请重新核实")
        if point.end_pose and point.resume:
            pose, end = current.get("odom_pose"), point.end_pose
            if (not pose or math.hypot(pose[0] - end[0], pose[1] - end[1]) > 0.02
                    or abs((pose[2] - end[2] + 180) % 360 - 180) > 2):
                allowed, message = False, "最新里程或航向与停车位置不符，请重新定位"
        if point.mode == "real":
            if current.get("frame_age_s") is None or current["frame_age_s"] > MAX_AUTONOMOUS_FRAME_AGE_S:
                allowed, message = False, "感知过程中视频已过期，请检查相机"
            elif current.get("battery") is None or current["battery"] < 25:
                allowed, message = False, "电量不足或未知，请检查电池"
        return {"allowed": bool(point.resume and allowed), "message": message,
                "arm_age_s": current.get("arm_age_s"), "grip_age_s": current.get("grip_age_s"),
                "illumination": light, "arm_pos": current.get("arm_pos"),
                "gripper_status": current.get("gripper_status"), "chassis_pos": current.get("chassis_pos")}, jpg, revision

    def review(self, task_id, username):
        with self.lock:
            point = self._get(task_id)
            point.ticket = ""
            point.generation += 1
            generation = point.generation
        info, jpg, revision = self._sense(point)
        with self.lock:
            if self._get(task_id) is not point or generation != point.generation:
                raise HTTPException(409, "任务已变化，请重新感知")
            if info["allowed"]:
                point.ticket = secrets.token_urlsafe(24)
                point.expires = time.monotonic() + REVIEW_TTL_S
                point.reviewer = username
                point.reviewed_revision = revision
                info.update(ticket=point.ticket, ttl_s=REVIEW_TTL_S)
        return {**point.public(), **info, "jpeg": base64.b64encode(jpg).decode("ascii")}

    def confirm(self, task_id, username, payload, request):
        with self.lock:
            point = self._get(task_id)
            if not point.resume or not point.ticket or point.reviewer != username or (
                payload.get("ticket") != point.ticket or time.monotonic() >= point.expires
            ):
                raise HTTPException(409, "请先重新感知，再由同一操作人确认")
            if payload.get("confirm") is not True or (point.mode == "real" and payload.get("confirm_real") is not True):
                raise HTTPException(409, "需要明确确认现场和剩余动作")
            generation = point.generation
            point.ticket = ""  # single use, including failed rechecks
        info, _, revision = self._sense(point)
        if not info["allowed"]:
            raise HTTPException(409, info["message"])
        if revision != point.reviewed_revision:
            raise HTTPException(409, "LEDGER 观测记录已经变化，请重新感知")
        with self.lock:
            if self._get(task_id) is not point or generation != point.generation:
                raise HTTPException(409, "断点已变化")
            if time.monotonic() >= point.expires:
                raise HTTPException(409, "确认已过期，请重新感知")
            self.point = None
        return point.resume(request)

    def dismiss(self, task_id):
        with self.lock:
            self._get(task_id)
            self.point = None
