"""自主视觉识别 → 视觉伺服对准靠近 → Z3 安全门控 → 分段机械臂夹取状态机。

物理与安全依据：
- 底盘 /move 约定（已真机实测）：x>0 前进、y>0 右移、y<0 左移、z>0 左转、z<0 右转；
- 机械臂标定工作空间（docs/arm_calibration.md）：
  后收巡检约 (75, 58)mm、前伸低位抓地约 (195, -35)mm、抬升携带约 (105, 65)mm；
  单步严格控制在 [10, 50]mm（避开 <10mm 静默忽略，且满足服务端 60mm 与 Z3 C3 限幅）；
- Z3 安全契约（backend/z3_ep_safety_verifier.py）：
  移动前验 move(C0/C1/C2/C4/C5)，夹取前验 grab(C0/C3/C4/C5，0.18<=d<=0.35, |du|<=0.12)；
- 任意阶段每步前检查 cancel_event 与控制服务 estop，急停或取消立即中止并停车。
"""
import math
import os
import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

from services.illumination import AutonomyBlocked
from .autonomy import AutonomousControl
from . import action_witness, ml, z3_ep_safety_verifier as z3v

F_PX_640 = 212.0

# 抓取包络与视觉伺服容差（严格落在 Z3 C3 合约 [0.18, 0.35]m / |du|<=0.12 内部）
GRASP_DIST_MIN_M = 0.18
GRASP_DIST_MAX_M = 0.35
TARGET_GRASP_DIST_M = 0.26
ALIGN_DU_TOL = 0.10
STRAFE_SWITCH_DIST_M = 0.55

# 机械臂标定关键位姿（单位 mm，参考 docs/arm_calibration.md）
ARM_PATROL_POS = (75, 58)
ARM_GRASP_POS = (195, -35)
ARM_CARRY_POS = (105, 65)
ARM_DROP_POS = (185, -30)
ARM_STEP_MAX_MM = 50
ARM_STEP_MIN_MM = 10


def chunk_arm_delta(dx_mm: float, dy_mm: float, max_step: int = ARM_STEP_MAX_MM,
                    min_step: int = ARM_STEP_MIN_MM) -> list[tuple[int, int]]:
    """将机械臂相对位移拆分为安全的单轴优先分段步进，每步严格满足 |s| <= max_step。

    RoboMaster EP 实测单步 <8~10mm 会被静默忽略，因此总位移小于 min_step 时跳过。
    """
    steps: list[tuple[int, int]] = []
    for axis, total in (("x", float(dx_mm)), ("y", float(dy_mm))):
        rem = total
        if abs(rem) < min_step:
            continue
        while abs(rem) >= min_step:
            mag = min(float(max_step), abs(rem))
            # 若剩余尾部会落入 (0, min_step)，且与前一步合并后不超 max_step，则在上一轮吃掉；
            # 否则均匀两段拆开，避免留下无法执行的残余小步。
            leftover = abs(rem) - mag
            if 0 < leftover < min_step and abs(rem) <= max_step * 2:
                mag = abs(rem) / 2.0
            step_val = int(round(math.copysign(mag, rem)))
            if abs(step_val) < min_step:
                break
            steps.append((step_val, 0) if axis == "x" else (0, step_val))
            rem -= step_val
    return steps


def plan_arm_trajectory(current_pos, target_pos, fallback_delta: tuple[int, int],
                        order: str = "xy", max_step: int = ARM_STEP_MAX_MM) -> list[tuple[int, int]]:
    """根据当前机械臂位置规划到目标位姿的安全分段轨迹（无位置反馈时回退相对增量）。

    order:
      - 'xy': 先前后伸缩，再上下升降（伸臂抓地时先伸出避开车身再下压）
      - 'yx': 先上下升降，再前后伸缩（抓起后先垂直抬离地面再回缩）
    """
    if (isinstance(current_pos, (list, tuple)) and len(current_pos) >= 2
            and current_pos[0] is not None and current_pos[1] is not None):
        dx = float(target_pos[0]) - float(current_pos[0])
        dy = float(target_pos[1]) - float(current_pos[1])
    else:
        dx, dy = float(fallback_delta[0]), float(fallback_delta[1])

    sx = chunk_arm_delta(dx, 0, max_step=max_step)
    sy = chunk_arm_delta(0, dy, max_step=max_step)
    return (sx + sy) if order == "xy" else (sy + sx)


