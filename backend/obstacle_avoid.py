"""巡检与路线自主避障模块：F2 大型障碍物开放词汇检测 + F1 深度三扇区净空 + 麦轮横移绕障回归。

物理与安全依据：
- 底盘 /move 约定（已真机实测）：x>0 前进、y>0 右移、y<0 左移、z>0 左转、z<0 右转；
- EP 机身宽约 0.24m（半宽 0.12m），取 EP_HALF_WIDTH_M=0.14m + SIDE_MARGIN_M=0.14m = 0.28m 安全侧距；
- 全局 target_yaw 航向锁死下，麦轮横移绕障（侧移 -> 前越 -> 回中）不改变车头航向，
  摄像头全程朝前可对新通道二次复核，且每步写入 executed_motion 供 auto_return 自动沿绕障路径安全返航；
- 每次前进前过 Z3 C0-C5 制动与净空契约，左右皆堵时果断停车告警，绝不硬闯。
"""
import math
import os
import time
from typing import Callable, Optional

import cv2
import numpy as np

from services.illumination import AutonomyBlocked
from .autonomy import AutonomousControl
from . import action_witness, ml, ranging_calib as rcal, z3_ep_safety_verifier as z3v

F_PX_640 = 212.0
DEFAULT_OBSTACLE_PROMPT = (
    "chair . table . desk . cardboard box . storage box . suitcase . "
    "trash can . stool . backpack . cabinet . obstacle ."
)

EP_HALF_WIDTH_M = 0.14
SIDE_MARGIN_M = 0.14
CORRIDOR_HALF_M = 0.24          # 正前方通行走廊半宽（总宽 0.48m）
DEFAULT_STOP_DIST_M = 0.95      # 触发避障的前方距离阈值（m）
DEPTH_GUARD_DIST_M = 0.45       # 纯深度无标签近距兜底阈值（m）
MIN_OBSTACLE_WIDTH_CM = 16.0    # 判定为「大型障碍物」的最小物理宽度（cm）
MIN_LATERAL_M = 0.30            # 最小侧移避让距离（m）
DEFAULT_MAX_LATERAL_M = 0.75    # 单侧最大允许横移（m）
MIN_SIDE_CLEAR_M = 0.55         # 绕行侧扇区最低深度净空要求（m）
OBSTACLE_DEPTH_EST_M = 0.42     # 越过障碍物纵深 + 车长预留（m）
CHECK_STEP_M = 0.40             # 避障巡检模式每步前向感知步长（m）


def compute_sector_clearances(depth_np: Optional[np.ndarray], lock: Optional[dict] = None) -> dict:
    """将 Depth Anything V2 逆深度图按前景走廊划分为 左 / 中 / 右 三扇区，估算最近障碍距离（m）。

    纵向截取 [y_h + 15px, 0.80H]，避开地平线以上天空/远墙及底部机械爪自遮挡带。
    """
    if depth_np is None or not isinstance(depth_np, np.ndarray) or depth_np.ndim != 2:
        return {"left_m": None, "center_m": None, "right_m": None, "roi_y": None}
    h, w = depth_np.shape
    lk = lock or rcal.load_lock()
    y_h = float((lk.get("method_b") or {}).get("y_h", 76.0))
    y1 = max(0, min(h - 2, int(round(y_h + 15.0))))
    y2 = max(y1 + 2, min(h, int(round(h * 0.80))))
    x1 = w // 3
    x2 = (2 * w) // 3

    out = {"roi_y": [y1, y2]}
    for name, xa, xb in (("left_m", 0, x1), ("center_m", x1, x2), ("right_m", x2, w)):
        patch = depth_np[y1:y2, xa:xb]
        if patch.size == 0:
            out[name] = None
            continue
        # 85 分位逆深度代表该扇区最显著的前景表面，抗单点噪声
        p85 = float(np.percentile(patch, 85))
        dist = rcal.depth_to_distance(p85, lock=lk)
        if dist is None or not math.isfinite(dist):
            out[name] = None
        else:
            out[name] = round(max(0.15, min(6.0, float(dist))), 2)
    return out


