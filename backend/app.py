"""EPCare 后端（:8000）：登录/权限、房间地标、巡检与找东西任务、告警、规则、评测、看板、审计。

机器人动作一切经过控制服务（:8001），后端不做 SDK 调用；安全约束由控制服务强制执行。
"""
import base64
import hashlib
import hmac
import io
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
import uuid

import cv2
import numpy as np
import requests
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from requests.adapters import HTTPAdapter

from logutil import JsonlLogger
from services.illumination import AutonomyBlocked
from .autonomy import AutonomousControl
from .recovery import Recovery
from . import (
    auto_grasp,
    contact_sheet,
    db,
    frame_dedup,
    ml,
    object_ledger,
    obstacle_avoid,
    ranging_calib,
    security_hygiene,
)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATIC = os.path.join(HERE, "static")
CONTROL = os.environ.get("CONTROL_URL", "http://127.0.0.1:8001")
INFER = os.environ.get("INFER_URL", "http://10.81.215.183:8010")
INFER_KEY = os.environ.get("INFER_KEY", "epcare-demo-key")
SECRET_FILE = os.path.join(ROOT, "db", "secret")
os.makedirs(os.path.dirname(SECRET_FILE), exist_ok=True)
if not os.path.exists(SECRET_FILE):
    open(SECRET_FILE, "w").write(os.urandom(32).hex())
SECRET = open(SECRET_FILE).read().strip().encode()

ROLE_ORDER = {"family": 1, "caregiver": 2, "admin": 3}
ZH2EN = {
    "拖鞋": "slippers", "纸箱": "cardboard box", "盒子": "box", "椅子": "chair",
    "水瓶": "water bottle", "水杯": "cup", "电线": "cable", "药盒": "pill box",
    "眼镜": "glasses", "遥控器": "remote control", "袜子": "socks", "玩具": "toy",
    "书": "book", "包": "bag", "手机": "cell phone", "箱子": "box", "桶": "bin",
    "垃圾箱": "trash can", "瓶子": "bottle", "鞋子": "shoe", "书包": "backpack",
    "药": "medicine", "水果": "fruit", "牛奶": "milk", "零食": "snack",
    "收纳盒": "storage box",
    "收纳箱": "storage box",
    "纸盒": "carton",
    "纸杯": "paper cup",
    "喷壶": "spray bottle",
    "洗洁精": "detergent bottle",
    "饮料瓶": "bottle",
    "塑料瓶": "plastic bottle",
    "拖鞋": "slippers",
    "地垫": "floor mat",
    "垃圾桶": "trash can",
    "插座": "power strip",
    "电线": "cable",
    "充电线": "cable",
    "脸盆": "basin",
    "拖把": "mop",
    "扫把": "broom",
    "收纳包": "pouch . zipper case . backpack",
    "老花镜": "glasses",
}
ZH2EN_EXPAND = {
    "水瓶": ["water bottle", "beverage carton"],
    "收纳包": ["pouch", "zipper case", "backpack"],
    "纸箱": ["cardboard box"],
}


def _query_to_prompt(query: str) -> str:
    """将中文/英文查询词展开为去重的多短语同句竞争 Prompt（以 ' . ' 连接）。"""
    words = [w for w in query.replace("，", " ").replace(",", " ").replace("、", " ").split() if w]
    phrases = []
    seen = set()
    for w in words:
        cands = ZH2EN_EXPAND.get(w)
        if not cands:
            mapped = ZH2EN.get(w, w)
            cands = [p.strip() for p in mapped.split(".") if p.strip()]
        for p in cands:
            pl = p.lower()
            if pl not in seen:
                seen.add(pl)
                phrases.append(p)
    return " . ".join(phrases) + " ."

app = FastAPI(title="EPCare Backend")
LOGIN_LIMITER = security_hygiene.LoginRateLimiter()

# 运行日志：每个请求一行 JSON；前端事件由 /api/client-log 汇总到独立文件
REQUEST_LOG = JsonlLogger(os.path.join(ROOT, "logs", "backend_requests.jsonl"))
CLIENT_LOG = JsonlLogger(os.path.join(ROOT, "logs", "frontend_events.jsonl"))


@app.middleware("http")
async def log_requests(request: Request, call_next):
    t0 = time.perf_counter()
    rid = uuid.uuid4().hex[:12]
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        for hk, hv in security_hygiene.SECURITY_HEADERS.items():
            response.headers.setdefault(hk, hv)
        return response
    finally:
        user = read_session(request) or {}
        REQUEST_LOG.write({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "request_id": rid,
            "method": request.method,
            "path": request.url.path,
            "query": request.url.query[:500],
            "status": status,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            "user": user.get("username"),
            "role": user.get("role"),
            "client": request.client.host if request.client else None,
            "ua": (request.headers.get("user-agent") or "")[:200],
        })


def sign(payload: bytes) -> str:
    return hmac.new(SECRET, payload, hashlib.sha256).hexdigest()


def make_session(user):
    data = json.dumps({"u": user["username"], "r": user["role"], "t": int(time.time())}).encode()
    return base64.urlsafe_b64encode(data).decode() + "." + sign(data)


def read_session(request: Request):
    raw = request.cookies.get("epcare_session")
    if not raw or "." not in raw:
        return None
    b64, sig = raw.rsplit(".", 1)
    try:
        data = base64.urlsafe_b64decode(b64.encode())
    except Exception:
        return None
    if not hmac.compare_digest(sign(data), sig):
        return None
    d = json.loads(data)
    if time.time() - d.get("t", 0) > 7 * 86400:
        return None
    return {"username": d["u"], "role": d["r"]}


def require(request: Request, min_role="family"):
    user = read_session(request)
    if not user:
        raise HTTPException(401, "未登录")
    if ROLE_ORDER[user["role"]] < ROLE_ORDER[min_role]:
        raise HTTPException(403, "权限不足")
    return user


_CTRL_SESSION = requests.Session()
_CTRL_SESSION.mount("http://", HTTPAdapter(pool_connections=16, pool_maxsize=32))


def ctrl(path, method="GET", body=None, timeout=20):
    url = CONTROL + path
    try:
        r = _CTRL_SESSION.request(
            method, url, json=body if body is not None else None, timeout=timeout
        )
        if r.status_code == 409 and (body or {}).get("autonomous"):
            detail = r.json().get("detail")
            if isinstance(detail, dict) and detail.get("reason_code") in ("very_dark_stop", "frame_unavailable"):
                blocked = AutonomyBlocked(detail.get("illumination"), detail.get("motion_interrupted", False))
                blocked.progress = detail.get("progress")
                raise blocked
        if r.status_code >= 400:
            raise HTTPException(r.status_code, f"控制服务: {r.text}")
        return r.content, r.headers.get("Content-Type", "application/json"), r.status_code
    except (HTTPException, AutonomyBlocked):
        raise
    except Exception as e:
        raise HTTPException(503, f"控制服务不可用: {e!r}")


def ctrl_json(path, method="GET", body=None, timeout=20):
    raw, _, _ = ctrl(path, method, body, timeout=timeout)
    return json.loads(raw)


@app.on_event("startup")
def startup():
    db.init()


@app.post("/api/client-log")
def client_log(request: Request, payload: dict = Body(...)):
    """接收前端批量事件（导航/API/JS 错误），写 logs/frontend_events.jsonl。"""
    events = payload.get("events") or []
    if not isinstance(events, list):
        raise HTTPException(400, "events 必须是数组")
    user = read_session(request) or {}
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    n = 0
    for event in events[:100]:
        raw = json.dumps(event, ensure_ascii=False, default=str)
        CLIENT_LOG.write({
            "ts": now,
            "user": user.get("username"),
            "role": user.get("role"),
            "client": request.client.host if request.client else None,
            "event": event if len(raw) <= 2000 else {"truncated": raw[:2000]},
        })
        n += 1
    return {"ok": True, "n": n}


# ---------------- 认证 ----------------
@app.post("/api/login")
def login(request: Request, resp: Response, username: str = Body(...), password: str = Body(...)):
    client_ip = request.client.host if request.client else "local"
    blocked, retry_after = LOGIN_LIMITER.is_blocked(client_ip)
    if blocked:
        raise HTTPException(429, f"登录失败次数过多，请 {retry_after} 秒后再试")
    u = db.check_user(username, password)
    if not u:
        LOGIN_LIMITER.record_failure(client_ip)
        raise HTTPException(401, "用户名或密码错误")
    LOGIN_LIMITER.record_success(client_ip)
    resp.set_cookie("epcare_session", make_session(u), httponly=True, samesite="lax", max_age=7 * 86400)
    db.audit(u["username"], "login")
    return {"ok": True, "username": u["username"], "role": u["role"]}


@app.post("/api/logout")
def logout(request: Request, resp: Response):
    u = read_session(request)
    if u:
        db.audit(u["username"], "logout")
    resp.delete_cookie("epcare_session")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    return require(request)


# ---------------- 控制服务代理 ----------------
@app.get("/api/control/state")
def control_state(request: Request):
    require(request)
    return ctrl_json("/state")


@app.get("/api/control/frame.jpg")
def control_frame(request: Request):
    require(request)
    raw, ctype, _ = ctrl("/frame.jpg")
    return Response(content=raw, media_type=ctype)


@app.post("/api/control/estop")
def control_estop(request: Request):
    require(request)  # 所有角色都可以急停
    with _AUTO_GRASP_LOCK:
        ctl = _AUTO_GRASP_ACTIVE.get("controller")
    if ctl is not None:
        ctl.cancel_event.set()
    db.audit(read_session(request)["username"], "estop")
    return ctrl_json("/estop", "POST")


@app.post("/api/control/clear-estop")
def control_clear(request: Request):
    require(request, "admin")
    db.audit(read_session(request)["username"], "clear_estop")
    return ctrl_json("/clear-estop", "POST")