def select_grasp_target(items: list[dict], prev_center: Optional[tuple[float, float]] = None,
                        img_w: int = 640) -> tuple[Optional[dict], Optional[dict]]:
    """从过滤后的检测列表中选择最佳可抓取目标。

    返回 (graspable_target, non_graspable_alert)：
    - 优先选择 graspable=True 且 zone in ('grasp_ready', 'ground_target') 的目标；
    - 若存在上一帧跟踪中心 prev_center，在同级优先级内偏好空间连续的目标防跳变；
    - 若全为大件/不可抓告警目标，返回 (None, top_alert)，禁止伸爪。
    """
    graspable = [
        it for it in items
        if it.get("graspable") and it.get("zone") in ("grasp_ready", "ground_target")
    ]
    if graspable:
        if prev_center is not None:
            px, py = prev_center
            def _track_key(it):
                x1, y1, x2, y2 = it["box"]
                cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                shift = math.hypot(cx - px, cy - py) / max(float(img_w), 1.0)
                d = float(it["dist_m"]) if it.get("dist_m") is not None else 99.0
                zone_rank = 0 if it.get("zone") == "grasp_ready" else 1
                return (zone_rank, round(shift, 2) if shift > 0.20 else 0.0, d, -float(it.get("score", 0.0)))
            graspable.sort(key=_track_key)
        return graspable[0], None

    alerts = [it for it in items if it.get("zone") == "alert_large"]
    if alerts:
        return None, alerts[0]
    return None, None


def compute_visual_servo_step(target: dict, img_w: int = 640, img_h: int = 360,
                              target_dist_m: float = TARGET_GRASP_DIST_M,
                              du_tol: float = ALIGN_DU_TOL,
                              dist_min: float = GRASP_DIST_MIN_M,
                              dist_max: float = GRASP_DIST_MAX_M) -> dict:
    """根据目标框与标定融合距离计算单步视觉伺服控制量。

    返回字典:
      {
        "aligned": bool,          # 是否已进入 Z3 C3 安全抓取包络
        "action": "grasp"|"yaw"|"strafe"|"approach"|"backoff"|"no_distance",
        "du_norm": float,         # 有符号水平偏移 (cx - W/2)/W，正=偏右，负=偏左
        "yaw_err_deg": float,     # 目标偏角（度，正=偏右）
        "dist_m": float|None,
        "move": {"x", "y", "z", "speed", "z_speed"} | None,
        "reason": str,
      }
    """
    x1, y1, x2, y2 = [float(v) for v in target["box"]]
    cx = (x1 + x2) / 2.0
    du_norm = round((cx - img_w / 2.0) / max(float(img_w), 1.0), 4)
    f_px = F_PX_640 * (float(img_w) / 640.0)
    yaw_err_deg = round(math.degrees(math.atan2(cx - img_w / 2.0, f_px)), 2)
    dist = target.get("dist_m")
    if dist is None or float(dist) <= 0:
        return {
            "aligned": False, "action": "no_distance", "du_norm": du_norm,
            "yaw_err_deg": yaw_err_deg, "dist_m": None, "move": None,
            "reason": "目标缺少有效融合距离，禁止盲目靠近",
        }
    dist_m = float(dist)

    # 1) 水平对准优先：先让物体落入机械爪正前方中心窗口
    if abs(du_norm) > du_tol:
        if dist_m > STRAFE_SWITCH_DIST_M:
            # 远距离用原地旋转对准：目标偏右 (yaw_err_deg>0) -> 右转 (z<0)
            turn_mag = max(4.0, min(30.0, abs(yaw_err_deg) * 0.75))
            z_deg = round(-math.copysign(turn_mag, yaw_err_deg), 1)
            return {
                "aligned": False, "action": "yaw", "du_norm": du_norm,
                "yaw_err_deg": yaw_err_deg, "dist_m": dist_m,
                "move": {"x": 0.0, "y": 0.0, "z": z_deg, "speed": 0.22, "z_speed": 45.0},
                "reason": f"水平偏差 {du_norm:+.3f}（{yaw_err_deg:+.1f}°），转向 z={z_deg:+.1f}°",
            }
        # 近距离用麦轮横移精对准，避免原地旋转把近处物体甩出视野：目标偏右 (du>0) -> 右移 (y>0)
        lat_raw = abs(du_norm) * dist_m * 1.45
        lat_mag = max(0.04, min(0.20, lat_raw))
        y_m = round(math.copysign(lat_mag, du_norm), 3)
        return {
            "aligned": False, "action": "strafe", "du_norm": du_norm,
            "yaw_err_deg": yaw_err_deg, "dist_m": dist_m,
            "move": {"x": 0.0, "y": y_m, "z": 0.0, "speed": 0.20, "z_speed": 45.0},
            "reason": f"近距水平偏差 {du_norm:+.3f}，麦轮横移 y={y_m:+.3f}m",
        }

    # 2) 纵向距离对准：进入 [dist_min, dist_max]
    if dist_m > dist_max:
        err_d = dist_m - target_dist_m
        # 阻尼增益 0.65，防止单步冲过头；距离接近时缩小步长
        step_x = round(max(0.06, min(0.35, err_d * 0.65)), 3)
        spd = 0.20 if dist_m < 0.65 else 0.26
        return {
            "aligned": False, "action": "approach", "du_norm": du_norm,
            "yaw_err_deg": yaw_err_deg, "dist_m": dist_m,
            "move": {"x": step_x, "y": 0.0, "z": 0.0, "speed": spd, "z_speed": 45.0},
            "reason": f"当前距离 {dist_m:.2f}m > {dist_max:.2f}m，缓速前进 {step_x:.2f}m",
        }

    if dist_m < dist_min:
        back_x = round(-max(0.06, min(0.18, (target_dist_m - dist_m) * 0.75)), 3)
        return {
            "aligned": False, "action": "backoff", "du_norm": du_norm,
            "yaw_err_deg": yaw_err_deg, "dist_m": dist_m,
            "move": {"x": back_x, "y": 0.0, "z": 0.0, "speed": 0.18, "z_speed": 45.0},
            "reason": f"目标过近 {dist_m:.2f}m < {dist_min:.2f}m，轻微后退 {back_x:.2f}m 留出伸臂空间",
        }

    # 3) 已完全进入安全抓取包络
    return {
        "aligned": True, "action": "grasp", "du_norm": du_norm,
        "yaw_err_deg": yaw_err_deg, "dist_m": dist_m, "move": None,
        "reason": f"已对准目标（dist={dist_m:.2f}m, du={du_norm:+.3f}），满足抓取包络",
    }