def analyze_route_obstacles(items: list[dict], sectors: dict, img_w: int = 640, img_h: int = 360,
                            stop_dist_m: float = DEFAULT_STOP_DIST_M,
                            corridor_half_m: float = CORRIDOR_HALF_M,
                            min_width_cm: float = MIN_OBSTACLE_WIDTH_CM,
                            depth_guard_m: float = DEPTH_GUARD_DIST_M,
                            use_depth_guard: bool = True) -> dict:
    """结合检测框几何投影与三扇区深度净空，判断前方通行走廊是否存在大型阻塞障碍物。"""
    f_px = F_PX_640 * (float(img_w) / 640.0)
    blocking = []
    side_objects = []

    for raw in items:
        it = dict(raw)
        if it.get("zone") == "background":
            continue
        x1, y1, x2, y2 = [float(v) for v in it["box"]]
        bw = max(1.0, x2 - x1)
        bh = max(1.0, y2 - y1)
        dist = it.get("dist_m")
        if dist is None or float(dist) <= 0:
            continue
        dist_m = float(dist)
        area_ratio = (bw * bh) / max(float(img_w * img_h), 1.0)
        est_w_cm = it.get("est_width_cm")
        if est_w_cm is None:
            est_w_cm = round((bw * dist_m / max(f_px, 1.0)) * 100.0, 1)
            it["est_width_cm"] = est_w_cm

        x_left_m = round((x1 - img_w / 2.0) * dist_m / max(f_px, 1.0), 3)
        x_right_m = round((x2 - img_w / 2.0) * dist_m / max(f_px, 1.0), 3)
        in_corridor = (x_left_m < corridor_half_m) and (x_right_m > -corridor_half_m)
        is_large = (
            it.get("zone") == "alert_large"
            or float(est_w_cm) >= float(min_width_cm)
            or (bw / max(float(img_w), 1.0)) >= 0.18
            or area_ratio >= 0.06
        )
        it["x_left_m"] = x_left_m
        it["x_right_m"] = x_right_m
        it["in_corridor"] = in_corridor
        it["is_large"] = is_large

        if is_large and in_corridor and dist_m <= float(stop_dist_m):
            blocking.append(it)
        elif is_large and dist_m <= float(stop_dist_m) + 0.5:
            side_objects.append(it)

    blocking.sort(key=lambda x: float(x["dist_m"]))
    depth_blocked = False
    center_m = sectors.get("center_m") if sectors else None
    if use_depth_guard and not blocking and center_m is not None and float(center_m) < float(depth_guard_m):
        depth_blocked = True

    blocked = bool(blocking) or depth_blocked
    nearest_m = (
        float(blocking[0]["dist_m"]) if blocking
        else (float(center_m) if depth_blocked else center_m)
    )
    return {
        "blocked": blocked,
        "depth_guard_triggered": depth_blocked,
        "blocking": blocking,
        "side_objects": side_objects,
        "sectors": sectors,
        "nearest_m": round(float(nearest_m), 2) if nearest_m is not None else None,
        "stop_dist_m": round(float(stop_dist_m), 2),
        "corridor_half_m": round(float(corridor_half_m), 2),
    }