@app.post("/api/control/move")
def control_move(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    db.audit(u["username"], "move", json.dumps(payload, ensure_ascii=False))
    payload.pop("autonomous", None)
    return ctrl_json("/move", "POST", payload)


@app.post("/api/control/stop")
def control_stop(request: Request):
    u = require(request)
    db.audit(u["username"], "stop")
    return ctrl_json("/stop", "POST")


@app.post("/api/control/drive_hold")
def control_drive(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    db.audit(u["username"], "drive_hold", json.dumps(payload))
    return ctrl_json("/drive_hold", "POST", payload)


@app.post("/api/control/stop_drive")
def control_stop_drive(request: Request, payload: dict | None = Body(default=None)):
    require(request)
    return ctrl_json("/stop_drive", "POST", payload or {})


@app.post("/api/control/grab")
def control_grab(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    db.audit(u["username"], "grab", json.dumps(payload))
    payload.pop("autonomous", None)
    return ctrl_json("/grab", "POST", payload)


@app.post("/api/control/arm")
def control_arm(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    db.audit(u["username"], "arm", json.dumps(payload))
    payload.pop("autonomous", None)
    return ctrl_json("/arm", "POST", payload)


@app.post("/api/control/arm_hold")
def control_arm_hold(request: Request, payload: dict = Body(...)):
    require(request, "caregiver")
    return ctrl_json("/arm_hold", "POST", payload)


@app.post("/api/control/stop_arm")
def control_stop_arm(request: Request):
    require(request, "caregiver")
    return ctrl_json("/stop_arm", "POST")


@app.post("/api/control/connect")
def control_connect(request: Request, payload: dict = Body(...)):
    u = require(request, "admin")
    db.audit(u["username"], "connect", payload.get("mode", ""))
    return ctrl_json("/connect", "POST", payload)


@app.post("/api/control/disconnect")
def control_disconnect(request: Request):
    u = require(request, "admin")
    db.audit(u["username"], "disconnect")
    return ctrl_json("/disconnect", "POST")


@app.post("/api/control/limits")
def control_limits(request: Request, payload: dict = Body(...)):
    u = require(request, "admin")
    db.audit(u["username"], "set_limits", json.dumps(payload))
    return ctrl_json("/limits", "POST", payload)


# ---------------- 视觉（F1/F2） ----------------
def latest_frame():
    raw, _, _ = ctrl("/frame.jpg")
    return raw


@app.get("/api/depth.jpg")
def depth_image(request: Request):
    require(request)
    jpg = latest_frame()
    png, _ = ml.depth_map(jpg)
    if png is None:
        raise HTTPException(500, "深度图生成失败")
    return Response(content=png, media_type="image/png")


# ---------------- 远程推理（图片上传 → 5070 GPU 找东西） ----------------
@app.get("/api/remote_find/status")
def remote_find_status(request: Request):
    """检查远程推理服务是否可用（不消耗 GPU）。"""
    require(request)
    import urllib.request as _ur
    try:
        with _ur.urlopen(INFER + "/health", timeout=3) as r:
            return {"ok": True, "server": INFER, **json.loads(r.read().decode())}
    except Exception as e:
        return {"ok": False, "server": INFER, "error": f"{type(e).__name__}: {e}"}


@app.post("/api/remote_find")
async def remote_find(request: Request, image: UploadFile = File(...), query: str = Form(""),
                      with_depth: bool = Form(False)):
    """上传一张图 + 要找的东西，转给 5070 推理服务，返回框/分数/标注图。

    与 /api/detect 的区别：不依赖机器人实时画面，任意照片都能测（实验室/宿舍/路上拍的）。
    """
    u = require(request)
    query = (query or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    raw = await image.read()
    if not raw:
        raise HTTPException(400, "图片为空")
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "图片过大（上限 20MB）")
    # 中文 → 英文提示在本机完成：5070 端不必重启就能支持新词
    words = [w for w in query.replace("，", " ").replace("、", " ").split() if w]
    en_query = " ".join(ZH2EN.get(w, w) for w in words) or query
    try:
        import requests as _rq
    except ImportError:
        raise HTTPException(500, "后端缺少 requests（ai312 环境应已安装）")
    try:
        r = _rq.post(
            INFER.rstrip("/") + "/find",
            headers={"X-API-Key": INFER_KEY},
            files={"image": (image.filename or "upload.jpg", raw, image.content_type or "image/jpeg")},
            data={"query": en_query, "with_depth": "true" if with_depth else "false"},
            timeout=180,
        )
    except Exception as e:
        raise HTTPException(502, f"连不上远程推理服务（{INFER}）：{type(e).__name__}: {e}")
    if r.status_code != 200:
        raise HTTPException(502, f"远程推理失败 HTTP {r.status_code}：{r.text[:300]}")
    out = r.json()
    db.audit(u["username"], "remote_find",
             f"query={query} count={out.get('count')} latency={out.get('latency_ms')}ms")
    REQUEST_LOG.write({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "remote_find",
               "user": u["username"], "query": query, "count": out.get("count"),
               "latency_ms": out.get("latency_ms"), "device": out.get("device"),
               "image_bytes": len(raw)})
    return out


def _safe_assess_illumination(jpg: bytes) -> dict | None:
    try:
        return ml.assess_frame_illumination(jpg)
    except Exception:
        return None


@app.post("/api/detect")
def detect(request: Request, payload: dict = Body(...)):
    u = require(request)
    query = (payload.get("query") or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    filter_bg = bool(payload.get("filter_bg", True))
    max_dist_m = max(0.5, min(6.0, float(payload.get("max_dist_m", 2.2))))
    text = _query_to_prompt(query)
    jpg = latest_frame()
    illum = _safe_assess_illumination(jpg)
    items, filtered = ml.detect(
        jpg, text, nms_iou=0.5, filter_bg=filter_bg, max_dist_m=max_dist_m, return_filtered=True
    )
    db.audit(u["username"], "detect", f"{query} -> {text} kept={len(items)} bg_filtered={len(filtered)}")
    return {
        "query": query, "prompt": text,
        "items": items, "count": len(items),
        "filtered_out": filtered, "filtered_count": len(filtered),
        "raw_count": len(items) + len(filtered),
        "filter_bg": filter_bg, "max_dist_m": max_dist_m,
        "illumination": illum,
    }


# ---------------- 房间 / 地标 ----------------
@app.get("/api/rooms")
def rooms(request: Request):
    require(request)
    with db.conn() as c:
        rms = [dict(r) for r in c.execute("SELECT * FROM rooms ORDER BY id")]
        for r in rms:
            r["landmarks"] = [dict(x) for x in c.execute(
                "SELECT * FROM landmarks WHERE room_id=? ORDER BY id", (r["id"],))]
    return rms


@app.post("/api/rooms")
def add_room(request: Request, payload: dict = Body(...)):
    u = require(request, "admin")
    with db.conn() as c:
        try:
            cur = c.execute("INSERT INTO rooms(name, note, created) VALUES(?,?,?)",
                            (payload["name"], payload.get("note", ""), db.now()))
        except Exception:
            raise HTTPException(400, "房间已存在")
    db.audit(u["username"], "add_room", payload["name"])
    return {"id": cur.lastrowid}


@app.post("/api/rooms/{room_id}/landmarks")
def add_landmark(request: Request, room_id: int, payload: dict = Body(...)):
    u = require(request, "admin")
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO landmarks(room_id, name, tag_id, x, y, created) VALUES(?,?,?,?,?,?)",
            (room_id, payload["name"], payload.get("tag_id", ""),
             float(payload.get("x", 0)), float(payload.get("y", 0)), db.now()))
    db.audit(u["username"], "add_landmark", payload["name"])
    return {"id": cur.lastrowid}


# ---------------- 暗光中断与人工确认 ----------------
RECOVERY = Recovery(lambda: ctrl_json("/state"), lambda: latest_frame())


@app.get("/api/recovery")
def current_checkpoint(request: Request):
    require(request, "caregiver")
    with RECOVERY.lock:
        return {"checkpoint": RECOVERY.point.public() if RECOVERY.point else None}


@app.post("/api/tasks/{task_id}/recheck")
def recheck_task(request: Request, task_id: int):
    u = require(request, "caregiver")
    result = RECOVERY.review(task_id, u["username"])
    db.audit(u["username"], "light_recheck", f"task {task_id} allowed={result['allowed']}")
    return result


@app.post("/api/tasks/{task_id}/resume")
def resume_task(request: Request, task_id: int, payload: dict = Body(...)):
    u = require(request, "caregiver")
    result = RECOVERY.confirm(task_id, u["username"], payload, request)
    db.audit(u["username"], "light_resume", f"task {task_id} -> {result.get('task_id')}")
    return result


@app.post("/api/tasks/{task_id}/dismiss")
def dismiss_checkpoint(request: Request, task_id: int):
    u = require(request, "caregiver")
    RECOVERY.dismiss(task_id)
    db.audit(u["username"], "light_dismiss", f"task {task_id}")
    return {"ok": True}


def _review_path(jpg, cfg=None):
    analysis = _obstacle_scan_frame(jpg, cfg or {})
    if analysis.get("blocked") is not False:
        return False, "前方可能有障碍，请手动核实路线"
    center = (analysis.get("sectors") or {}).get("center_m")
    if center is None or not math.isfinite(center) or center <= 0:
        return False, "深度数据不足，无法复核前方通道"
    return True, "前方未检测到阻挡，请另行核实侧方、后方及整段路径"


def _review_target(jpg, query, identity, max_dist=2.2, expected=None, items=None):
    """Read-only association. Never update the ledger with the frame being verified."""
    if items is None:
        items, _ = _auto_grasp_detect(jpg, _query_to_prompt(query), max_dist)
    label = object_ledger.canonical_label_zh(expected or LEDGER.extract_target_label(query) or query)
    candidates = [item for item in items
                  if object_ledger.canonical_label_zh(item.get("label_zh") or item.get("label", "")) == label
                  and auto_grasp.select_grasp_target([item])[0]]
    if len(candidates) != 1:
        return False, f"新画面有 {len(candidates)} 个可抓取的{label}候选，无法确认唯一目标"
    if not _ledger_enabled():
        return False, "LEDGER 未启用，无法核实原目标"
    anchor = _load_anchor()
    st = ctrl_json("/state")
    diff = _anchor_odom_diff(anchor, st) if anchor else None
    if (not diff or diff["yaw_diff_deg"] is None or anchor.get("mode") != st.get("mode")
            or (st.get("mode") == "real" and not st.get("odom_pose"))):
        return False, "缺少同一基准点下的有效位姿，无法和 LEDGER 核对"
    h, w = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape[:2]
    obs = object_ledger.observations_from_detections(
        candidates, diff["rel_x_m"], diff["rel_y_m"], -math.radians(diff["yaw_diff_deg"]), w, h)
    if not obs:
        return False, "新画面中目标的距离无法核实"
    match = LEDGER.match_observation(obs[0], since=anchor.get("set_at"))
    if not match:
        return False, "LEDGER 中没有唯一且近期的位置匹配，请手动确认物品"
    if identity.setdefault("id", match["id"]) != match["id"]:
        return False, "匹配的 LEDGER 编号发生变化，请手动确认目标"
    if st.get("mode") == "real":
        arm = st.get("arm_pos")
        if (not arm or len(arm) < 2 or st.get("arm_age_s") is None or st["arm_age_s"] > 1
                or math.dist(arm[:2], auto_grasp.ARM_PATROL_POS) > auto_grasp.ARM_STEP_MIN_MM
                or st.get("grip_age_s") is None or st["grip_age_s"] > 1 or st.get("gripper_status") != "open"):
            return False, "LEDGER 位置相符，但未核实收臂和开爪状态，请手动接管"
    note = f"新画面与 LEDGER #{match['id']} 的{label}位置相符，偏差约 {match['offset_m']*100:.1f} 厘米，请核对实物"
    return True, note, match["revision"]


# ---------------- 任务 ----------------
@app.get("/api/tasks")
def list_tasks(request: Request):
    require(request)
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 50")]


@app.post("/api/tasks/find")
def task_find(request: Request, payload: dict = Body(...)):
    u = require(request)
    query = payload.get("query", "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    filter_bg = bool(payload.get("filter_bg", True))
    max_dist_m = max(0.5, min(6.0, float(payload.get("max_dist_m", 2.2))))
    text = _query_to_prompt(query)
    jpg = latest_frame()
    illum = _safe_assess_illumination(jpg)
    items, filtered = ml.detect(
        jpg, text, nms_iou=0.5, filter_bg=filter_bg, max_dist_m=max_dist_m, return_filtered=True
    )
    # 存一张标注截图（绿=可抓/地面，橙=大件告警）
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    for it in items[:8]:
        x1, y1, x2, y2 = [int(v) for v in it["box"]]
        col = (0, 165, 255) if it.get("zone") == "alert_large" else (0, 255, 0)
        cv2.rectangle(img, (x1, y1), (x2, y2), col, 2)
    shot_dir = os.path.join(ROOT, "results", "find")
    os.makedirs(shot_dir, exist_ok=True)
    shot = os.path.join(shot_dir, f"find_{int(time.time())}.jpg")
    cv2.imwrite(shot, img)
    status = "found" if items else "not_found"
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created, finished) "
            "VALUES(?,?,?,?,?,?,?)",
            ("find", json.dumps({"query": query, "prompt": text, "filter_bg": filter_bg,
                                 "max_dist_m": max_dist_m}, ensure_ascii=False),
             status, json.dumps({"items": items[:20], "filtered_count": len(filtered),
                                 "shot": os.path.relpath(shot, ROOT)},
                                ensure_ascii=False), u["username"], db.now(), db.now()))
    db.audit(u["username"], "find", f"{query} -> {len(items)} 前景 / 滤除 {len(filtered)} 背景")
    ledger_summary = None
    if _ledger_enabled() and illum and not illum["low_light_warning"]:
        h_img, w_img = (img.shape[0], img.shape[1]) if img is not None else (360, 640)
        ledger_summary = _ledger_ingest_detections(
            items, img_w=w_img, img_h=h_img, task_id=cur.lastrowid,
            photo_path=os.path.relpath(shot, ROOT),
        )
    resp = {"task_id": cur.lastrowid, "query": query, "items": items,
            "count": len(items), "filtered_count": len(filtered), "status": status,
            "illumination": illum}
    if ledger_summary is not None:
        resp["ledger"] = ledger_summary
    return resp


@app.post("/api/tasks/{task_id}/run")
def run_task(request: Request, task_id: int, payload: dict | None = Body(default=None)):
    return _run_plan(request, task_id, payload)


def _run_plan(request, task_id, payload, completed=None, first_distance=0.2):
    u = require(request, "caregiver")
    with db.conn() as c:
        task = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not task:
        raise HTTPException(404, "任务不存在")
    if task["kind"] != "patrol":
        raise HTTPException(400, "只有巡检任务可以执行")
    if task["status"] not in (("aborted",) if completed is not None else ("planned", "finished")):
        raise HTTPException(409, "任务状态不允许执行")
    st = ctrl_json("/state")
    confirm = bool(payload.get("confirm_real")) if isinstance(payload, dict) else False
    if st.get("mode") != "replay":
        if not confirm:
            raise HTTPException(409, "真机执行需现场确认：请传 confirm_real=true（确保周围 1.5m 无障碍）")
        if st.get("battery") is not None and st["battery"] < 25:
            raise HTTPException(409, f"电量过低（{st['battery']}%），拒绝真机执行")
    plan = json.loads(task["payload"]).get("plan", [])
    steps = list(completed or [])
    with db.conn() as c:
        c.execute("UPDATE tasks SET status='running' WHERE id=?", (task_id,))
    auto = AutonomousControl(ctrl_json, latest_frame)
    blocked = {}
    status = "finished"
    for name in plan[len(steps):]:
        st = ctrl_json("/state")
        if st.get("estop"):
            status = "aborted"
            steps.append({"landmark": name, "result": "aborted: estop"})
            break
        dist, first_distance = first_distance, 0.2
        try:
            auto.command("/move", "POST", {"x": dist, "y": 0.0, "z": 0.0})
        except AutonomyBlocked as exc:
            blocked = exc.result()
            status = "aborted"
            done = list(steps)
            remaining = (exc.progress or {}).get("remaining", dist)
            RECOVERY.remember(task_id, blocked, st.get("mode"),
                              f"地标巡检已完成 {len(done)}/{len(plan)}，下一站 {name}，前进 {remaining} 米",
                              lambda req: _run_plan(req, task_id, {"confirm_real": st.get("mode") == "real"}, done, remaining),
                              _review_path)
            steps.append({"landmark": name, "result": str(exc)})
            break
        steps.append({"landmark": name, "result": f"{st.get('mode')} move {dist}m"})
    with db.conn() as c:
        c.execute("UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
                  (status, json.dumps({"steps": steps, "mode": st.get("mode"), **blocked},
                                      ensure_ascii=False), db.now(), task_id))
    db.audit(u["username"], "patrol_run", f"task {task_id}: {len(steps)} 步")
    return {"ok": status == "finished", "task_id": task_id, "steps": steps, "status": status, **blocked}


@app.post("/api/tasks/fetch")
def task_fetch(request: Request, payload: dict = Body(...)):
    """找东西→取回（replay 演示动作序列：对准→伸臂→夹取→回收）。真机暂未开放。"""
    u = require(request, "caregiver")
    query = (payload.get("query") or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    st = ctrl_json("/state")
    if st.get("mode") != "replay" and not payload.get("confirm_real"):
        raise HTTPException(409, "真机取回需现场确认：请传 confirm_real=true")
    steps = []
    auto = AutonomousControl(ctrl_json, latest_frame)
    result = {"ok": True, "status": "finished"}
    for ep, act in [("/arm", {"x_mm": 20, "y_mm": 0}), ("/grab", {"action": "open"}),
                    ("/arm", {"x_mm": 10, "y_mm": -5}), ("/grab", {"action": "close"}),
                    ("/arm", {"x_mm": -20, "y_mm": 0})]:
        try:
            auto.command(ep, "POST", act)
        except AutonomyBlocked as exc:
            result = exc.result()
            break
        steps.append({"api": ep, **act})
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created, finished) "
            "VALUES(?,?,?,?,?,?,?)",
            ("fetch", json.dumps({"query": query}, ensure_ascii=False), result["status"],
             json.dumps({"steps": steps, "mode": st.get("mode"), **result},
                        ensure_ascii=False), u["username"], db.now(), db.now()))
    if result.get("reason_code"):
        identity = {}
        summary = "取回序列尚未开始，下一步前伸机械臂 20 毫米"
        if steps:
            summary = f"取回序列已执行 {len(steps)} 步。机械臂或夹爪已动作，请手动接管，勿重复取回。"
        RECOVERY.remember(cur.lastrowid, result, st.get("mode"), summary,
                          None if steps else lambda req: task_fetch(req, {"query": query, "confirm_real": st.get("mode") == "real"}),
                          lambda jpg: _review_target(jpg, query, identity))
        with db.conn() as c:
            c.execute("UPDATE tasks SET result=? WHERE id=?",
                      (json.dumps({"steps": steps, "mode": st.get("mode"), **result}, ensure_ascii=False), cur.lastrowid))
    db.audit(u["username"], "fetch", query)
    return {**result, "task_id": cur.lastrowid, "query": query, "steps": steps}


# ---------------- 自主识别 → 视觉伺服对准 → 安全夹取 ----------------
_AUTO_GRASP_LOCK = threading.Lock()
_AUTO_GRASP_ACTIVE: dict = {"task_id": None, "controller": None, "state": None}
_AUTO_GRASP_HISTORY: dict[int, dict] = {}


def _auto_grasp_detect(jpg_bytes: bytes, prompt: str, max_dist_m: float):
    return ml.detect(
        jpg_bytes, prompt, nms_iou=0.5, filter_bg=True,
        max_dist_m=max_dist_m, return_filtered=True,
    )


def _auto_grasp_finalize(task_id: int, username: str, res: dict):
    with db.conn() as c:
        c.execute(
            "UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
            (res.get("status", "finished"),
             json.dumps(res, ensure_ascii=False),
             res.get("finished_at") or db.now(),
             task_id),
        )
        if res.get("status") == "non_graspable":
            t = res.get("target") or {}
            desc = (f"自主夹取拦截不可抓目标：{t.get('label', res.get('query', ''))}"
                    f"（距离 {t.get('dist_m')}m，估算宽 {t.get('est_width_cm')}cm），仅拍照告警")
            c.execute(
                "INSERT INTO alerts(room_id, kind, description, photo, status, created) "
                "VALUES(?,?,?,?,?,?)",
                (None, "non_graspable", desc, res.get("latest_shot") or "", "open", db.now()),
            )
    db.audit(username, "auto_grasp_done",
             f"task {task_id} query={res.get('query')} status={res.get('status')} "
             f"iters={res.get('iters_used')} steps={len(res.get('steps') or [])}")


@app.post("/api/tasks/auto_grasp")
def start_auto_grasp(request: Request, payload: dict = Body(...)):
    return _start_auto_grasp(request, payload)


def _start_auto_grasp(request, payload, identity=None):
    u = require(request, "caregiver")
    query = (payload.get("query") or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    surface = str(payload.get("surface") or "tile").strip().lower()
    if surface not in ("tile", "wood", "carpet"):
        surface = "tile"
    max_dist_m = max(0.5, min(4.0, float(payload.get("max_dist_m", 2.2))))
    max_iters = max(1, min(15, int(payload.get("max_iters", 8))))
    power = max(10, min(100, int(payload.get("power", 80))))
    scan_if_missing = bool(payload.get("scan_if_missing", True))
    confirm_real = bool(payload.get("confirm_real", False))
    dry_run = bool(payload.get("dry_run", False))
    drop_after = bool(payload.get("drop_after", False))
    sync = bool(payload.get("sync", False))

    st = ctrl_json("/state")
    if not st.get("connected"):
        raise HTTPException(409, "机器人未连接（先连接真机或 replay）")
    if st.get("estop"):
        raise HTTPException(423, "当前处于急停状态，请先解除急停")
    mode = st.get("mode") or "replay"
    if mode == "real" and not dry_run and not confirm_real:
        raise HTTPException(409, "真机自主抓取需现场确认：请勾选 confirm_real=true（确保周围 1.5m 无障碍）")
    if mode == "real" and st.get("battery") is not None and st["battery"] < 25:
        raise HTTPException(409, f"电量过低（{st['battery']}% < 25%），拒绝启动")

    prompt = _query_to_prompt(query)
    continuation = identity is not None
    if identity is None:
        identity = {}

    def detect_target(jpg, prompt, max_dist):
        items, filtered = _auto_grasp_detect(jpg, prompt, max_dist)
        if continuation:
            matched, reason, *_ = _review_target(jpg, query, identity, max_dist, items=items)
            if not matched:
                raise auto_grasp.TargetMismatch(reason)
            label = object_ledger.canonical_label_zh(LEDGER.extract_target_label(query) or query)
            items = [it for it in items if object_ledger.canonical_label_zh(
                it.get("label_zh") or it.get("label", "")) == label]
        elif _ledger_enabled() and "id" not in identity and items:
            # Capture a known ledger ID while the target is visible, before any interruption.
            try:
                _review_target(jpg, query, identity, max_dist, items=items)
            except Exception:
                pass
        return items, filtered

    with _AUTO_GRASP_LOCK:
        cur_active = _AUTO_GRASP_ACTIVE.get("state")
        if cur_active and cur_active.get("status") == "running":
            raise HTTPException(409, f"已有自主抓取任务 #{_AUTO_GRASP_ACTIVE['task_id']} 正在运行，请等待完成或先取消")

        with db.conn() as c:
            cur = c.execute(
                "INSERT INTO tasks(kind, payload, status, result, created_by, created) "
                "VALUES(?,?,?,?,?,?)",
                ("auto_grasp",
                 json.dumps({
                     "query": query, "prompt": prompt, "surface": surface,
                     "max_dist_m": max_dist_m, "max_iters": max_iters,
                     "scan_if_missing": scan_if_missing, "dry_run": dry_run,
                     "power": power, "drop_after": drop_after, "mode": mode,
                 }, ensure_ascii=False),
                 "running", "{}", u["username"], db.now()),
            )
            task_id = cur.lastrowid

        shot_dir = os.path.join(ROOT, "results", "auto_grasp", f"task_{task_id}")

        def _on_update(snap: dict):
            if snap.get("reason_code"):
                # Publish the terminal state only once its checkpoint is registered.
                return
            snap["task_id"] = task_id
            with _AUTO_GRASP_LOCK:
                _AUTO_GRASP_HISTORY[task_id] = snap
                if _AUTO_GRASP_ACTIVE.get("task_id") == task_id:
                    _AUTO_GRASP_ACTIVE["state"] = snap

        ctl = auto_grasp.AutoGraspController(
            ctrl_fn=ctrl_json,
            frame_fn=latest_frame,
            detect_fn=detect_target,
            shot_dir=shot_dir,
            root_dir=ROOT,
            on_update=_on_update,
        )
        init_state = {
            "task_id": task_id, "status": "running", "phase": "PRECHECK",
            "query": query, "prompt": prompt, "surface": surface,
            "mode": mode, "dry_run": dry_run, "message": "自主抓取已启动",
            "steps": [], "shots": [], "latest_shot": None, "z3_checks": [],
            "iters_used": 0, "started_at": db.now(), "updated_at": db.now(),
        }
        _AUTO_GRASP_ACTIVE["task_id"] = task_id
        _AUTO_GRASP_ACTIVE["controller"] = ctl
        _AUTO_GRASP_ACTIVE["state"] = init_state
        _AUTO_GRASP_HISTORY[task_id] = init_state

    db.audit(u["username"], "auto_grasp_start",
             f"task {task_id} query={query} mode={mode} dry_run={dry_run}")

    def _worker():
        try:
            res = ctl.run(
                query=query, prompt=prompt, surface=surface,
                max_dist_m=max_dist_m, max_iters=max_iters,
                scan_if_missing=scan_if_missing, confirm_real=confirm_real,
                dry_run=dry_run, power=power, drop_after=drop_after,
            )
            res["task_id"] = task_id
            if res.get("reason_code"):
                last = res.get("last_manipulation")
                summary = f"重新识别{query}，从当前位置重新对准。不会重复之前的底盘动作。"
                if last:
                    summary = _manual_arm_summary(last)
                expected = (res.get("target") or {}).get("label")
                RECOVERY.remember(
                    task_id, res, mode, summary,
                    None if last else lambda req: _start_auto_grasp(
                        req, {**payload, "scan_if_missing": False, "confirm_real": mode == "real"}, identity),
                    lambda jpg: _review_target(jpg, query, identity, max_dist_m, expected))
            with _AUTO_GRASP_LOCK:
                _AUTO_GRASP_HISTORY[task_id] = res
                if _AUTO_GRASP_ACTIVE.get("task_id") == task_id:
                    _AUTO_GRASP_ACTIVE["state"] = res
                    _AUTO_GRASP_ACTIVE["controller"] = None
            _auto_grasp_finalize(task_id, u["username"], res)
            return res
        except Exception as e:
            err_res = {
                "task_id": task_id, "status": "failed", "phase": "FAILED",
                "query": query, "message": f"后台异常：{e!r}",
                "finished_at": db.now(), "steps": [], "shots": [],
            }
            with _AUTO_GRASP_LOCK:
                _AUTO_GRASP_HISTORY[task_id] = err_res
                if _AUTO_GRASP_ACTIVE.get("task_id") == task_id:
                    _AUTO_GRASP_ACTIVE["state"] = err_res
                    _AUTO_GRASP_ACTIVE["controller"] = None
            _auto_grasp_finalize(task_id, u["username"], err_res)
            return err_res

    if sync:
        res = _worker()
        return {"ok": res.get("status") == "finished", **res}

    threading.Thread(target=_worker, daemon=True, name=f"auto_grasp_{task_id}").start()
    return {"ok": True, **init_state}


@app.get("/api/tasks/auto_grasp/status")
def auto_grasp_status(request: Request, task_id: int | None = None):
    """查询当前或指定自主抓取任务的实时状态、步进日志与最新标注帧。"""
    require(request)
    with _AUTO_GRASP_LOCK:
        if task_id is not None and task_id in _AUTO_GRASP_HISTORY:
            return dict(_AUTO_GRASP_HISTORY[task_id])
        if task_id is None and _AUTO_GRASP_ACTIVE.get("state") is not None:
            return dict(_AUTO_GRASP_ACTIVE["state"])

    with db.conn() as c:
        if task_id is not None:
            row = c.execute("SELECT * FROM tasks WHERE id=? AND kind='auto_grasp'", (task_id,)).fetchone()
        else:
            row = c.execute("SELECT * FROM tasks WHERE kind='auto_grasp' ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return {"status": "idle", "phase": "IDLE", "message": "暂无自主抓取记录", "steps": [], "shots": []}
    try:
        res = json.loads(row["result"] or "{}")
    except Exception:
        res = {}
    res.setdefault("task_id", row["id"])
    res.setdefault("status", row["status"])
    return res


@app.post("/api/tasks/auto_grasp/cancel")
def cancel_auto_grasp(request: Request):
    """安全中止正在运行的自主抓取任务并立即停车。"""
    u = require(request)
    with _AUTO_GRASP_LOCK:
        ctl = _AUTO_GRASP_ACTIVE.get("controller")
        tid = _AUTO_GRASP_ACTIVE.get("task_id")
    if ctl is not None:
        ctl.cancel()
        db.audit(u["username"], "auto_grasp_cancel", f"task {tid}")
        return {"ok": True, "cancelled": True, "task_id": tid}
    return {"ok": True, "cancelled": False, "message": "当前没有运行中的自主抓取任务"}


def _manual_arm_summary(last):
    if last.get("action") == "close":
        return "已发出闭爪指令，夹稳情况未知。请核实物品后手动接管，避免再次张爪。"
    if last.get("action") == "open":
        return "已发出张爪指令。请核实物品和机械臂位置，手动接管。"
    return f"机械臂已动作，最后一步为 ({last.get('x_mm')}, {last.get('y_mm')}) 毫米。请核实夹爪和目标位置，手动接管。"


@app.post("/api/tasks/auto_grasp/release")
def release_auto_grasp(request: Request, payload: dict | None = Body(default=None)):
    """安全放下已抓取物品并收回机械臂至巡检平视姿态。"""
    u = require(request, "caregiver")
    payload = payload or {}
    confirm_real = bool(payload.get("confirm_real", False))
    dry_run = bool(payload.get("dry_run", False))
    power = max(10, min(100, int(payload.get("power", 80))))

    st = ctrl_json("/state")
    if not st.get("connected"):
        raise HTTPException(409, "机器人未连接")
    if st.get("estop"):
        raise HTTPException(423, "当前处于急停状态，请先解除急停")
    mode = st.get("mode") or "replay"
    if mode == "real" and not dry_run and not confirm_real:
        raise HTTPException(409, "真机放下需现场确认：请传 confirm_real=true")

    shot_dir = os.path.join(ROOT, "results", "auto_grasp", "release")
    ctl = auto_grasp.AutoGraspController(
        ctrl_fn=ctrl_json, frame_fn=latest_frame, detect_fn=_auto_grasp_detect,
        shot_dir=shot_dir, root_dir=ROOT,
    )
    state = {"status": "running", "phase": "RELEASE", "mode": mode, "dry_run": dry_run,
             "steps": [], "shots": [], "latest_shot": None}
    try:
        ok = ctl.execute_release_sequence(state, mode, dry_run=dry_run, power=power)
    except AutonomyBlocked as exc:
        ok = False
        state.update(exc.result(), phase="ABORTED")
    state["status"] = "finished" if ok else state.get("status", "aborted")
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created, finished) "
            "VALUES(?,?,?,?,?,?,?)",
            ("auto_grasp_release", json.dumps({"mode": mode, "dry_run": dry_run, "power": power}),
             state["status"], json.dumps(state, ensure_ascii=False), u["username"], db.now(), db.now()),
        )
        tid = cur.lastrowid
    if state.get("reason_code"):
        state["last_manipulation"] = ctl.autonomy.last_manipulation
        RECOVERY.remember(tid, state, mode, "放下任务中断，请核实物品和机械臂位置，手动接管。", None)
        with db.conn() as c:
            c.execute("UPDATE tasks SET result=? WHERE id=?", (json.dumps(state, ensure_ascii=False), tid))
    db.audit(u["username"], "auto_grasp_release", f"task {tid} status={state['status']}")
    return {"ok": ok, "task_id": tid, **state}


@app.post("/api/tasks/patrol_loop")
def patrol_loop(request: Request, payload: dict = Body(...)):
    return _patrol_loop(request, payload)


def _patrol_loop(request, payload, completed=0, remainder=None):
    u = require(request, "caregiver")
    st = ctrl_json("/state")
    if st.get("mode") != "real":
        raise HTTPException(409, "仅真机模式可用")
    if not payload.get("confirm_real"):
        raise HTTPException(409, "需现场确认：传 confirm_real=true（周围 1.5m 无障碍）")
    if st.get("battery") is not None and st["battery"] < 25:
        raise HTTPException(409, f"电量过低（{st['battery']}%）")
    side = float(payload.get("side_m", 0.3))
    if not (0.1 <= side <= 0.6):
        raise HTTPException(400, "side_m 需在 0.1–0.6 米之间")
    # 分段限速：把第 4 周标定值写进这里（或环境变量），默认保守值
    fwd = float(payload.get("forward_speed", os.environ.get("PATROL_FWD_SPEED", "0.35")))
    turn = float(payload.get("turn_speed", os.environ.get("PATROL_TURN_SPEED", "60")))
    fwd = max(0.1, min(1.0, fwd))
    turn = max(10.0, min(120.0, turn))
    cap_interval = _parse_capture_interval(payload.get("auto_capture_interval_s"))
    cap_ranging = bool(payload.get("auto_capture_to_ranging", False))
    steps, shots = [], []
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created) "
            "VALUES(?,?,?,?,?,?)",
            ("patrol", json.dumps({"side_m": side, "square": True,
                                   "forward_speed": fwd, "turn_speed": turn,
                                   "auto_capture_interval_s": cap_interval}, ensure_ascii=False),
             "running", "{}", u["username"], db.now()))
        task_id = cur.lastrowid
    task_shot_dir, task_folder = _patrol_task_dir(task_id)
    auto_items = []
    auto = AutonomousControl(ctrl_json, latest_frame)
    blocked = {}
    with _AutoCaptureSession(
        task_id, cap_interval, task_shot_dir,
        also_save_ranging=cap_ranging,
        dedup_frames=bool(payload.get("auto_capture_dedup", False)),
    ) as cap:
        try:
            for corner in range(completed // 2, 4):
                if ctrl_json("/state").get("estop"):
                    steps.append({"corner": corner + 1, "result": "aborted: estop"})
                    break
                if corner * 2 >= completed:
                    length, remainder = remainder or side, None
                    mv_fwd = {"x": length, "y": 0, "z": 0, "speed": fwd}
                    auto.command("/move", "POST", mv_fwd, timeout=_move_http_timeout(mv_fwd))
                    steps.append({"corner": corner + 1, "action": f"forward {length}m", "result": "ok"})
                angle, remainder = remainder or 90, None
                mv_turn = {"x": 0, "y": 0, "z": -angle, "speed": fwd, "z_speed": turn}
                auto.command("/move", "POST", mv_turn, timeout=_move_http_timeout(mv_turn))
                steps.append({"corner": corner + 1, "action": f"turn {angle}°", "result": "ok"})
                try:
                    jpg = ctrl("/frame.jpg")[0]
                    os.makedirs(task_shot_dir, exist_ok=True)
                    p = os.path.join(task_shot_dir, f"loop_{task_id}_{corner+1}.jpg")
                    open(p, "wb").write(jpg)
                    shots.append(os.path.relpath(p, ROOT))
                except Exception:
                    pass
            status = "finished" if completed + len(steps) == 8 and steps[-1]["result"] == "ok" else "aborted"
        except AutonomyBlocked as exc:
            blocked = exc.result()
            status = "aborted"
            n = completed + len(steps)
            left = (exc.progress or {}).get("remaining", angle if n % 2 else length)
            action = f"右转 {left}°" if n % 2 else f"前进 {left} 米"
            RECOVERY.remember(task_id, blocked, "real", f"方形巡检已完成 {n}/8，下一步{action}",
                              lambda req: _patrol_loop(req, payload, n, left), _review_path)
            steps.append({"corner": corner + 1, "result": str(exc)})
        except HTTPException as e:
            status = "failed"
            steps.append({"error": str(e.detail)})
    auto_items = cap.items
    shots.extend(cap.paths)
    with db.conn() as c:
        c.execute("UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
                  (status, json.dumps({**blocked, "steps": steps, "shots": shots,
                                       "shot_folder": task_folder,
                                       "auto_shots": auto_items,
                                       "auto_capture_count": len(auto_items)}, ensure_ascii=False),
                   db.now(), task_id))
    db.audit(u["username"], "patrol_loop", f"task {task_id} side={side} auto_shots={len(auto_items)}")
    return {**blocked, "task_id": task_id, "status": status, "steps": steps, "shots": shots,
            "shot_folder": task_folder, "auto_shots": auto_items, "auto_capture_count": len(auto_items)}


# ---------------- 自定义巡检路线（步骤自由编辑） ----------------
ROUTES_DIR = os.path.join(ROOT, "data", "routes")
ROUTE_ACTIONS = {"forward", "backward", "left", "right", "turn_left", "turn_right",
                 "stop", "photo", "wait"}
ROUTE_LIMITS = {
    "linear": (0.05, 10.0),   # m（单步可写很长，执行时按块切分）
    "turn": (5.0, 360.0),     # deg（单步可写整圈，执行时按块切分）
    "wait": (0.5, 30.0),      # s
    "speed": (0.1, 1.0),      # m/s
    "turn_speed": (10.0, 120.0),
    "max_steps": 60,
}
# 每块的最大长度/角度：底层已改为 drive_speed 连续线性控制 + 50ms 急停响应，默认 1.0m 一次走完零停顿
ROUTE_CHUNK_M = max(0.2, min(1.0, float(os.environ.get("ROUTE_CHUNK_M", "1.0"))))
ROUTE_CHUNK_DEG = max(30.0, min(180.0, float(os.environ.get("ROUTE_CHUNK_DEG", "90"))))
ROUTE_CHUNK_PAUSE_S = max(0.0, min(1.0, float(os.environ.get("ROUTE_CHUNK_PAUSE_S", "0.0"))))


def _move_http_timeout(mv: dict) -> float:
    """按单块位移/转角与速度估算后端等待控制服务 /move 的 HTTP 超时（秒）。"""
    sp = max(0.1, float(mv.get("speed", 0.5)))
    zs = max(10.0, float(mv.get("z_speed", 90.0)))
    dist = (float(mv.get("x", 0)) ** 2 + float(mv.get("y", 0)) ** 2) ** 0.5
    t_est = max(dist / sp, abs(float(mv.get("z", 0))) / zs)
    return max(20.0, min(45.0, t_est * 2.0 + 16.0))


def _split_chunks(total: float, chunk: float):
    """把一步拆成 n 个等长块，每块 <= chunk。"""
    total = abs(float(total))
    n = max(1, int(-(-total // chunk)))  # ceil
    return [round(total / n, 4)] * n


def _route_path(name: str) -> str:
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_ 中文（）()")
    safe = safe.strip().replace(" ", "_")
    if not safe:
        raise HTTPException(400, "路线名不能为空")
    return os.path.join(ROUTES_DIR, safe + ".json")


def _validate_steps(steps):
    if not isinstance(steps, list) or not steps:
        raise HTTPException(400, "steps 必须是非空数组")
    if len(steps) > ROUTE_LIMITS["max_steps"]:
        raise HTTPException(400, f"步骤过多（上限 {ROUTE_LIMITS['max_steps']} 步）")
    out = []
    for i, raw in enumerate(steps, 1):
        if not isinstance(raw, dict):
            raise HTTPException(400, f"第 {i} 步格式不对")
        act = str(raw.get("action", "")).strip()
        if act not in ROUTE_ACTIONS:
            raise HTTPException(400, f"第 {i} 步动作不支持：{act}")
        step = {"action": act, "note": str(raw.get("note", ""))[:40]}
        if act in ("forward", "backward", "left", "right"):
            v = float(raw.get("value", 0))
            lo, hi = ROUTE_LIMITS["linear"]
            if not (lo <= abs(v) <= hi):
                raise HTTPException(400, f"第 {i} 步距离需在 {lo}–{hi} 米")
            step["value"] = round(abs(v), 3)
        elif act in ("turn_left", "turn_right"):
            v = float(raw.get("value", 0))
            lo, hi = ROUTE_LIMITS["turn"]
            if not (lo <= abs(v) <= hi):
                raise HTTPException(400, f"第 {i} 步角度需在 {lo}–{hi} 度")
            step["value"] = round(abs(v), 1)
        elif act == "wait":
            v = float(raw.get("value", 1))
            lo, hi = ROUTE_LIMITS["wait"]
            if not (lo <= v <= hi):
                raise HTTPException(400, f"第 {i} 步等待需在 {lo}–{hi} 秒")
            step["value"] = round(v, 1)
        if act in ("forward", "backward", "left", "right") and raw.get("speed") is not None:
            sp = float(raw["speed"])
            lo, hi = ROUTE_LIMITS["speed"]
            if not (lo <= sp <= hi):
                raise HTTPException(400, f"第 {i} 步速度需在 {lo}–{hi} m/s")
            step["speed"] = round(sp, 2)
        if act in ("turn_left", "turn_right") and raw.get("turn_speed") is not None:
            ts = float(raw["turn_speed"])
            lo, hi = ROUTE_LIMITS["turn_speed"]
            if not (lo <= ts <= hi):
                raise HTTPException(400, f"第 {i} 步转向速度需在 {lo}–{hi} deg/s")
            step["turn_speed"] = round(ts, 1)
        out.append(step)
    return out


def _step_to_move(step, plan_fwd, plan_turn):
    act = step["action"]
    if act in ("forward", "backward", "left", "right"):
        d = step["value"]
        sp = step.get("speed", plan_fwd)
        if act == "forward":
            return {"x": d, "y": 0, "z": 0, "speed": sp}
        if act == "backward":
            return {"x": -d, "y": 0, "z": 0, "speed": sp}
        if act == "left":
            return {"x": 0, "y": -d, "z": 0, "speed": sp}
        return {"x": 0, "y": d, "z": 0, "speed": sp}
    if act in ("turn_left", "turn_right"):
        # 实测：z>0 = 左转（逆时针），z<0 = 右转（顺时针）
        ang = step["value"] if act == "turn_left" else -step["value"]
        return {"x": 0, "y": 0, "z": ang, "speed": plan_fwd,
                "z_speed": step.get("turn_speed", plan_turn)}
    return None


ANCHOR_FILE = os.path.join(ROUTES_DIR, "_anchor.json")
MOTION_ACTIONS = {"forward", "backward", "left", "right", "turn_left", "turn_right"}


def _parse_capture_interval(raw) -> float:
    """解析巡检自动定时抓拍间隔（秒）：0 或空表示关闭，开启时限制在 0.05–30 秒。"""
    if raw is None or raw == "" or raw is False:
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if v <= 0:
        return 0.0
    return round(max(0.05, min(30.0, v)), 2)


def _patrol_task_dir(task_id: int) -> tuple[str, str]:
    """按巡检任务开始时间生成分类目录：results/patrol/YYYY-MM-DD_HH-MM-SS_task<id>/。"""
    folder = f"{time.strftime('%Y-%m-%d_%H-%M-%S')}_task{task_id}"
    return os.path.join(ROOT, "results", "patrol", folder), folder


class _AutoCaptureSession:
    """巡检期间后台定时抓拍：直接读控制服务缓存 JPEG（~2ms），可选纯 CPU dHash 去重，按任务时间文件夹分类保存。"""

    def __init__(self, task_id: int, interval_s: float, task_dir: str,
                 also_save_ranging: bool = False, max_shots: int = 120,
                 dedup_frames: bool = False, dedup_max_hamming: int = 6):
        self.task_id = task_id
        self.interval_s = float(interval_s or 0.0)
        self.task_dir = task_dir
        self.also_save_ranging = bool(also_save_ranging)
        self.max_shots = int(max_shots)
        self.dedup_frames = bool(dedup_frames)
        self._dedup = frame_dedup.FrameDeduplicator(max_hamming=dedup_max_hamming) if self.dedup_frames else None
        self._stop = threading.Event()
        self._thread = None
        self.items = []
        self.paths = []
        self.skipped_duplicates = 0

    def __enter__(self):
        if self.interval_s > 0:
            os.makedirs(self.task_dir, exist_ok=True)
            if self.also_save_ranging:
                os.makedirs(os.path.join(ROOT, "data", "ep_ranging", "images"), exist_ok=True)
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _capture_once(self, idx: int):
        raw, _, _ = ctrl("/frame.jpg", timeout=4)
        if not raw:
            return
        if self._dedup is not None:
            try:
                chk = self._dedup.check(raw)
                if not chk["keep"]:
                    self.skipped_duplicates += 1
                    return
            except Exception:
                pass
        ts_tag = time.strftime("%H%M%S")
        fname = f"snap_{idx:03d}_{ts_tag}.jpg"
        out_path = os.path.join(self.task_dir, fname)
        with open(out_path, "wb") as f:
            f.write(raw)
        rel = os.path.relpath(out_path, ROOT)
        if self.also_save_ranging:
            r_name = f"patrol_t{self.task_id}_{idx:03d}_{ts_tag}.jpg"
            r_path = os.path.join(ROOT, "data", "ep_ranging", "images", r_name)
            try:
                with open(r_path, "wb") as f:
                    f.write(raw)
            except Exception:
                pass
        self.paths.append(rel)
        self.items.append({
            "idx": idx,
            "path": rel,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "size": len(raw),
        })

    def _loop(self):
        idx = 0
        while not self._stop.is_set() and idx < self.max_shots:
            idx += 1
            try:
                self._capture_once(idx)
            except Exception:
                pass
            if self._stop.wait(self.interval_s):
                break


def _wrap_deg(d: float) -> float:
    return ((float(d) + 180.0) % 360.0) - 180.0


def _load_anchor() -> dict:
    if not os.path.exists(ANCHOR_FILE):
        return {}
    try:
        return json.load(open(ANCHOR_FILE, encoding="utf-8"))
    except Exception:
        return {}


def _save_anchor(doc: dict):
    os.makedirs(ROUTES_DIR, exist_ok=True)
    json.dump(doc, open(ANCHOR_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def build_return_steps(steps: list, mode: str = "reverse") -> list:
    """将单程路线（或实际已执行动作序列）数学倒推为返回基准点的路线。

    - mode='reverse'（默认，推荐）：逆序原路倒退，不额外掉头，位置与朝向均精确恢复基准点。
    - mode='turn_back'：先掉头 180° 让摄像头朝前开回原点，回到基准点后再转回原朝向。
    """
    motion = [dict(s) for s in (steps or []) if isinstance(s, dict) and s.get("action") in MOTION_ACTIONS]
    if not motion:
        return []
    m = (mode or "reverse").strip().lower()
    rev_map = {
        "forward": "backward",
        "backward": "forward",
        "left": "right",
        "right": "left",
        "turn_left": "turn_right",
        "turn_right": "turn_left",
    }
    if m == "turn_back":
        # 180° 旋转坐标系 R(φ+π) = -R(φ)：平移保持同局部方向，旋转取反
        out = [{"action": "turn_right", "value": 180.0, "note": "返航掉头"}]
        for s in reversed(motion):
            act = s["action"]
            new_act = rev_map[act] if act in ("turn_left", "turn_right") else act
            item = {"action": new_act, "value": s["value"], "note": "自动返航(正开)"}
            if s.get("speed") is not None:
                item["speed"] = s["speed"]
            if s.get("turn_speed") is not None:
                item["turn_speed"] = s["turn_speed"]
            out.append(item)
        out.append({"action": "turn_left", "value": 180.0, "note": "恢复出发朝向"})
        return out
    # 默认 reverse：逆序取反
    out = []
    for s in reversed(motion):
        item = {"action": rev_map[s["action"]], "value": s["value"], "note": "自动返航"}
        if s.get("speed") is not None:
            item["speed"] = s["speed"]
        if s.get("turn_speed") is not None:
            item["turn_speed"] = s["turn_speed"]
        out.append(item)
    return out


def simulate_route_pose(steps: list, plan_fwd: float = 0.35, plan_turn: float = 60.0) -> dict:
    """2D 运动学预览仿真（x 朝前，y 朝左，yaw 逆时针为正），用于轨迹校验与耗时估算。"""
    x, y, yaw = 0.0, 0.0, 0.0
    total_m, est_s = 0.0, 0.0
    pts = [{"x": 0.0, "y": 0.0, "yaw": 0.0}]
    for s in steps or []:
        act = s.get("action")
        val = float(s.get("value", 0) or 0)
        rad = math.radians(yaw)
        if act in ("forward", "backward", "left", "right"):
            sp = max(0.1, float(s.get("speed") or plan_fwd))
            dx_l = val if act == "forward" else (-val if act == "backward" else 0.0)
            dy_l = val if act == "left" else (-val if act == "right" else 0.0)
            x += dx_l * math.cos(rad) - dy_l * math.sin(rad)
            y += dx_l * math.sin(rad) + dy_l * math.cos(rad)
            total_m += abs(val)
            est_s += abs(val) / sp + 0.15
            pts.append({"x": round(x, 4), "y": round(y, 4), "yaw": round(_wrap_deg(yaw), 2)})
        elif act in ("turn_left", "turn_right"):
            ts = max(10.0, float(s.get("turn_speed") or plan_turn))
            yaw = _wrap_deg(yaw + (val if act == "turn_left" else -val))
            est_s += abs(val) / ts + 0.15
            pts.append({"x": round(x, 4), "y": round(y, 4), "yaw": round(yaw, 2)})
        elif act == "wait":
            est_s += val
        elif act == "photo":
            est_s += 0.3
    return {
        "final_pose": {"x": round(x, 4), "y": round(y, 4), "yaw": round(_wrap_deg(yaw), 2)},
        "end_dist_m": round(math.hypot(x, y), 4),
        "total_m": round(total_m, 3),
        "est_s": round(est_s, 1),
        "points": pts,
    }


def _obstacle_scan_frame(jpg_bytes: bytes, avoid_cfg: dict) -> dict:
    prompt = (avoid_cfg.get("prompt") or "").strip()
    en_prompt = _query_to_prompt(prompt) if prompt else obstacle_avoid.DEFAULT_OBSTACLE_PROMPT
    analysis, _items = obstacle_avoid.detect_route_obstacles(
        jpg_bytes,
        obstacle_prompt=en_prompt,
        stop_dist_m=float(avoid_cfg.get("stop_dist_m", obstacle_avoid.DEFAULT_STOP_DIST_M)),
        max_detect_m=float(avoid_cfg.get("max_detect_m", 2.5)),
        use_depth_guard=bool(avoid_cfg.get("use_depth_guard", True)),
    )
    return analysis


def _record_obstacle_alert(kind: str, description: str, photo: str = ""):
    try:
        with db.conn() as c:
            c.execute(
                "INSERT INTO alerts(room_id, kind, description, photo, status, created) "
                "VALUES(?,?,?,?,?,?)",
                (None, kind, description, photo or "", "open", db.now()),
            )
    except Exception:
        pass


def _execute_route_steps(steps, plan_fwd, plan_turn, task_id, shot_dir,
                         phase="outbound", start_idx=1, ref_yaw=None,
                         avoid_cfg=None):
    """按块执行路线步骤，全程锁死全局目标航向(ref_yaw)消除累计偏航，并可选开启前向大型障碍自主绕行。"""
    auto = AutonomousControl(ctrl_json, latest_frame)
    done, shots, executed_motion = [], [], []
    aborted = False
    cur_yaw = float(ref_yaw) if ref_yaw is not None else None
    avoid_on = bool(avoid_cfg and avoid_cfg.get("enabled"))
    for offset, step in enumerate(steps):
        i = start_idx + offset
        if aborted:
            done.append({"step": i, "phase": phase, "action": step["action"], "result": "skipped"})
            continue
        try:
            if ctrl_json("/state").get("estop"):
                done.append({"step": i, "phase": phase, "action": step["action"], "result": "aborted: estop"})
                aborted = True
                continue
            act = step["action"]
            if act == "wait":
                time.sleep(step["value"])
                done.append({"step": i, "phase": phase, "action": act, "value": step["value"], "result": "ok"})
            elif act == "stop":
                ctrl_json("/stop", "POST", {})
                done.append({"step": i, "phase": phase, "action": act, "result": "ok"})
            elif act == "photo":
                jpg = ctrl("/frame.jpg")[0]
                os.makedirs(shot_dir, exist_ok=True)
                p = os.path.join(shot_dir, f"route_{task_id}_{i}.jpg")
                open(p, "wb").write(jpg)
                rel = os.path.relpath(p, ROOT)
                shots.append(rel)
                done.append({"step": i, "phase": phase, "action": act, "result": "ok", "photo": rel})
            elif act == "forward" and avoid_on:
                leg_spd = float(step.get("speed", plan_fwd))
                leg = obstacle_avoid.execute_avoid_forward_leg(
                    total_dist_m=float(step["value"]),
                    speed=leg_spd,
                    cur_yaw=cur_yaw,
                    ctrl_fn=ctrl_json,
                    frame_fn=latest_frame,
                    scan_fn=lambda jpg: _obstacle_scan_frame(jpg, avoid_cfg),
                    shot_dir=shot_dir,
                    root_dir=ROOT,
                    tag=f"route_{task_id}_{phase}_s{i}",
                    surface=str(avoid_cfg.get("surface", "tile")),
                    stop_dist_m=float(avoid_cfg.get("stop_dist_m", obstacle_avoid.DEFAULT_STOP_DIST_M)),
                    max_lateral_m=float(avoid_cfg.get("max_lateral_m", obstacle_avoid.DEFAULT_MAX_LATERAL_M)),
                    rejoin_centerline=bool(avoid_cfg.get("rejoin_centerline", True)),
                    move_timeout_fn=_move_http_timeout,
                )
                shots.extend(leg.get("shots") or [])
                executed_motion.extend(leg.get("executed_motion") or [])
                if leg.get("bypasses", 0) > 0:
                    last_bp = next((e for e in reversed(leg.get("events") or []) if e.get("type") == "bypass_ok"), None)
                    if last_bp:
                        _record_obstacle_alert(
                            "obstacle_avoided",
                            f"路线 #{task_id} 第 {i} 步自主绕过大型障碍：{last_bp.get('reason', '')}",
                            last_bp.get("shot") or "",
                        )
                if leg.get("ok"):
                    done.append({
                        "step": i, "phase": phase, "action": act, "value": step.get("value"),
                        "bypasses": leg.get("bypasses", 0), "avoid_events": leg.get("events") or [],
                        "photo": (leg.get("shots") or [None])[-1],
                        "result": "ok" if not leg.get("bypasses") else f"ok（自动绕障 {leg['bypasses']} 次）",
                    })
                else:
                    if leg.get("reason_code"):
                        done.append({"step": i, "phase": phase, "action": act, "result": leg["message"],
                                     "reason_code": leg["reason_code"], "illumination": leg["illumination"],
                                     "avoid_events": leg.get("events", []), "remaining": leg["remaining_m"],
                                     "motion_interrupted": leg.get("motion_interrupted"),
                                     "progress": leg.get("progress"), "lateral_offset_m": leg["lateral_offset_m"]})
                        aborted = True
                        continue
                    if leg.get("blocking_alert"):
                        ba = leg["blocking_alert"]
                        _record_obstacle_alert("route_blocked", ba.get("description", ""), ba.get("photo", ""))
                    done.append({
                        "step": i, "phase": phase, "action": act, "value": step.get("value"),
                        "bypasses": leg.get("bypasses", 0), "avoid_events": leg.get("events") or [],
                        "photo": (leg.get("shots") or [None])[-1],
                        "result": f"{leg.get('status', 'aborted')}: {leg.get('reason', '')}",
                    })
                    aborted = True
            elif act in ("forward", "backward", "left", "right"):
                parts = _split_chunks(step["value"], ROUTE_CHUNK_M)
                for k, part in enumerate(parts, 1):
                    if ctrl_json("/state").get("estop"):
                        raise HTTPException(423, "急停中，块间中止")
                    sub = dict(step)
                    sub["value"] = part
                    mv = _step_to_move(sub, plan_fwd, plan_turn)
                    if cur_yaw is not None:
                        mv["target_yaw"] = round(cur_yaw, 2)
                    auto.command("/move", "POST", mv, timeout=_move_http_timeout(mv))
                    executed_motion.append({k2: v2 for k2, v2 in sub.items()
                                            if k2 in ("action", "value", "speed", "turn_speed")})
                    if k < len(parts) and ROUTE_CHUNK_PAUSE_S > 0:
                        time.sleep(ROUTE_CHUNK_PAUSE_S)
                done.append({"step": i, "phase": phase, "action": act, "value": step.get("value"),
                             "chunks": len(parts), "result": "ok"})
            elif act in ("turn_left", "turn_right"):
                parts = _split_chunks(step["value"], ROUTE_CHUNK_DEG)
                for k, part in enumerate(parts, 1):
                    if ctrl_json("/state").get("estop"):
                        raise HTTPException(423, "急停中，块间中止")
                    sub = dict(step)
                    sub["value"] = part
                    mv = _step_to_move(sub, plan_fwd, plan_turn)
                    if cur_yaw is not None:
                        # EP 航向角顺时针右转为正 (+part)，逆时针左转为负 (-part)
                        cur_yaw = _wrap_deg(cur_yaw + (-part if act == "turn_left" else part))
                        mv["target_yaw"] = round(cur_yaw, 2)
                    auto.command("/move", "POST", mv, timeout=_move_http_timeout(mv))
                    executed_motion.append({k2: v2 for k2, v2 in sub.items()
                                            if k2 in ("action", "value", "speed", "turn_speed")})
                    if k < len(parts) and ROUTE_CHUNK_PAUSE_S > 0:
                        time.sleep(ROUTE_CHUNK_PAUSE_S)
                done.append({"step": i, "phase": phase, "action": act, "value": step.get("value"),
                             "chunks": len(parts), "result": "ok"})
            else:
                mv = _step_to_move(step, plan_fwd, plan_turn)
                auto.command("/move", "POST", mv)
                done.append({"step": i, "phase": phase, "action": act, "value": step.get("value"), "result": "ok"})
        except AutonomyBlocked as exc:
            partial = (exc.progress or {}).get("completed", 0)
            if partial:
                executed_motion.append({**sub, "value": partial})
            done.append({"step": i, "phase": phase, "action": act, "result": str(exc),
                         "reason_code": exc.code, "illumination": exc.illumination,
                         "motion_interrupted": exc.motion_interrupted, "progress": exc.progress,
                         "remaining": round(sum(parts[k - 1:]) - partial, 4)})
            aborted = True
        except HTTPException as e:
            done.append({"step": i, "phase": phase, "action": step["action"], "result": f"failed: {e.detail}"})
            aborted = True
    return done, shots, executed_motion, aborted, cur_yaw


def _route_block_info(done):
    for step in done:
        if step.get("reason_code"):
            return {"ok": False, "reason_code": step["reason_code"],
                    "message": step["result"], "illumination": step["illumination"],
                    "progress": step.get("progress"), "motion_interrupted": step.get("motion_interrupted", False)}
    return {}


def _homing_trim_to_anchor(anc: dict, step_idx: int) -> dict | None:
    """返航末尾闭环精微对准：利用 EP 全向麦轮平移 + 航向锁死，把里程计残差拉回基准点 (<2cm, <0.8°)。"""
    if not anc or not anc.get("chassis_pos") or anc.get("chassis_yaw") is None:
        return None
    try:
        st = ctrl_json("/state", timeout=3)
    except Exception:
        return None
    if not st.get("connected") or st.get("estop") or not st.get("chassis_pos") or st.get("chassis_yaw") is None:
        return None

    auto = AutonomousControl(ctrl_json, latest_frame)
    anc_yaw = float(anc["chassis_yaw"])
    cur_yaw = float(st["chassis_yaw"])
    yaw_err_cw = _wrap_deg(anc_yaw - cur_yaw)  # >0 需右转(-z)，<0 需左转(+z)
    trimmed = False

    # 1) 先把车头角度对准基准航向（仅在 0.8°–35° 合理残差区间内微调）
    if 0.8 < abs(yaw_err_cw) <= 35.0:
        mv_z = {"x": 0.0, "y": 0.0, "z": round(-yaw_err_cw, 2), "speed": 0.22,
                "z_speed": 40.0, "target_yaw": round(anc_yaw, 2)}
        try:
            auto.command("/move", "POST", mv_z, timeout=_move_http_timeout(mv_z))
            trimmed = True
            st = ctrl_json("/state", timeout=3)
        except AutonomyBlocked as exc:
            return {"step": step_idx, "phase": "return", "action": "homing_trim",
                    "result": str(exc), "reason_code": exc.code, "illumination": exc.illumination,
                    "motion_interrupted": exc.motion_interrupted, "progress": exc.progress}
        except Exception:
            return None

    # 2) 再将世界系残差 (x0 - x, y0 - y) 投影到当前车体系（+x 前，+y 右）做一次慢速全向平移
    apos = anc["chassis_pos"]
    cpos = st.get("chassis_pos") or [0.0, 0.0, 0.0]
    ex = float(apos[0]) - float(cpos[0])
    ey = float(apos[1]) - float(cpos[1])
    dist = math.hypot(ex, ey)
    if 0.02 < dist <= 0.80:
        rad = math.radians(float(st.get("chassis_yaw", anc_yaw)))
        dx_body = round(ex * math.cos(rad) + ey * math.sin(rad), 3)
        dy_body = round(-ex * math.sin(rad) + ey * math.cos(rad), 3)
        mv_xy = {"x": dx_body, "y": dy_body, "z": 0.0, "speed": 0.22, "target_yaw": round(anc_yaw, 2)}
        try:
            auto.command("/move", "POST", mv_xy, timeout=_move_http_timeout(mv_xy))
            trimmed = True
        except AutonomyBlocked as exc:
            return {"step": step_idx, "phase": "return", "action": "homing_trim",
                    "result": str(exc), "reason_code": exc.code, "illumination": exc.illumination,
                    "motion_interrupted": exc.motion_interrupted, "progress": exc.progress}
        except Exception:
            pass
    if not trimmed:
        return None
    return {
        "step": step_idx, "phase": "return", "action": "homing_trim",
        "value": round(dist, 3), "result": "ok",
    }


def _anchor_odom_diff(anchor: dict, st: dict) -> dict | None:
    """计算当前实机里程计/航向角相对基准点的偏差。"""
    apos = anchor.get("chassis_pos")
    cpos = st.get("chassis_pos")
    if not (isinstance(apos, list) and len(apos) >= 2 and isinstance(cpos, list) and len(cpos) >= 2):
        return None
    dx = round(float(cpos[0]) - float(apos[0]), 4)
    dy = round(float(cpos[1]) - float(apos[1]), 4)
    dist = round(math.hypot(dx, dy), 4)
    yaw_diff = None
    if anchor.get("chassis_yaw") is not None and st.get("chassis_yaw") is not None:
        yaw_diff = round(_wrap_deg(float(st["chassis_yaw"]) - float(anchor["chassis_yaw"])), 2)
    return {"rel_x_m": dx, "rel_y_m": dy, "dist_m": dist, "yaw_diff_deg": yaw_diff}


@app.get("/api/patrol/anchor")
def get_patrol_anchor(request: Request):
    """查询巡检基准点、实时相对位移以及待原路返航步数。"""
    require(request)
    anc = _load_anchor()
    rel = None
    if anc:
        try:
            st = ctrl_json("/state", timeout=3)
            if st.get("connected"):
                rel = _anchor_odom_diff(anc, st)
        except Exception:
            pass
    pending = anc.get("pending_return_steps") or []
    return {
        "has_anchor": bool(anc),
        "anchor": anc or None,
        "relative": rel,
        "pending_count": len(pending),
        "return_preview_reverse": build_return_steps(pending, "reverse") if pending else [],
    }


@app.post("/api/patrol/anchor")
def set_patrol_anchor(request: Request, payload: dict | None = Body(default=None)):
    """将机器人当前位置设为巡检基准点（Home Anchor），清空历史未返航记录。"""
    u = require(request, "caregiver")
    note = str((payload or {}).get("note", "")).strip()[:60] or "手动设定基准点"
    st = {}
    try:
        st = ctrl_json("/state", timeout=4)
    except Exception:
        pass
    doc = {
        "set_at": db.now(),
        "set_by": u["username"],
        "note": note,
        "mode": st.get("mode") or "offline",
        "chassis_pos": list(st["chassis_pos"]) if st.get("chassis_pos") else [0.0, 0.0, 0.0],
        "chassis_yaw": float(st["chassis_yaw"]) if st.get("chassis_yaw") is not None else 0.0,
        "pending_return_steps": [],
        "last_route_name": "",
        "last_task_id": None,
    }
    _save_anchor(doc)
    with RECOVERY.lock:
        RECOVERY.point = None
    db.audit(u["username"], "set_anchor", f"{note} pos={doc['chassis_pos']} yaw={doc['chassis_yaw']}")
    return {"ok": True, "anchor": doc}


@app.delete("/api/patrol/anchor")
def clear_patrol_anchor(request: Request):
    u = require(request, "caregiver")
    if os.path.exists(ANCHOR_FILE):
        os.remove(ANCHOR_FILE)
    db.audit(u["username"], "clear_anchor", "")
    return {"ok": True}


@app.get("/api/patrol/shots")
def list_patrol_shots(request: Request, folder: str | None = None,
                      task_id: int | None = None, limit: int = 60):
    """查询巡检自动抓拍与路线拍照留存相册（按任务时间文件夹分类，时间倒序）。"""
    require(request)
    base = os.path.join(ROOT, "results", "patrol")
    if not os.path.exists(base):
        return {"folders": [], "shots": [], "total": 0}

    # 汇总所有任务时间子文件夹
    folder_map = {}
    all_rows = []
    for dirpath, _, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, base)
        group = "patrol" if rel_dir == "." else rel_dir.replace("\\", "/")
        for fn in filenames:
            if not fn.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, ROOT)
            t_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))
            row = {
                "file": fn,
                "rel": rel,
                "url": "/files/" + rel.replace("\\", "/"),
                "group": group,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "time": t_str,
            }
            all_rows.append(row)
            finfo = folder_map.setdefault(group, {"name": group, "count": 0, "latest_mtime": 0.0, "latest": ""})
            finfo["count"] += 1
            if st.st_mtime >= finfo["latest_mtime"]:
                finfo["latest_mtime"] = st.st_mtime
                finfo["latest"] = t_str

    folders = sorted(folder_map.values(), key=lambda x: (x["name"], x["latest_mtime"]), reverse=True)
    folders = [{"name": f["name"], "count": f["count"], "latest": f["latest"]} for f in folders]

    rows = all_rows
    if folder:
        rows = [r for r in rows if r["group"] == folder]
    elif task_id is not None:
        suf = f"_task{task_id}"
        rows = [r for r in rows if r["group"].endswith(suf) or r["group"] == f"task_{task_id}"]
    rows.sort(key=lambda x: x["mtime"], reverse=True)
    lim = max(1, min(200, int(limit)))
    return {"folders": folders, "shots": rows[:lim], "total": len(rows)}


def _collect_contact_sheet_images(folder: str | None = None) -> tuple[list[str], str]:
    """按优先顺序收集用于 12 宫格图鉴的真实图像路径（巡检目录 -> 找物目录 -> GT30 实拍证据集）。"""
    patrol_base = os.path.join(ROOT, "results", "patrol")
    candidates: list[tuple[str, str]] = []
    if folder:
        safe_f = os.path.normpath(folder).lstrip("\\/")
        target = os.path.abspath(os.path.join(patrol_base, safe_f))
        if target.startswith(os.path.abspath(patrol_base)) and os.path.isdir(target):
            candidates.append((target, f"Patrol: {safe_f}"))
    else:
        if os.path.isdir(patrol_base):
            candidates.append((patrol_base, "EPCare Patrol Gallery"))
        candidates.append((os.path.join(ROOT, "results", "find"), "EPCare Find Captures"))
        candidates.append((os.path.join(ROOT, "submission", "2026-11-17", "evidence", "gt30_frames"), "EP Real GT30 Frames (12-Grid Digest)"))

    for base_dir, label in candidates:
        if not os.path.isdir(base_dir):
            continue
        found = []
        for dp, _, fns in os.walk(base_dir):
            for fn in sorted(fns):
                if fn.lower().endswith((".jpg", ".jpeg", ".png")) and "contact_sheet" not in fn.lower():
                    found.append(os.path.join(dp, fn))
        if found:
            found.sort()
            return found, label
    return [], "EPCare 12-Grid Digest"


@app.get("/api/patrol/contact-sheet")
def patrol_contact_sheet(request: Request, folder: str | None = None, dedup: bool = True, max_hamming: int = 6):
    """纯 CPU 多帧去重 + 4x3 12 宫格图鉴（自动标注编号、文件名、照度与暗光红线徽章）。"""
    require(request)
    img_paths, label = _collect_contact_sheet_images(folder)
    if not img_paths:
        raise HTTPException(404, "暂无可用于生成 12 宫格图鉴的实拍图片")
    jpg, meta = contact_sheet.build_12grid_contact_sheet(
        img_paths, title=label, dedup=bool(dedup), max_hamming=max(0, min(32, int(max_hamming)))
    )
    resp = Response(content=jpg, media_type="image/jpeg")
    resp.headers["X-Dedup-Total"] = str(meta["total_input"])
    resp.headers["X-Dedup-Kept"] = str(meta["kept_after_dedup"])
    resp.headers["X-Dedup-Dropped"] = str(meta["dropped_duplicates"])
    resp.headers["X-Dedup-Ratio"] = str(meta["dedup_ratio"])
    resp.headers["X-Dark-Frames"] = str(meta["dark_frames"])
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/patrol/dedup-preview")
def patrol_dedup_preview(request: Request, payload: dict | None = Body(default=None)):
    """纯 CPU 多帧去重统计接口（返回去重前后帧数、压缩率与关键帧列表）。"""
    require(request)
    body = payload if isinstance(payload, dict) else {}
    folder = body.get("folder")
    max_hamming = max(0, min(32, int(body.get("max_hamming", 6))))
    img_paths, label = _collect_contact_sheet_images(folder)
    res = frame_dedup.deduplicate_image_paths(img_paths, max_hamming=max_hamming, max_keep=12)
    return {
        "ok": True,
        "source": label,
        "total": res["total"],
        "kept_count": res["kept_count"],
        "dropped_count": res["dropped_count"],
        "sampled_count": res["sampled_count"],
        "dedup_ratio": res["dedup_ratio"],
        "kept_files": [x["file"] for x in res["kept"]],
    }


@app.get("/api/security/hygiene")
def security_hygiene_report(request: Request):
    """局域网安全卫生自检报告（密钥强度、CORS 白名单、安全头、限流与回环绑定）。"""
    require(request)
    return security_hygiene.audit_lan_security(ROOT)


@app.post("/api/eval-hub/test-illumination")
def eval_hub_test_illumination(request: Request, payload: dict | None = Body(default=None)):
    """在线演示照度红线门控（luma < 20 触发 very_dark_stop）：支持测试指定灰度值或实时帧。"""
    require(request)
    body = payload if isinstance(payload, dict) else {}
    if "synthetic_luma" in body and body["synthetic_luma"] is not None:
        val = max(0, min(255, int(body["synthetic_luma"])))
        from PIL import Image as _PILImage
        buf = io.BytesIO()
        _PILImage.new("RGB", (160, 90), (val, val, val)).save(buf, format="JPEG", quality=92)
        jpg = buf.getvalue()
        source = f"synthetic_luma_{val}"
    else:
        jpg = latest_frame()
        source = "live_camera_frame"
    illum = ml.assess_frame_illumination(jpg)
    return {"ok": True, "source": source, **illum}


@app.get("/api/routes")
def list_routes(request: Request):
    require(request)
    os.makedirs(ROUTES_DIR, exist_ok=True)
    items = []
    for fn in sorted(os.listdir(ROUTES_DIR)):
        if not fn.endswith(".json") or fn.startswith("_"):
            continue
        try:
            d = json.load(open(os.path.join(ROUTES_DIR, fn), encoding="utf-8"))
        except Exception:
            continue
        items.append({"name": d.get("name", fn[:-5]), "steps": len(d.get("steps", [])),
                      "updated": d.get("updated", "")})
    return {"routes": items}


@app.post("/api/routes")
def save_route(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    name = str(payload.get("name", "")).strip()
    steps = _validate_steps(payload.get("steps"))
    path = _route_path(name)
    os.makedirs(ROUTES_DIR, exist_ok=True)
    doc = {"name": name, "steps": steps, "updated": db.now(), "updated_by": u["username"]}
    json.dump(doc, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    db.audit(u["username"], "route_save", f"{name} ({len(steps)} 步)")
    return {"ok": True, "name": name, "steps": steps}


@app.get("/api/routes/{name}")
def get_route(request: Request, name: str):
    require(request)
    path = _route_path(name)
    if not os.path.exists(path):
        raise HTTPException(404, "路线不存在")
    return json.load(open(path, encoding="utf-8"))


@app.delete("/api/routes/{name}")
def delete_route(request: Request, name: str):
    u = require(request, "admin")
    path = _route_path(name)
    if os.path.exists(path):
        os.remove(path)
    db.audit(u["username"], "route_delete", name)
    return {"ok": True}


def _remember_route(task_id, result, payload, phase_steps, log, avoid_cfg, previous=None):
    if not result.get("reason_code"):
        return
    index = next(i for i, row in enumerate(log) if row.get("reason_code"))
    row = log[index]
    is_return = row["phase"] == "return"
    tail = [dict(step) for step in phase_steps[index:]]
    if tail:
        tail[0]["value"] = row["remaining"]
    names = {"forward": "前进", "backward": "后退", "left": "左移", "right": "右移",
             "turn_left": "左转", "turn_right": "右转"}
    unit = "度" if row["action"].startswith("turn") else "米"
    summary = ("返航" if is_return else "去程") + f"已完成 {index} 步。"
    resume = None
    if row.get("lateral_offset_m"):
        summary += "绕障侧移后尚未回到原路线，请手动接管。"
    elif not tail or not tail[0].get("value"):
        summary += "请手动核实基准点及车身姿态。"
    else:
        summary += f"下一步{names[row['action']]} {tail[0]['value']} {unit}，还剩 {len(tail)} 步。"
        body = {**payload, "steps": tail, "save_as_anchor": False, "confirm_real": True}
        body.pop("name", None)
        if is_return:
            resume = lambda req: _return_home(req, body, tail, avoid_cfg)
        else:
            resume = lambda req: _run_route(req, body, previous)
    RECOVERY.remember(task_id, result, "real", summary, resume, lambda jpg: _review_path(jpg, avoid_cfg))


@app.post("/api/tasks/run_route")
def run_route(request: Request, payload: dict = Body(...)):
    return _run_route(request, payload)


def _run_route(request, payload, previous=None):
    u = require(request, "caregiver")
    route_name = ""
    if payload.get("name"):
        route_name = str(payload["name"]).strip()
        path = _route_path(route_name)
        if not os.path.exists(path):
            raise HTTPException(404, "路线不存在")
        steps = json.load(open(path, encoding="utf-8"))["steps"]
    else:
        steps = _validate_steps(payload.get("steps"))
    plan_fwd = max(0.1, min(1.0, float(payload.get("forward_speed", 0.35))))
    plan_turn = max(10.0, min(120.0, float(payload.get("turn_speed", 60))))
    auto_return = bool(payload.get("auto_return", False))
    return_mode = str(payload.get("return_mode", "reverse")).strip().lower()
    if return_mode not in ("reverse", "turn_back"):
        return_mode = "reverse"
    save_as_anchor = bool(payload.get("save_as_anchor", False))

    ret_steps = build_return_steps(steps, return_mode) if auto_return else []
    if payload.get("dry_run"):
        out_sim = simulate_route_pose(steps, plan_fwd, plan_turn)
        full_sim = simulate_route_pose(steps + ret_steps, plan_fwd, plan_turn)
        return {
            "ok": True, "dry_run": True,
            "steps": steps, "return_steps": ret_steps,
            "n_steps": len(steps), "n_return_steps": len(ret_steps),
            "forward_speed": plan_fwd, "turn_speed": plan_turn,
            "auto_return": auto_return, "return_mode": return_mode,
            "outbound_summary": out_sim, "total_summary": full_sim,
        }

    st = ctrl_json("/state")
    if st.get("mode") != "real":
        raise HTTPException(409, "仅真机模式可用")
    if not payload.get("confirm_real"):
        raise HTTPException(409, "需现场确认：传 confirm_real=true（路线范围无障碍）")
    if st.get("battery") is not None and st["battery"] < 25:
        raise HTTPException(409, f"电量过低（{st['battery']}%）")

    # 基准点：若勾选出发前设基准点、或尚未设置基准点，则自动锁定当前位姿为基准点
    anc = _load_anchor()
    if anc.get("relocalize_required") and not save_as_anchor:
        raise HTTPException(409, "上次中断的实际位移未知，请手动定位后重设基准点")
    if save_as_anchor or not anc:
        anc = {
            "set_at": db.now(),
            "set_by": u["username"],
            "note": f"路线出发点({route_name or '未命名'})",
            "mode": st.get("mode"),
            "chassis_pos": list(st["chassis_pos"]) if st.get("chassis_pos") else [0.0, 0.0, 0.0],
            "chassis_yaw": float(st["chassis_yaw"]) if st.get("chassis_yaw") is not None else 0.0,
            "pending_return_steps": [],
            "last_route_name": route_name,
            "last_task_id": None,
        }
        _save_anchor(anc)

    cap_interval = _parse_capture_interval(payload.get("auto_capture_interval_s"))
    cap_ranging = bool(payload.get("auto_capture_to_ranging", False))
    avoid_obstacles = bool(payload.get("avoid_obstacles", False))
    avoid_surface = str(payload.get("obstacle_surface") or "tile").strip().lower()
    if avoid_surface not in ("tile", "wood", "carpet"):
        avoid_surface = "tile"
    avoid_cfg = {
        "enabled": avoid_obstacles,
        "stop_dist_m": max(0.45, min(2.0, float(payload.get("obstacle_stop_dist_m", obstacle_avoid.DEFAULT_STOP_DIST_M)))),
        "max_lateral_m": max(0.30, min(0.85, float(payload.get("obstacle_max_lateral_m", obstacle_avoid.DEFAULT_MAX_LATERAL_M)))),
        "surface": avoid_surface,
        "prompt": str(payload.get("obstacle_prompt") or "").strip(),
        "rejoin_centerline": bool(payload.get("rejoin_centerline", True)),
        "use_depth_guard": bool(payload.get("use_depth_guard", True)),
    } if avoid_obstacles else None
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created) "
            "VALUES(?,?,?,?,?,?)",
            ("route", json.dumps({
                "name": route_name, "steps": steps, "forward_speed": plan_fwd,
                "turn_speed": plan_turn, "auto_return": auto_return, "return_mode": return_mode,
                "auto_capture_interval_s": cap_interval, "avoid_obstacles": avoid_obstacles,
            }, ensure_ascii=False), "running", "{}", u["username"], db.now()))
        task_id = cur.lastrowid

    shot_dir, task_folder = _patrol_task_dir(task_id)
    init_yaw = float(st["chassis_yaw"]) if st.get("chassis_yaw") is not None else None
    with _AutoCaptureSession(
        task_id, cap_interval, shot_dir,
        also_save_ranging=cap_ranging,
        dedup_frames=bool(payload.get("auto_capture_dedup", False)),
    ) as cap:
        done, shots, exec_out, aborted, yaw_after_out = _execute_route_steps(
            steps, plan_fwd, plan_turn, task_id, shot_dir,
            phase="outbound", start_idx=1, ref_yaw=init_yaw, avoid_cfg=avoid_cfg,
        )

        ret_done = []
        ret_aborted = False
        if auto_return and not aborted and exec_out:
            actual_ret = build_return_steps((previous or []) + exec_out, return_mode)
            ret_avoid = avoid_cfg if (avoid_cfg and return_mode == "turn_back") else None
            ret_done, ret_shots, exec_ret, ret_aborted, _ = _execute_route_steps(
                actual_ret, plan_fwd, plan_turn, task_id, shot_dir,
                phase="return", start_idx=len(done) + 1, ref_yaw=yaw_after_out, avoid_cfg=ret_avoid,
            )
            done.extend(ret_done)
            shots.extend(ret_shots)
            if not ret_aborted:
                trim_step = _homing_trim_to_anchor(anc, len(done) + 1)
                if trim_step:
                    ret_done.append(trim_step)
                    done.append(trim_step)
                    ret_aborted = bool(trim_step.get("reason_code"))
            if not ret_aborted:
                anc["pending_return_steps"] = []
            else:
                # 若返航半路中断，保留原去程叠加已完成返航的净待返步（供再次返航）
                anc["pending_return_steps"] = (anc.get("pending_return_steps") or []) + exec_out + exec_ret
        else:
            # 单程执行或去程半路中止：把实际已走完的去程步追加进待返航栈
            anc["pending_return_steps"] = (anc.get("pending_return_steps") or []) + exec_out

    shots.extend(cap.paths)
    anc["last_route_name"] = route_name or anc.get("last_route_name", "")
    anc["last_task_id"] = task_id
    if any(row.get("motion_interrupted") and not row.get("progress") for row in done):
        anc["relocalize_required"] = True
    _save_anchor(anc)

    odom_after = None
    try:
        odom_after = _anchor_odom_diff(anc, ctrl_json("/state", timeout=3))
    except Exception:
        pass

    total_expected = len(steps) + (len(ret_done) if auto_return and not aborted else 0)
    ok_n = sum(1 for d in done if str(d["result"]).startswith("ok"))
    total_bypasses = sum(int(d.get("bypasses", 0)) for d in done)
    any_aborted = aborted or ret_aborted
    status = "finished" if (not any_aborted and ok_n == total_expected) else ("aborted" if any_aborted else "failed")
    res_obj = {
        **_route_block_info(done),
        "steps": done, "shots": shots, "shot_folder": task_folder, "auto_shots": cap.items,
        "auto_capture_count": len(cap.items), "auto_capture_interval_s": cap_interval,
        "auto_return": auto_return, "return_mode": return_mode,
        "avoid_obstacles": avoid_obstacles, "total_bypasses": total_bypasses,
        "pending_return_count": len(anc.get("pending_return_steps") or []),
        "anchor_diff": odom_after,
    }
    if ret_aborted:
        _remember_route(task_id, res_obj, payload, actual_ret, ret_done, ret_avoid)
    elif aborted:
        _remember_route(task_id, res_obj, payload, steps, done, avoid_cfg, (previous or []) + exec_out)
    with db.conn() as c:
        c.execute("UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
                  (status, json.dumps(res_obj, ensure_ascii=False), db.now(), task_id))
    db.audit(u["username"], "run_route",
             f"task {task_id} {ok_n}/{len(done)} 步 auto_return={auto_return}({return_mode}) auto_shots={len(cap.items)} status={status}")
    return {"task_id": task_id, "status": status, **res_obj}


@app.post("/api/tasks/return_home")
def return_home(request: Request, payload: dict | None = Body(default=None)):
    return _return_home(request, payload)


def _return_home(request, payload, remaining=None, avoid_cfg=None):
    u = require(request, "caregiver")
    body = payload or {}
    anc = _load_anchor()
    pending = anc.get("pending_return_steps") or []
    if anc.get("relocalize_required"):
        raise HTTPException(409, "底盘上次中断的实际位移未知，请手动定位后重设基准点")
    if not pending:
        raise HTTPException(400, "当前没有待返航的已执行路线（或已在基准点）")
    return_mode = str(body.get("return_mode", "reverse")).strip().lower()
    if return_mode not in ("reverse", "turn_back"):
        return_mode = "reverse"
    plan_fwd = max(0.1, min(1.0, float(body.get("forward_speed", 0.35))))
    plan_turn = max(10.0, min(120.0, float(body.get("turn_speed", 60))))
    ret_steps = build_return_steps(pending, return_mode) if remaining is None else remaining

    if body.get("dry_run"):
        sim = simulate_route_pose(ret_steps, plan_fwd, plan_turn)
        return {"ok": True, "dry_run": True, "return_mode": return_mode,
                "steps": ret_steps, "n_steps": len(ret_steps), "summary": sim}

    st = ctrl_json("/state")
    if st.get("mode") != "real":
        raise HTTPException(409, "仅真机模式可用")
    if not body.get("confirm_real"):
        raise HTTPException(409, "需现场确认：传 confirm_real=true（返航路径无障碍）")
    if st.get("battery") is not None and st["battery"] < 20:
        raise HTTPException(409, f"电量过低（{st['battery']}%）")

    cap_interval = _parse_capture_interval(body.get("auto_capture_interval_s"))
    cap_ranging = bool(body.get("auto_capture_to_ranging", False))
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created) "
            "VALUES(?,?,?,?,?,?)",
            ("return_home", json.dumps({
                "return_mode": return_mode, "n_steps": len(ret_steps),
                "forward_speed": plan_fwd, "turn_speed": plan_turn,
                "auto_capture_interval_s": cap_interval,
            }, ensure_ascii=False), "running", "{}", u["username"], db.now()))
        task_id = cur.lastrowid

    shot_dir, task_folder = _patrol_task_dir(task_id)
    init_yaw = float(st["chassis_yaw"]) if st.get("chassis_yaw") is not None else None
    with _AutoCaptureSession(
        task_id, cap_interval, shot_dir,
        also_save_ranging=cap_ranging,
        dedup_frames=bool(body.get("auto_capture_dedup", False)),
    ) as cap:
        done, shots, exec_ret, aborted, _ = _execute_route_steps(
            ret_steps, plan_fwd, plan_turn, task_id, shot_dir,
            phase="return", start_idx=1, ref_yaw=init_yaw, avoid_cfg=avoid_cfg,
        )
        if not aborted:
            trim_step = _homing_trim_to_anchor(anc, len(done) + 1)
            if trim_step:
                done.append(trim_step)
                aborted = bool(trim_step.get("reason_code"))
    shots.extend(cap.paths)
    if not aborted:
        anc["pending_return_steps"] = []
    else:
        anc["pending_return_steps"] = pending + exec_ret
    anc["last_task_id"] = task_id
    if any(row.get("motion_interrupted") and not row.get("progress") for row in done):
        anc["relocalize_required"] = True
    _save_anchor(anc)

    odom_after = None
    try:
        odom_after = _anchor_odom_diff(anc, ctrl_json("/state", timeout=3))
    except Exception:
        pass

    ok_n = sum(1 for d in done if d["result"] == "ok")
    status = "finished" if (not aborted and ok_n == len(done)) else "aborted"
    res_obj = {
        **_route_block_info(done),
        "steps": done, "shots": shots, "shot_folder": task_folder, "auto_shots": cap.items,
        "auto_capture_count": len(cap.items), "return_mode": return_mode,
        "pending_return_count": len(anc.get("pending_return_steps") or []),
        "anchor_diff": odom_after,
    }
    _remember_route(task_id, res_obj, body, ret_steps, done, avoid_cfg)
    with db.conn() as c:
        c.execute("UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
                  (status, json.dumps(res_obj, ensure_ascii=False), db.now(), task_id))
    db.audit(u["username"], "return_home", f"task {task_id} {ok_n}/{len(ret_steps)} 步 status={status}")
    return {"task_id": task_id, "status": status, **res_obj}


