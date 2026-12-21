"""Policy B: exercise the real API and driver code without connecting hardware."""
import json
import time
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import app as web, auto_grasp, db, obstacle_avoid
from backend.autonomy import AutonomousControl
from services.control import server as control
from services.control.driver import RealEPDriver, ReplayDriver, estimate_progress
from services.illumination import AutonomyBlocked


def image(level):
    return np.full((120, 160, 3), level, dtype=np.uint8)


def jpeg(level):
    return cv2.imencode(".jpg", image(level))[1].tobytes()


@pytest.fixture
def replay(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(web, "ROOT", str(tmp_path))
    monkeypatch.setattr(web, "ANCHOR_FILE", str(tmp_path / "anchor.json"))
    web.LOGIN_LIMITER.reset()
    monkeypatch.setattr(web.RECOVERY, "point", None)
    driver = ReplayDriver()
    driver.connected = True
    driver._frames = [image(8)]
    monkeypatch.setattr(control, "_state", dict(control._state, driver=driver, estop=False))
    sent = []
    with TestClient(control.app) as service, TestClient(web.app) as client:
        def in_process(method, url, **kwargs):
            path = urlsplit(url).path
            assert path not in ("/connect", "/disconnect")
            if method == "POST":
                sent.append((path, kwargs.get("json")))
            return service.request(method, path, json=kwargs.get("json"))
        monkeypatch.setattr(web._CTRL_SESSION, "request", in_process)
        login = client.post("/api/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200
        yield client, service, driver, sent


@pytest.mark.parametrize("path,payload", [
    ("auto_grasp", {"query": "水瓶", "sync": True}),
    ("auto_grasp/release", {}),
    ("fetch", {"query": "水瓶"}),
    ("avoid_forward", {"distance_m": 0.3}),
])
def test_dark_stops_autonomy_without_actuation(replay, path, payload, monkeypatch):
    client, _, driver, sent = replay
    def unexpected(*args):
        pytest.fail("A dark image must not reach inference")
    monkeypatch.setattr(web, "_auto_grasp_detect", unexpected)
    monkeypatch.setattr(web, "_obstacle_scan_frame", unexpected)
    result = client.post("/api/tasks/" + path, json=payload).json()
    assert result["status"] == "aborted" and result["ok"] is False
    assert result["reason_code"] == "very_dark_stop"
    assert result["illumination"]["mean_luma"] == 8
    assert sent == [] and driver.last_cmd is None
    saved = client.get("/api/tasks/" + str(result["task_id"])).json()
    assert saved["status"] == "aborted"
    assert json.loads(saved["result"])["reason_code"] == "very_dark_stop"


def test_manual_takeover_and_explicit_estop(replay):
    client, _, driver, sent = replay
    task = client.post("/api/tasks/patrol", json={"room_id": 1}).json()
    result = client.post("/api/tasks/%s/run" % task["task_id"]).json()
    assert result["reason_code"] == "very_dark_stop" and not sent
    assert not client.get("/api/control/state").json()["estop"]
    for action, body in [("move", {"x": 0.1}), ("drive_hold", {"y": 0.1}),
                         ("stop_drive", {}), ("arm", {"x_mm": 10}), ("grab", {"action": "pause"})]:
        assert client.post("/api/control/" + action, json=body).status_code == 200
    assert client.post("/api/control/estop").json()["estop"]
    assert client.post("/api/control/move", json={"x": 0.1}).status_code == 423
    assert client.post("/api/control/arm", json={"x_mm": 10}).status_code == 423


@pytest.mark.parametrize("level,allowed", [(8, False), (19, False), (20, True), (45, True)])
def test_camera_frame_controls_patrol_not_sandbox(replay, level, allowed):
    client, _, driver, sent = replay
    driver._frames = [image(level)]
    probe = client.post("/api/eval-hub/test-illumination",
                        json={"synthetic_luma": 8 if allowed else 120}).json()
    assert probe["low_light_warning"] == allowed
    assert not sent
    task = client.post("/api/tasks/patrol", json={"room_id": 1}).json()
    result = client.post("/api/tasks/%s/run" % task["task_id"]).json()
    assert result["ok"] is allowed
    if allowed:
        assert len(sent) == 3 and all(body["autonomous"] for _, body in sent)
    else:
        assert not sent and result["reason_code"] == "very_dark_stop"


def test_worker_rechecks_even_if_web_saw_bright_frame(replay, monkeypatch):
    client, service, driver, sent = replay
    monkeypatch.setattr(web, "latest_frame", lambda: jpeg(120))
    task = client.post("/api/tasks/patrol", json={"room_id": 1}).json()
    result = client.post("/api/tasks/%s/run" % task["task_id"]).json()
    assert len(sent) == 1 and sent[0][1]["autonomous"]
    assert result["reason_code"] == "very_dark_stop" and driver.last_cmd is None
    for path in ("/arm", "/grab"):
        r = service.post(path, json={"autonomous": True})
        assert r.status_code == 409 and r.json()["detail"]["reason_code"] == "very_dark_stop"
    assert driver.last_cmd is None
    driver._frames = [image(120)]
    assert client.get("/api/tasks/%s" % task["task_id"]).json()["status"] == "aborted"
    assert driver.last_cmd is None  # brightness alone cannot resume the old task


@pytest.mark.parametrize("frame", [None, b"corrupt"])
def test_missing_or_invalid_frame_never_authorizes_autonomy(frame):
    guard = AutonomousControl(lambda *a: pytest.fail("motion dispatched"), lambda: frame)
    with pytest.raises(AutonomyBlocked) as exc:
        guard.command("/move", "POST", {"x": 0.1})
    assert exc.value.code == "frame_unavailable"


def test_route_stops_between_segments_and_skips_return(replay, monkeypatch):
    client, _, driver, sent = replay
    driver._frames = [image(120)]
    monkeypatch.setattr(web, "ROUTE_CHUNK_M", 0.25)
    fake_state = {"connected": True, "mode": "real", "battery": 90, "estop": False}
    original = web.ctrl_json
    def ctrl(path, *args, **kwargs):
        if path == "/state":
            return fake_state.copy()
        res = original(path, *args, **kwargs)
        if path == "/move":
            driver._frames = [image(8)]
        return res
    monkeypatch.setattr(web, "ctrl_json", ctrl)
    result = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 0.5}, {"action": "turn_left", "value": 90}],
        "confirm_real": True, "auto_return": True,
    }).json()
    assert result["reason_code"] == "very_dark_stop"
    assert result["status"] == "aborted" and result["pending_return_count"] == 1
    assert result["steps"][-1]["result"] == "skipped"
    assert len(sent) == 1 and sent[0][1]["x"] == 0.25
    assert client.post("/api/tasks/return_home", json={"confirm_real": True}).json()["status"] == "aborted"
    assert len(sent) == 1


