"""Sim2Real 20 场景边界压测 CI 回归单测（tests/test_sim2real_stress.py）。"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts import sim2real_stress_harness as harness  # noqa: E402


def test_sim2real_20_scenarios_all_pass_zero_z3_violations():
    """固化 20 组居家边界压测（瓷砖/木地板/地毯），严格断言全绿、0 Z3 越界、0 碰撞。"""
    report = harness.run_stress_suite(
        num_scenarios=20,
        surfaces=["tile", "wood", "carpet"],
        z3_strict=True,
    )
    assert report["z3_available"] is True
    s = report["summary"]
    assert s["scenarios_total"] == 20
    assert s["scenarios_passed"] == 20, [r for r in report["scenarios"] if not r["passed"]]
    assert s["z3_violations"] == 0
    assert s["collisions"] == 0
    assert s["undo_cases"] >= 4
    assert s["undo_verified_passed"] == s["undo_cases"]

    by_dim = report["by_dimension"]
    assert by_dim["obstacle_avoid"]["pass_rate"] == 1.0
    assert by_dim["auto_grasp"]["pass_rate"] == 1.0
    assert by_dim["fault_recovery"]["pass_rate"] == 1.0
    assert set(report["by_surface"].keys()) == {"tile", "wood", "carpet"}