# ---------------- 大型障碍物感知与自主避障前行 ----------------
@app.post("/api/obstacle/scan")
def obstacle_scan(request: Request, payload: dict | None = Body(default=None)):
    """单帧扫描前方大型障碍物、F1 三扇区深度净空并推演绕障方案（不移动底盘）。"""
    u = require(request)
    payload = payload or {}
    stop_dist_m = max(0.45, min(2.0, float(payload.get("stop_dist_m", obstacle_avoid.DEFAULT_STOP_DIST_M))))
    max_lateral_m = max(0.30, min(0.85, float(payload.get("max_lateral_m", obstacle_avoid.DEFAULT_MAX_LATERAL_M))))
    rem_forward_m = max(0.30, min(5.0, float(payload.get("rem_forward_m", 1.5))))
    surface = str(payload.get("surface") or "tile").strip().lower()
    if surface not in ("tile", "wood", "carpet"):
        surface = "tile"
    avoid_cfg = {
        "stop_dist_m": stop_dist_m,
        "max_detect_m": max(2.0, stop_dist_m + 1.0),
        "prompt": str(payload.get("obstacle_prompt") or "").strip(),
        "use_depth_guard": bool(payload.get("use_depth_guard", True)),
    }
    jpg = latest_frame()
    analysis = _obstacle_scan_frame(jpg, avoid_cfg)
    plan = obstacle_avoid.plan_obstacle_bypass(
        analysis, rem_forward_m=rem_forward_m, max_lateral_m=max_lateral_m,
    )
    ann = obstacle_avoid.annotate_obstacle_frame(
        jpg, analysis, plan,
        f"SCAN [{plan['action']}] blocked={analysis['blocked']} d={analysis.get('nearest_m')}m",
    )
    shot_dir = os.path.join(ROOT, "results", "obstacle_avoid")
    os.makedirs(shot_dir, exist_ok=True)
    shot_path = os.path.join(shot_dir, f"scan_{int(time.time())}.jpg")
    with open(shot_path, "wb") as f:
        f.write(ann or jpg)
    rel_shot = os.path.relpath(shot_path, ROOT).replace("\\", "/")

    from . import z3_ep_safety_verifier as z3v
    d_probe = analysis.get("nearest_m")
    z3_move = z3v.verify({
        "d_pred": d_probe, "speed_m_s": 0.30, "latency_s": 0.25,
        "battery_pct": 100, "estop": False, "queue_size": 0, "x": 0.4, "y": 0.0,
    }, surface=surface, action="move") if d_probe is not None else None

    db.audit(u["username"], "obstacle_scan",
             f"blocked={analysis['blocked']} action={plan['action']} blocking={len(analysis['blocking'])}")
    return {
        "ok": True,
        "blocked": analysis["blocked"],
        "analysis": analysis,
        "plan": plan,
        "z3_move": z3_move,
        "shot": rel_shot,
    }


