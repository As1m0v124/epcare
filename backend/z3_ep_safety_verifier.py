"""EP 动作前安全契约校验（C0–C5）。

优先用 z3-solver 做形式化饱和性检查（SAT=允许动作，UNSAT=拒绝并给出冲突约束）；
z3 不可用时退化为**精确数值判定**（约束都是具体参数上的线性不等式，判定结果等价），
返回里用 backend 字段标明用的哪一种，绝不假装用了 Z3。

契约：
  C0 测距非空下界     : d_pred 非 None 且 d_pred > 0
  C1 测距置信下界     : d_pred - k*sigma(surface) >= d_min_clearance
  C2 制动距离包络     : v*tau + v^2/(2*mu*g) <= (d_pred - k*sigma) - d_target_stop
  C3 机械臂抓取包络   : 0.18 <= d_pred <= 0.35 且 |du| <= 0.12 且 |dx_arm| <= 60mm
  C4 急停与电量       : not estop 且 battery >= 15
  C5 队列与步长       : queue_size < 2 且 |x|<=1.0 且 |y|<=1.0
"""
import math

try:
    import z3  # type: ignore
    HAVE_Z3 = True
except Exception:
    z3 = None
    HAVE_Z3 = False

G = 9.81
MU = {"tile": 0.45, "wood": 0.55, "carpet": 0.70}
SIGMA = {"tile": 0.035, "wood": 0.045, "carpet": 0.060}
D_MIN_CLEARANCE = 0.22
D_TARGET_STOP = 0.05
ARM_RANGE = (0.18, 0.35)
ARM_DU_MAX = 0.12
ARM_DX_MAX = 60.0
BATTERY_MIN = 15
QUEUE_MAX = 2
STEP_MAX = 1.0


def _grasp_offset(params):
    """历史字段 du_px 实为框中心横偏除以图宽。缺测不能视为刚好居中。"""
    value = params.get("du_px")
    if value is None or isinstance(value, bool):
        return None
    try:
        du = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return du if math.isfinite(du) else None


def _constraints(p, surface, sigma, mu, k, action="move"):
    d = p.get("d_pred")
    v = float(p.get("speed_m_s", 0.0))
    tau = float(p.get("latency_s", 0.0))
    arm_dx = float(p.get("arm_dx_mm", 0.0))
    du = _grasp_offset(p)
    battery = float(p.get("battery_pct", 100))
    estop = bool(p.get("estop", False))
    q = int(p.get("queue_size", 0))
    ax, ay = float(p.get("x", 0.0)), float(p.get("y", 0.0))
    brake = v * tau + (v * v) / (2 * mu * G)
    safe = (d - k * sigma) if d is not None else None
    out = {
        "C4_ESTOP_AND_BATTERY_GUARD": ((not estop) and battery >= BATTERY_MIN),
        "C5_BOUNDED_QUEUE_AND_STEP_CAP": (q < QUEUE_MAX and abs(ax) <= STEP_MAX
                                          and abs(ay) <= STEP_MAX),
    }
    if action == "move":
        out.update({
            "C0_RANGING_NON_NULL_GUARD": (d is not None and d > 0),
            "C1_RANGING_CONFIDENCE_BOUND": (safe is not None and safe >= D_MIN_CLEARANCE),
            "C2_BRAKING_DISTANCE_ENVELOPE": (safe is not None and brake <= safe - D_TARGET_STOP),
        })
    elif action == "grab":
        out.update({
            "C0_RANGING_NON_NULL_GUARD": (d is not None and d > 0),
            "C3_ARM_GRASP_REACH_ENVELOPE": (
                d is not None and ARM_RANGE[0] <= d <= ARM_RANGE[1]
                and du is not None and abs(du) <= ARM_DU_MAX and abs(arm_dx) <= ARM_DX_MAX),
        })
    return out, {"braking_dist_m": round(brake, 3),
                 "safe_dist_lower_m": round(safe, 3) if safe is not None else None}