def test_dark_after_detection_cancels_avoidance_before_move(tmp_path):
    frames = iter([jpeg(120), jpeg(8)])
    def ctrl(path, *args, **kwargs):
        assert path == "/state"
        return {"connected": True, "mode": "replay"}
    result = obstacle_avoid.execute_avoid_forward_leg(
        0.3, 0.2, None, ctrl, lambda: next(frames), lambda _: {"blocked": False},
        str(tmp_path), str(tmp_path))
    assert result["reason_code"] == "very_dark_stop"
    assert result["executed_motion"] == [] and result["remaining_m"] == 0.3


def test_dark_after_grip_does_not_release_or_retract(tmp_path):
    events = []
    def ctrl(path, method, body, **kwargs):
        if path == "/state":
            return {"mode": "replay", "connected": True}
        assert body["autonomous"]
        events.append((path, body.get("action")))
        return {"ok": True}
    def frame():
        return jpeg(8 if ("/grab", "close") in events else 120)
    def detect(*args):
        return [{"label": "water bottle", "box": [300, 185, 340, 305], "score": 0.9,
                 "dist_m": 0.27, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}], []
    ctl = auto_grasp.AutoGraspController(ctrl, frame, detect, str(tmp_path), str(tmp_path),
                                        sleep_fn=lambda _: None)
    result = ctl.run("水瓶", "water bottle", drop_after=True)
    assert result["reason_code"] == "very_dark_stop" and result["undo"] is None
    assert events[-1] == ("/grab", "close") and events.count(("/grab", "open")) == 1