@app.post("/api/tasks/avoid_forward")
def task_avoid_forward(request: Request, payload: dict = Body(...)):
    """独立向前自主避障前行任务：沿直线前行 distance_m，遇大型障碍自动麦轮侧移绕障并回归中轴线。"""
    u = require(request, "caregiver")
    distance_m = float(payload.get("distance_m", 1.5))
    if not (0.2 <= distance_m <= 6.0):
        raise HTTPException(400, "distance_m 需在 0.2–6.0 米之间")
    speed = max(0.15, min(0.60, float(payload.get("speed", 0.30))))
    surface = str(payload.get("surface") or "tile").strip().lower()
    if surface not in ("tile", "wood", "carpet"):
        surface = "tile"
    stop_dist_m = max(0.45, min(2.0, float(payload.get("stop_dist_m", obstacle_avoid.DEFAULT_STOP_DIST_M))))
    max_lateral_m = max(0.30, min(0.85, float(payload.get("max_lateral_m", obstacle_avoid.DEFAULT_MAX_LATERAL_M))))
    rejoin_centerline = bool(payload.get("rejoin_centerline", True))
    dry_run = bool(payload.get("dry_run", False))
    confirm_real = bool(payload.get("confirm_real", False))

    st = ctrl_json("/state")
    if not st.get("connected"):
        raise HTTPException(409, "机器人未连接（先连接真机或 replay）")
    if st.get("estop"):
        raise HTTPException(423, "当前处于急停状态，请先解除急停")
    mode = st.get("mode") or "replay"
    if mode == "real" and not dry_run and not confirm_real:
        raise HTTPException(409, "真机自主避障需现场确认：请传 confirm_real=true")
    if mode == "real" and st.get("battery") is not None and st["battery"] < 25:
        raise HTTPException(409, f"电量过低（{st['battery']}% < 25%），拒绝启动")

    avoid_cfg = {
        "stop_dist_m": stop_dist_m,
        "max_detect_m": max(2.2, stop_dist_m + 1.0),
        "prompt": str(payload.get("obstacle_prompt") or "").strip(),
        "use_depth_guard": bool(payload.get("use_depth_guard", True)),
    }
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created) "
            "VALUES(?,?,?,?,?,?)",
            ("avoid_forward", json.dumps({
                "distance_m": distance_m, "speed": speed, "surface": surface,
                "stop_dist_m": stop_dist_m, "max_lateral_m": max_lateral_m,
                "rejoin_centerline": rejoin_centerline, "dry_run": dry_run, "mode": mode,
            }, ensure_ascii=False), "running", "{}", u["username"], db.now()),
        )
        task_id = cur.lastrowid

    shot_dir = os.path.join(ROOT, "results", "obstacle_avoid", f"task_{task_id}")
    init_yaw = float(st["chassis_yaw"]) if st.get("chassis_yaw") is not None else None
    leg = obstacle_avoid.execute_avoid_forward_leg(
        total_dist_m=distance_m,
        speed=speed,
        cur_yaw=init_yaw,
        ctrl_fn=ctrl_json,
        frame_fn=latest_frame,
        scan_fn=lambda jpg: _obstacle_scan_frame(jpg, avoid_cfg),
        shot_dir=shot_dir,
        root_dir=ROOT,
        tag=f"avoid_{task_id}",
        surface=surface,
        stop_dist_m=stop_dist_m,
        max_lateral_m=max_lateral_m,
        rejoin_centerline=rejoin_centerline,
        dry_run=dry_run,
        move_timeout_fn=_move_http_timeout,
    )
    if leg.get("bypasses", 0) > 0:
        last_bp = next((e for e in reversed(leg.get("events") or []) if e.get("type") == "bypass_ok"), None)
        if last_bp:
            _record_obstacle_alert(
                "obstacle_avoided",
                f"自主避障任务 #{task_id} 绕过大型障碍：{last_bp.get('reason', '')}",
                last_bp.get("shot") or "",
            )
    if leg.get("blocking_alert"):
        ba = leg["blocking_alert"]
        _record_obstacle_alert("route_blocked", ba.get("description", ""), ba.get("photo", ""))

    if leg.get("reason_code"):
        left = leg["remaining_m"]
        resume = None
        summary = f"避障前行还剩 {left} 米。"
        if abs(leg.get("lateral_offset_m", 0)) > 0 or left < 0.2:
            summary += "尚未回到原路线或余程不足最小步长，请手动接管。"
        else:
            resume = lambda req: task_avoid_forward(req, {**payload, "distance_m": left, "confirm_real": mode == "real"})
        RECOVERY.remember(task_id, leg, mode, summary, resume, lambda jpg: _review_path(jpg, avoid_cfg))
    with db.conn() as c:
        c.execute(
            "UPDATE tasks SET status=?, result=?, finished=? WHERE id=?",
            (leg.get("status", "finished"), json.dumps(leg, ensure_ascii=False), db.now(), task_id),
        )
    db.audit(u["username"], "avoid_forward",
             f"task {task_id} dist={distance_m}m bypasses={leg.get('bypasses')} status={leg.get('status')}")
    return {"task_id": task_id, "mode": mode, "dry_run": dry_run, **leg}


