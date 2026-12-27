"""机器人控制服务 API（:8001）。只做机器人的事：连接、动作、急停、状态、视频帧。

安全约束（服务端强制执行，前端绕不过去）：
- 急停后拒绝一切动作，直到 clear_estop；
- 底盘距离与速度限幅（MAX_MOVE / SPEED_LIMIT）；
- 电量低于 15% 拒绝动作（真机模式）；
- 机械臂单次位移限幅 ±60mm；
- 每个动作写审计日志 logs/control_audit.jsonl。

启动（ep38 环境）:
  ep38/bin/python -m uvicorn services.control.server:app --host 127.0.0.1 --port 8001
"""
import os
import math
import uuid

from typing import Optional

import asyncio
import concurrent.futures
import queue as pyqueue
import threading
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from logutil import JsonlLogger
from .driver import MotionInhibited, ReplayDriver, RealEPDriver, audit, calc_move_timeout, load_yaw_scale, save_yaw_scale

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
REQUEST_LOG = JsonlLogger(os.path.join(ROOT, "logs", "control_requests.jsonl"))
ACTION_LOG = JsonlLogger(os.path.join(ROOT, "logs", "control_actions.jsonl"))

SPEED_LIMIT = float(os.environ.get("SPEED_LIMIT", "0.6"))   # m/s
MAX_MOVE = float(os.environ.get("MAX_MOVE", "1.0"))          # m（单次）
ARM_LIMIT_MM = int(os.environ.get("ARM_LIMIT_MM", "60"))     # mm（单次）
BATTERY_FLOOR = int(os.environ.get("BATTERY_FLOOR", "15"))   # %

app = FastAPI(title="EPCare Control Service")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    t0 = time.perf_counter()
    rid = uuid.uuid4().hex[:12]
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        REQUEST_LOG.write({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "request_id": rid,
            "method": request.method,
            "path": request.url.path,
            "query": request.url.query[:500],
            "status": status,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            "client": request.client.host if request.client else None,
        })


@app.on_event("startup")
def _startup():
    start_worker()

# ============ 动作队列：有界队列 + 单工作线程，根治指令堆积 ============
# 所有会动硬件/机械臂的动作都进队列，由唯一 worker 顺序执行；
# 队列满 -> 429；旧行为（直接并发调 SDK）可用 EP_CARE_LEGACY=1 复现卡死。
QMAX = int(os.environ.get("ACTION_QUEUE_MAX", "2"))  # 1 执行 + 1 排队，其余立即 429
ACTION_TIMEOUT = float(os.environ.get("ACTION_TIMEOUT", "12"))
LEGACY = os.environ.get("EPCARE_LEGACY", "0") == "1"
_action_q = pyqueue.Queue(maxsize=QMAX)
_worker = {"thread": None}
_stop_lock = threading.Lock()
_stop_retry = threading.Event()
_stop_retry.set()

_state = {"driver": None, "estop": False, "speed_limit": SPEED_LIMIT,
          "max_move": MAX_MOVE, "arm_limit_mm": ARM_LIMIT_MM,
          "yaw_scale": load_yaw_scale(), "events": 0}


def driver():
    return _state["driver"]


def _worker_loop():
    while True:
        job = _action_q.get()
        if job is None:
            break
        fn, args, fut = job
        if fut.set_running_or_notify_cancel() is False:
            continue
        try:
            device = getattr(fn, "__self__", None)
            if isinstance(device, RealEPDriver):
                check_in_flight(device)
            fut.set_result(fn(*args))
        except Exception as e:
            fut.set_exception(e)


def start_worker():
    if _worker["thread"] is None or not _worker["thread"].is_alive():
        _worker["thread"] = threading.Thread(target=_worker_loop, daemon=True)
        _worker["thread"].start()