def annotate_servo_frame(jpg_bytes: bytes, items: list[dict], target: Optional[dict],
                         phase: str, banner: str) -> Optional[bytes]:
    """在当前帧上叠加目标框、中心准星、水平偏差与阶段标签，供网页实时展示。"""
    if not jpg_bytes:
        return None
    img = cv2.imdecode(np.frombuffer(jpg_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    cx_mid = w // 2
    # 中心准星与安全对齐带（±ALIGN_DU_TOL）
    band = int(w * ALIGN_DU_TOL)
    cv2.line(img, (cx_mid, 0), (cx_mid, h), (180, 180, 180), 1)
    cv2.line(img, (cx_mid - band, 0), (cx_mid - band, h), (80, 140, 80), 1)
    cv2.line(img, (cx_mid + band, 0), (cx_mid + band, h), (80, 140, 80), 1)

    for it in items[:10]:
        x1, y1, x2, y2 = [int(v) for v in it["box"]]
        is_sel = target is not None and it["box"] == target["box"] and it.get("label") == target.get("label")
        if is_sel:
            col, thick = (0, 255, 0), 3
        elif it.get("zone") == "alert_large":
            col, thick = (0, 165, 255), 2
        else:
            col, thick = (255, 190, 60), 1
        cv2.rectangle(img, (x1, y1), (x2, y2), col, thick)
        lbl = f"{it.get('label', '')} {it.get('score', 0):.2f}"
        if it.get("dist_m") is not None:
            lbl += f" {it['dist_m']:.2f}m"
        if is_sel:
            lbl = "[TARGET] " + lbl
            tx = int((x1 + x2) / 2)
            ty = int((y1 + y2) / 2)
            cv2.arrowedLine(img, (cx_mid, ty), (tx, ty), (0, 255, 255), 2, tipLength=0.25)
        cv2.putText(img, lbl, (max(4, x1), max(18, y1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, col, 1, cv2.LINE_AA)

    cv2.rectangle(img, (0, 0), (w, 28), (20, 24, 32), -1)
    cv2.putText(img, f"[{phase}] {banner}"[:86], (8, 19),
                cv2.FONT_HERSHEY_SIMPLEX, 0.50, (240, 245, 255), 1, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return buf.tobytes() if ok else None


class TargetMismatch(Exception):
    """Stopped before acting on a different or unverified target after recovery."""


class AutoGraspController:
    """单任务自主识别-对准-夹取执行器（所有依赖均可注入以便单测与回放）。"""

    def __init__(self, ctrl_fn: Callable, frame_fn: Callable, detect_fn: Callable,
                 shot_dir: str, root_dir: str,
                 sleep_fn: Callable[[float], None] = time.sleep,
                 on_update: Optional[Callable[[dict], None]] = None):
        auto = AutonomousControl(ctrl_fn, frame_fn)
        self.autonomy = auto
        self.ctrl_fn = auto.command
        self.frame_fn = auto.frame
        self.detect_fn = detect_fn
        self.shot_dir = shot_dir
        self.root_dir = root_dir
        self.sleep_fn = sleep_fn
        self.on_update = on_update
        self.cancel_event = threading.Event()
        os.makedirs(self.shot_dir, exist_ok=True)

    def cancel(self):
        self.cancel_event.set()
        try:
            self.ctrl_fn("/stop", "POST", None)
        except Exception:
            pass

    def _emit(self, state: dict, phase: str, msg: str, **extra):
        state["phase"] = phase
        state["message"] = msg
        state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry = {"ts": state["updated_at"], "phase": phase, "msg": msg, **extra}
        state["steps"].append(entry)
        if self.on_update:
            try:
                self.on_update(dict(state))
            except Exception:
                pass

    def _save_shot(self, name: str, jpg_bytes: Optional[bytes], state: dict) -> Optional[str]:
        if not jpg_bytes:
            return None
        path = os.path.join(self.shot_dir, name)
        with open(path, "wb") as f:
            f.write(jpg_bytes)
        rel = os.path.relpath(path, self.root_dir).replace("\\", "/")
        state["latest_shot"] = rel
        state["shots"].append(rel)
        return rel

    def _check_alive(self, state: dict, mode: str) -> tuple[bool, dict]:
        """每步动作前核查取消信号、急停、连接与电量。"""
        if self.cancel_event.is_set():
            self._emit(state, "ABORTED", "任务已由用户取消并停车")
            state["status"] = "aborted"
            return False, {}
        st = self.ctrl_fn("/state", "GET", None)
        state["robot_state"] = {
            "mode": st.get("mode"), "battery": st.get("battery"),
            "arm_pos": st.get("arm_pos"), "gripper_status": st.get("gripper_status"),
            "estop": st.get("estop"),
        }
        if not st.get("connected"):
            self._emit(state, "FAILED", "机器人连接已断开，安全中止")
            state["status"] = "failed"
            return False, st
        if st.get("estop"):
            self._emit(state, "ABORTED", "检测到急停（E-Stop），立即中止自主抓取")
            state["status"] = "aborted"
            return False, st
        if mode == "real" and st.get("battery") is not None and st["battery"] < 25:
            self._emit(state, "ABORTED", f"电量过低（{st['battery']}% < 25%），拒绝继续动作")
            state["status"] = "aborted"
            return False, st
        return True, st

    def _execute_arm_chunks(self, chunks: list[tuple[int, int]], state: dict, mode: str,
                            dry_run: bool, label: str) -> bool:
        for idx, (dx, dy) in enumerate(chunks, 1):
            ok, _ = self._check_alive(state, mode)
            if not ok:
                return False
            if dry_run:
                self._emit(state, "GRASP", f"[dry-run] {label} {idx}/{len(chunks)}: dx={dx}mm, dy={dy}mm",
                           arm={"x_mm": dx, "y_mm": dy})
            else:
                self.ctrl_fn("/arm", "POST", {"x_mm": dx, "y_mm": dy, "wait": True})
                self._emit(state, "GRASP", f"{label} {idx}/{len(chunks)}: dx={dx}mm, dy={dy}mm",
                           arm={"x_mm": dx, "y_mm": dy})
                self.sleep_fn(0.20)
        return True

    def execute_grasp_sequence(self, state: dict, mode: str, dry_run: bool = False,
                               power: int = 80, lift_after: bool = True,
                               tracker: Optional[action_witness.WitnessTracker] = None) -> bool:
        """执行安全分段夹取序列：张爪 → 前伸 → 下压 → 夹紧 → 抬升回缩。"""
        ok, st = self._check_alive(state, mode)
        if not ok:
            return False
        cur_arm = st.get("arm_pos")

        # 1) 张开机械爪
        if dry_run:
            self._emit(state, "GRASP", f"[dry-run] 张开机械爪（power={power}）")
        else:
            self.ctrl_fn("/grab", "POST", {"action": "open", "power": power})
            self._emit(state, "GRASP", f"张开机械爪（power={power}）")
            self.sleep_fn(0.85)
        if tracker is not None:
            tracker.mark_gripper_closed(False)

        # 2) 前伸再下压到地面目标位置（xy 顺序防撞机身）
        reach_chunks = plan_arm_trajectory(
            cur_arm, ARM_GRASP_POS, fallback_delta=(110, -90), order="xy"
        )
        if tracker is not None and reach_chunks:
            tracker.mark_arm_extended(True)
        if not self._execute_arm_chunks(reach_chunks, state, mode, dry_run, "前伸下压机械臂"):
            return False

        # 3) 闭合机械爪夹取
        ok, _ = self._check_alive(state, mode)
        if not ok:
            return False
        if dry_run:
            self._emit(state, "GRASP", f"[dry-run] 闭合机械爪夹取（power={power}）")
        else:
            res = self.ctrl_fn("/grab", "POST", {"action": "close", "power": power})
            g_status = res.get("gripper_status") if isinstance(res, dict) else None
            self._emit(state, "GRASP", f"闭合机械爪夹取（power={power}）",
                       gripper_status=g_status)
            if tracker is not None:
                tracker.mark_gripper_closed(True)
            # 若真机明确回报机械爪未合拢（仍为 open/error），触发失败回滚，禁止半伸爪离开
            if g_status in ("open", "error", "failed"):
                self._emit(state, "FAILED", f"机械爪未正常合拢（gripper_status={g_status}），触发安全回滚")
                state["status"] = "grasp_failed"
                return False
            self.sleep_fn(1.25)

        # 4) 抬升并回缩至稳定携带姿态（yx 顺序：先离地再回收）
        if lift_after:
            ok, st2 = self._check_alive(state, mode)
            if not ok:
                return False
            lift_src = ARM_GRASP_POS if dry_run else st2.get("arm_pos")
            lift_chunks = plan_arm_trajectory(
                lift_src, ARM_CARRY_POS, fallback_delta=(-90, 95), order="yx"
            )
            if not self._execute_arm_chunks(lift_chunks, state, mode, dry_run, "抬升回缩机械臂"):
                return False
            if tracker is not None:
                tracker.mark_arm_extended(False)

        return True

    def run(self, query: str, prompt: str, surface: str = "tile",
            max_dist_m: float = 2.2, max_iters: int = 8,
            scan_if_missing: bool = True, confirm_real: bool = False,
            dry_run: bool = False, power: int = 80,
            drop_after: bool = False) -> dict:
        """执行端到端「识别 → 对准靠近 → Z3 安全门控 → 夹取抬升（可选放下）」主循环。"""
        state = {
            "status": "running",
            "phase": "PRECHECK",
            "query": query,
            "prompt": prompt,
            "surface": surface,
            "dry_run": dry_run,
            "mode": None,
            "message": "初始化自主抓取任务",
            "target": None,
            "z3_checks": [],
            "steps": [],
            "shots": [],
            "latest_shot": None,
            "iters_used": 0,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "finished_at": None,
            "robot_state": {},
        }

        try:
            st0 = self.ctrl_fn("/state", "GET", None)
            mode = st0.get("mode") or "replay"
            state["mode"] = mode
            if not st0.get("connected"):
                self._emit(state, "FAILED", "机器人未连接（请先连接真机或 replay）")
                state["status"] = "failed"
                return state
            if st0.get("estop"):
                self._emit(state, "ABORTED", "当前处于急停状态，拒绝启动自主抓取")
                state["status"] = "aborted"
                return state
            if mode == "real" and not dry_run and not confirm_real:
                self._emit(state, "ABORTED", "真机自主抓取需现场确认：请勾选 confirm_real=true")
                state["status"] = "aborted"
                return state
            if mode == "real" and st0.get("battery") is not None:
                if st0["battery"] < 25:
                    self._emit(state, "ABORTED", f"电量过低（{st0['battery']}% < 25%），拒绝启动")
                    state["status"] = "aborted"
                    return state
                if st0["battery"] <= 40:
                    self._emit(state, "PRECHECK",
                               f"注意：当前电量 {st0['battery']}% ≤ 40%，机械臂可能触发低电保护（建议 >80%）")

            self._emit(state, "PRECHECK",
                       f"前置自检通过（mode={mode}, surface={surface}, dry_run={dry_run}）")

            # 动作前状态见证（Trial by Trace + UndoBench）
            witness = action_witness.capture_pre_action_witness(
                action_kind="auto_grasp",
                robot_state=st0,
                meta={"query": query, "surface": surface, "mode": mode, "dry_run": dry_run},
            )
            tracker = action_witness.WitnessTracker(witness)
            state["witness"] = witness.to_dict()
            state["undo"] = None

            def _rollback(why: str):
                undo_res = tracker.undo(
                    self.ctrl_fn, reason=why, dry_run=dry_run, sleep_fn=self.sleep_fn
                )
                state["undo"] = undo_res
                self._emit(state, "UNDO",
                           f"执行确定性安全回滚（{why}，undo_verified={undo_res.get('undo_verified')}）",
                           undo=undo_res)
                return undo_res

            # -------- Phase 1: SEARCH（可选原地左右小幅扫视寻找目标） --------
            prev_center = None
            scan_angles = [0.0] + ([25.0, -50.0, 25.0] if (scan_if_missing and mode == "real" and not dry_run) else [])
            found_once = False
            for s_idx, scan_z in enumerate(scan_angles):
                ok, _ = self._check_alive(state, mode)
                if not ok:
                    return state
                if s_idx > 0 and abs(scan_z) >= 1.0:
                    self._emit(state, "SEARCH", f"当前视野未找到目标，小幅扫视 z={scan_z:+.0f}°")
                    self.ctrl_fn("/move", "POST", {"x": 0.0, "y": 0.0, "z": scan_z, "speed": 0.22, "z_speed": 45.0})
                    self.sleep_fn(0.35)
                jpg = self.frame_fn()
                items, filtered = self.detect_fn(jpg, prompt, max_dist_m)
                target, alert_it = select_grasp_target(items, prev_center=prev_center)
                ann = annotate_servo_frame(jpg, items, target, "SEARCH",
                                           f"found={len(items)} bg_filtered={len(filtered)}")
                self._save_shot(f"search_{s_idx:02d}.jpg", ann or jpg, state)
                if target is not None:
                    found_once = True
                    x1, y1, x2, y2 = target["box"]
                    prev_center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
                    state["target"] = target
                    self._emit(state, "SEARCH",
                               f"锁定前景目标：{target['label']}（score={target['score']}, "
                               f"dist={target.get('dist_m')}m, zone={target.get('zone')}，滤除背景 {len(filtered)} 个）",
                               target=target)
                    break
                if alert_it is not None:
                    state["target"] = alert_it
                    self._emit(state, "ABORTED",
                               f"检出目标为不可抓大件/障碍物（{alert_it['label']}，宽约 {alert_it.get('est_width_cm')}cm），已按安全策略仅告警不伸爪",
                               alert_target=alert_it)
                    state["status"] = "non_graspable"
                    return state

            if not found_once:
                self._emit(state, "FAILED", f"未在前景有效距离（≤{max_dist_m}m）内发现可抓取目标「{query}」")
                state["status"] = "not_found"
                return state

            # -------- Phase 2: VISUAL_SERVO_ALIGN（闭环视觉伺服对准与缓速靠近） --------
            aligned = False
            lost_streak = 0
            last_dist = state["target"].get("dist_m")
            last_img_w = 640.0

            for it_idx in range(1, max_iters + 1):
                ok, st_now = self._check_alive(state, mode)
                if not ok:
                    return state
                state["iters_used"] = it_idx

                jpg = self.frame_fn()
                img_arr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR) if jpg else None
                img_h, img_w = (img_arr.shape[:2] if img_arr is not None else (360, 640))
                last_img_w = float(img_w)
                items, filtered = self.detect_fn(jpg, prompt, max_dist_m)
                target, alert_it = select_grasp_target(items, prev_center=prev_center, img_w=img_w)

                if target is None:
                    if alert_it is not None:
                        self._emit(state, "ABORTED",
                                   f"靠近后识别为大件/不可抓（{alert_it['label']}），安全中止抓取",
                                   alert_target=alert_it)
                        state["status"] = "non_graspable"
                        return state
                    lost_streak += 1
                    ann = annotate_servo_frame(jpg, items, None, f"ALIGN-{it_idx}", f"target lost ({lost_streak}/2)")
                    self._save_shot(f"align_{it_idx:02d}.jpg", ann or jpg, state)
                    if lost_streak >= 2:
                        self._emit(state, "FAILED", "视觉伺服连续 2 帧丢失目标，安全停车中止")
                        state["status"] = "lost_target"
                        _rollback("visual_servo_lost_target")
                        return state
                    if not dry_run and mode == "real" and last_dist is not None and last_dist <= 0.42:
                        self._emit(state, "ALIGN", "近距目标疑似滑出画面底边，轻退 0.08m 重新找回")
                        self.ctrl_fn("/move", "POST", {"x": -0.08, "y": 0.0, "z": 0.0, "speed": 0.16, "z_speed": 45.0})
                        self.sleep_fn(0.35)
                    else:
                        self._emit(state, "ALIGN", "单帧未命中目标，等待下一帧复核")
                        self.sleep_fn(0.25)
                    continue

                lost_streak = 0
                x1, y1, x2, y2 = target["box"]
                prev_center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
                last_dist = target.get("dist_m")
                state["target"] = target

                servo = compute_visual_servo_step(target, img_w=img_w, img_h=img_h)
                ann = annotate_servo_frame(jpg, items, target, f"ALIGN-{it_idx}",
                                           f"{servo['action']} d={servo['dist_m']}m du={servo['du_norm']:+.2f}")
                self._save_shot(f"align_{it_idx:02d}.jpg", ann or jpg, state)

                if servo["action"] == "no_distance":
                    self._emit(state, "FAILED", servo["reason"])
                    state["status"] = "failed"
                    return state

                if servo["aligned"]:
                    aligned = True
                    self._emit(state, "ALIGN", f"第 {it_idx} 轮视觉伺服对准完成：{servo['reason']}", servo=servo)
                    break

                mv = servo["move"]
                # 移动前做 Z3 C0-C5 安全契约校验（前进方向必须严格满足制动包络）
                qsize = int((st_now.get("queue") or {}).get("size", 0))
                batt = st_now.get("battery")
                z3_params = {
                    "d_pred": servo["dist_m"],
                    "speed_m_s": mv["speed"] if mv["x"] > 0 else 0.0,
                    "latency_s": 0.25,
                    "battery_pct": batt if batt is not None else 100,
                    "estop": bool(st_now.get("estop", False)),
                    "queue_size": qsize,
                    "x": mv["x"], "y": mv["y"],
                }
                z3_res = z3v.verify(z3_params, surface=surface, action="move")
                state["z3_checks"].append({"iter": it_idx, "action": "move", **z3_res})
                if mv["x"] > 0 and not z3_res["ok"]:
                    self._emit(state, "ABORTED",
                               f"Z3 移动安全契约拒绝前进：{z3_res['unsat_core']}（d={servo['dist_m']}m）",
                               z3=z3_res)
                    state["status"] = "z3_rejected"
                    return state

                if dry_run:
                    self._emit(state, "ALIGN",
                               f"[dry-run] 第 {it_idx} 轮规划动作：{servo['reason']}",
                               servo=servo, z3=z3_res)
                    # dry_run 模式仅规划并展示首轮伺服指令，避免静态画面空转
                    aligned = True
                    break

                self.ctrl_fn("/move", "POST", mv)
                if abs(float(mv.get("y", 0.0))) > 1e-3:
                    tracker.record_lateral(
                        "right" if float(mv["y"]) > 0 else "left",
                        abs(float(mv["y"])),
                        float(mv.get("speed", 0.20)),
                    )
                self._emit(state, "ALIGN", f"第 {it_idx} 轮执行：{servo['reason']}", servo=servo, z3=z3_res)

                # 回放模式下帧为历史循环静态图，不会随底盘指令产生真实位移：演练 1 轮伺服后直接进入抓取演示
                if mode == "replay":
                    self._emit(state, "ALIGN",
                               "回放模式画面为历史静态帧（无法产生真实物理位移），已演练对准指令并转入夹取序列验证")
                    aligned = True
                    break

                self.sleep_fn(0.35)

            if not aligned:
                self._emit(state, "FAILED", f"在 {max_iters} 轮视觉伺服内未收敛至抓取包络，已安全停车")
                state["status"] = "align_timeout"
                return state

            # -------- Phase 3: Z3_GRASP_GATE（夹取前形式化安全门控 C0/C3/C4/C5） --------
            ok, st_grab = self._check_alive(state, mode)
            if not ok:
                return state
            cur_t = state["target"]
            du_final = 0.0
            if cur_t and cur_t.get("box"):
                bx1, _, bx2, _ = cur_t["box"]
                du_final = round(((bx1 + bx2) / 2.0 - last_img_w / 2.0) / max(last_img_w, 1.0), 4)
            # 回放演示或 dry_run 时静态帧未真实移动，校验记录真实当前参数；真机模式严格强制 SAT 才准伸爪
            grab_params = {
                "d_pred": cur_t.get("dist_m") if cur_t else None,
                "du_px": du_final,
                "arm_dx_mm": ARM_STEP_MAX_MM,
                "battery_pct": st_grab.get("battery") if st_grab.get("battery") is not None else 100,
                "estop": bool(st_grab.get("estop", False)),
                "queue_size": int((st_grab.get("queue") or {}).get("size", 0)),
                "x": 0.0, "y": 0.0,
            }
            z3_grab = z3v.verify(grab_params, surface=surface, action="grab")
            tracker.update_z3_verdict(z3_grab)
            state["witness"] = tracker.witness.to_dict()
            state["z3_checks"].append({"iter": "grasp", "action": "grab", **z3_grab})
            if mode == "real" and not dry_run and not z3_grab["ok"]:
                self._emit(state, "ABORTED",
                           f"Z3 抓取安全契约拒绝伸爪：{z3_grab['unsat_core']}（d={grab_params['d_pred']}m, du={du_final:+.3f}）",
                           z3=z3_grab)
                state["status"] = "z3_rejected"
                _rollback("z3_grab_rejected")
                return state
            self._emit(state, "Z3_GATE",
                       f"抓取安全门控：status={z3_grab['status']} backend={z3_grab['backend']}"
                       + ("（replay 演示放行）" if (mode == "replay" and not z3_grab["ok"]) else ""),
                       z3=z3_grab)

            # -------- Phase 4: GRASP_SEQUENCE（安全分段夹取与抬升） --------
            if not self.execute_grasp_sequence(state, mode, dry_run=dry_run, power=power,
                                               lift_after=True, tracker=tracker):
                _rollback(f"grasp_sequence_failed:{state.get('status')}")
                return state

            # -------- Phase 5: POST_VERIFY（抓后留证与可选放下） --------
            jpg_after = self.frame_fn()
            st_after = self.ctrl_fn("/state", "GET", None)
            ann_after = annotate_servo_frame(jpg_after, [], None, "VERIFY",
                                             f"gripper={st_after.get('gripper_status')} arm={st_after.get('arm_pos')}")
            self._save_shot("after_grasp.jpg", ann_after or jpg_after, state)
            self._emit(state, "VERIFY",
                       f"夹取抬升完成（gripper_status={st_after.get('gripper_status')}, arm_pos={st_after.get('arm_pos')}）")

            if drop_after:
                if not self.execute_release_sequence(state, mode, dry_run=dry_run, power=power):
                    return state

            state["status"] = "finished"
            self._emit(state, "DONE",
                       f"自主识别夹取任务完成（mode={mode}, dry_run={dry_run}）")
            return state

        except TargetMismatch as exc:
            state["status"] = "aborted"
            self._emit(state, "ABORTED", str(exc))
            return state
        except AutonomyBlocked as exc:
            # No autonomous undo, retreat or release after losing visual feedback.
            state.update(exc.result(), last_manipulation=self.autonomy.last_manipulation)
            self._emit(state, "ABORTED", str(exc), reason_code=exc.code)
            return state
        except Exception as e:
            state["status"] = "failed"
            self._emit(state, "FAILED", f"执行异常：{e!r}")
            try:
                self.ctrl_fn("/stop", "POST", None)
            except Exception:
                pass
            return state
        finally:
            state["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    def execute_release_sequence(self, state: dict, mode: str, dry_run: bool = False,
                                 power: int = 80) -> bool:
        """安全放下已抓取物体并回收到巡检平视姿态。"""
        ok, st = self._check_alive(state, mode)
        if not ok:
            return False
        drop_chunks = plan_arm_trajectory(
            st.get("arm_pos"), ARM_DROP_POS, fallback_delta=(80, -90), order="xy"
        )
        if not self._execute_arm_chunks(drop_chunks, state, mode, dry_run, "前伸下放机械臂"):
            return False

        ok, _ = self._check_alive(state, mode)
        if not ok:
            return False
        if dry_run:
            self._emit(state, "RELEASE", f"[dry-run] 张开机械爪放下物体（power={power}）")
        else:
            self.ctrl_fn("/grab", "POST", {"action": "open", "power": power})
            self._emit(state, "RELEASE", f"张开机械爪放下物体（power={power}）")
            self.sleep_fn(0.85)

        ok, st2 = self._check_alive(state, mode)
        if not ok:
            return False
        home_src = ARM_DROP_POS if dry_run else st2.get("arm_pos")
        home_chunks = plan_arm_trajectory(
            home_src, ARM_PATROL_POS, fallback_delta=(-110, 88), order="yx"
        )
        if not self._execute_arm_chunks(home_chunks, state, mode, dry_run, "收回至巡检平视姿态"):
            return False
        return True