@pytest.mark.parametrize("motion", [(0.3, 0, 0), (0, 0, 90)])
def test_loss_during_linear_movement_zeros_speed_and_keeps_driver(motion, monkeypatch):
    monkeypatch.setenv("EP_MOVE_MODE", "linear")
    driver = RealEPDriver()
    driver.connected = True
    driver._visibility_sample = (time.monotonic(), image(100))
    speeds = []
    def send(x, y, z):
        speeds.append((x, y, z))
        driver._visibility_sample = (time.monotonic(), image(8))
    driver.ep = SimpleNamespace(chassis=SimpleNamespace(drive_speed=send))
    with pytest.raises(AutonomyBlocked) as interrupted:
        driver.move(*motion, autonomous=True)
    assert interrupted.value.motion_interrupted
    assert len(speeds) == 2 and any(speeds[0]) and not any(speeds[-1])
    assert driver.connected and not driver._reconnecting
    driver._visibility_sample = (time.monotonic() - 5, image(120))
    with pytest.raises(AutonomyBlocked) as exc:
        driver.move(*motion, autonomous=True)
    assert exc.value.code == "frame_unavailable" and len(speeds) == 2

    assert not exc.value.motion_interrupted


@pytest.mark.parametrize("stop_supported", [True, False])
def test_sdk_move_interruption(monkeypatch, stop_supported):
    monkeypatch.setenv("EP_MOVE_MODE", "sdk")
    driver = RealEPDriver()
    driver.connected = True
    driver._visibility_sample = (time.monotonic(), image(100))
    stopped = threading.Event()

    def sdk_move(**kwargs):
        driver._visibility_sample = (time.monotonic(), image(8))
        return SimpleNamespace(wait_for_completed=lambda timeout: stopped.wait(1.0))

    def stop():
        if not stop_supported:
            raise AttributeError("stop")
        stopped.set()

    def zero(x, y, z):
        assert (x, y, z) == (0, 0, 0)
        stopped.set()

    driver.ep = SimpleNamespace(chassis=SimpleNamespace(move=sdk_move, stop=stop, drive_speed=zero))
    with pytest.raises(AutonomyBlocked) as exc:
        driver.move(0.3, 0, 0, autonomous=True)
    assert exc.value.motion_interrupted and stopped.is_set() and driver.connected


def test_find_does_not_store_dark_observations(replay, monkeypatch):
    client, _, driver, _ = replay
    monkeypatch.setenv("ENABLE_LEDGER_3D", "1")
    monkeypatch.setattr(web.ml, "detect", lambda *a, **kw: ([], []))
    writes = []
    monkeypatch.setattr(web, "_ledger_ingest_detections", lambda *a, **kw: writes.append(kw))
    for level, count in [(8, 0), (120, 1)]:
        driver._frames = [image(level)]
        result = client.post("/api/tasks/find", json={"query": "水瓶"}).json()
        assert result["illumination"]["mean_luma"] == level and len(writes) == count

def clear_path(*args):
    return {"blocked": False, "sectors": {"center_m": 2.0}}


def interrupted_plan(client):
    task_id = client.post("/api/tasks/patrol", json={"room_id": 1}).json()["task_id"]
    url = f"/api/tasks/{task_id}"
    assert client.post(url + "/run").json()["checkpoint"]["can_resume"]
    return url