# ---------------- 数据中台 / 安全校验（Tier-1 MVP） ----------------
@app.get("/api/data-hub/ranging-overview")
def ranging_overview(request: Request):
    """测距标定进度与方法 A/B/C 残差：3×2 材质×光照配额 + 逐点 A/B/C 预测。"""
    require(request)
    from . import ranging_calib as rcal
    lock = rcal.load_lock()
    csv_path = os.path.join(ROOT, "data", "ep_ranging", "measurements.csv")
    rows = []
    if os.path.exists(csv_path):
        import csv as _csv
        rows = list(_csv.DictReader(open(csv_path, encoding="utf-8")))
    quota, points = {}, []
    f_px_640, cam_h, h_half = 212.0, 0.25, 180.0
    for r in rows:
        key = f"{r.get('surface','?')}/{r.get('light','?')}"
        quota[key] = quota.get(key, 0) + 1
        try:
            v = float(r.get("v_px")); gt = float(r.get("distance_m"))
            u = float(r.get("u_px"))
        except (TypeError, ValueError):
            continue
        # 方法 A：固定针孔 Z = f*H / (v - h/2)
        za = (f_px_640 * cam_h / (v - h_half)) if v > h_half + 1.0 else None
        if za is not None and not (0.05 < za < 20):
            za = None
        # 方法 B：地平面标定 Z = a / (v - y_h)
        zb = rcal.row_to_distance(v, lock)
        # 方法 C：若 CSV 含 disp 列则用锁文件深度标定参数计算
        zc = None
        if r.get("disp") not in (None, ""):
            try:
                zc = rcal.depth_to_distance(float(r["disp"]), lock)
            except (TypeError, ValueError):
                zc = None
        points.append({
            "file": r.get("file"), "object": r.get("object"),
            "surface": r.get("surface", ""), "light": r.get("light", ""),
            "u_px": u, "v_px": v, "gt_m": gt,
            "pred_a_m": round(za, 3) if za else None,
            "err_a_pct": round(abs(za - gt) / gt * 100, 1) if za else None,
            "pred_b_m": round(zb, 3) if zb else None,
            "err_b_pct": round(abs(zb - gt) / gt * 100, 1) if zb else None,
            "pred_c_m": round(zc, 3) if zc else None,
            "err_c_pct": round(abs(zc - gt) / gt * 100, 1) if zc else None,
        })
    errs_a = [p["err_a_pct"] for p in points if p["err_a_pct"] is not None]
    errs_b = [p["err_b_pct"] for p in points if p["err_b_pct"] is not None]
    errs_c = [p["err_c_pct"] for p in points if p["err_c_pct"] is not None]
    eval_c_pct = None
    eval_json = os.path.join(ROOT, "results", "ep_ranging_eval.json")
    if os.path.exists(eval_json):
        try:
            ev = json.load(open(eval_json, encoding="utf-8"))
            mc_abs = (ev.get("method_c") or ev.get("C") or {}).get("absrel")
            if mc_abs is not None:
                eval_c_pct = round(float(mc_abs) * 100, 2)
        except Exception:
            pass
    lock_c_abs = (lock.get("method_c") or {}).get("absrel")
    img_dir = os.path.join(ROOT, "data", "ep_ranging", "images")
    images = sorted(os.listdir(img_dir)) if os.path.isdir(img_dir) else []
    return {
        "quota": quota,
        "n_points": len(points),
        "target_points": 30,
        "mean_err_a_pct": round(sum(errs_a) / len(errs_a), 2) if errs_a else None,
        "mean_err_b_pct": round(sum(errs_b) / len(errs_b), 2) if errs_b else None,
        "mean_err_c_pct": round(sum(errs_c) / len(errs_c), 2) if errs_c else None,
        "methods_summary": {
            "method_a": {"mean_err_pct": round(sum(errs_a) / len(errs_a), 2) if errs_a else None, "valid": len(errs_a)},
            "method_b": {"mean_err_pct": round(sum(errs_b) / len(errs_b), 2) if errs_b else None, "valid": len(errs_b)},
            "method_c": {
                "mean_err_pct": round(sum(errs_c) / len(errs_c), 2) if errs_c else None,
                "lock_absrel_pct": round(float(lock_c_abs) * 100, 2) if lock_c_abs is not None else None,
                "eval_absrel_pct": eval_c_pct,
                "valid": len(errs_c),
            },
        },
        "lock": lock, "points": points, "images": images,
    }