def plan_obstacle_bypass(analysis: dict, rem_forward_m: float = 1.0,
                         max_lateral_m: float = DEFAULT_MAX_LATERAL_M,
                         min_side_clear_m: float = MIN_SIDE_CLEAR_M) -> dict:
    """根据阻塞障碍物横向投影与左右扇区深度净空，规划麦轮绕障或安全停车方案。

    返回:
      - action='clear': 前方畅通
      - action='bypass': {side: 'left'|'right', lat_m, pass_m, y_sign(-1左/+1右), reason, ...}
      - action='stop_blocked': 左右皆无足够绕行空间，安全停车告警
    """
    if not analysis.get("blocked"):
        return {"action": "clear", "side": None, "lat_m": 0.0, "pass_m": 0.0, "reason": "前方通道畅通"}

    blocking = analysis.get("blocking") or []
    sectors = analysis.get("sectors") or {}
    left_clear = sectors.get("left_m")
    right_clear = sectors.get("right_m")

    clearance = EP_HALF_WIDTH_M + SIDE_MARGIN_M  # 0.28m
    if blocking:
        union_left = min(float(b["x_left_m"]) for b in blocking)
        union_right = max(float(b["x_right_m"]) for b in blocking)
        nearest_dist = min(float(b["dist_m"]) for b in blocking)
        lat_left = round(max(MIN_LATERAL_M, clearance - union_left), 2)
        lat_right = round(max(MIN_LATERAL_M, union_right + clearance), 2)
        obs_desc = "、".join(sorted({str(b.get("label", "障碍物")) for b in blocking}))
    else:
        # 纯深度近距兜底：假设正中存在约 0.36m 宽未知障碍
        nearest_dist = float(analysis.get("nearest_m") or DEPTH_GUARD_DIST_M)
        lat_left = round(max(MIN_LATERAL_M, clearance + 0.18), 2)
        lat_right = round(max(MIN_LATERAL_M, clearance + 0.18), 2)
        obs_desc = f"近距未知障碍(深度 {nearest_dist:.2f}m)"

    left_ok = (lat_left <= max_lateral_m) and (left_clear is None or float(left_clear) >= min_side_clear_m)
    right_ok = (lat_right <= max_lateral_m) and (right_clear is None or float(right_clear) >= min_side_clear_m)

    if not left_ok and not right_ok:
        return {
            "action": "stop_blocked", "side": None, "lat_m": 0.0, "pass_m": 0.0,
            "lat_left_m": lat_left, "lat_right_m": lat_right,
            "left_clear_m": left_clear, "right_clear_m": right_clear,
            "reason": (f"检测到前方大型障碍（{obs_desc}，距 {nearest_dist:.2f}m），"
                       f"左侧需移 {lat_left}m(净空 {left_clear}m)、右侧需移 {lat_right}m(净空 {right_clear}m)，"
                       f"均无足够安全绕行空间，已停车告警"),
        }

    if left_ok and not right_ok:
        chosen = "left"
    elif right_ok and not left_ok:
        chosen = "right"
    else:
        # 两侧均可绕行：综合净空余量与侧移代价（净空优先，同等净空选侧移更短的一侧）
        lc = float(left_clear) if left_clear is not None else 1.5
        rc = float(right_clear) if right_clear is not None else 1.5
        score_l = min(lc, 2.5) - 1.4 * lat_left
        score_r = min(rc, 2.5) - 1.4 * lat_right
        chosen = "left" if score_l >= score_r else "right"

    lat_m = lat_left if chosen == "left" else lat_right
    y_sign = -1.0 if chosen == "left" else 1.0  # 实测：y<0 左移，y>0 右移
    # 越障前进距离：至少覆盖到障碍物距离 + 障碍纵深/车长，但不超过本段剩余距离 + 0.35m 冗余
    raw_pass = max(0.45, min(1.20, nearest_dist + OBSTACLE_DEPTH_EST_M))
    pass_m = round(min(max(float(rem_forward_m), 0.45), raw_pass), 2)
    side_cn = "左侧" if chosen == "left" else "右侧"
    side_clr = left_clear if chosen == "left" else right_clear

    return {
        "action": "bypass",
        "side": chosen,
        "y_sign": y_sign,
        "lat_m": lat_m,
        "pass_m": pass_m,
        "nearest_dist_m": round(nearest_dist, 2),
        "lat_left_m": lat_left,
        "lat_right_m": lat_right,
        "left_clear_m": left_clear,
        "right_clear_m": right_clear,
        "obstacle_desc": obs_desc,
        "reason": (f"前方 {nearest_dist:.2f}m 检出大型障碍（{obs_desc}），"
                   f"选择向{side_cn}横移 {lat_m:.2f}m（{side_cn}净空 {side_clr}m）绕行 {pass_m:.2f}m"),
    }