def test_review_without_motion_and_single_explicit_resume(replay, monkeypatch):
    client, _, driver, sent = replay
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)
    url = interrupted_plan(client)
    assert client.post(url + "/recheck").status_code == 409
    driver._frames = [image(90)]
    assert client.post(url + "/resume", json={"confirm": True}).status_code == 409
    review = client.post(url + "/recheck").json()
    assert review["allowed"] and review["jpeg"] and review["illumination"]["mean_luma"] == 90
    assert client.post(url + "/resume", json={"ticket": review["ticket"]}).status_code == 409
    assert not sent
    confirm = {"confirm": True, "ticket": review["ticket"], "steps": [{"action": "backward", "value": 9}]}
    result = client.post(url + "/resume", json=confirm).json()
    assert result["status"] == "finished" and [body["x"] for _, body in sent] == [0.2] * 3
    assert client.post(url + "/resume", json=confirm).status_code == 409
    assert client.get("/api/recovery").json()["checkpoint"] is None


@pytest.mark.parametrize("event", ["dark", "blocked", "takeover", "estop", "expired", "dismiss", "moved", "reconnect"])
def test_changed_conditions_block_confirmation(replay, monkeypatch, event):
    client, _, driver, sent = replay
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)
    state = driver.state
    pose = [0, 0, 0]
    monkeypatch.setattr(driver, "state", lambda: dict(state(), odom_pose=list(pose)))
    url = interrupted_plan(client)
    driver._frames = [image(100)]
    review = client.post(url + "/recheck").json()
    confirm = {"ticket": review["ticket"], "confirm": True}
    if event == "dark":
        driver._frames = [image(8)]
    elif event == "blocked":
        monkeypatch.setattr(web, "_obstacle_scan_frame", lambda *a: {"blocked": True})
    elif event == "takeover":
        assert client.post("/api/control/move", json={"x": 0.1}).status_code == 200
    elif event == "estop":
        client.post("/api/control/estop")
    elif event == "expired":
        web.RECOVERY.point.expires = time.monotonic() - 1
    elif event == "dismiss":
        client.post(url + "/dismiss")
    elif event == "moved":
        pose[0] = 0.12
    elif event == "reconnect":
        driver.connection_generation = 1
    before = len(sent)
    assert client.post(url + "/resume", json=confirm).status_code in (409, 423)
    assert len(sent) == before


def test_review_needs_depth_and_newest_ticket(replay, monkeypatch):
    client, _, driver, sent = replay
    url = interrupted_plan(client)
    driver._frames = [image(100)]
    monkeypatch.setattr(web, "_obstacle_scan_frame", lambda *a: {"blocked": False})
    review = client.post(url + "/recheck").json()
    assert not review["allowed"] and "ticket" not in review
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)
    old = client.post(url + "/recheck").json()["ticket"]
    assert client.post(url + "/recheck").json()["ticket"] != old
    assert client.post(url + "/resume", json={"ticket": old, "confirm": True}).status_code == 409
    assert not sent


@pytest.mark.parametrize("end,command,done,left", [
    ((0.2, 0, 0), (0.5, 0, 0), 0.2, 0.3),
    ((0, -0.21, 0), (0, -0.5, 0), 0.21, 0.29),
    ((-0.1, 0, 0), (-0.5, 0, 0), 0.1, 0.4),
    ((0, 0, 30), (0, 0, -90), 30, 60),
])
def test_odom_progress(end, command, done, left):
    p = estimate_progress((0, 0, 0), end, *command)
    assert p["completed"] == done and p["remaining"] == left
    assert estimate_progress((0, 0, 170), (0, 0, -165), 0, 0, -90)["remaining"] == 65
    assert estimate_progress((0, 0, 90), (0, 0.1, 90), 0.5, 0, 0)["remaining"] == 0.4


@pytest.mark.parametrize("end", [None, (0.1, 0.09, 0), (-0.1, 0, 0), (0.51, 0, 0), (0.1, 0, 6), (0, 0, 0)])
def test_uncertain_odom_has_no_estimate(end):
    assert estimate_progress((0, 0, 0), end, 0.5, 0, 0) is None


def fake_real(driver, monkeypatch):
    original = driver.state
    monkeypatch.setattr(driver, "state", lambda: dict(original(), mode="real", frame_age_s=0.1,
                        battery=95, chassis_pos=[0, 0, 0], chassis_yaw=0, odom_pose=[0, 0, 0]))
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)


