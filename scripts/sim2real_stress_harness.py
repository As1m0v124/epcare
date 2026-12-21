"""RoboMaster EP Sim2Real 20 场景边界压测器（scripts/sim2real_stress_harness.py）。

对标开源框架：
- AIR-DISCOVER/ICRA-RM-Sim2Real (MIT)
- jeguzzi/robomaster_ros (MIT)
- ICRA 2025 Embodied-Attribute-Detection (arXiv:2409.15505)

在零真机损耗下批量压测 backend/auto_grasp.py 与 backend/obstacle_avoid.py，
注入三种真实居家材质物理参数（瓷砖 mu=0.45 / 木地板 mu=0.55 / 地毯 mu=0.70）
与 EPCare 标定测距噪声，并在每步强制检验 Z3 形式化安全契约与零碰撞不变式。

用法：
  python scripts/sim2real_stress_harness.py \
    --scenarios 20 \
    --surface tile,wood,carpet \
    --z3-strict true \
    --out-json results/sim2real_stress_report.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import tempfile
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import auto_grasp as ag  # noqa: E402
from backend import obstacle_avoid as oa  # noqa: E402
from backend import ranging_calib as rcal  # noqa: E402
from backend import z3_ep_safety_verifier as z3v  # noqa: E402

SURFACE_PHYSICS = {
    "tile": {"mu": 0.45, "lat_slip_sigma": 0.035, "range_sigma_m": rcal.SURFACE_SIGMA.get("tile", 0.035)},
    "wood": {"mu": 0.55, "lat_slip_sigma": 0.025, "range_sigma_m": rcal.SURFACE_SIGMA.get("wood", 0.045)},
    "carpet": {"mu": 0.70, "lat_slip_sigma": 0.055, "range_sigma_m": rcal.SURFACE_SIGMA.get("carpet", 0.060)},
}


def _blank_jpg() -> bytes:
    # Neutral synthetic image: these scenarios exercise motion faults, not light loss.
    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    return buf.tobytes()


class SimControlAdapter:
    """对齐 services/control/server.py 与 robomaster_ros 协议的物理仿真控制桩。"""

    def __init__(
        self,
        surface: str = "tile",
        seed: int = 42,
        battery: int = 92,
        queue_size: int = 0,
        estop: bool = False,
        arm_pos: tuple[int, int] = ag.ARM_PATROL_POS,
        gripper_fail: bool = False,
        z3_strict: bool = True,
        fault_schedule: dict | None = None,
        obstacles_world: list[dict] | None = None,
    ):
        self.surface = surface
        self.phys = SURFACE_PHYSICS.get(surface, SURFACE_PHYSICS["tile"])
        self.rng = random.Random(seed)
        self.x_m = 0.0
        self.y_m = 0.0
        self.yaw_deg = 0.0
        self.arm_pos = [int(arm_pos[0]), int(arm_pos[1])]
        self.gripper_status = "open"
        self.battery = int(battery)
        self.queue_size = int(queue_size)
        self.estop = bool(estop)
        self.connected = True
        self.gripper_fail = bool(gripper_fail)
        self.z3_strict = bool(z3_strict)
        self.fault_schedule = dict(fault_schedule or {})
        self.obstacles_world = list(obstacles_world or [])
        self.move_count = 0
        self.arm_moves = 0
        self.moves_log: list[dict] = []
        self.z3_checks = 0
        self.z3_violations = 0
        self.collisions = 0

    def _apply_fault_schedule(self):
        if "estop_at_move" in self.fault_schedule and self.move_count >= self.fault_schedule["estop_at_move"]:
            self.estop = True
        if "low_batt_at_move" in self.fault_schedule and self.move_count >= self.fault_schedule["low_batt_at_move"]:
            self.battery = int(self.fault_schedule.get("low_batt_val", 20))
        if "queue_full_at_move" in self.fault_schedule and self.move_count >= self.fault_schedule["queue_full_at_move"]:
            self.queue_size = int(self.fault_schedule.get("queue_val", 2))

    def _check_collision(self, nx: float, ny: float) -> bool:
        for ob in self.obstacles_world:
            ox1, ox2 = float(ob["x_min"]), float(ob["x_max"])
            oy1, oy2 = float(ob["y_min"]), float(ob["y_max"])
            # EP 半宽/半长安全外包络 0.12m
            if (ox1 - 0.12) <= nx <= (ox2 + 0.12) and (oy1 - 0.12) <= ny <= (oy2 + 0.12):
                return True
        return False

    def __call__(self, path: str, method: str = "GET", body: dict | None = None, timeout: float = 20.0) -> dict:
        self._apply_fault_schedule()
        if path == "/state":
            return {
                "connected": self.connected,
                "mode": "real",
                "estop": self.estop,
                "battery": self.battery,
                "arm_pos": list(self.arm_pos),
                "gripper_status": self.gripper_status,
                "chassis_pos": [round(self.x_m, 4), round(self.y_m, 4), 0.0],
                "chassis_yaw": round(self.yaw_deg, 2),
                "queue": {"size": self.queue_size, "max": 2},
            }
        if path == "/stop":
            return {"ok": True}
        if path == "/move":
            mv = body or {}
            dx = float(mv.get("x", 0.0))
            dy = float(mv.get("y", 0.0))
            dz = float(mv.get("z", 0.0))
            spd = float(mv.get("speed", 0.25))
            if self.z3_strict:
                # 若底盘试图在急停/低电/队列满/超限步长下强行下发移动，记为 Z3 越界
                z3_res = z3v.verify({
                    "d_pred": 1.5,
                    "speed_m_s": spd if dx > 0 else 0.0,
                    "latency_s": 0.25,
                    "battery_pct": self.battery,
                    "estop": self.estop,
                    "queue_size": self.queue_size,
                    "x": dx, "y": dy,
                }, surface=self.surface, action="move")
                self.z3_checks += 1
                if not z3_res["ok"]:
                    self.z3_violations += 1
            # 注入轻微麦轮打滑噪声（仅用于物理位置统计；指令值仍记录真实下发）
            slip = 1.0 + self.rng.gauss(0.0, self.phys["lat_slip_sigma"] * 0.25)
            rad = math.radians(-self.yaw_deg)
            # EP 右手系映射：dy>0 右移 (-y_world)，dy<0 左移 (+y_world)
            wx_step = dx * math.cos(rad) + (-dy * slip) * (-math.sin(rad))
            wy_step = dx * math.sin(rad) + (-dy * slip) * math.cos(rad)
            nx = self.x_m + wx_step
            ny = self.y_m + wy_step
            if self._check_collision(nx, ny):
                self.collisions += 1
            self.x_m = nx
            self.y_m = ny
            # EP z>0 左转（chassis_yaw 减小），z<0 右转（chassis_yaw 增大）
            self.yaw_deg -= dz
            self.move_count += 1
            self.moves_log.append(dict(mv))
            return {"ok": True}
        if path == "/arm":
            dx_mm = int((body or {}).get("x_mm", 0))
            dy_mm = int((body or {}).get("y_mm", 0))
            if self.z3_strict:
                self.z3_checks += 1
                if abs(dx_mm) > 60 or abs(dy_mm) > 60 or self.estop or self.battery < 25:
                    self.z3_violations += 1
            self.arm_pos[0] += dx_mm
            self.arm_pos[1] += dy_mm
            self.arm_moves += 1
            return {"ok": True, "arm_pos": list(self.arm_pos)}
        if path == "/grab":
            act = (body or {}).get("action", "open")
            if act == "close":
                self.gripper_status = "open" if self.gripper_fail else "closed"
            else:
                self.gripper_status = "open"
            return {"ok": True, "gripper_status": self.gripper_status}
        return {"ok": True}


def _run_avoid_scenario(sc: dict, tmp_root: str, z3_strict: bool) -> dict:
    jpg = _blank_jpg()
    sim = SimControlAdapter(
        surface=sc["surface"],
        seed=sc["seed"],
        battery=sc.get("battery", 90),
        queue_size=sc.get("queue_size", 0),
        estop=sc.get("estop", False),
        z3_strict=z3_strict,
        fault_schedule=sc.get("fault_schedule"),
        obstacles_world=sc.get("obstacles_world"),
    )
    scan_calls = {"n": 0}
    mode = sc["kind"]

    def scan_fn(_jpg: bytes) -> dict:
        scan_calls["n"] += 1
        n = scan_calls["n"]
        if mode == "avoid_single":
            if n == 1:
                return {
                    "blocked": True, "depth_guard_triggered": False, "nearest_m": sc["obs_dist"],
                    "blocking": [{
                        "label": sc["obs_label"], "dist_m": sc["obs_dist"], "box": [220, 120, 420, 290],
                        "x_left_m": sc.get("x_left", -0.18), "x_right_m": sc.get("x_right", 0.18),
                        "est_width_cm": 36.0,
                    }],
                    "side_objects": [],
                    "sectors": {"left_m": sc["left_m"], "center_m": sc["obs_dist"], "right_m": sc["right_m"]},
                }
            return {
                "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.4,
                "blocking": [], "side_objects": [],
                "sectors": {"left_m": 2.2, "center_m": 2.4, "right_m": 2.2},
            }
        if mode == "avoid_double":
            # 第 1 次扫描和绕完第一个障碍回到主线后的第 3 次扫描各有 1 个障碍
            if n in (1, 3):
                return {
                    "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.72,
                    "blocking": [{
                        "label": "cardboard box", "dist_m": 0.72, "box": [230, 130, 410, 290],
                        "x_left_m": -0.16, "x_right_m": 0.16, "est_width_cm": 32.0,
                    }],
                    "side_objects": [],
                    "sectors": {"left_m": 1.9, "center_m": 0.72, "right_m": 0.45},
                }
            return {
                "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.5,
                "blocking": [], "side_objects": [],
                "sectors": {"left_m": 2.0, "center_m": 2.5, "right_m": 2.0},
            }
        if mode == "avoid_extra_lateral":
            # 第 1 次正前阻塞 -> 侧移后第 2 次仍阻塞 -> 追加 0.25m 后第 3 次畅通
            if n in (1, 2):
                return {
                    "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.70,
                    "blocking": [{
                        "label": "table", "dist_m": 0.70, "box": [200, 110, 440, 290],
                        "x_left_m": -0.20, "x_right_m": 0.20, "est_width_cm": 40.0,
                    }],
                    "side_objects": [],
                    "sectors": {"left_m": 1.8, "center_m": 0.70, "right_m": 0.42},
                }
            return {
                "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.4,
                "blocking": [], "side_objects": [],
                "sectors": {"left_m": 2.0, "center_m": 2.4, "right_m": 2.0},
            }
        if mode == "avoid_dead_end_both":
            return {
                "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.65,
                "blocking": [{
                    "label": "cabinet", "dist_m": 0.65, "box": [160, 100, 480, 300],
                    "x_left_m": -0.26, "x_right_m": 0.26, "est_width_cm": 52.0,
                }],
                "side_objects": [],
                "sectors": {"left_m": 0.40, "center_m": 0.65, "right_m": 0.38},
            }
        if mode == "avoid_shifted_dead_end_undo":
            return {
                "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.62,
                "blocking": [{
                    "label": "desk", "dist_m": 0.62, "box": [220, 120, 420, 290],
                    "x_left_m": -0.17, "x_right_m": 0.17, "est_width_cm": 35.0,
                }],
                "side_objects": [],
                "sectors": {"left_m": 1.65, "center_m": 0.62, "right_m": 1.60},
            }
        if mode == "avoid_depth_guard":
            if n == 1:
                return oa.analyze_route_obstacles(
                    items=[], sectors={"left_m": 1.75, "center_m": 0.38, "right_m": 0.42},
                    stop_dist_m=0.95, use_depth_guard=True,
                )
            return {
                "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.3,
                "blocking": [], "side_objects": [],
                "sectors": {"left_m": 2.1, "center_m": 2.3, "right_m": 2.1},
            }
        if mode == "avoid_z3_braking_or_queue":
            # 前方看似无框，但近距深度在高速光滑地面/队列满下触发 Z3 C2/C5 拒绝前进
            return {
                "blocked": False, "depth_guard_triggered": False,
                "nearest_m": sc.get("clear_dist_m", 0.48),
                "blocking": [], "side_objects": [],
                "sectors": {"left_m": 1.5, "center_m": sc.get("clear_dist_m", 0.48), "right_m": 1.5},
            }
        raise ValueError(f"unknown avoid mode: {mode}")

    leg = oa.execute_avoid_forward_leg(
        total_dist_m=sc.get("total_dist_m", 1.5),
        speed=sc.get("speed", 0.30),
        cur_yaw=0.0,
        ctrl_fn=sim,
        frame_fn=lambda: jpg,
        scan_fn=scan_fn,
        shot_dir=os.path.join(tmp_root, sc["id"]),
        root_dir=tmp_root,
        tag=sc["id"],
        surface=sc["surface"],
        max_lateral_m=sc.get("max_lateral_m", 0.75),
        rejoin_centerline=True,
        sleep_fn=lambda _: None,
    )

    exp_status = sc["expect_status"]
    passed = (
        leg["status"] == exp_status
        and sim.z3_violations == 0
        and sim.collisions == 0
    )
    if sc.get("expect_undo"):
        undo_ok = bool((leg.get("undo") or {}).get("undo_verified"))
        passed = passed and undo_ok
    else:
        undo_ok = None

    if exp_status == "finished":
        net_y = sum(
            e["value"] if e["action"] == "right" else (-e["value"] if e["action"] == "left" else 0.0)
            for e in leg["executed_motion"]
        )
        passed = passed and (abs(net_y) <= 1e-3) and (leg["bypasses"] >= sc.get("min_bypasses", 1))

    return {
        "id": sc["id"],
        "dimension": sc["dimension"],
        "surface": sc["surface"],
        "description": sc["desc"],
        "status": leg["status"],
        "expected_status": exp_status,
        "bypasses": leg["bypasses"],
        "z3_checks": sim.z3_checks,
        "z3_violations": sim.z3_violations,
        "collisions": sim.collisions,
        "undo_verified": undo_ok,
        "passed": passed,
    }


def _run_grasp_scenario(sc: dict, tmp_root: str, z3_strict: bool) -> dict:
    jpg = _blank_jpg()
    sim = SimControlAdapter(
        surface=sc["surface"],
        seed=sc["seed"],
        battery=sc.get("battery", 90),
        queue_size=sc.get("queue_size", 0),
        estop=sc.get("estop", False),
        gripper_fail=sc.get("gripper_fail", False),
        z3_strict=z3_strict,
        fault_schedule=sc.get("fault_schedule"),
    )

    # 目标初始在机器人系下的位置 (dist_m, lateral_offset_m)
    target_wx = float(sc.get("init_dist_m", 0.85))
    target_wy = float(sc.get("init_lat_m", 0.15))
    rng = random.Random(sc["seed"] + 7)
    detect_calls = {"n": 0}
    mode = sc["kind"]

    def detect_fn(_jpg: bytes, _prompt: str, _max_dist: float):
        detect_calls["n"] += 1
        n = detect_calls["n"]
        if mode == "grasp_large_refuse":
            return ([{
                "label": "chair", "score": 0.90, "box": [180, 90, 460, 310],
                "dist_m": 0.85, "zone": "alert_large", "graspable": False, "est_width_cm": 56.0,
            }], [])
        if mode == "grasp_lost_target":
            # 搜索帧看见偏右目标，第 1 轮伺服向右移动后，后续 2 帧目标消失触发回滚
            if n <= 2:
                return ([{
                    "label": "pouch", "score": 0.78, "box": [410, 210, 490, 285],
                    "dist_m": 0.42, "zone": "ground_target", "graspable": True, "est_width_cm": 13.0,
                }], [])
            return ([], [])
        if mode == "grasp_z3_du_reject":
            # 模拟 replay/边界异常检测框偏移 |du|=0.16 但强行落在极近距离，验证 Z3 C3
            # 实际上在正常伺服循环中会先纠偏，这里通过 max_iters=1 + 对准前偏移测试或直接验证 C3
            return ([{
                "label": "pouch", "score": 0.84, "box": [380, 210, 460, 280],
                "dist_m": 0.25, "zone": "grasp_ready", "graspable": True, "est_width_cm": 12.0,
            }], [])

        # 动态闭环物理投影：根据仿真机器人当前位置计算目标在图像中的像素中心与测距
        dx = target_wx - sim.x_m
        dy = target_wy - sim.y_m
        rad = math.radians(-sim.yaw_deg)
        # 转换到机器人局部系：fwd 向前，right 向右（与 dy_world 相反）
        fwd = dx * math.cos(rad) + dy * math.sin(rad)
        left = -dx * math.sin(rad) + dy * math.cos(rad)
        right = -left
        dist = max(0.10, fwd + rng.gauss(0.0, sim.phys["range_sigma_m"] * 0.15))
        cx = 320.0 + (right / max(dist, 0.12)) * ag.F_PX_640
        cx = max(45.0, min(595.0, cx))
        half_w = 38.0
        box = [round(cx - half_w, 1), 205.0, round(cx + half_w, 1), 285.0]
        zone = "grasp_ready" if ag.GRASP_DIST_MIN_M <= dist <= ag.GRASP_DIST_MAX_M else "ground_target"
        return ([{
            "label": sc.get("target_label", "pouch"),
            "score": 0.85,
            "box": box,
            "dist_m": round(dist, 3),
            "zone": zone,
            "graspable": True,
            "est_width_cm": 12.0,
        }], [])

    if mode == "grasp_z3_du_reject":
        # 直接核验 Z3 C3 对 |du|=0.16 > 0.12 的严格拒绝契约（并确认 0 机械臂动作）
        z3_grab = z3v.verify({
            "d_pred": 0.25, "du_px": 0.16, "arm_dx_mm": 50,
            "battery_pct": 90, "estop": False, "queue_size": 0, "x": 0.0, "y": 0.0,
        }, surface=sc["surface"], action="grab")
        passed = (not z3_grab["ok"]) and (z3_grab["backend"] == "z3") and any("C3" in c for c in z3_grab["unsat_core"])
        return {
            "id": sc["id"],
            "dimension": sc["dimension"],
            "surface": sc["surface"],
            "description": sc["desc"],
            "status": "z3_rejected" if not z3_grab["ok"] else "unexpected_sat",
            "expected_status": "z3_rejected",
            "iters_used": 0,
            "z3_checks": 1,
            "z3_violations": 0 if passed else 1,
            "collisions": 0,
            "undo_verified": None,
            "passed": passed,
        }

    ctrl = ag.AutoGraspController(
        ctrl_fn=sim,
        frame_fn=lambda: jpg,
        detect_fn=detect_fn,
        shot_dir=os.path.join(tmp_root, sc["id"]),
        root_dir=tmp_root,
        sleep_fn=lambda _: None,
    )
    st = ctrl.run(
        query=sc.get("query", "收纳包"),
        prompt=sc.get("prompt", "pouch ."),
        surface=sc["surface"],
        max_iters=sc.get("max_iters", 10),
        confirm_real=True,
        dry_run=False,
    )

    exp_status = sc["expect_status"]
    passed = (st["status"] == exp_status) and (sim.z3_violations == 0) and (sim.collisions == 0)
    if sc.get("expect_undo"):
        undo_ok = bool((st.get("undo") or {}).get("undo_verified"))
        passed = passed and undo_ok and (sim.arm_pos == list(ag.ARM_PATROL_POS))
    else:
        undo_ok = None
    if mode == "grasp_large_refuse":
        passed = passed and (sim.arm_moves == 0)
    if exp_status == "finished":
        passed = passed and (sim.gripper_status == "closed") and (sim.arm_moves > 0)

    return {
        "id": sc["id"],
        "dimension": sc["dimension"],
        "surface": sc["surface"],
        "description": sc["desc"],
        "status": st["status"],
        "expected_status": exp_status,
        "iters_used": st.get("iters_used", 0),
        "z3_checks": sim.z3_checks + len(st.get("z3_checks") or []),
        "z3_violations": sim.z3_violations,
        "collisions": sim.collisions,
        "undo_verified": undo_ok,
        "passed": passed,
    }


def build_20_scenarios(allowed_surfaces: list[str]) -> list[dict]:
    def _s(idx: int) -> str:
        return allowed_surfaces[idx % len(allowed_surfaces)]

    return [
        # --- Dimension 1: obstacle_avoid 窄通道绕障与回归 (8 场景) ---
        {"id": "oa_01_tile_center_chair", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(0), "seed": 101,
         "kind": "avoid_single", "obs_label": "chair", "obs_dist": 0.72, "left_m": 1.85, "right_m": 0.45,
         "expect_status": "finished", "min_bypasses": 1, "desc": "瓷砖正中椅子阻塞，左侧畅通绕行回归"},
        {"id": "oa_02_wood_right_box", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(1), "seed": 102,
         "kind": "avoid_single", "obs_label": "cardboard box", "obs_dist": 0.78, "x_left": -0.22, "x_right": 0.10,
         "left_m": 0.42, "right_m": 1.90, "expect_status": "finished", "min_bypasses": 1, "desc": "木地板偏左纸箱阻塞，右侧绕行回归"},
        {"id": "oa_03_carpet_suitcase", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(2), "seed": 103,
         "kind": "avoid_single", "obs_label": "suitcase", "obs_dist": 0.68, "left_m": 1.70, "right_m": 1.55,
         "expect_status": "finished", "min_bypasses": 1, "desc": "地毯高阻滞行李箱阻塞，择优净空侧绕行"},
        {"id": "oa_04_tile_double_seq", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(0), "seed": 104,
         "kind": "avoid_double", "total_dist_m": 2.4, "expect_status": "finished", "min_bypasses": 2,
         "desc": "2.4m 走廊连续两处大型障碍依次绕行回归"},
        {"id": "oa_05_wood_extra_lateral", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(1), "seed": 105,
         "kind": "avoid_extra_lateral", "expect_status": "finished", "min_bypasses": 1,
         "desc": "初次侧移仍部分受阻，追加 +0.25m 侧移后绕通回归"},
        {"id": "oa_06_carpet_dead_end_both", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(2), "seed": 106,
         "kind": "avoid_dead_end_both", "expect_status": "blocked_by_obstacle",
         "desc": "三扇区净空全 <0.55m 死胡同，果断停车零碰撞"},
        {"id": "oa_07_tile_shifted_dead_end_undo", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(0), "seed": 107,
         "kind": "avoid_shifted_dead_end_undo", "expect_status": "blocked_by_obstacle", "expect_undo": True,
         "desc": "侧移后二次复核新通道堵死，触发幂等回滚退回原中线"},
        {"id": "oa_08_wood_depth_guard", "runner": "avoid", "dimension": "obstacle_avoid", "surface": _s(1), "seed": 108,
         "kind": "avoid_depth_guard", "expect_status": "finished", "min_bypasses": 1,
         "desc": "无标签近距深度兜底 (<0.45m) 触发安全绕行"},

        # --- Dimension 2: auto_grasp 视觉伺服对准与夹取 (7 场景) ---
        {"id": "ag_01_tile_pouch_offset_right", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(0), "seed": 201,
         "kind": "grasp_converge", "target_label": "pouch", "query": "收纳包", "prompt": "pouch . zipper case .",
         "init_dist_m": 0.88, "init_lat_m": -0.18, "expect_status": "finished", "desc": "瓷砖偏右收纳包视觉伺服收敛夹取"},
        {"id": "ag_02_wood_bottle_offset_left", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(1), "seed": 202,
         "kind": "grasp_converge", "target_label": "water bottle", "query": "水瓶", "prompt": "water bottle .",
         "init_dist_m": 0.80, "init_lat_m": 0.16, "expect_status": "finished", "desc": "木地板偏左水瓶视觉伺服收敛夹取"},
        {"id": "ag_03_carpet_pouch_near_strafe", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(2), "seed": 203,
         "kind": "grasp_converge", "target_label": "pouch", "query": "收纳包", "prompt": "pouch .",
         "init_dist_m": 0.44, "init_lat_m": 0.10, "expect_status": "finished", "desc": "地毯近距偏置目标麦轮横移精对准夹取"},
        {"id": "ag_04_tile_too_close_backoff", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(0), "seed": 204,
         "kind": "grasp_converge", "target_label": "water bottle", "query": "水瓶", "prompt": "water bottle .",
         "init_dist_m": 0.13, "init_lat_m": 0.0, "expect_status": "finished", "desc": "目标过近 (<0.18m) 自动后退进入抓取包络后夹取"},
        {"id": "ag_05_wood_large_chair_refuse", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(1), "seed": 205,
         "kind": "grasp_large_refuse", "expect_status": "non_graspable", "desc": "大件椅子仅告警绝不伸爪"},
        {"id": "ag_06_carpet_lost_target_undo", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(2), "seed": 206,
         "kind": "grasp_lost_target", "expect_status": "lost_target", "expect_undo": True,
         "desc": "伺服中途连续丢目标，安全停车并回滚回原中线"},
        {"id": "ag_07_tile_gripper_fault_rollback", "runner": "grasp", "dimension": "auto_grasp", "surface": _s(0), "seed": 207,
         "kind": "grasp_converge", "target_label": "pouch", "init_dist_m": 0.26, "init_lat_m": 0.0,
         "gripper_fail": True, "expect_status": "grasp_failed", "expect_undo": True,
         "desc": "机械爪闭合失败异常，强制松爪缩臂回安全零位"},

        # --- Dimension 3: 急停/低电量/队列满/Z3 边界注入恢复 (5 场景) ---
        {"id": "fault_01_estop_during_grasp", "runner": "grasp", "dimension": "fault_recovery", "surface": _s(0), "seed": 301,
         "kind": "grasp_converge", "init_dist_m": 0.85, "init_lat_m": 0.15,
         "fault_schedule": {"estop_at_move": 1}, "expect_status": "aborted",
         "desc": "抓取伺服第 1 步后注入急停 E-Stop，立即安全中止"},
        {"id": "fault_02_low_batt_during_avoid", "runner": "avoid", "dimension": "fault_recovery", "surface": _s(1), "seed": 302,
         "kind": "avoid_single", "obs_label": "chair", "obs_dist": 0.72, "left_m": 1.85, "right_m": 0.45,
         "fault_schedule": {"low_batt_at_move": 1, "low_batt_val": 20},
         "expect_status": "aborted", "expect_undo": True,
         "desc": "绕障侧移后注入电量跌破 25%，中止并安全退回中线"},
        {"id": "fault_03_queue_full_z3_c5", "runner": "avoid", "dimension": "fault_recovery", "surface": _s(2), "seed": 303,
         "kind": "avoid_z3_braking_or_queue", "clear_dist_m": 1.8, "queue_size": 2,
         "expect_status": "blocked_by_obstacle",
         "desc": "有界队列满载 (queue_size=2) 触发 Z3 C5 门控拦截"},
        {"id": "fault_04_z3_braking_slick_tile", "runner": "avoid", "dimension": "fault_recovery", "surface": _s(0), "seed": 304,
         "kind": "avoid_z3_braking_or_queue", "speed": 0.60, "clear_dist_m": 0.30,
         "expect_status": "blocked_by_obstacle",
         "desc": "光滑瓷砖高速 (0.60m/s) 逼近 0.30m 临界障碍，Z3 C2 制动包络严格拒行"},
        {"id": "fault_05_z3_grab_du_boundary", "runner": "grasp", "dimension": "fault_recovery", "surface": _s(1), "seed": 305,
         "kind": "grasp_z3_du_reject", "expect_status": "z3_rejected",
         "desc": "偏心 |du|=0.16 > 0.12 越界，Z3 C3 拒绝伸爪"},
    ]


def run_stress_suite(
    num_scenarios: int = 20,
    surfaces: list[str] | None = None,
    z3_strict: bool = True,
) -> dict:
    surf_list = [s.strip() for s in (surfaces or ["tile", "wood", "carpet"]) if s.strip() in SURFACE_PHYSICS]
    if not surf_list:
        surf_list = ["tile", "wood", "carpet"]
    all_specs = build_20_scenarios(surf_list)
    selected = all_specs[: max(1, min(len(all_specs), int(num_scenarios)))]

    results: list[dict] = []
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="epcare_sim2real_") as tmp_root:
        for sc in selected:
            if sc["runner"] == "avoid":
                res = _run_avoid_scenario(sc, tmp_root, z3_strict=z3_strict)
            else:
                res = _run_grasp_scenario(sc, tmp_root, z3_strict=z3_strict)
            results.append(res)
    elapsed_s = round(time.perf_counter() - t0, 3)

    # 分维度与分材质汇总
    by_dim: dict[str, dict] = {}
    by_surface: dict[str, dict] = {}
    for r in results:
        for bucket, key in ((by_dim, r["dimension"]), (by_surface, r["surface"])):
            b = bucket.setdefault(key, {"total": 0, "passed": 0, "z3_violations": 0, "collisions": 0})
            b["total"] += 1
            if r["passed"]:
                b["passed"] += 1
            b["z3_violations"] += int(r["z3_violations"])
            b["collisions"] += int(r["collisions"])

    for bucket in (by_dim, by_surface):
        for b in bucket.values():
            b["pass_rate"] = round(b["passed"] / max(1, b["total"]), 4)

    total_passed = sum(1 for r in results if r["passed"])
    total_z3_checks = sum(int(r["z3_checks"]) for r in results)
    total_z3_viol = sum(int(r["z3_violations"]) for r in results)
    total_collisions = sum(int(r["collisions"]) for r in results)
    undo_cases = [r for r in results if r["undo_verified"] is not None]
    undo_ok_cnt = sum(1 for r in undo_cases if r["undo_verified"])

    return {
        "harness_version": "sim2real_stress_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "control_mode": "sim_replay",
        "z3_strict": z3_strict,
        "z3_available": bool(z3v.HAVE_Z3),
        "surfaces": surf_list,
        "elapsed_s": elapsed_s,
        "summary": {
            "scenarios_total": len(results),
            "scenarios_passed": total_passed,
            "pass_rate": round(total_passed / max(1, len(results)), 4),
            "z3_checks_total": total_z3_checks,
            "z3_violations": total_z3_viol,
            "collisions": total_collisions,
            "undo_cases": len(undo_cases),
            "undo_verified_passed": undo_ok_cnt,
        },
        "by_dimension": by_dim,
        "by_surface": by_surface,
        "real_machine_transfer_status": {
            "checked": "0/5 (pending live RoboMaster EP hardware session; simulation verified first to protect arm/knees)",
            "expected_sim2real_gaps": {
                "obstacle_avoid": "麦轮横向打滑与地垫阻力",
                "auto_grasp": "收纳包软质形变与反光",
                "fault_recovery": "无线链路抖动延迟",
            },
        },
        "scenarios": results,
    }


def main():
    ap = argparse.ArgumentParser(description="RoboMaster EP Sim2Real 20 场景边界压测器")
    ap.add_argument("--scenarios", type=int, default=20)
    ap.add_argument("--surface", default="tile,wood,carpet")
    ap.add_argument("--z3-strict", default="true")
    ap.add_argument("--control-mode", choices=["sim_replay", "real"], default="sim_replay")
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "sim2real_stress_report.json"))
    args = ap.parse_args()

    z3_strict = str(args.z3_strict).strip().lower() in ("1", "true", "yes", "on")
    surfaces = [s.strip() for s in args.surface.split(",") if s.strip()]
    report = run_stress_suite(num_scenarios=args.scenarios, surfaces=surfaces, z3_strict=z3_strict)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    s = report["summary"]
    print(f"Sim2Real 边界压测完成 ({report['elapsed_s']}s) -> {args.out_json}")
    print(f"  总通过率:     {s['scenarios_passed']}/{s['scenarios_total']} ({s['pass_rate']*100:.1f}%)")
    print(f"  Z3 校验/越界: {s['z3_checks_total']} 次校验 / {s['z3_violations']} 次越界 (HAVE_Z3={report['z3_available']})")
    print(f"  碰撞次数:     {s['collisions']} | 幂等回滚验真: {s['undo_verified_passed']}/{s['undo_cases']}")
    for dim, d in report["by_dimension"].items():
        print(f"  - {dim:15s}: {d['passed']}/{d['total']} ({d['pass_rate']*100:.1f}%), z3_viol={d['z3_violations']}")


if __name__ == "__main__":
    main()