def submit_action(fn, *args, timeout=ACTION_TIMEOUT):
    """有界队列提交动作，返回执行结果；队列满 429，超时 504。

    每个动作写 logs/control_actions.jsonl：动作名、参数、队列长度、结果、耗时。
    """
    t0 = time.perf_counter()
    action = getattr(fn, "__name__", type(fn).__name__)
    qsize = _action_q.qsize()
    outcome = "ok"
    try:
        if LEGACY:
            outcome = "legacy"
            return fn(*args)  # 旧版：直接并发调用（用于复现卡死）
        fut = concurrent.futures.Future()
        try:
            _action_q.put_nowait((fn, args, fut))
        except pyqueue.Full:
            outcome = "queue_full"
            audit("queue_full", qsize=_action_q.qsize(), qmax=QMAX)
            raise HTTPException(429, "动作队列已满（机器人正忙），请稍后重试")
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            outcome = "timeout"
            raise HTTPException(504, "动作执行超时：连接可能已失效，请重新连接")
    except HTTPException as e:
        outcome = f"http_{e.status_code}"
        raise
    except Exception as e:
        outcome = f"error:{type(e).__name__}"
        raise
    finally:
        ACTION_LOG.write({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "action_id": uuid.uuid4().hex[:12],
            "action": action,
            "args": [repr(a)[:100] for a in args],
            "queue_size": qsize,
            "queue_after": _action_q.qsize(),
            "outcome": outcome,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            "mode": getattr(driver(), "mode", None),
        })


def drain_queue():
    while True:
        try:
            job = _action_q.get_nowait()
        except pyqueue.Empty:
            break
        if job is None:
            continue
        _, _, fut = job
        if not fut.done():
            fut.set_exception(RuntimeError("急停：动作已取消"))


def require_driver():
    d = driver()
    if d is None or not d.connected:
        raise HTTPException(409, "机器人未连接（先 POST /connect）")
    return d


def guard_motion(d):
    if _state["estop"]:
        audit("reject", reason="estop")
        raise HTTPException(423, "急停中：请先解除急停")
    if d.mode == "real":
        fault = d.feedback_fault()
        if fault:
            audit("reject", reason="feedback", stream=fault)
            raise HTTPException(503, f"动作已拒绝，反馈无效：{fault}")
        b = d.battery()
        if b is not None and b < BATTERY_FLOOR:
            audit("reject", reason="low_battery", battery=b)
            raise HTTPException(409, f"电量过低（{b}% < {BATTERY_FLOOR}%），已拒绝动作")


class ConnectReq(BaseModel):
    mode: str = "replay"  # replay | real


class MoveReq(BaseModel):
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    wait: bool = True
    speed: float = 0.5      # m/s，平移速度（巡检分段限速写这里）
    z_speed: float = 90.0   # deg/s，转向速度
    target_yaw: Optional[float] = None  # 可选：全局绝对航向锁定（消除多段累计偏航）


class DriveReq(BaseModel):
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    seq: Optional[int] = None


class StopDriveReq(BaseModel):
    seq: Optional[int] = None


class GrabReq(BaseModel):
    action: str = "open"
    power: int = 80


class ArmReq(BaseModel):
    x_mm: float = 0.0
    y_mm: float = 0.0
    wait: bool = True


class ArmHoldReq(BaseModel):
    dx_mm: float = 0.0
    dy_mm: float = 0.0


class LimitsReq(BaseModel):
    speed_limit: Optional[float] = None
    max_move: Optional[float] = None
    arm_limit_mm: Optional[int] = None
    yaw_scale: Optional[float] = None


@app.get("/health")
def health():
    return {"ok": True, "service": "control"}


@app.get("/state")
def state():
    d = driver()
    st = {"connected": False, "mode": None, "estop": _state["estop"],
          "speed_limit": _state["speed_limit"], "max_move": _state["max_move"],
          "arm_limit_mm": _state["arm_limit_mm"], "yaw_scale": _state["yaw_scale"]}
    if d:
        st.update(d.state() if d.connected else {"mode": d.mode, "connected": d.connected})
        if d.mode == "real":
            st["feedback_fault"] = d.feedback_fault()
            st["motion_inhibited"] = bool(st["estop"] or st["feedback_fault"])
    st["queue"] = {"size": _action_q.qsize(), "max": QMAX, "legacy": LEGACY}
    return st


@app.post("/connect")
def connect(req: ConnectReq):
    d = driver()
    if d:
        d.close()
    if req.mode == "real":
        d = RealEPDriver()
        d.motion_interlock = check_in_flight
        d.after_move = check_settling
        d._yaw_scale = _state["yaw_scale"]
    elif req.mode == "replay":
        d = ReplayDriver()
    else:
        raise HTTPException(400, "mode 只能是 real 或 replay")
    try:
        d.connect()
    except Exception as e:
        raise HTTPException(502, f"连接失败: {e!r}")
    _state["driver"] = d
    audit("connect_ok", mode=req.mode)
    return {"ok": True, "mode": req.mode}