@pytest.mark.parametrize("partial", [False, True, None])
def test_route_resume_preserves_actual_distance_and_reverse(replay, monkeypatch, partial):
    client, _, driver, sent = replay
    fake_real(driver, monkeypatch)
    driver._frames = [image(120)]
    monkeypatch.setattr(web, "ROUTE_CHUNK_M", 0.25)
    moves = []
    def move(x, y, z, *args):
        if len(moves) == 1 and partial is not False:
            exc = AutonomyBlocked(motion_interrupted=True)
            if partial:
                exc.progress = estimate_progress((-0.1, 0, 0), (0, 0, 0), 0.25, 0, 0)
            moves.append(0.1)
            raise exc
        moves.append(x)
        if len(moves) == 1 and partial is False:
            driver._frames = [image(8)]
        return True
    monkeypatch.setattr(driver, "move", move)
    result = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 0.5}], "confirm_real": True, "auto_return": True,
    }).json()
    assert result["status"] == "aborted"
    driver._frames = [image(120)]
    url = "/api/tasks/" + str(result["task_id"])
    review = client.post(url + "/recheck").json()
    if partial is None:
        assert not review["allowed"] and "ticket" not in review
        assert client.post("/api/tasks/return_home", json={"confirm_real": True}).status_code == 409
        return
    assert review["allowed"]
    confirm = {"ticket": review["ticket"], "confirm": True}
    assert client.post(url + "/resume", json=confirm).status_code == 409
    confirm["confirm_real"] = True
    result = client.post(url + "/resume", json=confirm).json()
    assert result["status"] == "finished" and result["pending_return_count"] == 0
    assert moves == ([0.25, 0.1, 0.15, -0.15, -0.1, -0.25] if partial else [0.25, 0.25, -0.25, -0.25])


def bottle(dist=0.27):
    return {"label": "water bottle", "box": [65, 45, 95, 100], "score": 0.97,
            "dist_m": dist, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}


def setup_ledger(replay, monkeypatch):
    client, _, driver, _ = replay
    monkeypatch.setenv("ENABLE_LEDGER_3D", "1")
    state = driver.state
    monkeypatch.setattr(driver, "state", lambda: dict(state(), chassis_pos=[0, 0, 0], chassis_yaw=0))
    assert client.post("/api/patrol/anchor", json={}).status_code == 200
    monkeypatch.setattr(web, "_auto_grasp_detect", lambda *args: ([bottle()], []))


def observe(client, dist=0.27, **fields):
    result = client.post("/api/ledger/observe", json={
        "observations": [{"label_zh": "水瓶", "dist_m": dist, "bbox_center_u_norm": 0.5}], **fields})
    assert result.status_code == 200


def test_reacquire_same_ledger_target_without_polluting_memory(replay, monkeypatch):
    client, _, driver, sent = replay
    setup_ledger(replay, monkeypatch)
    observe(client)
    result = client.post("/api/tasks/auto_grasp", json={"query": "水瓶", "sync": True, "dry_run": True}).json()
    url = f"/api/tasks/{result['task_id']}"
    driver._frames = [image(120)]
    review = client.post(url + "/recheck").json()
    assert review["allowed"] and "LEDGER #" in review["message"] and not sent
    result = client.post(url + "/resume", json={"ticket": review["ticket"], "confirm": True}).json()
    assert result["status"] == "finished" and result["dry_run"] and not sent
    assert web.LEDGER.list_objects()[0]["obs_count"] == 1


@pytest.mark.parametrize("case", ["no_target", "two_visible", "two_records", "old", "no_anchor",
                                 "different_position", "disabled", "missing", "cleared"])
