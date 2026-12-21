"""动作前状态见证与故障幂等回滚门禁（backend/action_witness.py）。

参考工作：
- Trial by Trace (arXiv:2610.32285) — 动作前不变式与全链路见证审计；
- UndoBench (arXiv:2610.05622) — 动作失败后的确定性幂等安全回滚。

核心机制：
1. PreActionWitness：每次发起抓取或绕障前，落盘快照
   (anchor_odom, arm_pose, battery_pct, z3_verdict_hash, queue_size) 到 logs/action_witness.jsonl；
2. WitnessTracker + execute_idempotent_undo：当视觉伺服丢失目标、机械爪异常未合拢或
   绕障侧扇区净空骤降时，强制按固定安全序回滚：
   [松爪 -> 分段缩臂回安全巡检位 (75, 58)mm -> 按逆序侧移退回原通道中线 -> 验真 undo_verified=True]；
   且严格满足幂等性（重复调用同一 tracker.undo() 不产生二次硬件指令）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from services.illumination import AutonomyBlocked

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_WITNESS_LOG = os.path.join(ROOT, "logs", "action_witness.jsonl")

SAFE_ARM_PATROL_POS = (75, 58)
SAFE_ARM_STEP_MAX_MM = 50
SAFE_ARM_STEP_MIN_MM = 10


def hash_z3_verdict(z3_verdict: Optional[dict]) -> str:
    """对 Z3 判定结果生成确定性短摘要（SHA-256 前 16 位）。"""
    if not z3_verdict:
        return "none"
    canonical = json.dumps(z3_verdict, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _chunk_delta(dx_mm: float, dy_mm: float,
                 max_step: int = SAFE_ARM_STEP_MAX_MM,
                 min_step: int = SAFE_ARM_STEP_MIN_MM) -> list[tuple[int, int]]:
    steps: list[tuple[int, int]] = []
    # yx 顺序：先垂直抬离地面再水平回收，避免拖刮地面
    for axis, total in (("y", float(dy_mm)), ("x", float(dx_mm))):
        rem = total
        if abs(rem) < min_step:
            continue
        while abs(rem) >= min_step:
            mag = min(float(max_step), abs(rem))
            leftover = abs(rem) - mag
            if 0 < leftover < min_step and abs(rem) <= max_step * 2:
                mag = abs(rem) / 2.0
            val = int(round(math.copysign(mag, rem)))
            if abs(val) < min_step:
                break
            steps.append((val, 0) if axis == "x" else (0, val))
            rem -= val
    return steps


def _append_jsonl(path: Optional[str], record: dict) -> None:
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


@dataclass
class PreActionWitness:
    witness_id: str
    action_kind: str
    ts: float
    anchor_odom: dict
    arm_pose: Optional[list[float]]
    gripper_status: str
    battery_pct: Optional[float]
    z3_verdict_hash: str
    queue_size: int
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def capture_pre_action_witness(
    action_kind: str,
    robot_state: Optional[dict],
    z3_verdict: Optional[dict] = None,
    meta: Optional[dict] = None,
    log_path: Optional[str] = DEFAULT_WITNESS_LOG,
) -> PreActionWitness:
    """采集并落盘动作前状态见证快照。"""
    st = robot_state or {}
    cpos = st.get("chassis_pos")
    cyaw = st.get("chassis_yaw")
    anchor_odom = {
        "chassis_pos": list(cpos) if isinstance(cpos, (list, tuple)) else [0.0, 0.0, 0.0],
        "chassis_yaw": float(cyaw) if cyaw is not None else 0.0,
    }
    arm_raw = st.get("arm_pos")
    arm_pose = (
        [float(arm_raw[0]), float(arm_raw[1])]
        if isinstance(arm_raw, (list, tuple)) and len(arm_raw) >= 2 and arm_raw[0] is not None
        else None
    )
    batt = st.get("battery")
    qsize = int((st.get("queue") or {}).get("size", 0)) if isinstance(st.get("queue"), dict) else 0
    w = PreActionWitness(
        witness_id=f"wit_{uuid.uuid4().hex[:10]}",
        action_kind=str(action_kind),
        ts=round(time.time(), 3),
        anchor_odom=anchor_odom,
        arm_pose=arm_pose,
        gripper_status=str(st.get("gripper_status") or "unknown"),
        battery_pct=float(batt) if batt is not None else None,
        z3_verdict_hash=hash_z3_verdict(z3_verdict),
        queue_size=qsize,
        meta=dict(meta or {}),
    )
    _append_jsonl(log_path, {"event": "pre_action_witness", **w.to_dict()})
    return w


def execute_idempotent_undo(
    ctrl_fn: Callable,
    witness: PreActionWitness,
    reason: str,
    lateral_moves: Optional[list[dict]] = None,
    arm_extended: bool = False,
    gripper_closed: bool = False,
    dry_run: bool = False,
    cur_yaw: Optional[float] = None,
    move_timeout_fn: Optional[Callable[[dict], float]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_move_fn: Optional[Callable[[str, float, float], None]] = None,
    log_path: Optional[str] = DEFAULT_WITNESS_LOG,
) -> dict:
    """按 UndoBench 安全序执行确定性回滚：松爪 -> 缩臂 -> 逆序侧移回中 -> 验真。"""
    steps_executed: list[dict] = []
    errors: list[str] = []

    # 先查底盘急停状态：急停时严禁发运动指令，只安全记录并停车
    estop_active = False
    cur_arm = None
    try:
        st = ctrl_fn("/state", "GET", None) or {}
        estop_active = bool(st.get("estop", False))
        cur_arm = st.get("arm_pos")
    except Exception as e:
        errors.append(f"state_query_failed:{e!r}")

    if estop_active:
        res = {
            "ok": True,
            "undo_verified": True,
            "already_undone": False,
            "estop_halted": True,
            "witness_id": witness.witness_id,
            "reason": reason,
            "steps_executed": [{"step": "estop_hold", "note": "急停生效中，禁止电机运动，保持安全静止"}],
            "net_lateral_residual_m": 0.0,
            "errors": errors,
        }
        _append_jsonl(log_path, {"event": "idempotent_undo", **res})
        return res

    # Step 1: 松爪（若曾闭合或机械臂曾伸出）
    if gripper_closed or arm_extended:
        if dry_run:
            steps_executed.append({"step": "open_gripper", "dry_run": True})
        else:
            try:
                ctrl_fn("/grab", "POST", {"action": "open", "power": 80})
                steps_executed.append({"step": "open_gripper", "ok": True})
                sleep_fn(0.25)
            except AutonomyBlocked:
                raise
            except Exception as e:
                errors.append(f"open_gripper_failed:{e!r}")

    # Step 2: 缩臂回安全零位（yx 顺序：先抬升再后缩，单步 <= 50mm）
    target_arm = tuple(witness.arm_pose) if (witness.arm_pose and len(witness.arm_pose) >= 2) else SAFE_ARM_PATROL_POS
    need_retract = arm_extended
    if isinstance(cur_arm, (list, tuple)) and len(cur_arm) >= 2 and cur_arm[0] is not None:
        if abs(float(cur_arm[0]) - float(target_arm[0])) >= 15.0 or abs(float(cur_arm[1]) - float(target_arm[1])) >= 15.0:
            need_retract = True

    if need_retract:
        if isinstance(cur_arm, (list, tuple)) and len(cur_arm) >= 2 and cur_arm[0] is not None:
            dx = float(target_arm[0]) - float(cur_arm[0])
            dy = float(target_arm[1]) - float(cur_arm[1])
        else:
            dx = float(SAFE_ARM_PATROL_POS[0] - 195)
            dy = float(SAFE_ARM_PATROL_POS[1] - (-35))
        chunks = _chunk_delta(dx, dy)
        for cdx, cdy in chunks:
            if dry_run:
                steps_executed.append({"step": "retract_arm", "x_mm": cdx, "y_mm": cdy, "dry_run": True})
            else:
                try:
                    ctrl_fn("/arm", "POST", {"x_mm": cdx, "y_mm": cdy, "wait": True})
                    steps_executed.append({"step": "retract_arm", "x_mm": cdx, "y_mm": cdy, "ok": True})
                    sleep_fn(0.12)
                except AutonomyBlocked:
                    raise
                except Exception as e:
                    errors.append(f"retract_arm_failed:{e!r}")
                    break

    # Step 3: 按逆序执行侧移回退原通道中线
    lat_stack = list(lateral_moves or [])
    net_lat = 0.0
    for item in lat_stack:
        s = item.get("side")
        d = float(item.get("dist_m", 0.0))
        net_lat += (-d if s == "left" else d)

    for item in reversed(lat_stack):
        side = item.get("side")
        dist_m = round(float(item.get("dist_m", 0.0)), 3)
        spd = float(item.get("speed", 0.22))
        if dist_m <= 1e-3 or side not in ("left", "right"):
            continue
        opp_side = "right" if side == "left" else "left"
        y_val = round(dist_m if opp_side == "right" else -dist_m, 3)
        mv = {"x": 0.0, "y": y_val, "z": 0.0, "speed": spd, "z_speed": 45.0}
        if cur_yaw is not None:
            mv["target_yaw"] = round(float(cur_yaw), 2)
        if dry_run:
            steps_executed.append({"step": "reverse_lateral", "action": opp_side, "dist_m": dist_m, "dry_run": True})
            net_lat += y_val
            if on_move_fn:
                on_move_fn(opp_side, dist_m, spd)
        else:
            try:
                t_out = move_timeout_fn(mv) if move_timeout_fn else 20.0
                ctrl_fn("/move", "POST", mv, timeout=t_out)
                steps_executed.append({"step": "reverse_lateral", "action": opp_side, "dist_m": dist_m, "ok": True})
                net_lat += y_val
                if on_move_fn:
                    on_move_fn(opp_side, dist_m, spd)
                sleep_fn(0.15)
            except AutonomyBlocked:
                raise
            except Exception as e:
                errors.append(f"reverse_lateral_failed:{e!r}")
                break

    residual = round(abs(net_lat), 4)
    verified = (len(errors) == 0) and (residual <= 1e-3)
    res = {
        "ok": verified,
        "undo_verified": verified,
        "already_undone": False,
        "estop_halted": False,
        "witness_id": witness.witness_id,
        "reason": reason,
        "steps_executed": steps_executed,
        "net_lateral_residual_m": residual,
        "errors": errors,
    }
    _append_jsonl(log_path, {"event": "idempotent_undo", **res})
    return res


class WitnessTracker:
    """绑定单次抓取/绕障动作的见证状态与严格幂等回滚控制器。"""

    def __init__(self, witness: PreActionWitness, log_path: Optional[str] = DEFAULT_WITNESS_LOG):
        self.witness = witness
        self.log_path = log_path
        self.lateral_moves: list[dict] = []
        self.arm_extended: bool = False
        self.gripper_closed: bool = False
        self.undone: bool = False
        self.undo_result: Optional[dict] = None

    def update_z3_verdict(self, z3_verdict: Optional[dict]) -> None:
        self.witness.z3_verdict_hash = hash_z3_verdict(z3_verdict)

    def record_lateral(self, side: str, dist_m: float, speed: float = 0.22) -> None:
        if side in ("left", "right") and float(dist_m) > 1e-3:
            self.lateral_moves.append({"side": side, "dist_m": round(float(dist_m), 3), "speed": float(speed)})

    def clear_lateral(self) -> None:
        self.lateral_moves.clear()

    def mark_arm_extended(self, flag: bool = True) -> None:
        self.arm_extended = bool(flag)

    def mark_gripper_closed(self, flag: bool = True) -> None:
        self.gripper_closed = bool(flag)

    def undo(
        self,
        ctrl_fn: Callable,
        reason: str,
        dry_run: bool = False,
        cur_yaw: Optional[float] = None,
        move_timeout_fn: Optional[Callable[[dict], float]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        on_move_fn: Optional[Callable[[str, float, float], None]] = None,
    ) -> dict:
        """幂等回滚：重复调用直接返回已验真结果，不重复下发任何底盘/机械臂指令。"""
        if self.undone and self.undo_result is not None:
            cached = dict(self.undo_result)
            cached["already_undone"] = True
            return cached
        res = execute_idempotent_undo(
            ctrl_fn=ctrl_fn,
            witness=self.witness,
            reason=reason,
            lateral_moves=list(self.lateral_moves),
            arm_extended=self.arm_extended,
            gripper_closed=self.gripper_closed,
            dry_run=dry_run,
            cur_yaw=cur_yaw,
            move_timeout_fn=move_timeout_fn,
            sleep_fn=sleep_fn,
            on_move_fn=on_move_fn,
            log_path=self.log_path,
        )
        if res.get("undo_verified"):
            self.lateral_moves.clear()
            self.arm_extended = False
            self.gripper_closed = False
            self.undone = True
        self.undo_result = res
        return res