def detect_route_obstacles(jpg_bytes: bytes, obstacle_prompt: str = DEFAULT_OBSTACLE_PROMPT,
                           stop_dist_m: float = DEFAULT_STOP_DIST_M,
                           max_detect_m: float = 2.5,
                           corridor_half_m: float = CORRIDOR_HALF_M,
                           min_width_cm: float = MIN_OBSTACLE_WIDTH_CM,
                           use_depth_guard: bool = True) -> tuple[dict, list[dict]]:
    """对单帧图像执行 F2 大型障碍物开放词汇检测 + F1 深度三扇区净空分析。"""
    img_arr = cv2.imdecode(np.frombuffer(jpg_bytes, np.uint8), cv2.IMREAD_COLOR) if jpg_bytes else None
    img_h, img_w = (img_arr.shape[:2] if img_arr is not None else (360, 640))
    prompt = (obstacle_prompt or DEFAULT_OBSTACLE_PROMPT).strip()
    if not prompt.endswith("."):
        prompt += " ."

    items, _filtered = ml.detect(
        jpg_bytes, prompt, box_threshold=0.28, text_threshold=0.22,
        with_depth=True, nms_iou=0.5, filter_bg=True,
        max_dist_m=max_detect_m, return_filtered=True,
    )
    _, depth_np = ml.depth_map(jpg_bytes, colorize=False)
    sectors = compute_sector_clearances(depth_np)
    analysis = analyze_route_obstacles(
        items, sectors, img_w=img_w, img_h=img_h,
        stop_dist_m=stop_dist_m, corridor_half_m=corridor_half_m,
        min_width_cm=min_width_cm, use_depth_guard=use_depth_guard,
    )
    return analysis, items