@app.post("/api/data-hub/upload")
async def upload_ranging_image(request: Request, image: UploadFile = File(...)):
    """网页直接上传实拍测距图到 data/ep_ranging/images/（供立即点选底部接触点）。"""
    u = require(request, "admin")
    raw_name = os.path.basename(image.filename or "")
    ext = os.path.splitext(raw_name)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png"):
        raise HTTPException(400, "仅支持 .jpg / .jpeg / .png 图片")
    raw = await image.read()
    if not raw or len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "图片为空或超过 10MB 上限")
    stem = "".join(ch for ch in os.path.splitext(raw_name)[0] if ch.isalnum() or ch in "-_中文")[:40] or "ranging"
    img_dir = os.path.join(ROOT, "data", "ep_ranging", "images")
    os.makedirs(img_dir, exist_ok=True)
    name = f"{stem}{ext}"
    out_path = os.path.join(img_dir, name)
    if os.path.exists(out_path):
        name = f"{stem}_{int(time.time())}{ext}"
        out_path = os.path.join(img_dir, name)
    with open(out_path, "wb") as f:
        f.write(raw)
    db.audit(u["username"], "ranging_upload", f"{name} ({len(raw)}B)")
    return {"ok": True, "file": name, "size": len(raw)}


@app.post("/api/data-hub/capture")
def capture_ranging_image(request: Request, payload: dict | None = Body(default=None)):
    """一键从当前机器人图传抓拍并保存到 data/ep_ranging/images/，方便快速采集多材质测距图。"""
    u = require(request, "admin")
    raw = latest_frame()
    tag = "".join(ch for ch in str((payload or {}).get("tag", "ep")) if ch.isalnum() or ch in "-_")[:24] or "ep"
    img_dir = os.path.join(ROOT, "data", "ep_ranging", "images")
    os.makedirs(img_dir, exist_ok=True)
    name = f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
    out_path = os.path.join(img_dir, name)
    if os.path.exists(out_path):
        name = f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.jpg"
        out_path = os.path.join(img_dir, name)
    with open(out_path, "wb") as f:
        f.write(raw)
    db.audit(u["username"], "ranging_capture", f"{name} ({len(raw)}B)")
    return {"ok": True, "file": name, "size": len(raw)}


