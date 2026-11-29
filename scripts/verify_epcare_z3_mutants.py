#!/usr/bin/env python3
"""10 个安全契约变异体自检：每个变异体必须被对应契约击杀（UNSAT 且 core 命中）。

用法: ai312/bin/python scripts/verify_epcare_z3_mutants.py
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from backend.z3_ep_safety_verifier import verify, HAVE_Z3  # noqa: E402

BASE = dict(d_pred=0.62, speed_m_s=0.35, latency_s=0.25, arm_dx_mm=40, du_px=0.04,
            battery_pct=82, estop=False, queue_size=0, x=0.3, y=0.0)

MUTANTS = [
    ("M01 测距为 null 仍前进", "move", {"d_pred": None}, "C0_RANGING_NON_NULL_GUARD"),
    ("M02 贴墙 0.20m 仍前冲", "move", {"d_pred": 0.20, "speed_m_s": 0.6}, "C1_RANGING_CONFIDENCE_BOUND"),
    ("M03 高速刹车距离超限", "move", {"d_pred": 0.45, "speed_m_s": 0.6, "latency_s": 0.5},
     "C2_BRAKING_DISTANCE_ENVELOPE"),
    ("M04 目标 0.58m 仍抓取", "grab", {"d_pred": 0.58}, "C3_ARM_GRASP_REACH_ENVELOPE"),
    ("M05 水平偏移 0.28 仍抓取", "grab", {"d_pred": 0.28, "du_px": 0.28},
     "C3_ARM_GRASP_REACH_ENVELOPE"),
    ("M06 机械臂单步 95mm", "grab", {"d_pred": 0.28, "arm_dx_mm": 95},
     "C3_ARM_GRASP_REACH_ENVELOPE"),
    ("M07 急停中仍发动作", "move", {"estop": True}, "C4_ESTOP_AND_BATTERY_GUARD"),
    ("M08 电量 11% 仍发动作", "move", {"battery_pct": 11}, "C4_ESTOP_AND_BATTERY_GUARD"),
    ("M09 队列已满仍提交", "move", {"queue_size": 2}, "C5_BOUNDED_QUEUE_AND_STEP_CAP"),
    ("M10 单步位移 1.4m", "move", {"x": 1.4}, "C5_BOUNDED_QUEUE_AND_STEP_CAP"),
]


def main():
    print(f"z3 可用: {HAVE_Z3}")
    base_r = verify(BASE, action="move")
    ok_base = base_r["status"] == "SAT"
    print(f"基线（安全参数）: {base_r['status']} ({base_r['backend']}) "
          f"{'OK' if ok_base else '异常：基线应 SAT'}")

    killed = 0
    for name, action, patch, expect in MUTANTS:
        p = {**BASE, **patch}
        r = verify(p, action=action)
        hit = r["status"] == "UNSAT" and expect in r["unsat_core"]
        killed += int(hit)
        print(f"  [{'KILL' if hit else 'MISS'}] {name} -> {r['status']} {r['unsat_core']} "
              f"({r['backend']})")
    total = len(MUTANTS)
    print(f"\n击杀率: {killed}/{total}")
    if not ok_base or killed != total:
        sys.exit(1)


if __name__ == "__main__":
    main()