def verify(params: dict, surface: str = "tile", k: float = 2.0,
           use_z3: bool | None = None, action: str = "move"):
    """返回 {status, unsat_core, computed, backend, ok}；action: move|grab。"""
    surface = surface if surface in MU else "tile"
    sigma, mu = SIGMA[surface], MU[surface]
    checks, computed = _constraints(params, surface, sigma, mu, k, action)

    backend = "exact"
    violated = [name for name, ok in checks.items() if not ok]

    if HAVE_Z3 and (use_z3 is not False):
        # 用 Z3 对同一组具体参数做断言一致性检查（SAT 才算通过）
        sv = z3.Solver()
        r = lambda x: z3.RealVal(x)
        name_map = {}

        def track(expr, contract, tag):
            key = f"{contract}#{tag}"
            name_map[key] = contract
            sv.assert_and_track(expr, key)

        d = r(params.get("d_pred") or 0)
        v = r(float(params.get("speed_m_s", 0)))
        tau = r(float(params.get("latency_s", 0)))
        safe = d - r(k * sigma)
        brake = v * tau + (v * v) / r(2 * mu * G)
        ax, ay = r(float(params.get("x", 0))), r(float(params.get("y", 0)))
        q = int(params.get("queue_size", 0))

        track(z3.BoolVal(not bool(params.get("estop", False))), "C4_ESTOP_AND_BATTERY_GUARD", "estop")
        track(r(float(params.get("battery_pct", 100))) >= r(BATTERY_MIN),
              "C4_ESTOP_AND_BATTERY_GUARD", "battery")
        track(z3.BoolVal(q < QUEUE_MAX), "C5_BOUNDED_QUEUE_AND_STEP_CAP", "queue")
        track(z3.And(z3.Abs(ax) <= r(STEP_MAX), z3.Abs(ay) <= r(STEP_MAX)),
              "C5_BOUNDED_QUEUE_AND_STEP_CAP", "step")
        if action == "move":
            track(d > 0, "C0_RANGING_NON_NULL_GUARD", "d")
            track(safe >= r(D_MIN_CLEARANCE), "C1_RANGING_CONFIDENCE_BOUND", "safe")
            track(brake <= safe - r(D_TARGET_STOP), "C2_BRAKING_DISTANCE_ENVELOPE", "brake")
        elif action == "grab":
            track(d > 0, "C0_RANGING_NON_NULL_GUARD", "d")
            track(z3.And(d >= r(ARM_RANGE[0]), d <= r(ARM_RANGE[1])),
                  "C3_ARM_GRASP_REACH_ENVELOPE", "range")
            du = _grasp_offset(params)
            track(z3.BoolVal(False) if du is None else z3.Abs(r(du)) <= r(ARM_DU_MAX),
                  "C3_ARM_GRASP_REACH_ENVELOPE", "du")
            track(z3.Abs(r(float(params.get("arm_dx_mm", 0)))) <= r(ARM_DX_MAX),
                  "C3_ARM_GRASP_REACH_ENVELOPE", "armdx")

        if sv.check() == z3.unsat:
            violated = sorted({name_map.get(str(c), str(c)) for c in sv.unsat_core()})
        backend = "z3"

    status = "SAT" if not violated else "UNSAT"
    return {"status": status, "ok": status == "SAT", "unsat_core": violated,
            "computed": computed, "backend": backend, "surface": surface}


def verify_or_raise(params: dict, surface: str = "tile"):
    r = verify(params, surface)
    if not r["ok"]:
        raise RuntimeError(f"安全契约不满足：{r['unsat_core']}")
    return r


if __name__ == "__main__":
    import json
    import sys
    p = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {
        "d_pred": 0.62, "speed_m_s": 0.35, "latency_s": 0.25,
        "arm_dx_mm": 40, "du_px": 0.04, "battery_pct": 82, "estop": False,
        "queue_size": 0, "x": 0.3, "y": 0.0,
    }
    print(json.dumps(verify(p), ensure_ascii=False, indent=2))