@app.post("/disconnect")
def disconnect():
    d = driver()
    if d:
        d.close()
    _state["driver"] = None
    return {"ok": True}


def check_in_flight(d):
    if _state["estop"] or d is not driver():
        raise MotionInhibited("控制已中断")
    fault = d.feedback_fault()
    if fault:
        estop()
        audit("feedback_lost", stream=fault)
        raise MotionInhibited(f"动作中反馈失效：{fault}")


def check_settling(d):
    """Occupy the motion worker until new pose data supports a stop.

    Experimental limits for offline evaluation only. This catches continuing
    odometric motion, not skidding or an independent physical stop.
    """
    stamp = (d._pos_ts, d._att_ts)
    start = time.monotonic()
    first = None
    try:
        while time.monotonic() - start < .40:
            check_in_flight(d)
            d.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            time.sleep(.05)
            check_in_flight(d)
            if d._pos_ts <= stamp[0] or d._att_ts <= stamp[1]:
                continue
            stamp = (d._pos_ts, d._att_ts)
            now = time.monotonic()
            xy, yaw = d._chassis_pos[:2], d._chassis_yaw
            if first is None:
                first = (now, xy, yaw)
                continue
            if (math.dist(first[1], xy) > .010 or
                    abs((yaw - first[2] + 180) % 360 - 180) > 1.5):
                break
            if now - first[0] >= .12:
                return
    except MotionInhibited:
        raise
    except Exception as exc:
        audit("settle_error", error=repr(exc))
    estop()
    raise MotionInhibited("未获得停车后的稳定反馈，已锁定急停")


def _retry_zero(cancel):
    # Independent of the motion lock, arm and gripper RPCs. A local send, even
    # one that succeeds, is never evidence of a physical stop.
    while not cancel.is_set() and _state["estop"]:
        d = driver()
        if isinstance(d, RealEPDriver) and d.ep is not None:
            try:
                d.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            except Exception:
                pass  # Retry even during link failure or automatic reconnection.
        cancel.wait(.10)


@app.post("/estop")
def estop():
    global _stop_retry
    with _stop_lock:
        _state["estop"] = True
        if _stop_retry.is_set():
            _stop_retry = threading.Event()
            threading.Thread(target=_retry_zero, args=(_stop_retry,), daemon=True).start()
    drain_queue()
    d = driver()

    def _safe_stop():
        try:
            d.stop()
        except Exception:
            pass

    # 停止在后台执行：动作可能占着锁，急停接口不能卡住网页
    if d and d.connected:
        threading.Thread(target=_safe_stop, daemon=True).start()
    audit("estop")
    return {"ok": True, "estop": True, "physical_stop_verified": False}


@app.post("/clear-estop")
def clear_estop():
    with _stop_lock:
        d = driver()
        if _state["estop"] and isinstance(d, RealEPDriver) and d.feedback_fault():
            raise HTTPException(409, "反馈异常，保持急停")
        _stop_retry.set()
        _state["estop"] = False
    audit("clear_estop")
    return {"ok": True, "estop": False}


@app.post("/move")
def move(req: MoveReq):
    d = require_driver()
    guard_motion(d)
    for v in (req.x, req.y):
        if abs(v) > _state["max_move"]:
            raise HTTPException(400, f"单次位移超限（|{v}| > {_state['max_move']} m）")
    if abs(req.z) > 180:
        raise HTTPException(400, "单次旋转超限（>180°）")
    drv_timeout = calc_move_timeout(req.x, req.y, req.z, req.speed, req.z_speed)
    # 队列等待超时必须严格大于驱动 SDK 超时，避免队列先报 504 而锁仍被占死
    q_timeout = max(ACTION_TIMEOUT, drv_timeout + 4.0)
    try:
        submit_action(d.move, req.x, req.y, req.z, True if not LEGACY else req.wait,
                      req.speed, req.z_speed, drv_timeout, req.target_yaw, timeout=q_timeout)
    except MotionInhibited as e:
        raise HTTPException(423, str(e))
    except HTTPException:
        raise
    except TimeoutError as e:
        audit("move_timeout", error=str(e), timeout=drv_timeout)
        raise HTTPException(504, f"动作执行超时（>{drv_timeout}s）：已停车并触发自动重连")
    except Exception as e:
        audit("move_error", error=repr(e))
        raise HTTPException(500, f"动作失败: {e!r}")
    return {"ok": True, "timeout_s": drv_timeout}