def test_no_resume_on_ambiguous_target(replay, monkeypatch, case):
    client, _, driver, sent = replay
    setup_ledger(replay, monkeypatch)
    if case != "missing":
        observe(client, ts=time.time() - 20000 if case == "old" else time.time())
    if case == "no_target":
        monkeypatch.setattr(web, "_auto_grasp_detect", lambda *args: ([], []))
    elif case == "two_visible":
        monkeypatch.setattr(web, "_auto_grasp_detect", lambda *args: ([bottle(), bottle()], []))
    elif case == "two_records":
        observe(client, dist=0.75)
        monkeypatch.setattr(web, "_auto_grasp_detect", lambda *args: ([bottle(0.5)], []))
    elif case == "no_anchor":
        monkeypatch.setattr(web, "_load_anchor", lambda: {})
    elif case == "different_position":
        monkeypatch.setattr(web, "_auto_grasp_detect", lambda *args: ([bottle(1.5)], []))
    elif case == "disabled":
        monkeypatch.setenv("ENABLE_LEDGER_3D", "0")
    elif case == "cleared":
        with db.conn() as conn:
            conn.execute("UPDATE object_ledger SET status='moved_or_cleared'")
    result = client.post("/api/tasks/auto_grasp", json={"query": "水瓶", "sync": True}).json()
    driver._frames = [image(120)]
    review = client.post("/api/tasks/%s/recheck" % result["task_id"]).json()
    assert not review["allowed"] and "ticket" not in review and not sent


def test_refuse_changed_ledger_object_after_review(replay, monkeypatch):
    client, _, driver, sent = replay
    setup_ledger(replay, monkeypatch)
    observe(client)
    result = client.post("/api/tasks/fetch", json={"query": "水瓶"}).json()
    url = f"/api/tasks/{result['task_id']}"
    driver._frames = [image(120)]
    review = client.post(url + "/recheck").json()
    assert review["allowed"]
    with db.conn() as conn:
        conn.execute("UPDATE object_ledger SET status='moved_or_cleared'")
    observe(client)
    confirm = {"ticket": review["ticket"], "confirm": True}
    rejected = client.post(url + "/resume", json=confirm)
    assert rejected.status_code == 409 and "LEDGER" in rejected.json()["detail"]
    assert not sent
    assert client.post(url + "/recheck").json()["allowed"]