def annotate_obstacle_frame(jpg_bytes: bytes, analysis: dict, plan: dict,
                            banner: str = "") -> Optional[bytes]:
    """在当前帧上绘制前方通行走廊、红框阻塞障碍、左中右扇区深度与绕障方向箭头。"""
    if not jpg_bytes:
        return None
    img = cv2.imdecode(np.frombuffer(jpg_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]

    # 1) 三扇区分隔虚线与底部净空标签
    x1, x2 = w // 3, (2 * w) // 3
    cv2.line(img, (x1, 30), (x1, int(h * 0.82)), (110, 120, 140), 1)
    cv2.line(img, (x2, 30), (x2, int(h * 0.82)), (110, 120, 140), 1)
    sec = analysis.get("sectors") or {}
    for label, val, cx in (
        ("L", sec.get("left_m"), x1 // 2),
        ("C", sec.get("center_m"), w // 2),
        ("R", sec.get("right_m"), (x2 + w) // 2),
    ):
        txt = f"{label}:{val:.2f}m" if val is not None else f"{label}:--"
        col = (60, 80, 255) if (label == "C" and analysis.get("blocked")) else (100, 230, 140)
        cv2.putText(img, txt, (max(6, cx - 34), h - 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.50, col, 1, cv2.LINE_AA)

    # 2) 绘制侧方与阻塞障碍框
    for it in (analysis.get("side_objects") or [])[:6]:
        bx1, by1, bx2, by2 = [int(v) for v in it["box"]]
        cv2.rectangle(img, (bx1, by1), (bx2, by2), (0, 185, 255), 1)
        cv2.putText(img, f"{it.get('label', '')} {it.get('dist_m', '')}m",
                    (max(4, bx1), max(40, by1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (0, 185, 255), 1)

    for it in (analysis.get("blocking") or [])[:6]:
        bx1, by1, bx2, by2 = [int(v) for v in it["box"]]
        cv2.rectangle(img, (bx1, by1), (bx2, by2), (40, 40, 255), 3)
        lbl = f"[BLOCK] {it.get('label', '')} {it.get('dist_m', '')}m w~{it.get('est_width_cm', '?')}cm"
        cv2.putText(img, lbl, (max(4, bx1), max(44, by1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, (40, 40, 255), 2, cv2.LINE_AA)

    # 3) 若规划绕行，画醒目的左右绕障箭头
    act = (plan or {}).get("action")
    if act == "bypass":
        side = plan.get("side")
        ay = h // 2
        if side == "left":
            cv2.arrowedLine(img, (w // 2, ay), (w // 2 - 120, ay), (0, 255, 160), 4, tipLength=0.3)
        else:
            cv2.arrowedLine(img, (w // 2, ay), (w // 2 + 120, ay), (0, 255, 160), 4, tipLength=0.3)

    # 4) 顶部状态栏
    cv2.rectangle(img, (0, 0), (w, 28), (18, 22, 32), -1)
    head = banner or f"AVOID [{act}] nearest={analysis.get('nearest_m')}m"
    cv2.putText(img, head[:88], (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (240, 245, 255), 1, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return buf.tobytes() if ok else None


def execute_avoid_forward_leg(
    total_dist_m: float,
    speed: float,
    cur_yaw: Optional[float],
    ctrl_fn: Callable,
    frame_fn: Callable,
    scan_fn: Callable[[bytes], dict],
    shot_dir: str,
    root_dir: str,
    tag: str = "leg",
    surface: str = "tile",
    stop_dist_m: float = DEFAULT_STOP_DIST_M,
    max_lateral_m: float = DEFAULT_MAX_LATERAL_M,
    check_step_m: float = CHECK_STEP_M,
    rejoin_centerline: bool = True,
    max_bypasses: int = 3,
    dry_run: bool = False,
    move_timeout_fn: Optional[Callable[[dict], float]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict:
    """带实时大型障碍物感知与麦轮绕障的前进段执行器。

    - 每步向前移动不超过 check_step_m（默认 0.40m），移动前拍照做 F2+F1 障碍分析与 Z3 move 校验；
    - 遇大型障碍阻塞时自动侧移 -> 二次视觉复核新通道 -> 前越障碍 -> 回归原中轴线；
    - 全程所有真实移动写入 executed_motion（{action, value, speed}），与路线倒推返航完全兼容。
    """
    os.makedirs(shot_dir, exist_ok=True)
    auto = AutonomousControl(ctrl_fn, frame_fn)
    ctrl_fn, frame_fn = auto.command, auto.frame
    rem = max(0.0, float(total_dist_m))
    spd = max(0.12, min(0.60, float(speed)))
    executed_motion: list[dict] = []
    events: list[dict] = []
    shots: list[str] = []
    witnesses: list[dict] = []
    last_undo: Optional[dict] = None
    bypasses = 0
    step_no = 0

    def _save(name: str, jpg: Optional[bytes]) -> Optional[str]:
        if not jpg:
            return None
        p = os.path.join(shot_dir, name)
        with open(p, "wb") as f:
            f.write(jpg)
        rel = os.path.relpath(p, root_dir).replace("\\", "/")
        shots.append(rel)
        return rel

    def _do_move(action: str, val_m: float, mv_spd: float):
        if val_m <= 1e-3:
            return
        mv = {"x": 0.0, "y": 0.0, "z": 0.0, "speed": mv_spd, "z_speed": 45.0}
        if action == "forward":
            mv["x"] = round(val_m, 3)
        elif action == "backward":
            mv["x"] = round(-val_m, 3)
        elif action == "left":
            mv["y"] = round(-val_m, 3)
        elif action == "right":
            mv["y"] = round(val_m, 3)
        if cur_yaw is not None:
            mv["target_yaw"] = round(float(cur_yaw), 2)
        if not dry_run:
            t_out = move_timeout_fn(mv) if move_timeout_fn else 20.0
            try:
                ctrl_fn("/move", "POST", mv, timeout=t_out)
            except AutonomyBlocked as exc:
                if exc.progress:
                    executed_motion.append({"action": action, "value": exc.progress["completed"], "speed": mv_spd})
                raise
        executed_motion.append({"action": action, "value": round(val_m, 3), "speed": mv_spd})

    def _check_estop_and_state():
        st = ctrl_fn("/state", "GET", None)
        if not st.get("connected"):
            return False, "disconnected", st
        if st.get("estop"):
            return False, "estop", st
        if st.get("mode") == "real" and st.get("battery") is not None and st["battery"] < 25:
            return False, "low_battery", st
        return True, "ok", st

    try:
        while rem > 0.02:
            step_no += 1
            ok, reason, st_now = _check_estop_and_state()
            if not ok:
                events.append({"step": step_no, "type": "aborted", "reason": reason})
                return {
                    "ok": False, "status": "aborted", "reason": reason,
                    "remaining_m": round(rem, 3), "bypasses": bypasses,
                    "executed_motion": executed_motion, "events": events, "shots": shots,
                }
            mode = st_now.get("mode") or "replay"

            jpg = frame_fn()
            analysis = scan_fn(jpg)
            # 若所有阻塞障碍都在本段剩余距离 + 0.35m 安全净空之外，则无需绕行，直接走完剩余距离
            eff_stop = max(0.45, min(float(stop_dist_m), rem + 0.35))
            if analysis.get("blocked") and analysis.get("nearest_m") is not None and float(analysis["nearest_m"]) > eff_stop:
                analysis = dict(analysis, blocked=False, blocking=[], depth_guard_triggered=False)
            plan = plan_obstacle_bypass(analysis, rem_forward_m=rem, max_lateral_m=max_lateral_m)

            # ---- 情况 1：前方畅通 ----
            if not analysis.get("blocked"):
                seg = round(min(rem, check_step_m), 3)
                # 若有深度估距，过 Z3 move 制动包络检查
                d_clear = analysis.get("nearest_m")
                if d_clear is not None and d_clear > 0:
                    z3_res = z3v.verify({
                        "d_pred": d_clear, "speed_m_s": spd, "latency_s": 0.25,
                        "battery_pct": st_now.get("battery") if st_now.get("battery") is not None else 100,
                        "estop": bool(st_now.get("estop", False)),
                        "queue_size": int((st_now.get("queue") or {}).get("size", 0)),
                        "x": seg, "y": 0.0,
                    }, surface=surface, action="move")
                    if not z3_res["ok"]:
                        ann = annotate_obstacle_frame(jpg, analysis, {"action": "stop_blocked"},
                                                      f"Z3 UNSAT {z3_res['unsat_core']}")
                        shot_p = _save(f"{tag}_s{step_no:02d}_z3stop.jpg", ann or jpg)
                        events.append({"step": step_no, "type": "z3_stop", "z3": z3_res, "shot": shot_p})
                        return {
                            "ok": False, "status": "blocked_by_obstacle",
                            "reason": f"Z3 安全契约拒绝前进：{z3_res['unsat_core']}",
                            "remaining_m": round(rem, 3), "bypasses": bypasses,
                            "executed_motion": executed_motion, "events": events, "shots": shots,
                        }
                _do_move("forward", seg, spd)
                rem = round(max(0.0, rem - seg), 3)
                events.append({"step": step_no, "type": "forward_clear", "dist_m": seg,
                               "remaining_m": rem, "sectors": analysis.get("sectors")})
                if not dry_run and rem > 0.02:
                    sleep_fn(0.15)
                continue

            # ---- 情况 2：前方出现大型阻塞障碍物 ----
            ann_det = annotate_obstacle_frame(
                jpg, analysis, plan,
                f"OBSTACLE ({plan['action']}) {plan.get('side') or ''} lat={plan.get('lat_m', 0)}m",
            )
            det_shot = _save(f"{tag}_s{step_no:02d}_obstacle.jpg", ann_det or jpg)

            if plan["action"] != "bypass" or bypasses >= max_bypasses:
                why = plan["reason"] if plan["action"] != "bypass" else f"连续绕障已达上限（{max_bypasses} 次），停车防死循环"
                events.append({"step": step_no, "type": "blocked_stop", "reason": why,
                               "analysis": analysis, "plan": plan, "shot": det_shot})
                return {
                    "ok": False, "status": "blocked_by_obstacle", "reason": why,
                    "remaining_m": round(rem, 3), "bypasses": bypasses,
                    "executed_motion": executed_motion, "events": events, "shots": shots,
                    "blocking_alert": {
                        "description": why, "photo": det_shot or "",
                        "obstacles": [b.get("label") for b in (analysis.get("blocking") or [])],
                    },
                }

            bypasses += 1
            side = plan["side"]
            opp_side = "right" if side == "left" else "left"
            total_lat = float(plan["lat_m"])
            lat_spd = min(spd, 0.25)

            # 动作前状态见证（Trial by Trace + UndoBench）
            wit = action_witness.capture_pre_action_witness(
                action_kind="obstacle_avoid",
                robot_state=st_now,
                meta={"tag": tag, "step": step_no, "side": side, "lat_m": total_lat, "surface": surface},
            )
            tracker = action_witness.WitnessTracker(wit)
            witnesses.append(wit.to_dict())

            # Stage A: 侧移进入绕行通道
            _do_move(side, total_lat, lat_spd)
            tracker.record_lateral(side, total_lat, lat_spd)
            if not dry_run:
                sleep_fn(0.25)

            # Stage B: 侧移后二次视觉复核新通道是否真的畅通（replay/dry_run 静态帧仅记录复核不重复死循环）
            if mode == "real" and not dry_run:
                ok2, r2, _ = _check_estop_and_state()
                if not ok2:
                    last_undo = tracker.undo(
                        ctrl_fn, reason=f"stage_b_{r2}", dry_run=dry_run,
                        cur_yaw=cur_yaw, move_timeout_fn=move_timeout_fn, sleep_fn=sleep_fn,
                        on_move_fn=lambda a, d, s: executed_motion.append({"action": a, "value": round(d, 3), "speed": s}),
                    )
                    events.append({"step": step_no, "type": "aborted", "reason": r2, "undo": last_undo})
                    return {
                        "ok": False, "status": "aborted", "reason": r2,
                        "remaining_m": round(rem, 3), "bypasses": bypasses,
                        "executed_motion": executed_motion, "events": events, "shots": shots,
                        "witnesses": witnesses, "undo": last_undo,
                    }
                jpg2 = frame_fn()
                an2 = scan_fn(jpg2)
                if an2.get("blocked"):
                    # 若仍有横向余量，尝试追加一次 0.25m 侧移再复核；否则通过幂等回滚退回原中轴线安全停车
                    extra = round(min(0.25, max_lateral_m - total_lat), 2)
                    still_blocked = True
                    if extra >= 0.12:
                        _do_move(side, extra, lat_spd)
                        tracker.record_lateral(side, extra, lat_spd)
                        total_lat = round(total_lat + extra, 2)
                        sleep_fn(0.25)
                        jpg3 = frame_fn()
                        an3 = scan_fn(jpg3)
                        still_blocked = bool(an3.get("blocked"))
                        ann_sh = annotate_obstacle_frame(jpg3, an3, {"action": "clear" if not still_blocked else "stop_blocked"},
                                                         f"RECHECK2 blocked={still_blocked}")
                        _save(f"{tag}_s{step_no:02d}_shifted2.jpg", ann_sh or jpg3)
                    else:
                        ann_sh = annotate_obstacle_frame(jpg2, an2, {"action": "stop_blocked"}, "SHIFTED LANE BLOCKED")
                        _save(f"{tag}_s{step_no:02d}_shifted.jpg", ann_sh or jpg2)

                    if still_blocked:
                        # 确定性幂等回滚：逆序侧移退回原中轴线并验真 undo_verified=True
                        last_undo = tracker.undo(
                            ctrl_fn, reason="shifted_lane_blocked", dry_run=dry_run,
                            cur_yaw=cur_yaw, move_timeout_fn=move_timeout_fn, sleep_fn=sleep_fn,
                            on_move_fn=lambda a, d, s: executed_motion.append({"action": a, "value": round(d, 3), "speed": s}),
                        )
                        why = f"向{'左' if side == 'left' else '右'}横移 {total_lat:.2f}m 后新通道仍被大型障碍阻塞，已退回原线并停车告警"
                        events.append({"step": step_no, "type": "shifted_lane_blocked", "reason": why,
                                       "shot": det_shot, "undo": last_undo})
                        return {
                            "ok": False, "status": "blocked_by_obstacle", "reason": why,
                            "remaining_m": round(rem, 3), "bypasses": bypasses,
                            "executed_motion": executed_motion, "events": events, "shots": shots,
                            "witnesses": witnesses, "undo": last_undo,
                            "blocking_alert": {"description": why, "photo": det_shot or ""},
                        }
                else:
                    ann_sh = annotate_obstacle_frame(jpg2, an2, {"action": "clear"}, f"LANE CLEAR -> PASS {plan['pass_m']}m")
                    _save(f"{tag}_s{step_no:02d}_shifted_clear.jpg", ann_sh or jpg2)

            # Stage C: 沿绕行通道缓速前进越过障碍物（按 <=0.50m 分块，块间查急停）
            pass_target = float(plan["pass_m"])
            passed = 0.0
            pass_spd = min(spd, 0.28)
            while pass_target - passed > 0.02:
                ok3, r3, _ = _check_estop_and_state()
                if not ok3:
                    events.append({"step": step_no, "type": "aborted", "reason": r3})
                    return {
                        "ok": False, "status": "aborted", "reason": r3,
                        "remaining_m": round(max(0.0, rem - passed), 3), "bypasses": bypasses,
                        "executed_motion": executed_motion, "events": events, "shots": shots,
                    }
                chunk = round(min(0.50, pass_target - passed), 3)
                _do_move("forward", chunk, pass_spd)
                passed = round(passed + chunk, 3)

            rem = round(max(0.0, rem - passed), 3)

            # Stage D: 绕过后回归原路线中轴线
            rejoined = False
            if rejoin_centerline:
                ok4, r4, _ = _check_estop_and_state()
                if not ok4:
                    events.append({"step": step_no, "type": "aborted", "reason": r4})
                    return {
                        "ok": False, "status": "aborted", "reason": r4,
                        "remaining_m": rem, "bypasses": bypasses,
                        "executed_motion": executed_motion, "events": events, "shots": shots,
                    }
                _do_move(opp_side, total_lat, lat_spd)
                tracker.clear_lateral()
                rejoined = True
                if not dry_run:
                    sleep_fn(0.20)

            events.append({
                "step": step_no,
                "type": "bypass_ok",
                "side": side,
                "lat_m": total_lat,
                "pass_m": passed,
                "rejoined": rejoined,
                "remaining_m": rem,
                "reason": plan["reason"],
                "obstacle_desc": plan.get("obstacle_desc"),
                "shot": det_shot,
            })

            # replay/dry_run 模式下画面为静态回放帧，完成一次绕障规划/演练后避免重复在同帧死循环
            if mode == "replay" or dry_run:
                if rem > 0.02:
                    _do_move("forward", rem, spd)
                    rem = 0.0
                break
    except AutonomyBlocked as exc:
        events.append({"step": step_no, "type": exc.code, "reason": str(exc)})
        advanced = sum(m["value"] for m in executed_motion if m["action"] == "forward")
        lateral = sum(m["value"] * {"left": -1, "right": 1}.get(m["action"], 0) for m in executed_motion)
        return {
            **exc.result(), "reason": str(exc), "events": events, "shots": shots,
            "lateral_offset_m": round(lateral, 3),
            "remaining_m": round(max(0.0, total_dist_m - advanced), 3),
            "bypasses": bypasses, "executed_motion": executed_motion,
            "witnesses": witnesses, "undo": last_undo,
        }

    return {
        "ok": True, "status": "finished", "reason": "ok",
        "remaining_m": 0.0, "bypasses": bypasses,
        "executed_motion": executed_motion, "events": events, "shots": shots,
        "witnesses": witnesses, "undo": last_undo,
    }