@app.post("/drive_hold")
def drive_hold(req: DriveReq):
    d = require_driver()
    guard_motion(d)
    if abs(req.x) > _state["speed_limit"] or abs(req.y) > _state["speed_limit"]:
        raise HTTPException(400, "速度超限")
    if abs(req.z) > 90:
        raise HTTPException(400, "转向速度超限")
    applied = d.drive_hold(req.x, req.y, req.z, seq=req.seq)
    return {"ok": True, "applied": applied}


@app.post("/stop_drive")
def stop_drive(req: Optional[StopDriveReq] = None):
    d = driver()
    applied = False
    if d and d.connected:
        applied = d.stop_drive(seq=req.seq if req else None)
    return {"ok": True, "applied": applied}


@app.post("/stop")
def stop():
    d = driver()
    if d and d.connected:
        d.stop()
    audit("stop_api")
    return {"ok": True}


@app.post("/grab")
def grab(req: GrabReq):
    d = require_driver()
    guard_motion(d)
    if req.action not in ("open", "close", "pause"):
        raise HTTPException(400, "action 只能是 open/close/pause")
    # 机械爪为 4 字节轻量直发指令（~25ms），不挤占慢动作队列，连按不报 429
    ok = d.grab(req.action, power=req.power)
    return {"ok": bool(ok), "action": req.action, "power": req.power,
            "gripper_status": getattr(d, "_gripper_status", None)}


@app.post("/arm")
def arm(req: ArmReq):
    d = require_driver()
    guard_motion(d)
    if abs(req.x_mm) > _state["arm_limit_mm"] or abs(req.y_mm) > _state["arm_limit_mm"]:
        raise HTTPException(400, f"机械臂单次位移超限（>{_state['arm_limit_mm']}mm）")
    # 队列模式下必须等动作完成再执行下一条，否则 SDK 报 already performing
    submit_action(d.arm_move, req.x_mm, req.y_mm, True if not LEGACY else req.wait)
    return {"ok": True}


@app.post("/arm_hold")
def arm_hold(req: ArmHoldReq):
    d = require_driver()
    guard_motion(d)
    if abs(req.dx_mm) > _state["arm_limit_mm"] or abs(req.dy_mm) > _state["arm_limit_mm"]:
        raise HTTPException(400, f"机械臂单步超限（>{_state['arm_limit_mm']}mm）")
    d.arm_hold(req.dx_mm, req.dy_mm)
    return {"ok": True}


@app.post("/stop_arm")
def stop_arm():
    d = driver()
    if d and d.connected:
        d.stop_arm()
    return {"ok": True}


@app.post("/limits")
def set_limits(req: LimitsReq):
    if req.speed_limit is not None:
        _state["speed_limit"] = max(0.1, min(1.5, req.speed_limit))
    if req.max_move is not None:
        _state["max_move"] = max(0.1, min(2.0, req.max_move))
    if req.arm_limit_mm is not None:
        _state["arm_limit_mm"] = max(10, min(150, req.arm_limit_mm))
    if req.yaw_scale is not None:
        _state["yaw_scale"] = save_yaw_scale(req.yaw_scale)
        d = driver()
        if d is not None and hasattr(d, "_yaw_scale"):
            d._yaw_scale = _state["yaw_scale"]
    audit("set_limits", **{k: v for k, v in _state.items() if k != "driver"})
    return {"ok": True, **{k: _state[k] for k in ("speed_limit", "max_move", "arm_limit_mm", "yaw_scale")}}


@app.get("/stream.mjpg")
def stream_mjpg():
    """异步低延迟 MJPEG 流（约 15 帧/秒），不占用 uvicorn 同步线程池。"""
    d = driver()
    if d is None:
        raise HTTPException(409, "未连接")

    async def gen():
        boundary = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
        while True:
            cur = driver()
            if cur is None or not cur.connected:
                break
            jpg = cur.frame_jpeg()
            if jpg:
                yield boundary + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(1 / 15)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/frame.jpg")
def frame():
    d = driver()
    if d is None:
        raise HTTPException(409, "未连接")
    jpg = d.frame_jpeg()
    if jpg is None:
        raise HTTPException(404, "暂无画面")
    return Response(content=jpg, media_type="image/jpeg")