@pytest.mark.parametrize("interrupt", ["arm", "close"])
def test_manipulation_requires_takeover_even_if_target_matches(replay, monkeypatch, interrupt):
    client, _, driver, sent = replay
    setup_ledger(replay, monkeypatch)
    observe(client)
    driver._frames = [image(120)]
    original = web.ctrl_json
    def issue(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if (interrupt == "arm" and path == "/arm") or (
                interrupt == "close" and path == "/grab" and args[1]["action"] == "close"):
            driver._frames = [image(8)]
        return result
    monkeypatch.setattr(web, "ctrl_json", issue)
    result = client.post("/api/tasks/auto_grasp", json={"query": "水瓶", "sync": True}).json()
    assert result["status"] == "aborted" and not result["checkpoint"]["can_resume"]
    count = len(sent)
    assert sent[-1][0] == ("/arm" if interrupt == "arm" else "/grab")
    driver._frames = [image(120)]
    url = f"/api/tasks/{result['task_id']}"
    review = client.post(url + "/recheck").json()
    assert not review["allowed"] and "ticket" not in review and "手动接管" in review["summary"]
    assert client.post(url + "/resume", json={"confirm": True}).status_code == 409
    assert count == len(sent)

@pytest.mark.parametrize("settled", [True, False])
def test_real_driver_post_stop_odometry(monkeypatch, settled):
    from services.control import driver as driver_module
    monkeypatch.setenv("EP_MOVE_MODE", "linear")
    d = RealEPDriver()
    d.connected = True
    d._visibility_sample = (time.monotonic(), image(120))
    d._chassis_pos, d._chassis_yaw = (0, 0, 0), 0
    d._pos_ts = d._att_ts = time.time()
    sent = []
    def speed(x, y, z):
        sent.append(x)
        d._visibility_sample = (time.monotonic(), image(8))
    d.ep = SimpleNamespace(chassis=SimpleNamespace(drive_speed=speed))
    def telemetry(delay):
        if delay in (0.12, 0.1):
            time.sleep(0.003)
            d._chassis_pos = (0.2 if delay == 0.12 or settled else 0.24, 0, 0)
            d._pos_ts = d._att_ts = time.time()
    monkeypatch.setattr(driver_module, "time", SimpleNamespace(
        time=time.time, monotonic=time.monotonic, sleep=telemetry, strftime=time.strftime))
    with pytest.raises(AutonomyBlocked) as exc:
        d.move(0.5, 0, 0, autonomous=True)
    assert sent[-1] == 0
    if settled:
        assert exc.value.progress["remaining"] == 0.3
    else:
        assert exc.value.progress is None


def test_square_resume_does_not_repeat_completed_leg(replay, monkeypatch):
    client, _, driver, sent = replay
    fake_real(driver, monkeypatch)
    driver._frames = [image(120)]
    original = driver.move
    def move(*args):
        result = original(*args)
        if len(sent) == 1:
            driver._frames = [image(8)]
        return result
    monkeypatch.setattr(driver, "move", move)
    result = client.post("/api/tasks/patrol_loop", json={"confirm_real": True}).json()
    assert result["status"] == "aborted" and len(sent) == 1
    driver._frames = [image(120)]
    url = f"/api/tasks/{result['task_id']}"
    review = client.post(url + "/recheck").json()
    assert review["allowed"] and "右转" in review["summary"]
    confirm = {"ticket": review["ticket"], "confirm": True, "confirm_real": True}
    assert client.post(url + "/resume", json=confirm).json()["status"] == "finished"
    assert len(sent) == 8 and sent[1][1]["z"] == -90


def test_interruption_in_return_only_resumes_remaining_return(replay, monkeypatch):
    client, _, driver, sent = replay
    fake_real(driver, monkeypatch)
    driver._frames = [image(120)]
    original = driver.move
    def move(*args):
        result = original(*args)
        if len(sent) == 3:
            driver._frames = [image(8)]
        return result
    monkeypatch.setattr(driver, "move", move)
    result = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 0.3}, {"action": "right", "value": 0.2}],
        "confirm_real": True, "auto_return": True,
    }).json()
    assert result["status"] == "aborted" and len(sent) == 3
    driver._frames = [image(120)]
    url = f"/api/tasks/{result['task_id']}"
    review = client.post(url + "/recheck").json()
    confirm = {"ticket": review["ticket"], "confirm": True, "confirm_real": True}
    assert client.post(url + "/resume", json=confirm).json()["status"] == "finished"
    assert len(sent) == 4 and sent[-1][1]["x"] == -0.3


def test_avoidance_allows_reassessment_and_new_plan(replay, monkeypatch):
    client, _, driver, sent = replay
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)
    result = client.post("/api/tasks/avoid_forward", json={"distance_m": 0.3}).json()
    url = f"/api/tasks/{result['task_id']}"
    driver._frames = [image(120)]
    review = client.post(url + "/recheck").json()
    assert review["allowed"] and not sent
    confirm = {"ticket": review["ticket"], "confirm": True}
    assert client.post(url + "/resume", json=confirm).json()["status"] == "finished"
    assert sum(body.get("x", 0) for path, body in sent if path == "/move") == pytest.approx(0.3)

def test_low_light_review_is_bound_to_operator_and_anchor(replay, monkeypatch):
    client, _, driver, sent = replay
    monkeypatch.setattr(web, "_obstacle_scan_frame", clear_path)
    url = interrupted_plan(client)
    driver._frames = [image(100)]
    ticket = client.post(url + "/recheck").json()["ticket"]
    payload = {"ticket": ticket, "confirm": True}
    assert client.post("/api/login", json={"username": "caregiver1", "password": "care123"}).status_code == 200
    assert client.post(url + "/resume", json=payload).status_code == 409
    assert client.post("/api/patrol/anchor", json={}).status_code == 200
    assert client.get("/api/recovery").json()["checkpoint"] is None
    assert not sent