@app.get("/api/data-hub/image/{name}")
def ranging_image(request: Request, name: str):
    """读取 data/ep_ranging/images 下的标定图（用于网页标注）。"""
    require(request)
    base = os.path.abspath(os.path.join(ROOT, "data", "ep_ranging", "images"))
    p = os.path.abspath(os.path.join(base, os.path.basename(name)))
    if not p.startswith(base) or not os.path.exists(p):
        raise HTTPException(404, "图片不存在")
    return FileResponse(p)


@app.post("/api/data-hub/measurement")
def add_ranging_measurement(request: Request, payload: dict = Body(...)):
    """网页标注：追加一条「图片/物体/真值/接触点」到 measurements.csv。"""
    u = require(request, "admin")
    import csv as _csv
    name = os.path.basename(str(payload.get("file", "")))
    img_path = os.path.join(ROOT, "data", "ep_ranging", "images", name)
    if not name or not os.path.exists(img_path):
        raise HTTPException(404, "图片不存在")
    try:
        distance_m = float(payload["distance_m"])
        u_px = float(payload["u_px"])
        v_px = float(payload["v_px"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "distance_m / u_px / v_px 必须是数字")
    if distance_m <= 0 or u_px < 0 or v_px < 0:
        raise HTTPException(400, "距离必须 >0，接触点坐标必须 >=0")
    row = {
        "file": name,
        "object": str(payload.get("object", "")).strip() or "未命名",
        "distance_m": round(distance_m, 3),
        "distance_tiles": round(distance_m / 0.6, 2),
        "surface": str(payload.get("surface", "瓷砖")).strip() or "瓷砖",
        "light": str(payload.get("light", "白天")).strip() or "白天",
        "u_px": round(u_px, 1),
        "v_px": round(v_px, 1),
        "note": "web-annotate",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if payload.get("dry_run"):
        return {"ok": True, "dry_run": True, "row": row}
    csv_path = os.path.join(ROOT, "data", "ep_ranging", "measurements.csv")
    fields = ["file", "object", "distance_m", "distance_tiles", "surface", "light",
              "u_px", "v_px", "note", "ts"]
    new_file = not os.path.exists(csv_path) or os.path.getsize(csv_path) == 0
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=fields)
        if new_file:
            w.writeheader()
        w.writerow(row)
    db.audit(u["username"], "ranging_annotate", f"{name} {row['object']} {distance_m}m")
    return {"ok": True, "row": row}


@app.post("/api/data-hub/recalibrate-commit")
def recalibrate_commit(request: Request, payload: dict = Body(...)):
    """重新拟合 B（可选 C），金丝雀不退化才写入 lock。"""
    u = require(request, "admin")
    from . import ranging_calib as rcal
    csv_path = os.path.join(ROOT, "data", "ep_ranging", "measurements.csv")
    import csv as _csv
    pts = []
    for r in _csv.DictReader(open(csv_path, encoding="utf-8")):
        try:
            pts.append((float(r["v_px"]), float(r["distance_m"])))
        except (KeyError, TypeError, ValueError):
            continue
    if len(pts) < 5:
        raise HTTPException(400, f"有效标定点太少（{len(pts)}），至少 5 个")
    best = None
    for yh in range(-1080, 721, 2):
        if any(abs(v - yh) < 1 for v, _ in pts):
            continue
        r_ = [1.0 / (v - yh) for v, _ in pts]
        z = [g for _, g in pts]
        den = sum(x * x for x in r_)
        if den <= 0:
            continue
        a = sum(zz * rr for zz, rr in zip(z, r_)) / den
        if a <= 0:
            continue
        rmse = (sum((a * rr - zz) ** 2 for (_, zz), rr in zip(pts, r_)) / len(pts)) ** 0.5
        if best is None or rmse < best[0]:
            best = (rmse, a, yh)
    if not best:
        raise HTTPException(500, "拟合失败")
    rmse, a, yh = best
    absrel = sum(abs(a / (v - yh) - g) / g for v, g in pts) / len(pts)
    cur = rcal.load_lock()
    raw_absrel = cur["method_b"].get("absrel")
    cur_absrel = 1.0 if raw_absrel is None else float(raw_absrel)
    canary_ok = absrel <= cur_absrel + 1e-9
    if not canary_ok and not payload.get("force"):
        raise HTTPException(409, f"金丝雀不通过：新 AbsRel {absrel:.3f} > 旧 {cur_absrel:.3f}")
    doc = rcal.write_lock({"a": a, "y_h": yh, "absrel": round(absrel, 4)},
                          alpha_fuse=payload.get("alpha_fuse"),
                          dataset={"files": len({p[0] for p in pts}), "points": len(pts),
                                   "sha256": rcal.dataset_sha256(csv_path)[:16]})
    db.audit(u["username"], "recalibrate_commit", f"a={a:.3f} y_h={yh} absrel={absrel:.4f}")
    return {"ok": True, "lock": doc, "canary_passed": canary_ok,
            "fit": {"a": round(a, 4), "y_h": yh, "absrel": round(absrel, 4), "rmse_m": round(rmse, 4)}}


@app.post("/api/eval-hub/verify-z3-motion")
def verify_z3_motion(request: Request, payload: dict = Body(...)):
    """动作前安全契约校验（C0–C5），返回 SAT/UNSAT 与冲突契约。"""
    require(request)
    from .z3_ep_safety_verifier import verify
    p = dict(payload)
    action = str(p.pop("action", "move"))
    surface = str(p.pop("surface", "tile"))
    return verify(p, surface=surface, action=action)


def _find_gt30_assets():
    """定位 30 帧 GT 标注与图片目录（兼容本机 data/ 与仓库 evidence/）。"""
    gt_candidates = [
        os.path.join(ROOT, "data", "gt_gt30", "gt.jsonl"),
        os.path.join(ROOT, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl"),
        os.path.join(ROOT, "submission", "2026-11-17", "evidence", "gt30_gt.jsonl"),
    ]
    frame_candidates = [
        os.path.join(ROOT, "data", "gt_gt30", "frames"),
        os.path.join(ROOT, "submission", "2026-11-17", "evidence", "gt30_frames"),
    ]
    gt_path = next((p for p in gt_candidates if os.path.exists(p)), None)
    frame_dir = next((d for d in frame_candidates if os.path.isdir(d)), None)
    return gt_path, frame_dir


@app.get("/api/eval-hub/frame/{name}")
def eval_hub_frame(request: Request, name: str):
    """读取 30 帧 GT 原图（供双模型竞技场 Canvas 渲染）。"""
    require(request)
    _, frame_dir = _find_gt30_assets()
    if not frame_dir:
        raise HTTPException(404, "未找到 GT 帧目录")
    base = os.path.abspath(frame_dir)
    p = os.path.abspath(os.path.join(base, os.path.basename(name)))
    if not p.startswith(base) or not os.path.exists(p):
        raise HTTPException(404, "帧图片不存在")
    return FileResponse(p)


@app.get("/api/eval-hub/arena")
def eval_hub_arena(request: Request, iou_thr: float = 0.5, score_thr: float = 0.3):
    """双模型竞技场数据：30 帧 GT 上并列返回定位 AP vs 类别感知 mAP 与逐帧框。"""
    require(request)
    from collections import Counter, defaultdict
    from scripts import eval_det_gt as edg

    gt_path, frame_dir = _find_gt30_assets()
    if not gt_path:
        raise HTTPException(404, "未找到 gt30_gt.jsonl")

    ignore = {"其他"}
    gt_rows = edg.load_jsonl(gt_path)
    gts, ignores, gts_labeled, gt_by_frame = {}, {}, {}, {}
    gts_by_class = defaultdict(lambda: defaultdict(list))
    class_counts = Counter()
    frames = []
    for r in gt_rows:
        fn = r["file"]
        frames.append(fn)
        keep, ign, kept_labeled = [], [], []
        gt_by_frame[fn] = r["boxes"]
        for b in r["boxes"]:
            lab = b.get("label", "")
            if lab in ignore:
                ign.append(b["xyxy"])
            else:
                keep.append(b["xyxy"])
                kept_labeled.append((b["xyxy"], lab))
                gts_by_class[lab][fn].append(b["xyxy"])
                class_counts[lab] += 1
        gts[fn] = keep
        ignores[fn] = ign
        gts_labeled[fn] = kept_labeled

    classes = sorted(class_counts.keys(), key=lambda c: (-class_counts[c], c))
    model_specs = [
        ("gdino", "Grounding DINO（旧单类基线）", os.path.join(ROOT, "results", "det_gdino_gt30.jsonl")),
        ("gdino_joint", "Grounding DINO（同句+跨类NMS · Mac）", os.path.join(ROOT, "results", "det_gdino_joint_gt30.jsonl")),
        ("gdino_joint_5070", "Grounding DINO（同句+跨类NMS · 5070）", os.path.join(ROOT, "results", "det_gdino_joint_5070_gt30.jsonl")),
        ("la", "LocateAnything-3B（5070对照）", os.path.join(ROOT, "results", "det_la_30.jsonl")),
        ("dart_5070", "DART（SAM3 实时多类 · 5070）", os.path.join(ROOT, "results", "det_dart_5070_gt30.jsonl")),
    ]
    models_out = []
    for mid, title, path in model_specs:
        if not os.path.exists(path):
            continue
        rows = edg.load_jsonl(path)
        dets = [(it["score"], r["file"], it["box"]) for r in rows for it in r.get("items", [])]
        dets_labeled = [
            (it["score"], r["file"], it["box"], edg.normalize_label(it.get("label", ""), classes))
            for r in rows for it in r.get("items", [])
        ]
        lat = [r.get("latency_ms") for r in rows if r.get("latency_ms") is not None]
        mean_lat = round(sum(lat) / len(lat), 1) if lat else None
        bf = edg.best_f1(dets, gts, iou_thr, ignores) or {}
        ap_loc, _, _ = edg.ap_at_iou(dets, gts, iou_thr, ignores)
        bc = edg.eval_by_class(dets_labeled, gts_by_class, classes, iou_thr, score_thr, ignores)
        same_cls, cross = edg.diagnose_cross_class(
            dets_labeled, gts_labeled, iou_thr, bf.get("score_thr", 0.0)
        )
        boxes_by_frame = {}
        for r in rows:
            boxes_by_frame[r["file"]] = [
                {
                    "label": edg.normalize_label(it.get("label", ""), classes),
                    "raw_label": it.get("label", ""),
                    "score": it["score"],
                    "box": it["box"],
                }
                for it in r.get("items", [])
            ]
        models_out.append({
            "id": mid,
            "title": title,
            "latency_ms": mean_lat,
            "loc": {"ap": ap_loc, "best_f1": bf.get("f1"), "best_thr": bf.get("score_thr"),
                    "precision": bf.get("precision"), "recall": bf.get("recall"),
                    "tp": bf.get("tp"), "fp": bf.get("fp")},
            "by_class": bc,
            "cross_class": {
                "same": same_cls,
                "wrong": sum(cross.values()),
                "detail": [{"pred": pc, "gt": gc, "count": cnt} for (pc, gc), cnt in cross.most_common()],
            },
            "boxes_by_frame": boxes_by_frame,
        })

    return {
        "n_frames": len(frames),
        "n_gt": sum(class_counts.values()),
        "n_ignore": sum(len(v) for v in ignores.values()),
        "classes": classes,
        "class_counts": dict(class_counts),
        "iou_thr": iou_thr,
        "score_thr": score_thr,
        "has_frames": bool(frame_dir),
        "frames": frames,
        "gt_by_frame": gt_by_frame,
        "models": models_out,
    }


@app.get("/api/tasks/{task_id}")
def get_task(request: Request, task_id: int):
    require(request)
    with db.conn() as c:
        r = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not r:
        raise HTTPException(404, "任务不存在")
    return dict(r)


@app.post("/api/tasks/patrol")
def task_patrol(request: Request, payload: dict = Body(...)):
    """生成巡检计划（按地标最近邻排序）。replay 模式可演练，真机执行需现场确认（未启用）。"""
    u = require(request, "caregiver")
    room_id = int(payload.get("room_id", 0))
    with db.conn() as c:
        room = c.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
        lms = [dict(r) for r in c.execute(
            "SELECT * FROM landmarks WHERE room_id=? ORDER BY id", (room_id,))]
    if not room:
        raise HTTPException(404, "房间不存在")
    if not lms:
        raise HTTPException(400, "房间没有地标")
    # 最近邻顺序
    plan, cur, rest = [], lms[0], lms[1:]
    plan.append(cur["name"])
    while rest:
        nxt = min(rest, key=lambda m: (m["x"] - cur["x"]) ** 2 + (m["y"] - cur["y"]) ** 2)
        plan.append(nxt["name"])
        rest.remove(nxt)
        cur = nxt
    state = ctrl_json("/state") if payload.get("probe", True) else {}
    mode = state.get("mode")
    rehearsal = payload.get("rehearse") and mode == "replay"
    status = "finished" if rehearsal else "planned"
    result = {"room": room["name"], "plan": plan, "mode": mode,
              "note": "replay 演练：只记录流程，未真实移动" if rehearsal
              else "计划已生成；真机执行需现场确认（后续版本启用）"}
    with db.conn() as c:
        cur2 = c.execute(
            "INSERT INTO tasks(kind, payload, status, result, created_by, created, finished) "
            "VALUES(?,?,?,?,?,?,?)",
            ("patrol", json.dumps({"room_id": room_id, "plan": plan}, ensure_ascii=False),
             status, json.dumps(result, ensure_ascii=False), u["username"],
             db.now(), db.now() if rehearsal else None))
    db.audit(u["username"], "patrol_plan", json.dumps({"room": room["name"], "plan": plan},
                                                      ensure_ascii=False))
    return {"task_id": cur2.lastrowid, **result, "status": status}


# ---------------- 告警 ----------------
@app.get("/api/alerts")
def alerts(request: Request):
    require(request)
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 100")]


@app.post("/api/alerts")
def add_alert(request: Request, payload: dict = Body(...)):
    u = require(request, "caregiver")
    try:
        jpg = latest_frame()
        shot_dir = os.path.join(ROOT, "results", "alerts")
        os.makedirs(shot_dir, exist_ok=True)
        photo = os.path.join(shot_dir, f"alert_{int(time.time())}.jpg")
        open(photo, "wb").write(jpg)
        photo_rel = os.path.relpath(photo, ROOT)
    except Exception:
        photo_rel = ""
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO alerts(room_id, kind, description, photo, status, created) "
            "VALUES(?,?,?,?,?,?)",
            (payload.get("room_id"), payload.get("kind", "other"),
             payload.get("description", ""), photo_rel, "open", db.now()))
    db.audit(u["username"], "add_alert", payload.get("kind", ""))
    return {"id": cur.lastrowid, "photo": photo_rel}


@app.post("/api/alerts/{alert_id}/resolve")
def resolve_alert(request: Request, alert_id: int):
    u = require(request, "caregiver")
    with db.conn() as c:
        c.execute("UPDATE alerts SET status='resolved', resolved_by=?, resolved_at=? WHERE id=?",
                  (u["username"], db.now(), alert_id))
    db.audit(u["username"], "resolve_alert", str(alert_id))
    return {"ok": True}


# ---------------- 收纳规则与纠偏进化闭环（TidyBot） ----------------
def _parse_rule_pairs(examples_raw):
    pairs = []
    for line in examples_raw:
        if ":" in line:
            o, p = line.split(":", 1)
        elif "：" in line:
            o, p = line.split("：", 1)
        elif "放" in line:
            o, p = line.split("放", 1)
        else:
            continue
        o, p = o.strip(), p.strip()
        if o and p:
            pairs.append((o, p))
    return pairs


def _eval_mapping_acc(mapping: dict, truth_pairs: list):
    if not truth_pairs:
        return 1.0, 0, 0
    hits = sum(1 for item, place in truth_pairs if mapping.get(item) == place)
    return round(hits / len(truth_pairs), 4), hits, len(truth_pairs)


@app.get("/api/rules")
def get_rules(request: Request):
    require(request)
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM rules ORDER BY id DESC LIMIT 20")]


@app.post("/api/rules")
def add_rules(request: Request, payload: dict = Body(...)):
    u = require(request)
    examples_raw = payload.get("examples", [])
    pairs = _parse_rule_pairs(examples_raw)
    if len(pairs) < 2:
        raise HTTPException(400, "至少给两条示例（以冒号或“放”分隔，如 降压药:床头柜）")
    household = str(payload.get("household") or "默认家庭").strip() or "默认家庭"
    res = ml.tidy_rules(pairs)
    mapping = {o: p for o, p in pairs}
    acc, _, _ = _eval_mapping_acc(mapping, pairs)
    now_ts = db.now()
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO rules(household, examples, rules_text, created) VALUES(?,?,?,?)",
            (household, json.dumps(examples_raw, ensure_ascii=False), res["rules"], now_ts))
        max_v = c.execute(
            "SELECT COALESCE(MAX(version), 0) v FROM rule_versions WHERE household=?",
            (household,)).fetchone()["v"]
        c.execute("UPDATE rule_versions SET active=0 WHERE household=?", (household,))
        c.execute(
            "INSERT INTO rule_versions(household, version, mapping_json, rules_text, canary_acc, active, note, created) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (household, max_v + 1, json.dumps(mapping, ensure_ascii=False),
             res["rules"], acc, 1, f"初始归纳（{len(pairs)} 条示例）", now_ts))
    db.audit(u["username"], "tidy_rules", res.get("model", ""))
    return {"id": cur.lastrowid, "rules": res["rules"], "model": res.get("model", ""),
            "version": max_v + 1, "mapping": mapping}


@app.get("/api/rules/evolution")
def get_rule_evolution(request: Request, household: str = "默认家庭"):
    """返回某家庭的线上规则版本、历史版本、纠偏记录与 Seen≥3 硬规则列表。"""
    require(request)
    household = household.strip() or "默认家庭"
    with db.conn() as c:
        vers = [dict(r) for r in c.execute(
            "SELECT * FROM rule_versions WHERE household=? ORDER BY version DESC LIMIT 20",
            (household,))]
        corrs = [dict(r) for r in c.execute(
            "SELECT * FROM rule_corrections WHERE household=? ORDER BY seen_count DESC, id DESC LIMIT 50",
            (household,))]
    for v in vers:
        try:
            v["mapping"] = json.loads(v["mapping_json"])
        except Exception:
            v["mapping"] = {}
    active = next((v for v in vers if v.get("active")), vers[0] if vers else None)
    hard_rules = [x for x in corrs if x["seen_count"] >= 3 or x["promoted"]]
    return {"household": household, "active_version": active, "versions": vers,
            "corrections": corrs, "hard_rules": hard_rules}


@app.post("/api/rules/correct")
def correct_rule(request: Request, payload: dict = Body(...)):
    """记录用户纠偏样本（同物品→同目标位置累计 Seen 计数，>=3 自动标为硬规则候选）。"""
    u = require(request)
    household = str(payload.get("household") or "默认家庭").strip() or "默认家庭"
    item = str(payload.get("item", "")).strip()
    correct_place = str(payload.get("correct_place", "")).strip()
    predicted_place = str(payload.get("predicted_place", "")).strip()
    if not item or not correct_place:
        raise HTTPException(400, "item 和 correct_place 不能为空")
    now_ts = db.now()
    with db.conn() as c:
        row = c.execute(
            "SELECT * FROM rule_corrections WHERE household=? AND item=? AND correct_place=?",
            (household, item, correct_place)).fetchone()
        if row:
            seen = int(row["seen_count"]) + 1
            promoted = 1 if (row["promoted"] or seen >= 3) else 0
            c.execute(
                "UPDATE rule_corrections SET seen_count=?, promoted=?, predicted_place=?, updated=? WHERE id=?",
                (seen, promoted, predicted_place or row["predicted_place"], now_ts, row["id"]))
            cid = row["id"]
        else:
            seen = 1
            promoted = 0
            cur = c.execute(
                "INSERT INTO rule_corrections(household, item, predicted_place, correct_place, "
                "seen_count, promoted, created, updated) VALUES(?,?,?,?,?,?,?,?)",
                (household, item, predicted_place, correct_place, 1, 0, now_ts, now_ts))
            cid = cur.lastrowid
    db.audit(u["username"], "rule_correct", f"{household}: {item}->{correct_place} (seen={seen})")
    return {"ok": True, "id": cid, "household": household, "item": item,
            "correct_place": correct_place, "seen_count": seen,
            "promoted": bool(promoted), "hard_rule_ready": seen >= 3}


@app.post("/api/rules/evolve")
def evolve_rules(request: Request, payload: dict = Body(...)):
    """影子金丝雀门禁进化：合并纠偏生成候选规则，准确率不退化才切为线上新版本。"""
    u = require(request, "caregiver")
    household = str(payload.get("household") or "默认家庭").strip() or "默认家庭"
    force = bool(payload.get("force", False))
    min_seen = max(1, int(payload.get("min_seen", 1)))
    with db.conn() as c:
        active = c.execute(
            "SELECT * FROM rule_versions WHERE household=? AND active=1 ORDER BY version DESC LIMIT 1",
            (household,)).fetchone()
        corrs = [dict(r) for r in c.execute(
            "SELECT * FROM rule_corrections WHERE household=? ORDER BY updated ASC, id ASC",
            (household,))]
    if not corrs:
        raise HTTPException(400, "暂无纠偏样本，无法进化")

    old_mapping = json.loads(active["mapping_json"]) if active else {}
    # 构造家庭真值集合：旧映射为基础，最新纠偏覆盖同物品真值
    truth = dict(old_mapping)
    for r in corrs:
        truth[r["item"]] = r["correct_place"]
    truth_pairs = list(truth.items())

    cand_mapping = dict(old_mapping)
    applied = [r for r in corrs if r["seen_count"] >= min_seen or r["promoted"]]
    if not applied:
        raise HTTPException(400, f"没有满足 seen>={min_seen} 的纠偏样本")
    for r in applied:
        cand_mapping[r["item"]] = r["correct_place"]

    old_acc, old_hits, total = _eval_mapping_acc(old_mapping, truth_pairs)
    new_acc, new_hits, _ = _eval_mapping_acc(cand_mapping, truth_pairs)
    canary_passed = new_acc >= old_acc - 1e-9
    if not canary_passed and not force:
        raise HTTPException(409, f"影子金丝雀不通过：候选准确率 {new_acc:.2%} < 线上 {old_acc:.2%}")

    res = ml.tidy_rules(list(cand_mapping.items()))
    now_ts = db.now()
    with db.conn() as c:
        max_v = c.execute(
            "SELECT COALESCE(MAX(version), 0) v FROM rule_versions WHERE household=?",
            (household,)).fetchone()["v"]
        c.execute("UPDATE rule_versions SET active=0 WHERE household=?", (household,))
        cur = c.execute(
            "INSERT INTO rule_versions(household, version, mapping_json, rules_text, canary_acc, active, note, created) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (household, max_v + 1, json.dumps(cand_mapping, ensure_ascii=False),
             res["rules"], new_acc, 1,
             f"纠偏进化（应用 {len(applied)} 条，准确率 {old_acc:.0%}→{new_acc:.0%}）", now_ts))
        ver_id = cur.lastrowid
        for r in applied:
            c.execute("UPDATE rule_corrections SET promoted=1 WHERE id=?", (r["id"],))
        c.execute(
            "INSERT INTO rules(household, examples, rules_text, created) VALUES(?,?,?,?)",
            (household, json.dumps([f"{k}:{v}" for k, v in cand_mapping.items()], ensure_ascii=False),
             res["rules"], now_ts))
    db.audit(u["username"], "rule_evolve", f"{household} v{max_v+1} {old_acc:.2%}->{new_acc:.2%}")
    return {"ok": True, "version_id": ver_id, "version": max_v + 1, "household": household,
            "old_acc": old_acc, "new_acc": new_acc, "old_hits": old_hits, "new_hits": new_hits,
            "total": total, "canary_passed": canary_passed, "applied_count": len(applied),
            "mapping": cand_mapping, "rules_text": res["rules"]}


@app.post("/api/rules/rollback")
def rollback_rules(request: Request, payload: dict = Body(...)):
    """一键回滚到指定的历史规则版本。"""
    u = require(request, "caregiver")
    household = str(payload.get("household") or "默认家庭").strip() or "默认家庭"
    ver_id = payload.get("version_id")
    if ver_id is None:
        raise HTTPException(400, "缺少 version_id")
    with db.conn() as c:
        target = c.execute(
            "SELECT * FROM rule_versions WHERE id=? AND household=?",
            (int(ver_id), household)).fetchone()
        if not target:
            raise HTTPException(404, "目标规则版本不存在")
        c.execute("UPDATE rule_versions SET active=0 WHERE household=?", (household,))
        c.execute("UPDATE rule_versions SET active=1 WHERE id=?", (target["id"],))
    db.audit(u["username"], "rule_rollback", f"{household} -> v{target['version']} (id={target['id']})")
    return {"ok": True, "household": household, "active_version_id": target["id"],
            "active_version": target["version"]}


# ---------------- 评测 / 看板 / 设备 / 审计 ----------------
@app.get("/api/eval")
def eval_results(request: Request):
    require(request)
    res_dir = os.path.join(ROOT, "results")
    out = {}
    mapping = {
        "nyu_f1.json": "F1 NYU-D",
        "coco_f2.json": "F2 COCO(500)",
        "coco_f2_full.json": "F2 COCO(全量)",
        "tidybot_f3.json": "F3 TidyBot(20)",
        "tidybot_f3_96.json": "F3 TidyBot(96)",
        "tidybot_f3_96_qwen4_35b.json": "F3 TidyBot(96 · Qwen4-35B)",
        "tidybot_f3_40_zh.json": "F3 中文场景(40)",
        "tidybot_f3_40_zh_qwen4_35b.json": "F3 中文场景(40 · Qwen4-35B)",
        "da2k.json": "F1 DA-2K",
        "refcoco.json": "F2 RefCOCO",
        "ledger_3d_eval.json": "LEDGER 3D 记忆评测",
        "ledger_real_frames_5070.json": "LEDGER 真实巡检序列(5070)",
        "sim2real_stress_report.json": "Sim2Real 20场景压测",
        "vram_mutex_5070_bench.json": "5070 12GB 显存互斥",
        "lowlight_blur_robustness_5070.json": "5070 暗光/模糊消融",
        "dart_5070_ablation_summary.json": "F2 DART(SAM3) 5070 全消融",
        "mask_ranging_ablation_dart_5070.json": "F1 DART 像素掩码接触点消融",
    }
    for fn, name in mapping.items():
        p = os.path.join(res_dir, fn)
        if os.path.exists(p):
            out[name] = json.load(open(p))
    return out


@app.get("/api/dashboard")
def dashboard(request: Request):
    require(request)
    with db.conn() as c:
        tasks = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) n FROM tasks GROUP BY status")}
        alerts_open = c.execute("SELECT COUNT(*) n FROM alerts WHERE status='open'").fetchone()["n"]
        alerts_total = c.execute("SELECT COUNT(*) n FROM alerts").fetchone()["n"]
    try:
        st = ctrl_json("/state")
    except Exception:
        st = {"connected": False}
    return {"tasks": tasks, "alerts_open": alerts_open, "alerts_total": alerts_total,
            "robot": st}


@app.get("/api/audit")
def audit_log(request: Request):
    require(request)
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100")]
    ctrl_events = []
    p = os.path.join(ROOT, "logs", "control_audit.jsonl")
    if os.path.exists(p):
        ctrl_events = [json.loads(l) for l in open(p).read().strip().split("\n")[-50:] if l]
    return {"backend": rows, "control": ctrl_events}


# ---------------- LEDGER 3D 持久物体记忆账本 ----------------
LEDGER = object_ledger.ObjectLedger()


def _ledger_enabled() -> bool:
    return os.environ.get("ENABLE_LEDGER_3D", "0").strip().lower() in ("1", "true", "yes", "on")


def _current_robot_pose_anchor() -> tuple[float, float, float]:
    """返回机器人相对巡检基准点的 (x_m, y_m, yaw_rad)；离线或无锚点时安全回退 (0, 0, 0)。"""
    try:
        anc = _load_anchor()
        st = ctrl_json("/state", timeout=2)
        if anc and st.get("connected"):
            diff = _anchor_odom_diff(anc, st)
            if diff:
                # EP chassis_yaw 顺时针为正，右手系 yaw 逆时针为正 -> 取负号对齐右手系
                yaw_deg = float(diff.get("yaw_diff_deg") or 0.0)
                return float(diff["rel_x_m"]), float(diff["rel_y_m"]), -math.radians(yaw_deg)
    except Exception:
        pass
    return 0.0, 0.0, 0.0


def _ledger_ingest_detections(items: list[dict], img_w: int = 640, img_h: int = 360,
                              task_id: int = 0, photo_path: str = "") -> dict | None:
    try:
        rx, ry, ryaw = _current_robot_pose_anchor()
        obs = object_ledger.observations_from_detections(
            items,
            robot_x_m=rx, robot_y_m=ry, robot_yaw_rad=ryaw,
            img_w=img_w, img_h=img_h,
            ts=time.time(), task_id=task_id, photo_path=photo_path,
            row_to_dist_fn=ranging_calib.row_to_distance,
        )
        return LEDGER.ingest_frame(
            robot_x_m=rx, robot_y_m=ry, robot_yaw_rad=ryaw,
            observations=obs, ts=time.time(), task_id=task_id, photo_path=photo_path,
        )
    except Exception:
        return None


@app.get("/api/ledger/objects")
def ledger_list_objects(request: Request, status: str | None = None,
                        label: str | None = None, refresh_stale: bool = False):
    require(request)
    stale_marked = LEDGER.refresh_stale() if refresh_stale else 0
    objs = LEDGER.list_objects(status=status, label=label)
    counts = {"present": 0, "moved_or_cleared": 0, "stale": 0}
    for o in objs:
        s = o.get("status")
        if s in counts:
            counts[s] += 1
    return {
        "enabled": _ledger_enabled(),
        "stale_marked": stale_marked,
        "count": len(objs),
        "counts": counts,
        "objects": objs,
    }


@app.get("/api/ledger/query")
def ledger_query(request: Request, q: str):
    require(request)
    if not q or not q.strip():
        raise HTTPException(400, "q 不能为空")
    return LEDGER.query_natural(q)


@app.post("/api/ledger/observe")
def ledger_observe(request: Request, payload: dict = Body(...)):
    """写入单帧 3D 观测（供巡检脚本、仿真器或前端调试推送观测并执行视锥消失校验）。"""
    u = require(request, "caregiver")
    rx = float(payload.get("robot_x_m", 0.0))
    ry = float(payload.get("robot_y_m", 0.0))
    ryaw = float(payload.get("robot_yaw_rad", 0.0))
    ts = float(payload.get("ts") or time.time())
    task_id = int(payload.get("task_id", 0))
    photo_path = str(payload.get("photo_path", ""))
    hfov_rad = float(payload.get("hfov_rad", object_ledger.DEFAULT_HFOV_RAD))
    verify_frustum = bool(payload.get("verify_frustum", True))
    raw_obs = payload.get("observations") or []
    obs_list = []
    for o in raw_obs:
        obs_list.append(
            object_ledger.WorldObservation(
                label_zh=str(o.get("label_zh") or o.get("label") or ""),
                score=float(o.get("score", 0.8)),
                robot_x_m=float(o.get("robot_x_m", rx)),
                robot_y_m=float(o.get("robot_y_m", ry)),
                robot_yaw_rad=float(o.get("robot_yaw_rad", ryaw)),
                dist_m=float(o["dist_m"]),
                bbox_center_u_norm=float(o.get("bbox_center_u_norm", 0.5)),
                hfov_rad=float(o.get("hfov_rad", hfov_rad)),
                ts=float(o.get("ts") or ts),
                task_id=int(o.get("task_id", task_id)),
                photo_path=str(o.get("photo_path", photo_path)),
                label_en=str(o.get("label_en", "")),
                z_m=float(o.get("z_m", 0.0)),
            )
        )
    summary = LEDGER.ingest_frame(
        robot_x_m=rx, robot_y_m=ry, robot_yaw_rad=ryaw,
        observations=obs_list, ts=ts, task_id=task_id, photo_path=photo_path,
        hfov_rad=hfov_rad, verify_frustum=verify_frustum,
    )
    db.audit(u["username"], "ledger_observe",
             f"in={summary['ingested']} new={len(summary['created_ids'])} cleared={len(summary['cleared_ids'])}")
    return {"ok": True, **summary}


@app.post("/api/ledger/recheck/{obj_id}")
def ledger_recheck(request: Request, obj_id: int, payload: dict | None = Body(default=None)):
    """生成直奔目标 3D 坐标的定向复巡航点（兼容 /api/tasks/run_route）。"""
    u = require(request)
    body = payload if isinstance(payload, dict) else {}
    if "robot_x_m" in body or "robot_y_m" in body or "robot_yaw_rad" in body:
        rx = float(body.get("robot_x_m", 0.0))
        ry = float(body.get("robot_y_m", 0.0))
        ryaw = float(body.get("robot_yaw_rad", 0.0))
    else:
        rx, ry, ryaw = _current_robot_pose_anchor()
    standoff_m = max(0.35, min(1.5, float(body.get("standoff_m", 0.55))))
    plan = LEDGER.build_recheck_route(
        obj_id, robot_x_m=rx, robot_y_m=ry, robot_yaw_rad=ryaw, standoff_m=standoff_m
    )
    if not plan:
        raise HTTPException(404, f"账本物体 #{obj_id} 不存在")
    db.audit(u["username"], "ledger_recheck_plan", f"obj=#{obj_id} {plan['label_zh']} dist={plan['direct_dist_m']}m")
    return {"ok": True, **plan}


@app.delete("/api/ledger/objects/{obj_id}")
def ledger_delete_object(request: Request, obj_id: int):
    u = require(request, "caregiver")
    ok = LEDGER.delete_object(obj_id)
    if not ok:
        raise HTTPException(404, f"账本物体 #{obj_id} 不存在")
    db.audit(u["username"], "ledger_delete", f"obj=#{obj_id}")
    return {"ok": True, "deleted_id": obj_id}


# ---------------- 侧边栏助手（规则路由 + LEDGER 时空问答） ----------------
@app.get("/api/assistant")
def assistant(request: Request, q: str):
    require(request)
    q = q.strip()
    if not q:
        raise HTTPException(400, "q 不能为空")
    ledger_intent = any(k in q for k in ("收走", "拿走", "移走", "还在吗", "还在不在", "账本", "3D记忆", "3d记忆"))
    if _ledger_enabled() or ledger_intent:
        lres = LEDGER.query_natural(q)
        if lres.get("matched"):
            return {
                "action": "ledger",
                "reply": lres["reply"],
                "query": q,
                "ledger": lres,
                "recheck_obj_id": lres.get("recheck_obj_id"),
            }
    if any(k in q for k in ("找", "在哪", "快照")):
        return {"action": "find", "reply": "好的，我去找一下。", "query": q}
    if any(k in q for k in ("巡检", "巡视", "检查")):
        return {"action": "patrol", "reply": "可以，去「巡检任务」页选房间生成计划。"}
    if any(k in q for k in ("收纳", "放哪", "规则", "习惯")):
        return {"action": "rules", "reply": "去「家庭收纳习惯」录入示例，我来归纳。"}
    if any(k in q for k in ("电量", "状态", "连接")):
        try:
            st = ctrl_json("/state")
            return {"action": "status", "reply": f"机器人：{'已连接' if st.get('connected') else '未连接'}，"
                                                 f"模式 {st.get('mode')}，电量 {st.get('battery')}%，急停 {'开' if st.get('estop') else '关'}。"}
        except Exception as e:
            return {"action": "status", "reply": f"控制服务不可用：{e!r}"}
    return {"action": "help", "reply": "我可以帮你：找东西、生成巡检计划、归纳收纳规则、查机器人状态。"}


# ---------------- 静态前端 ----------------
@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/files/{path:path}")
def result_files(request: Request, path: str):
    require(request)
    base = os.path.abspath(os.path.join(ROOT, "results"))
    p = os.path.abspath(os.path.join(ROOT, path))
    if not p.startswith(base):
        raise HTTPException(403)
    if not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/static/{path:path}")
def static_files(path: str):
    p = os.path.join(STATIC, path)
    if not os.path.abspath(p).startswith(os.path.abspath(STATIC)):
        raise HTTPException(403)
    return FileResponse(p)
