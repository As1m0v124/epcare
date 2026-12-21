"""EPCare 核心模块 pytest 单元测试（>=10 项，隔离临时目录，不污染正式库/标定锁）。

覆盖范围：
  1. Z3 动作前安全契约（基线 SAT、10/10 变异体击杀、HTTP 接口鉴权与校验）
  2. 数据中台 DataHub 接口（overview、图片防穿越、measurement 校验/dry-run/落盘、recalibrate-commit 金丝雀门禁）
  3. 检测评测 eval_det_gt --by-class 与 det_run 多类别同句竞争 + 跨类 NMS
  4. 控制服务动态超时、路线分块、Replay 模式急停拦截、RealEPDriver 超时停车与 SDK 心跳保活
  5. 标定测距边界安全下界
"""
import csv
import json
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import app as backend_app
from backend import db as backend_db
from backend import ranging_calib as rcal
from backend.z3_ep_safety_verifier import HAVE_Z3, verify as z3_verify
from scripts import det_run, eval_det_gt
from scripts.verify_epcare_z3_mutants import BASE as Z3_BASE, MUTANTS as Z3_MUTANTS
from services.control import driver as ctrl_driver
from services.control import server as ctrl_server


# -------------------- Fixtures --------------------

@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """隔离 DB、标定锁与 data/ep_ranging 目录，确保测试零副作用。"""
    db_file = tmp_path / "epcare_test.db"
    monkeypatch.setattr(backend_db, "DB_PATH", str(db_file))
    backend_db.init()

    # 复制标定锁与造一份轻量测试标定目录（1 张测试图 + 6 条合法标定点）
    ranging_dir = tmp_path / "data" / "ep_ranging"
    img_dir = ranging_dir / "images"
    img_dir.mkdir(parents=True)
    # 写入最小有效 JPEG 字节作为测试标定图
    (img_dir / "sample_01.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")

    # 满足 Z = 90.0 / (v - (-12)) 的干净点（AbsRel 极小）
    csv_path = ranging_dir / "measurements.csv"
    fields = ["file", "object", "distance_m", "distance_tiles", "surface", "light",
              "u_px", "v_px", "note", "ts"]
    sample_pts = [
        ("sample_01.jpg", "水瓶", 0.6, 1.0, "瓷砖", "白天", 320, 138.0),
        ("sample_01.jpg", "水瓶", 0.9, 1.5, "瓷砖", "白天", 320, 88.0),
        ("sample_01.jpg", "水瓶", 1.2, 2.0, "木地板", "白天", 320, 63.0),
        ("sample_01.jpg", "盒子", 1.5, 2.5, "木地板", "夜晚", 320, 48.0),
        ("sample_01.jpg", "收纳包", 1.8, 3.0, "地垫", "白天", 320, 38.0),
        ("sample_01.jpg", "收纳包", 2.0, 3.33, "地垫", "夜晚", 320, 33.0),
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for fn, obj, dm, dt, surf, light, u, v in sample_pts:
            w.writerow({"file": fn, "object": obj, "distance_m": dm, "distance_tiles": dt,
                        "surface": surf, "light": light, "u_px": u, "v_px": v,
                        "note": "pytest", "ts": "2026-12-05T11:00:00"})

    lock_path = ranging_dir / "calibration_lock.json"
    init_lock = {
        "version": "test-1",
        "method_b": {"a": 90.1205, "y_h": -12.0, "absrel": 0.0304},
        "method_c": {"a": 0.84908, "b": 0.032706, "absrel": 0.0321},
        "alpha_fuse": 1.0,
        "dataset": {"files": 1, "points": 6, "sha256": "test"},
    }
    lock_path.write_text(json.dumps(init_lock, ensure_ascii=False, indent=2), encoding="utf-8")

    monkeypatch.setattr(backend_app, "ROOT", str(tmp_path))
    monkeypatch.setattr(rcal, "LOCK_PATH", str(lock_path))
    return {"tmp": tmp_path, "csv": csv_path, "lock": lock_path, "img_dir": img_dir}


def _login(client: TestClient, username: str, password: str):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


# -------------------- 1. Z3 安全契约测试 --------------------

def test_z3_baseline_sat():
    res = z3_verify(Z3_BASE, action="move")
    assert res["status"] == "SAT"
    assert res["ok"] is True
    assert res["unsat_core"] == []
    if HAVE_Z3:
        assert res["backend"] == "z3"


def test_z3_all_10_mutants_killed():
    for name, action, patch, expected_contract in Z3_MUTANTS:
        res = z3_verify({**Z3_BASE, **patch}, action=action)
        assert res["status"] == "UNSAT", f"{name} 应被拒绝"
        assert expected_contract in res["unsat_core"], f"{name} 未命中 {expected_contract}: {res}"


def test_api_eval_hub_verify_z3_motion_sat_and_unsat(isolated_env):
    client = TestClient(backend_app.app)
    # 未登录应拒绝
    r0 = client.post("/api/eval-hub/verify-z3-motion", json=Z3_BASE)
    assert r0.status_code == 401

    _login(client, "admin", "admin123")
    r_sat = client.post("/api/eval-hub/verify-z3-motion", json={**Z3_BASE, "action": "move"})
    assert r_sat.status_code == 200
    assert r_sat.json()["status"] == "SAT"

    r_unsat = client.post(
        "/api/eval-hub/verify-z3-motion",
        json={**Z3_BASE, "action": "grab", "d_pred": 0.58},
    )
    assert r_unsat.status_code == 200
    body = r_unsat.json()
    assert body["status"] == "UNSAT"
    assert "C3_ARM_GRASP_REACH_ENVELOPE" in body["unsat_core"]


def test_eval_hub_arena_and_frame_serving(tmp_path, monkeypatch):
    db_file = tmp_path / "epcare_arena.db"
    monkeypatch.setattr(backend_db, "DB_PATH", str(db_file))
    backend_db.init()
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r = client.get("/api/eval-hub/arena")
    assert r.status_code == 200
    data = r.json()
    assert data["n_frames"] == 30
    assert data["n_gt"] == 87
    by_id = {m["id"]: m for m in data["models"]}
    assert {"gdino", "gdino_joint", "la"} <= set(by_id.keys())
    assert by_id["gdino_joint"]["by_class"]["mAP"] > 0.50
    assert by_id["gdino"]["cross_class"]["wrong"] == 18

    # 帧图服务 + 路径穿越拦截
    r_ok = client.get("/api/eval-hub/frame/gt_02_1.jpg")
    assert r_ok.status_code == 200 and r_ok.content.startswith(b"\xff\xd8")
    assert client.get("/api/eval-hub/frame/..%2F..%2Fetc%2Fpasswd").status_code == 404


# -------------------- 2. DataHub 接口与金丝雀门禁测试 --------------------

def test_datahub_overview_and_image_serving(isolated_env):
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r = client.get("/api/data-hub/ranging-overview")
    assert r.status_code == 200
    data = r.json()
    assert data["n_points"] == 6
    assert "瓷砖/白天" in data["quota"]
    assert "木地板/白天" in data["quota"]
    assert "sample_01.jpg" in data["images"]
    assert data["mean_err_b_pct"] is not None and data["mean_err_b_pct"] < 1.0

    # 正常读图与不存在/路径穿越防护
    r_img = client.get("/api/data-hub/image/sample_01.jpg")
    assert r_img.status_code == 200
    assert r_img.content.startswith(b"\xff\xd8")
    assert client.get("/api/data-hub/image/not_exists.jpg").status_code == 404
    assert client.get("/api/data-hub/image/..%2F..%2Fetc%2Fpasswd").status_code == 404


def test_datahub_measurement_validation_and_dry_run(isolated_env):
    client = TestClient(backend_app.app)
    # family 角色无权标注
    _login(client, "family1", "family123")
    r_forbid = client.post("/api/data-hub/measurement", json={
        "file": "sample_01.jpg", "object": "水瓶", "distance_m": 1.0, "u_px": 300, "v_px": 78
    })
    assert r_forbid.status_code == 403

    _login(client, "admin", "admin123")
    # 负数距离 -> 400
    r_bad = client.post("/api/data-hub/measurement", json={
        "file": "sample_01.jpg", "object": "水瓶", "distance_m": -0.5, "u_px": 300, "v_px": 78
    })
    assert r_bad.status_code == 400
    # 图片不存在 -> 404
    r_missing = client.post("/api/data-hub/measurement", json={
        "file": "missing.jpg", "object": "水瓶", "distance_m": 1.0, "u_px": 300, "v_px": 78
    })
    assert r_missing.status_code == 404
    # dry_run 不写 CSV
    before_lines = len(isolated_env["csv"].read_text(encoding="utf-8").splitlines())
    r_dry = client.post("/api/data-hub/measurement", json={
        "file": "sample_01.jpg", "object": "收纳包", "distance_m": 1.0,
        "u_px": 310, "v_px": 78, "surface": "地垫", "light": "白天", "dry_run": True
    })
    assert r_dry.status_code == 200
    assert r_dry.json()["dry_run"] is True
    assert len(isolated_env["csv"].read_text(encoding="utf-8").splitlines()) == before_lines


def test_datahub_measurement_persist_and_audit(isolated_env):
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r = client.post("/api/data-hub/measurement", json={
        "file": "sample_01.jpg", "object": "药盒", "distance_m": 1.0,
        "u_px": 305, "v_px": 78, "surface": "木地板", "light": "夜晚"
    })
    assert r.status_code == 200
    assert r.json()["ok"] is True

    ov = client.get("/api/data-hub/ranging-overview").json()
    assert ov["n_points"] == 7
    assert ov["quota"]["木地板/夜晚"] == 2


def test_datahub_recalibrate_commit_canary_reject_and_pass(isolated_env):
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    # 1) 干净数据拟合后 AbsRel 极低 (<0.0304)，金丝雀放行并写入 lock
    r_ok = client.post("/api/data-hub/recalibrate-commit", json={})
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["canary_passed"] is True
    assert body["fit"]["absrel"] < 0.01

    # 2) 注入严重噪声点让新 AbsRel 退化，金丝雀必须以 409 拦截
    r_noise = client.post("/api/data-hub/measurement", json={
        "file": "sample_01.jpg", "object": "噪声", "distance_m": 5.0,
        "u_px": 300, "v_px": 138.0, "surface": "瓷砖", "light": "白天"
    })
    assert r_noise.status_code == 200
    r_reject = client.post("/api/data-hub/recalibrate-commit", json={})
    assert r_reject.status_code == 409
    assert "金丝雀不通过" in r_reject.json()["detail"]

    # 3) 显式 force=True 允许强制提交
    r_force = client.post("/api/data-hub/recalibrate-commit", json={"force": True})
    assert r_force.status_code == 200
    assert r_force.json()["canary_passed"] is False


def test_datahub_upload_and_abc_comparison(isolated_env):
    client = TestClient(backend_app.app)
    # 非管理员拒绝上传
    _login(client, "family1", "family123")
    r_deny = client.post(
        "/api/data-hub/upload",
        files={"image": ("wood_01.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert r_deny.status_code == 403

    _login(client, "admin", "admin123")
    # 非图片扩展名拒绝
    r_bad = client.post(
        "/api/data-hub/upload",
        files={"image": ("bad.txt", b"hello", "text/plain")},
    )
    assert r_bad.status_code == 400

    # 合法图片上传成功并出现在 overview.images 与 methods_summary 中
    r_up = client.post(
        "/api/data-hub/upload",
        files={"image": ("wood_day_01.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\xff\xd9", "image/jpeg")},
    )
    assert r_up.status_code == 200
    fname = r_up.json()["file"]
    assert fname.endswith(".jpg")

    # 追加一条 v_px > 180 的近距点，验证方法 A/B/C 汇总字段完整
    r_add = client.post("/api/data-hub/measurement", json={
        "file": fname, "object": "水瓶", "distance_m": 0.45,
        "u_px": 320, "v_px": 240, "surface": "木地板", "light": "白天",
    })
    assert r_add.status_code == 200
    ov = client.get("/api/data-hub/ranging-overview").json()
    assert fname in ov["images"]
    assert ov["target_points"] == 30
    ms = ov["methods_summary"]
    assert ms["method_a"]["valid"] >= 1 and ms["method_a"]["mean_err_pct"] is not None
    assert ms["method_b"]["valid"] == 7 and ms["method_b"]["mean_err_pct"] is not None
    assert ms["method_c"]["lock_absrel_pct"] is not None


# -------------------- 3. eval_det_gt --by-class 与 det_run NMS 测试 --------------------

def test_eval_det_gt_by_class_catches_cross_class_confusion():
    # 纸箱预测框精准叠在水瓶 GT 上：类别无关 AP=1.0，但类别感知 mAP 必须=0.0
    gts_by_class = {"水瓶": {"a.jpg": [[10, 10, 50, 50]]}, "纸箱": {"a.jpg": []}}
    gts_labeled = {"a.jpg": [([10, 10, 50, 50], "水瓶")]}
    dets_labeled = [(0.9, "a.jpg", [10, 10, 50, 50], eval_det_gt.normalize_label("cardboard box", ["水瓶", "纸箱"]))]

    ap_ag, tp_ag, fp_ag = eval_det_gt.ap_at_iou(
        [(0.9, "a.jpg", [10, 10, 50, 50])], {"a.jpg": [[10, 10, 50, 50]]}, 0.5
    )
    assert ap_ag == 1.0 and tp_ag == 1 and fp_ag == 0

    bc = eval_det_gt.eval_by_class(dets_labeled, gts_by_class, ["水瓶", "纸箱"], 0.5, 0.3)
    assert bc["mAP"] == 0.0
    assert bc["per_class"]["水瓶"]["ap"] == 0.0

    same, cross = eval_det_gt.diagnose_cross_class(dets_labeled, gts_labeled, 0.5, 0.3)
    assert same == 0
    assert cross[("纸箱", "水瓶")] == 1


def test_eval_det_gt_reproduces_gt30_baseline_and_joint_gain():
    gt_path = os.path.join(ROOT, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl")
    old_det = os.path.join(ROOT, "results", "det_gdino_gt30.jsonl")
    new_det = os.path.join(ROOT, "results", "det_gdino_joint_gt30.jsonl")
    gt_rows = eval_det_gt.load_jsonl(gt_path)

    gts_by_class = {}
    ignores = {}
    for r in gt_rows:
        ign = []
        for b in r["boxes"]:
            if b["label"] == "其他":
                ign.append(b["xyxy"])
            else:
                gts_by_class.setdefault(b["label"], {}).setdefault(r["file"], []).append(b["xyxy"])
        ignores[r["file"]] = ign
    classes = ["水瓶", "收纳包", "纸箱"]

    def _eval(path):
        rows = eval_det_gt.load_jsonl(path)
        dets = [
            (it["score"], r["file"], it["box"], eval_det_gt.normalize_label(it["label"], classes))
            for r in rows for it in r.get("items", [])
        ]
        return eval_det_gt.eval_by_class(dets, gts_by_class, classes, 0.5, 0.3, ignores)

    old_bc = _eval(old_det)
    new_bc = _eval(new_det)
    assert old_bc["mAP"] < 0.25
    assert old_bc["per_class"]["收纳包"]["best"]["tp"] == 0
    assert new_bc["mAP"] > 0.50
    assert new_bc["per_class"]["水瓶"]["ap"] == 1.0
    assert new_bc["per_class"]["收纳包"]["best"]["tp"] >= 20


def test_det_run_joint_prompt_and_cross_class_nms():
    prompt, p2c = det_run.build_joint_prompt(["水瓶", "收纳包", "纸箱"])
    assert "water bottle" in prompt and "pouch" in prompt and "cardboard box" in prompt
    assert det_run.resolve_joint_label("zipper case cardboard box", p2c) == "cardboard box"
    assert det_run.resolve_joint_label("zipper case", p2c) == "storage bag"
    assert det_run.resolve_joint_label("beverage carton", p2c) == "water bottle"

    # 跨类 NMS：同一位置高分 water bottle 抑制低分 cardboard box，远离的框保留
    kept = det_run.cross_class_nms([
        {"label": "cardboard box", "score": 0.45, "box": [10, 10, 50, 50]},
        {"label": "water bottle", "score": 0.85, "box": [12, 10, 51, 50]},
        {"label": "storage bag", "score": 0.35, "box": [200, 200, 240, 230]},
    ], iou_thr=0.5)
    assert len(kept) == 2
    assert kept[0]["label"] == "water bottle"
    assert kept[1]["label"] == "storage bag"


def test_online_query_to_prompt_and_ml_nms():
    from backend import ml as backend_ml

    prompt = backend_app._query_to_prompt("水瓶、收纳包，纸箱")
    for phrase in ("water bottle", "beverage carton", "pouch", "zipper case", "backpack", "cardboard box"):
        assert phrase in prompt
    assert prompt.endswith(" .")

    kept = backend_ml.cross_class_nms([
        {"label": "cardboard box", "score": 0.41, "box": [10, 10, 60, 60]},
        {"label": "water bottle", "score": 0.88, "box": [11, 11, 59, 60]},
        {"label": "pouch", "score": 0.32, "box": [180, 150, 210, 175]},
    ], iou_thr=0.5)
    assert len(kept) == 2
    assert kept[0]["label"] == "water bottle"
    assert kept[1]["label"] == "pouch"


# -------------------- 4. 控制服务超时、路线分块与 SDK 保活测试 --------------------

def test_calc_move_timeout_scales_with_distance_and_speed():
    assert ctrl_driver.calc_move_timeout(0.3, 0, 0, speed=0.5) == 10.0
    slow_long = ctrl_driver.calc_move_timeout(0.8, 0, 0, speed=0.15)
    assert 16.0 <= slow_long <= 20.0
    slow_turn = ctrl_driver.calc_move_timeout(0, 0, 90, z_speed=10.0)
    assert slow_turn == 24.0
    # 上限封顶 30s
    assert ctrl_driver.calc_move_timeout(1.0, 0, 180, speed=0.1, z_speed=10.0) == 30.0


def test_route_chunking_and_http_timeout():
    chunks = backend_app._split_chunks(1.0, 0.5)
    assert chunks == [0.5, 0.5]
    mv = {"x": 0.5, "y": 0, "z": 0, "speed": 0.25}
    drv_t = ctrl_driver.calc_move_timeout(mv["x"], mv["y"], mv["z"], mv["speed"])
    http_t = backend_app._move_http_timeout(mv)
    assert http_t > drv_t + 4.0


def test_control_service_replay_move_and_estop_guard():
    ctrl_server.start_worker()
    ctrl_server._state["estop"] = False
    client = TestClient(ctrl_server.app)

    assert client.post("/connect", json={"mode": "replay"}).status_code == 200
    r_mv = client.post("/move", json={"x": 0.5, "y": 0, "z": 0, "speed": 0.35})
    assert r_mv.status_code == 200
    assert r_mv.json()["timeout_s"] >= 10.0

    # 超出单次限幅 -> 400
    assert client.post("/move", json={"x": 1.5, "y": 0, "z": 0}).status_code == 400

    # 急停拦截 -> 423；解除后恢复 200
    assert client.post("/estop").status_code == 200
    assert client.post("/move", json={"x": 0.3, "y": 0, "z": 0}).status_code == 423
    assert client.post("/arm_hold", json={"dx_mm": 14, "dy_mm": 0}).status_code == 423
    assert client.post("/clear-estop").status_code == 200
    assert client.post("/move", json={"x": 0.3, "y": 0, "z": 0}).status_code == 200
    assert client.post("/arm_hold", json={"dx_mm": 14, "dy_mm": 0}).status_code == 200
    assert client.post("/arm_hold", json={"dx_mm": 80, "dy_mm": 0}).status_code == 400
    assert client.post("/stop_arm").status_code == 200
    for act in ("open", "close", "pause"):
        assert client.post("/grab", json={"action": act}).status_code == 200
    assert client.post("/disconnect").status_code == 200


def test_real_driver_move_timeout_triggers_stop_and_unhealthy(monkeypatch):
    monkeypatch.setenv("EP_MOVE_MODE", "sdk")
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    stopped = []
    unhealthy_reasons = []

    class _FakeAction:
        is_completed = False

        def wait_for_completed(self, timeout=None):
            return False

    class _FakeChassis:
        def move(self, **kw):
            return _FakeAction()

        def stop(self):
            stopped.append(True)

    drv.ep = SimpleNamespace(chassis=_FakeChassis(), close=lambda: None)
    drv._mark_unhealthy = lambda reason: unhealthy_reasons.append(reason)

    with pytest.raises(TimeoutError):
        drv.move(0.5, 0.0, 0.0, wait=True, speed=0.5, timeout=2.0)

    assert stopped == [True]
    assert len(unhealthy_reasons) == 1 and "move" in unhealthy_reasons[0]


def test_real_driver_linear_move_uses_drive_speed_and_odom(monkeypatch):
    """默认线性移动模式走 drive_speed + 里程计/航向角闭环，并保持旋转符号正确。"""
    monkeypatch.setenv("EP_MOVE_MODE", "linear")
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    drv._chassis_pos = (0.0, 0.0, 0.0)
    drv._chassis_yaw = 0.0
    drv._pos_ts = time.time()
    drv._att_ts = time.time()
    cmds = []

    class _FakeChassis:
        def drive_speed(self, x=0.0, y=0.0, z=0.0):
            cmds.append((round(x, 3), round(y, 3), round(z, 2)))
            now = time.time()
            # 模拟每次 50ms 周期推进距离与航向角
            px, py, pz = drv._chassis_pos
            drv._chassis_pos = (px + x * 0.15, py + y * 0.15, pz)
            drv._pos_ts = now
            drv._chassis_yaw = drv._chassis_yaw + z * 0.15
            drv._att_ts = now

    drv.ep = SimpleNamespace(chassis=_FakeChassis())

    # 1) 直线前进 0.5m（speed=0.35 m/s，不强制拉到 0.5）
    assert drv.move(0.5, 0.0, 0.0, speed=0.35, timeout=5.0) is True
    assert any(0.30 <= c[0] <= 0.36 for c in cmds)
    assert cmds[-1] == (0.0, 0.0, 0.0)

    # 2) 右转 90°（z=-90 -> drive_speed 应发 +z 顺时针）
    cmds.clear()
    assert drv.move(0.0, 0.0, -90.0, z_speed=60.0, timeout=5.0) is True
    assert any(c[2] > 0 for c in cmds)
    assert cmds[-1] == (0.0, 0.0, 0.0)

    # 3) 左转 90°（z=+90 -> drive_speed 应发 -z 逆时针）
    cmds.clear()
    assert drv.move(0.0, 0.0, 90.0, z_speed=60.0, timeout=5.0) is True
    assert any(c[2] < 0 for c in cmds)
    assert cmds[-1] == (0.0, 0.0, 0.0)

    # 4) 验证 yaw_scale 补偿系数 + 有符号积分（不受反向抖动误累加导致欠转）
    drv._chassis_yaw = 0.0
    drv._yaw_scale = 1.08
    step_i = [0]

    def _noisy_drive_speed(x=0.0, y=0.0, z=0.0):
        step_i[0] += 1
        now = time.time()
        # 每第 3 拍注入 -0.4° 反向抖动，旧版 abs() 会误累加导致严重欠转
        jitter = -0.4 if (z > 0 and step_i[0] % 3 == 0) else 0.0
        drv._chassis_yaw = drv._chassis_yaw + z * 0.05 + jitter
        drv._att_ts = now

    drv.ep.chassis.drive_speed = _noisy_drive_speed
    assert drv.move(0.0, 0.0, -90.0, z_speed=60.0, timeout=5.0) is True
    # 目标 90 * 1.08 = 97.2°，有符号闭环应精准停在 96.5°~98.5° 之间
    assert 96.2 <= drv._chassis_yaw <= 99.0


def test_real_driver_keepalive_detects_stale_disconnect():
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    drv._running = True
    drv._keepalive_interval = 0.02
    drv._keepalive_stale = 0.01
    drv._last_telemetry_ts = time.time() - 10.0
    drv._last_cmd_ts = time.time() - 10.0

    reasons = []

    def _fail_version():
        raise RuntimeError("socket dead")

    def _mark(reason):
        reasons.append(reason)
        drv._running = False
        drv.connected = False

    drv.ep = SimpleNamespace(get_version=_fail_version)
    drv._mark_unhealthy = _mark

    t = threading.Thread(target=drv._keepalive_loop, daemon=True)
    t.start()
    t.join(timeout=1.0)

    assert drv._keepalive_failures >= 2
    assert len(reasons) == 1 and "心跳保活" in reasons[0]


def test_real_driver_keepalive_handles_none_version_timeout():
    """真机实测：RoboMaster SDK 超时时 get_version() 返回 None 而不抛异常，保活必须将其判为失败。"""
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    drv._running = True
    drv._keepalive_interval = 0.02
    drv._keepalive_stale = 0.01
    drv._last_telemetry_ts = time.time() - 10.0
    drv._last_cmd_ts = time.time() - 10.0

    reasons = []

    def _mark(reason):
        reasons.append(reason)
        drv._running = False
        drv.connected = False

    drv.ep = SimpleNamespace(get_version=lambda: None)
    drv._mark_unhealthy = _mark

    t = threading.Thread(target=drv._keepalive_loop, daemon=True)
    t.start()
    t.join(timeout=1.0)

    assert drv._keepalive_failures >= 2
    assert len(reasons) == 1 and "心跳保活" in reasons[0]


def test_real_driver_drive_seq_prevents_stale_stop_and_arm_lock_isolation():
    """回归验证：1) 旧 seq 的 stop_drive 绝不能取消新按键；2) 机械臂持锁不阻塞底盘 drive_hold。"""
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    drv._running = False  # 不启后台线程，直接测状态机与锁隔离
    sent = []
    drv.ep = SimpleNamespace(
        chassis=SimpleNamespace(drive_speed=lambda x=0, y=0, z=0: sent.append((x, y, z)))
    )

    # 1) 模拟乱序：新按键 seq=10 先到，旧松手 seq=9 后到 -> 必须忽略 seq=9
    assert drv.drive_hold(0.3, 0.0, 0.0, seq=10) is True
    assert drv.stop_drive(seq=9) is False
    assert drv._drive_active is True
    assert drv._drive == (0.3, 0.0, 0.0)

    # 2) 机械臂独立锁被占用时，底盘 stop_drive 仍应毫秒级完成
    with drv._arm_lock:
        t0 = time.perf_counter()
        assert drv.stop_drive(seq=11) is True
        dt_ms = (time.perf_counter() - t0) * 1000
    assert dt_ms < 50.0
    assert drv._drive_active is False
    assert sent[-1] == (0.0, 0.0, 0.0)

    # 3) 模拟网页刷新（旧标签页 seq=363，刷新后新页面发 seq=1 且超过 2s 窗口）-> 自动重置，绝不锁死
    assert drv.stop_drive(seq=363) is True
    assert drv.drive_hold(0.35, 0.0, 0.0, seq=1) is False  # 窗口内仍拦截乱序旧包
    drv._drive_seq_ts -= 2.5  # 超过 2s 防乱序窗口
    assert drv.drive_hold(0.35, 0.0, 0.0, seq=1) is True
    assert drv._drive_active is True
    assert drv._drive_seq == 1
    # epoch 毫秒级 seq（前端刷新后新时间戳）即使在 0s 内也严格递增并立刻生效
    epoch_seq = int(time.time() * 1000) * 100
    assert drv.drive_hold(0.5, 0.0, 0.0, seq=epoch_seq) is True
    assert drv.stop_drive(seq=epoch_seq + 1) is True
    assert drv._drive_active is False


def test_real_driver_jpeg_cache_and_instant_gripper():
    """验证 JPEG 按帧缓存避免重复编码，以及机械爪直发无阻塞（<50ms，支持 open/close/pause）。"""
    import numpy as np

    drv = ctrl_driver.RealEPDriver()
    drv._frame = np.zeros((180, 320, 3), dtype=np.uint8)
    drv._frame_seq = 1
    b1 = drv.frame_jpeg()
    b2 = drv.frame_jpeg()
    assert b1 is not None and b1 is b2  # 同一帧直接命中缓存对象
    drv._frame_seq = 2
    b3 = drv.frame_jpeg()
    assert b3 is not None and b3 is not b1  # 新帧才重新编码

    calls = []
    drv.ep = SimpleNamespace(
        gripper=SimpleNamespace(
            open=lambda power=80: calls.append(("open", power)),
            close=lambda power=80: calls.append(("close", power)),
            pause=lambda: calls.append(("pause", 0)),
        )
    )
    t0 = time.perf_counter()
    assert drv.grab("open", power=85) is True
    assert drv.grab("pause") is True
    assert drv.grab("close", power=85) is True
    assert (time.perf_counter() - t0) * 1000 < 50.0
    assert calls == [("open", 85), ("pause", 0), ("close", 85)]
    # 验证 SDK 返回 False 时 grab 透传 False（便于排查固件拒绝）
    drv.ep.gripper.close = lambda power=80: False
    assert drv.grab("close", power=80) is False
    assert "gripper_status" in drv.state()


# -------------------- 5. 标定测距模块安全边界测试 --------------------

def test_ranging_calib_horizon_guard_and_safe_distance():
    lock = {"method_b": {"a": 90.1205, "y_h": -12.0}, "method_c": {"a": 0.84908, "b": 0.032706}, "alpha_fuse": 1.0}
    # 贴近地平线应返回 None，避免除零或无穷大
    assert rcal.row_to_distance(-12.0, lock) is None
    assert rcal.row_to_distance(-11.5, lock) is None
    # 正常底部接触点返回合理距离
    z = rcal.row_to_distance(138.0, lock)
    assert z is not None and abs(z - 0.6) < 0.02
    # 安全下界扣除 k*sigma(surface)，且不低于 0
    assert rcal.safe_distance(0.6, surface="tile", k=2.0) == pytest.approx(0.6 - 0.07)
    assert rcal.safe_distance(0.05, surface="carpet", k=2.0) == 0.0


# -------------------- 6. TidyBot 收纳纠偏进化与一键回滚测试 --------------------

def test_tidybot_correction_seen3x_canary_evolution_and_rollback(isolated_env):
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    # 1) 初始归纳 v1
    r1 = client.post("/api/rules", json={
        "household": "测试家庭",
        "examples": ["降压药:床头柜", "拖鞋:门口", "老花镜:茶几"],
    })
    assert r1.status_code == 200
    assert r1.json()["version"] == 1

    # 2) 连续 3 次纠偏：老花镜应放床头柜 -> Seen 3x 自动升级硬规则
    for i in range(1, 4):
        rc = client.post("/api/rules/correct", json={
            "household": "测试家庭", "item": "老花镜",
            "predicted_place": "茶几", "correct_place": "床头柜",
        })
        assert rc.status_code == 200
        assert rc.json()["seen_count"] == i
        assert rc.json()["hard_rule_ready"] is (i >= 3)

    # 3) 影子金丝雀进化 -> 准确率从 2/3 升至 3/3 (1.0)，切为 v2
    re = client.post("/api/rules/evolve", json={"household": "测试家庭"})
    assert re.status_code == 200
    ev = re.json()
    assert ev["version"] == 2
    assert ev["canary_passed"] is True
    assert ev["new_acc"] == 1.0 and ev["old_acc"] < 1.0
    assert ev["mapping"]["老花镜"] == "床头柜"

    # 4) 查询演化历史并一键回滚回 v1
    evo = client.get("/api/rules/evolution", params={"household": "测试家庭"}).json()
    assert evo["active_version"]["version"] == 2
    assert len(evo["hard_rules"]) == 1
    v1_id = next(v["id"] for v in evo["versions"] if v["version"] == 1)

    rb = client.post("/api/rules/rollback", json={"household": "测试家庭", "version_id": v1_id})
    assert rb.status_code == 200
    assert rb.json()["active_version"] == 1
    evo_after = client.get("/api/rules/evolution", params={"household": "测试家庭"}).json()
    assert evo_after["active_version"]["version"] == 1
    assert client.post("/api/rules/rollback", json={"household": "测试家庭", "version_id": 99999}).status_code == 404


# -------------------- 7. 巡检基准点、路线自动倒推返航与重构前端测试 --------------------

def test_route_return_steps_exact_kinematic_closure():
    """验证任意不对称单程路线，无论原路倒退(reverse)还是掉头正开(turn_back)，均精确闭环回 (0,0,0°)。"""
    oneway = [
        {"action": "forward", "value": 1.2, "speed": 0.4},
        {"action": "turn_right", "value": 90.0},
        {"action": "left", "value": 0.5},
        {"action": "photo"},
        {"action": "forward", "value": 0.8},
        {"action": "turn_left", "value": 45.0},
        {"action": "right", "value": 0.3},
        {"action": "wait", "value": 1.0},
        {"action": "backward", "value": 0.4},
    ]
    out_sim = backend_app.simulate_route_pose(oneway)
    assert out_sim["end_dist_m"] > 0.5  # 单程确实远离原点

    for mode in ("reverse", "turn_back"):
        ret = backend_app.build_return_steps(oneway, mode=mode)
        assert len(ret) >= 7
        full = backend_app.simulate_route_pose(oneway + ret)
        assert full["end_dist_m"] < 1e-3, f"{mode} 未回到原点: {full}"
        assert abs(full["final_pose"]["yaw"]) < 1e-2, f"{mode} 朝向未恢复: {full}"


def test_patrol_anchor_auto_return_and_static_gui(isolated_env, monkeypatch, tmp_path):
    """验证基准点 API、单程后一键倒推返航、auto_return 自动闭环以及模块化前端静态资源。"""
    anchor_file = str(tmp_path / "_anchor.json")
    monkeypatch.setattr(backend_app, "ANCHOR_FILE", anchor_file)
    import cv2
    import numpy as np
    _, frame = cv2.imencode(".jpg", np.full((120, 160, 3), 120, dtype=np.uint8))
    monkeypatch.setattr(backend_app, "latest_frame", lambda: frame.tobytes())

    moves = []
    fake_state = {
        "connected": True, "mode": "real", "estop": False, "battery": 90,
        "chassis_pos": [1.0, 2.0, 0.0], "chassis_yaw": 15.0,
    }

    def _fake_ctrl_json(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return dict(fake_state)
        if path == "/move":
            moves.append(body)
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(backend_app, "ctrl_json", _fake_ctrl_json)
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    # 1) 模块化前端页面与 CSS/JS 静态资源均可正常访问
    assert client.get("/").status_code == 200
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200

    # 2) 设定基准点
    r_anc = client.post("/api/patrol/anchor", json={"note": "客厅起点"})
    assert r_anc.status_code == 200
    assert r_anc.json()["anchor"]["chassis_pos"] == [1.0, 2.0, 0.0]

    # 3) dry_run 自动返航推演
    oneway = [
        {"action": "forward", "value": 0.8},
        {"action": "turn_right", "value": 90},
        {"action": "forward", "value": 0.4},
    ]
    r_dry = client.post("/api/tasks/run_route", json={
        "steps": oneway, "dry_run": True, "auto_return": True, "return_mode": "reverse",
    })
    assert r_dry.status_code == 200
    assert r_dry.json()["n_return_steps"] == 3
    assert r_dry.json()["total_summary"]["end_dist_m"] == 0.0

    # 4) 先跑单程（auto_return=False）-> 待返航队列自动记录 -> 再一键 return_home 原路倒推回来
    moves.clear()
    r_go = client.post("/api/tasks/run_route", json={
        "steps": oneway, "confirm_real": True, "auto_return": False,
    })
    assert r_go.status_code == 200 and r_go.json()["status"] == "finished"
    assert r_go.json()["pending_return_count"] == 3
    assert [m["x"] for m in moves] == [0.8, 0, 0.4]

    anc_mid = client.get("/api/patrol/anchor").json()
    assert anc_mid["pending_count"] == 3

    moves.clear()
    r_home = client.post("/api/tasks/return_home", json={
        "confirm_real": True, "return_mode": "reverse",
    })
    assert r_home.status_code == 200 and r_home.json()["status"] == "finished"
    assert r_home.json()["pending_return_count"] == 0
    # 逆序倒推：先 backward 0.4 -> turn_left 90 (+z) -> backward 0.8
    assert moves[0]["x"] == -0.4
    assert moves[1]["z"] == 90
    assert moves[2]["x"] == -0.8

    # 5) 一次开启 auto_return=True 直接单程 + 自动返航闭环
    moves.clear()
    r_both = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 0.6}],
        "confirm_real": True, "auto_return": True, "return_mode": "reverse",
    })
    assert r_both.status_code == 200 and r_both.json()["status"] == "finished"
    assert r_both.json()["pending_return_count"] == 0
    assert [m["x"] for m in moves] == [0.6, -0.6]


def test_patrol_auto_capture_saves_photos_and_lists_gallery(isolated_env, monkeypatch, tmp_path):
    """验证巡检自动定时抓拍：后台周期抓拍不阻塞行驶、按任务目录落盘、并可由 /api/patrol/shots 查询。"""
    import cv2
    import numpy as np

    monkeypatch.setattr(backend_app, "ANCHOR_FILE", str(tmp_path / "_anchor.json"))
    monkeypatch.setattr(backend_app, "ROOT", str(tmp_path))

    ok, buf = cv2.imencode(".jpg", np.full((120, 160, 3), 120, dtype=np.uint8))
    assert ok
    fake_jpg = buf.tobytes()

    def _fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/frame.jpg":
            return fake_jpg, "image/jpeg", 200
        return b'{"ok":true}', "application/json", 200

    def _fake_ctrl_json(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 90,
                    "chassis_pos": [0.0, 0.0, 0.0], "chassis_yaw": 0.0}
        if path == "/move":
            time.sleep(0.18)  # 模拟行驶耗时，供后台定时抓拍至少拍出 2 张
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(backend_app, "ctrl", _fake_ctrl)
    monkeypatch.setattr(backend_app, "ctrl_json", _fake_ctrl_json)

    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 0.5}],
        "confirm_real": True,
        "auto_return": True,
        "auto_capture_interval_s": 0.08,
        "auto_capture_to_ranging": True,
    })
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "finished"
    assert d["auto_capture_count"] >= 2
    assert len(d["auto_shots"]) == d["auto_capture_count"]
    # 验证按任务时间建文件夹落盘（YYYY-MM-DD_HH-MM-SS_task<id>）+ 同步写入测距图库
    import re
    folder = d["shot_folder"]
    assert re.match(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_task\d+$", folder)
    first_rel = d["auto_shots"][0]["path"]
    assert folder in first_rel
    assert (tmp_path / first_rel).exists()
    assert len(list((tmp_path / "data" / "ep_ranging" / "images").glob("patrol_t*.jpg"))) >= 2

    # 查询巡检相册接口（支持按文件夹与 task_id 筛选）
    gal = client.get("/api/patrol/shots", params={"task_id": d["task_id"]})
    assert gal.status_code == 200
    assert gal.json()["total"] == d["auto_capture_count"]
    assert any(f["name"] == folder for f in gal.json()["folders"])
    gal_f = client.get("/api/patrol/shots", params={"folder": folder})
    assert gal_f.status_code == 200 and gal_f.json()["total"] == d["auto_capture_count"]
    assert client.get(gal.json()["shots"][0]["url"]).status_code == 200


def test_global_target_yaw_lock_and_homing_trim(monkeypatch):
    """验证全局目标航向锁死消除多段累计偏航，以及返航末尾世界→车体精微对准变换正确。"""
    # 1) 驱动层：初始已偏航 +3.0°，下发右转 90° 并指定 target_yaw=90.0 -> 应精准停在 ~90° 而非 93°
    monkeypatch.setenv("EP_MOVE_MODE", "linear")
    drv = ctrl_driver.RealEPDriver()
    drv.connected = True
    drv._yaw_scale = 1.0
    drv._chassis_yaw = 3.0
    drv._att_ts = time.time()

    def _sim_drive(x=0.0, y=0.0, z=0.0):
        drv._chassis_yaw = drv._chassis_yaw + z * 0.05
        drv._att_ts = time.time()

    drv.ep = SimpleNamespace(chassis=SimpleNamespace(drive_speed=_sim_drive))
    assert drv.move(0.0, 0.0, -90.0, z_speed=60.0, timeout=5.0, target_yaw=90.0) is True
    assert abs(drv._chassis_yaw - 90.0) <= 1.2

    # 2) 后端层：基准点 (0, 0, yaw=-90°)，返航后实机停在 (-0.10, +0.05, yaw=-93°)
    #    先旋转 +3°（左转→正 z=+3.0）对齐到 -90°，此时车头朝 -Y，右侧朝 +X：
    #    世界误差 ex=+0.10, ey=-0.05 -> 车体前向 dx_body=+0.05, 车体右向 dy_body=+0.10
    cur_state = {"connected": True, "estop": False, "chassis_pos": [-0.10, 0.05, 0.0], "chassis_yaw": -93.0}
    sent = []

    def _fake_ctrl_json(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return dict(cur_state)
        if path == "/move":
            sent.append(body)
            if abs(body.get("z", 0)) > 0:
                cur_state["chassis_yaw"] = -90.0
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(backend_app, "ctrl_json", _fake_ctrl_json)
    import cv2
    import numpy as np
    _, bright = cv2.imencode(".jpg", np.full((120, 160, 3), 120, dtype=np.uint8))
    monkeypatch.setattr(backend_app, "latest_frame", lambda: bright.tobytes())
    anc = {"chassis_pos": [0.0, 0.0, 0.0], "chassis_yaw": -90.0}
    step = backend_app._homing_trim_to_anchor(anc, 10)
    assert step is not None and step["action"] == "homing_trim" and step["result"] == "ok"
    assert len(sent) == 2
    assert sent[0]["z"] == pytest.approx(-3.0, abs=0.1)  # -93° -> -90° 需顺时针右转 3° -> /move z=-3.0
    assert sent[1]["x"] == pytest.approx(0.05, abs=0.01)
    assert sent[1]["y"] == pytest.approx(0.10, abs=0.01)


# -------------------- 8. 前景/背景分层过滤与机械爪安全门控测试 --------------------

def test_foreground_filter_zones_priority_and_self_gripper_mask():
    """验证 5 级分层门控：自车机械爪遮挡、地平线、距离、大件告警、可抓优先级。"""
    lock = {"method_b": {"y_h": 76.0}}
    items = [
        # 高分远景背景（底边在地平线以上）
        {"label": "backpack", "score": 0.92, "box": [240, 20, 290, 88], "dist_m": 6.5},
        # 超距背景（>2.2m）
        {"label": "water bottle", "score": 0.88, "box": [180, 70, 210, 120], "dist_m": 4.2},
        # 车身/机械爪自遮挡误识（底边居中窄带）
        {"label": "shoe", "score": 0.55, "box": [240, 295, 395, 358], "dist_m": 0.18},
        # 前景地面大箱（宽 >16cm -> alert_large，不可伸爪）
        {"label": "cardboard box", "score": 0.78, "box": [60, 40, 230, 180], "dist_m": 1.1},
        # 前方待靠近地面目标（1.2m）
        {"label": "tape roll", "score": 0.52, "box": [300, 150, 322, 172], "dist_m": 1.2},
        # 近距居中可夹取目标（0.66m，分数低于大箱/背景，但必须排第一）
        {"label": "water bottle", "score": 0.61, "box": [295, 140, 330, 240], "dist_m": 0.66},
    ]

    kept, filtered = backend_app.ml.classify_and_filter_detections(
        items, img_w=640, img_h=360, lock=lock, max_dist_m=2.2, filter_bg=True
    )
    assert len(filtered) == 3
    reasons = {x["label"]: x["filter_reason"] for x in filtered}
    assert "地平线" in reasons["backpack"]
    assert "超出巡检距离" in reasons["water bottle"]
    assert "机械爪" in reasons["shoe"]

    # kept 必须按 grasp_ready -> ground_target -> alert_large 排序
    assert [x["zone"] for x in kept] == ["grasp_ready", "ground_target", "alert_large"]
    assert kept[0]["label"] == "water bottle" and kept[0]["graspable"] is True
    assert kept[1]["label"] == "tape roll" and kept[1]["graspable"] is True
    assert kept[2]["label"] == "cardboard box" and kept[2]["graspable"] is False

    # filter_bg=False 时保留全部框，但仍打好 zone 标签
    kept_all, filt_none = backend_app.ml.classify_and_filter_detections(
        items, img_w=640, img_h=360, lock=lock, max_dist_m=2.2, filter_bg=False
    )
    assert len(kept_all) == 6 and len(filt_none) == 0
    assert sum(1 for x in kept_all if x["zone"] == "background") == 3


def test_api_detect_filter_bg_toggle(isolated_env, monkeypatch):
    """验证 /api/detect 默认启用背景过滤，且支持关闭对比。"""
    monkeypatch.setattr(backend_app, "latest_frame", lambda: b"\xff\xd8\xff\xd9")

    def _fake_detect(jpg, text, nms_iou=0.5, filter_bg=False, max_dist_m=2.2, return_filtered=False):
        kept = [{"label": "water bottle", "score": 0.72, "box": [300, 140, 330, 240],
                 "dist_m": 0.62, "zone": "grasp_ready", "graspable": True}]
        bg = [{"label": "backpack", "score": 0.45, "box": [240, 20, 280, 80],
               "dist_m": 6.5, "zone": "background", "graspable": False}]
        if filter_bg:
            return (kept, bg) if return_filtered else kept
        return (kept + bg, []) if return_filtered else (kept + bg)

    monkeypatch.setattr(backend_app.ml, "detect", _fake_detect)

    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r_on = client.post("/api/detect", json={"query": "水瓶"})
    assert r_on.status_code == 200
    d_on = r_on.json()
    assert d_on["filter_bg"] is True
    assert d_on["count"] == 1 and d_on["filtered_count"] == 1 and d_on["raw_count"] == 2

    r_off = client.post("/api/detect", json={"query": "水瓶", "filter_bg": False})
    assert r_off.status_code == 200
    d_off = r_off.json()
    assert d_off["filter_bg"] is False
    assert d_off["count"] == 2 and d_off["filtered_count"] == 0 and d_off["raw_count"] == 2


# -------------------- 9. 自主视觉识别 → 对准靠近 → 安全夹取测试 --------------------

def test_auto_grasp_arm_chunking_and_trajectory():
    """验证机械臂分段步进满足 10<=|step|<=50mm、总位移精确、且 xy/yx 顺序安全。"""
    from backend import auto_grasp as ag

    # 1) 120mm 应拆为 <=50mm 且 >=10mm 的安全步进，总和精确等于 120
    sx = ag.chunk_arm_delta(120, 0)
    assert all(10 <= abs(dx) <= 50 and dy == 0 for dx, dy in sx)
    assert sum(dx for dx, _ in sx) == 120

    # 2) 55mm 不应留下 5mm (<10mm) 残余步，应均匀拆分
    s55 = ag.chunk_arm_delta(55, 0)
    assert all(10 <= abs(dx) <= 50 for dx, _ in s55)
    assert abs(sum(dx for dx, _ in s55) - 55) <= 1

    # 3) 小于 10mm 应跳过防 EP 静默丢步
    assert ag.chunk_arm_delta(7, -8) == []

    # 4) 前伸下压顺序为先 x 后 y；抬升回缩顺序为先 y 后 x
    reach = ag.plan_arm_trajectory([75, 58], ag.ARM_GRASP_POS, fallback_delta=(110, -90), order="xy")
    first_y_idx = next(i for i, (_, dy) in enumerate(reach) if dy != 0)
    assert all(dy == 0 for _, dy in reach[:first_y_idx])
    assert all(dx == 0 for dx, _ in reach[first_y_idx:])

    lift = ag.plan_arm_trajectory([195, -35], ag.ARM_CARRY_POS, fallback_delta=(-90, 95), order="yx")
    first_x_idx = next(i for i, (dx, _) in enumerate(lift) if dx != 0)
    assert all(dx == 0 for dx, _ in lift[:first_x_idx])
    assert all(dy == 0 for _, dy in lift[first_x_idx:])


def test_auto_grasp_visual_servo_signs_and_envelope():
    """验证视觉伺服的底盘方向符号（右转 z<0、右移 y>0）与 Z3 C3 包络判定。"""
    from backend import auto_grasp as ag

    # 远距偏右 -> 原地右转 (z < 0)
    s_fr = ag.compute_visual_servo_step({"box": [440, 140, 520, 240], "dist_m": 1.0})
    assert s_fr["action"] == "yaw" and s_fr["move"]["z"] < 0 and s_fr["aligned"] is False

    # 远距偏左 -> 原地左转 (z > 0)
    s_fl = ag.compute_visual_servo_step({"box": [120, 140, 200, 240], "dist_m": 1.0})
    assert s_fl["action"] == "yaw" and s_fl["move"]["z"] > 0

    # 近距偏右 -> 麦轮右移 (y > 0)
    s_nr = ag.compute_visual_servo_step({"box": [420, 180, 480, 290], "dist_m": 0.45})
    assert s_nr["action"] == "strafe" and s_nr["move"]["y"] > 0

    # 近距偏左 -> 麦轮左移 (y < 0)
    s_nl = ag.compute_visual_servo_step({"box": [160, 180, 220, 290], "dist_m": 0.45})
    assert s_nl["action"] == "strafe" and s_nl["move"]["y"] < 0

    # 居中偏远 -> 缓速前进 (x > 0)
    s_ap = ag.compute_visual_servo_step({"box": [300, 150, 340, 240], "dist_m": 0.72})
    assert s_ap["action"] == "approach" and 0.06 <= s_ap["move"]["x"] <= 0.35

    # 居中过近 -> 轻退留出伸臂空间 (x < 0)
    s_bk = ag.compute_visual_servo_step({"box": [300, 220, 340, 330], "dist_m": 0.14})
    assert s_bk["action"] == "backoff" and s_bk["move"]["x"] < 0

    # 居中且在 [0.18, 0.35]m -> 已对准可抓取
    s_ok = ag.compute_visual_servo_step({"box": [300, 190, 340, 310], "dist_m": 0.27})
    assert s_ok["aligned"] is True and s_ok["action"] == "grasp" and s_ok["move"] is None


def test_auto_grasp_closed_loop_real_convergence_and_grasp(tmp_path):
    """端到端模拟真机闭环收敛：搜索 -> 右转对准 -> 前进逼近 -> Z3 门控 -> 分段夹取抬升。"""
    import cv2
    import numpy as np
    from backend import auto_grasp as ag

    img = np.full((360, 640, 3), 120, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    fake_jpg = buf.tobytes()

    # 模拟逐帧演进：搜索帧(偏右远) -> 伺服1(偏右远) -> 伺服2(居中0.62m) -> 伺服3(居中0.26m已对准)
    seq = [
        [{"label": "water bottle", "score": 0.85, "box": [450, 120, 500, 210],
          "dist_m": 0.90, "zone": "ground_target", "graspable": True, "center_offset": 0.24}],
        [{"label": "water bottle", "score": 0.86, "box": [450, 120, 500, 210],
          "dist_m": 0.90, "zone": "ground_target", "graspable": True, "center_offset": 0.24}],
        [{"label": "water bottle", "score": 0.89, "box": [300, 145, 340, 240],
          "dist_m": 0.62, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}],
        [{"label": "water bottle", "score": 0.92, "box": [300, 185, 340, 305],
          "dist_m": 0.26, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}],
    ]
    call_idx = {"i": 0}
    actions = []
    arm_pos = [75, 58]

    def fake_detect(jpg, prompt, max_dist_m):
        i = min(call_idx["i"], len(seq) - 1)
        call_idx["i"] += 1
        return seq[i], []

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 88,
                    "arm_pos": list(arm_pos), "gripper_status": "normal", "queue": {"size": 0}}
        actions.append((path, body))
        if path == "/arm" and body:
            arm_pos[0] += body["x_mm"]
            arm_pos[1] += body["y_mm"]
        return {"ok": True, "gripper_status": "normal"}

    ctl = ag.AutoGraspController(
        ctrl_fn=fake_ctrl, frame_fn=lambda: fake_jpg, detect_fn=fake_detect,
        shot_dir=str(tmp_path / "shots"), root_dir=str(tmp_path),
        sleep_fn=lambda _: None,
    )
    res = ctl.run(query="水瓶", prompt="water bottle .", surface="tile", confirm_real=True)
    assert res["status"] == "finished" and res["phase"] == "DONE"
    assert res["iters_used"] == 3
    # 确认有转向、前进、张爪、分段伸臂、闭爪、分段抬升
    move_cmds = [b for p, b in actions if p == "/move"]
    assert len(move_cmds) == 2
    assert move_cmds[0]["z"] < 0  # 先右转
    assert move_cmds[1]["x"] > 0  # 再缓速前进
    grab_cmds = [b["action"] for p, b in actions if p == "/grab"]
    assert grab_cmds == ["open", "close"]
    arm_cmds = [b for p, b in actions if p == "/arm"]
    assert len(arm_cmds) >= 4
    assert all(abs(a["x_mm"]) <= 50 and abs(a["y_mm"]) <= 50 for a in arm_cmds)
    # 最终机械臂回到携带姿态附近
    assert abs(arm_pos[0] - ag.ARM_CARRY_POS[0]) <= 10
    assert abs(arm_pos[1] - ag.ARM_CARRY_POS[1]) <= 10
    # 至少有 1 次 grab Z3 校验为 SAT
    assert any(z["action"] == "grab" and z["ok"] for z in res["z3_checks"])
    assert len(res["shots"]) >= 4


def test_auto_grasp_non_graspable_alert_and_estop_abort(tmp_path):
    """验证大件不可抓目标绝不伸爪、以及中途急停立即中止。"""
    import cv2
    import numpy as np
    from backend import auto_grasp as ag

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    # 1) 仅检出 alert_large -> 立即 non_graspable，零移动零夹取
    actions1 = []
    def ctrl1(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 90, "queue": {"size": 0}}
        actions1.append((path, body))
        return {"ok": True}

    def det_large(jpg, prompt, max_dist_m):
        return ([{"label": "cardboard box", "score": 0.88, "box": [60, 120, 300, 300],
                  "dist_m": 0.70, "zone": "alert_large", "graspable": False, "est_width_cm": 32.0}], [])

    ctl1 = ag.AutoGraspController(
        ctrl_fn=ctrl1, frame_fn=lambda: fake_jpg, detect_fn=det_large,
        shot_dir=str(tmp_path / "s1"), root_dir=str(tmp_path), sleep_fn=lambda _: None,
    )
    r1 = ctl1.run(query="纸箱", prompt="cardboard box .", confirm_real=True)
    assert r1["status"] == "non_graspable"
    assert actions1 == []

    # 2) 中途触发 estop -> 立即中止，绝不闭合机械爪
    state_calls = {"n": 0}
    actions2 = []
    def ctrl2(path, method="GET", body=None, timeout=20):
        if path == "/state":
            state_calls["n"] += 1
            return {"connected": True, "mode": "real", "estop": state_calls["n"] >= 4,
                    "battery": 90, "arm_pos": [75, 58], "queue": {"size": 0}}
        actions2.append((path, body))
        return {"ok": True}

    def det_ready(jpg, prompt, max_dist_m):
        return ([{"label": "water bottle", "score": 0.90, "box": [300, 185, 340, 305],
                  "dist_m": 0.26, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}], [])

    ctl2 = ag.AutoGraspController(
        ctrl_fn=ctrl2, frame_fn=lambda: fake_jpg, detect_fn=det_ready,
        shot_dir=str(tmp_path / "s2"), root_dir=str(tmp_path), sleep_fn=lambda _: None,
    )
    r2 = ctl2.run(query="水瓶", prompt="water bottle .", confirm_real=True)
    assert r2["status"] == "aborted"
    assert not any(p == "/grab" and (b or {}).get("action") == "close" for p, b in actions2)


def test_auto_grasp_api_end_to_end_and_release(isolated_env, monkeypatch):
    """验证 /api/tasks/auto_grasp、status、cancel、release 及不可抓自动写告警表。"""
    import cv2
    import numpy as np

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    mode_box = {"mode": "real", "arm_pos": [75, 58]}
    sent = []

    def fake_ctrl_json(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": mode_box["mode"], "estop": False,
                    "battery": 85, "arm_pos": list(mode_box["arm_pos"]),
                    "gripper_status": "normal", "queue": {"size": 0}}
        sent.append((path, body))
        if path == "/arm" and body:
            mode_box["arm_pos"][0] += body["x_mm"]
            mode_box["arm_pos"][1] += body["y_mm"]
        return {"ok": True, "gripper_status": "normal"}

    monkeypatch.setattr(backend_app, "ctrl_json", fake_ctrl_json)
    monkeypatch.setattr(backend_app, "latest_frame", lambda: fake_jpg)
    monkeypatch.setattr(backend_app.auto_grasp.time, "sleep", lambda _: None)

    # 先测真机未传 confirm_real 被 409 拦下
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    r_no_confirm = client.post("/api/tasks/auto_grasp", json={"query": "水瓶", "sync": True})
    assert r_no_confirm.status_code == 409

    # 1) 可抓目标同步跑通完整闭环
    monkeypatch.setattr(
        backend_app, "_auto_grasp_detect",
        lambda jpg, prompt, max_dist_m: (
            [{"label": "water bottle", "score": 0.91, "box": [300, 185, 340, 305],
              "dist_m": 0.27, "zone": "grasp_ready", "graspable": True, "center_offset": 0.0}],
            [],
        ),
    )
    r_ok = client.post("/api/tasks/auto_grasp", json={
        "query": "水瓶", "surface": "tile", "confirm_real": True, "sync": True,
    })
    assert r_ok.status_code == 200
    d_ok = r_ok.json()
    assert d_ok["ok"] is True and d_ok["status"] == "finished"
    tid = d_ok["task_id"]

    # 查询 status 接口返回完整轨迹
    r_st = client.get(f"/api/tasks/auto_grasp/status?task_id={tid}")
    assert r_st.status_code == 200 and r_st.json()["status"] == "finished"

    # 2) 放下并回巡检姿态接口
    r_rel = client.post("/api/tasks/auto_grasp/release", json={"confirm_real": True})
    assert r_rel.status_code == 200 and r_rel.json()["ok"] is True

    # 3) 不可抓大件 -> 自动在 alerts 表留存拍照告警
    monkeypatch.setattr(
        backend_app, "_auto_grasp_detect",
        lambda jpg, prompt, max_dist_m: (
            [{"label": "chair", "score": 0.88, "box": [80, 110, 320, 320],
              "dist_m": 0.85, "zone": "alert_large", "graspable": False, "est_width_cm": 45.0}],
            [],
        ),
    )
    r_ng = client.post("/api/tasks/auto_grasp", json={
        "query": "椅子", "confirm_real": True, "sync": True,
    })
    assert r_ng.status_code == 200 and r_ng.json()["status"] == "non_graspable"
    alerts = client.get("/api/alerts").json()
    assert any(a["kind"] == "non_graspable" and "chair" in a["description"] for a in alerts)

    # 4) cancel 接口（无运行中任务时平滑返回）
    r_can = client.post("/api/tasks/auto_grasp/cancel")
    assert r_can.status_code == 200 and r_can.json()["ok"] is True


# -------------------- 10. 大型障碍物感知与自主麦轮避障测试 --------------------

def test_obstacle_corridor_projection_and_sector_clearance():
    """验证三扇区深度净空、走廊横向投影、大小物体区分与纯深度近距兜底。"""
    import numpy as np
    from backend import obstacle_avoid as oa

    lock = {"method_b": {"y_h": 76.0}, "method_c": {"a": 0.85, "b": 0.03}}
    # 构造逆深度图（1/Z = a*disp + b）：左远(0.4 -> ~2.70m)、中近(3.30 -> ~0.35m)、右远(0.45 -> ~2.42m)
    depth = np.full((360, 640), 0.40, dtype=np.float32)
    depth[:, 213:426] = 3.30
    depth[:, 426:] = 0.45
    sec = oa.compute_sector_clearances(depth, lock=lock)
    assert sec["center_m"] < 0.45
    assert sec["left_m"] > 1.5 and sec["right_m"] > 1.5

    # 1) 检出：正中大椅子(阻塞) + 侧方远处纸箱(仅侧方) + 前方小水瓶(非大件)
    items = [
        {"label": "chair", "score": 0.85, "box": [240, 120, 400, 300],
         "dist_m": 0.75, "zone": "alert_large", "est_width_cm": 56.6},
        {"label": "cardboard box", "score": 0.80, "box": [520, 140, 620, 270],
         "dist_m": 0.85, "zone": "alert_large", "est_width_cm": 40.1},
        {"label": "water bottle", "score": 0.88, "box": [305, 190, 330, 260],
         "dist_m": 0.65, "zone": "ground_target", "est_width_cm": 7.7},
    ]
    an = oa.analyze_route_obstacles(items, {"left_m": 1.8, "center_m": 0.8, "right_m": 1.7})
    assert an["blocked"] is True and an["depth_guard_triggered"] is False
    assert len(an["blocking"]) == 1 and an["blocking"][0]["label"] == "chair"
    assert len(an["side_objects"]) == 1 and an["side_objects"][0]["label"] == "cardboard box"

    # 2) 无检测框但中心深度 <0.45m -> 触发纯深度近距兜底
    an_depth = oa.analyze_route_obstacles([], sec)
    assert an_depth["blocked"] is True and an_depth["depth_guard_triggered"] is True


def test_obstacle_bypass_planner_side_choice_and_blocked_stop():
    """验证绕障方向择优（偏移最小/净空更大）及双侧堵死时安全停车。"""
    from backend import obstacle_avoid as oa

    # 1) 障碍偏右、左右净空相同 -> 选左侧（侧移距离更短）
    an_right_bias = {
        "blocked": True,
        "blocking": [{"label": "chair", "dist_m": 0.72, "x_left_m": -0.02, "x_right_m": 0.34}],
        "sectors": {"left_m": 1.8, "center_m": 0.72, "right_m": 1.8},
    }
    p1 = oa.plan_obstacle_bypass(an_right_bias, rem_forward_m=1.5)
    assert p1["action"] == "bypass" and p1["side"] == "left" and p1["y_sign"] == -1.0
    assert p1["lat_m"] == pytest.approx(0.30, abs=0.02)

    # 2) 障碍居中、左侧贴墙 (0.35m < 0.55m)、右侧空旷 (1.9m) -> 必须选右侧
    an_left_wall = {
        "blocked": True,
        "blocking": [{"label": "cardboard box", "dist_m": 0.70, "x_left_m": -0.15, "x_right_m": 0.15}],
        "sectors": {"left_m": 0.35, "center_m": 0.70, "right_m": 1.90},
    }
    p2 = oa.plan_obstacle_bypass(an_left_wall, rem_forward_m=1.5)
    assert p2["action"] == "bypass" and p2["side"] == "right" and p2["y_sign"] == 1.0
    assert p2["lat_m"] == pytest.approx(0.43, abs=0.02)

    # 3) 左右两侧都贴墙 (<0.55m) -> 果断停车告警
    an_deadend = {
        "blocked": True,
        "blocking": [{"label": "table", "dist_m": 0.65, "x_left_m": -0.25, "x_right_m": 0.25}],
        "sectors": {"left_m": 0.38, "center_m": 0.65, "right_m": 0.40},
    }
    p3 = oa.plan_obstacle_bypass(an_deadend, rem_forward_m=1.5)
    assert p3["action"] == "stop_blocked"


def test_obstacle_avoid_forward_leg_detour_and_rejoin_closed_loop(tmp_path):
    """真机闭环模拟：前方遇箱 -> 右移 -> 二次复核畅通 -> 前越 -> 左移回中轴线 -> 走完余程。"""
    import cv2
    import numpy as np
    from backend import obstacle_avoid as oa

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    # 扫描序列：第1次见居中障碍(右侧开阔) -> 第2次侧移后复核畅通 -> 后续直行畅通
    scans = [
        {
            "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.65,
            "blocking": [{"label": "cardboard box", "dist_m": 0.65, "box": [240, 140, 400, 290],
                          "x_left_m": -0.14, "x_right_m": 0.14, "est_width_cm": 28.0}],
            "side_objects": [], "sectors": {"left_m": 0.40, "center_m": 0.65, "right_m": 1.95},
        },
        {
            "blocked": False, "depth_guard_triggered": False, "nearest_m": 1.90,
            "blocking": [], "side_objects": [],
            "sectors": {"left_m": 0.70, "center_m": 1.90, "right_m": 1.95},
        },
        {
            "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.10,
            "blocking": [], "side_objects": [],
            "sectors": {"left_m": 1.80, "center_m": 2.10, "right_m": 1.90},
        },
    ]
    s_idx = {"i": 0}
    moves = []

    def fake_scan(jpg):
        i = min(s_idx["i"], len(scans) - 1)
        s_idx["i"] += 1
        return scans[i]

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 90,
                    "chassis_yaw": 12.5, "queue": {"size": 0}}
        if path == "/move":
            moves.append(body)
        return {"ok": True}

    leg = oa.execute_avoid_forward_leg(
        total_dist_m=1.5, speed=0.30, cur_yaw=12.5,
        ctrl_fn=fake_ctrl, frame_fn=lambda: fake_jpg, scan_fn=fake_scan,
        shot_dir=str(tmp_path / "oa"), root_dir=str(tmp_path),
        rejoin_centerline=True, sleep_fn=lambda _: None,
    )
    assert leg["ok"] is True and leg["status"] == "finished"
    assert leg["bypasses"] == 1 and leg["remaining_m"] == 0.0
    # 全程锁死 target_yaw == 12.5
    assert all(m["target_yaw"] == pytest.approx(12.5) for m in moves)
    # 动作序列必须包含：右移(y>0) -> 前进(x>0) -> 左移回中(y<0)，且左右侧移抵消为 0
    acts = [e["action"] for e in leg["executed_motion"]]
    assert acts[0] == "right" and "forward" in acts and "left" in acts
    net_y = sum(e["value"] if e["action"] == "right" else (-e["value"] if e["action"] == "left" else 0.0)
                for e in leg["executed_motion"])
    assert net_y == pytest.approx(0.0, abs=1e-3)
    net_x = sum(e["value"] for e in leg["executed_motion"] if e["action"] == "forward")
    assert net_x == pytest.approx(1.5, abs=0.05)


def test_obstacle_avoid_shifted_lane_still_blocked_retreats_safely(tmp_path):
    """验证侧移后二次复核发现新通道仍被堵死时，自动退回原中轴线并安全停车告警。"""
    import cv2
    import numpy as np
    from backend import obstacle_avoid as oa

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    blocked_scan = {
        "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.65,
        "blocking": [{"label": "desk", "dist_m": 0.65, "box": [220, 120, 420, 290],
                      "x_left_m": -0.18, "x_right_m": 0.18, "est_width_cm": 36.0}],
        "side_objects": [], "sectors": {"left_m": 1.60, "center_m": 0.65, "right_m": 1.60},
    }
    moves = []

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 90, "queue": {"size": 0}}
        if path == "/move":
            moves.append(body)
        return {"ok": True}

    leg = oa.execute_avoid_forward_leg(
        total_dist_m=1.5, speed=0.30, cur_yaw=0.0,
        ctrl_fn=fake_ctrl, frame_fn=lambda: fake_jpg, scan_fn=lambda _: blocked_scan,
        shot_dir=str(tmp_path / "oa_blk"), root_dir=str(tmp_path),
        max_lateral_m=0.75, sleep_fn=lambda _: None,
    )
    assert leg["ok"] is False and leg["status"] == "blocked_by_obstacle"
    assert leg.get("blocking_alert") is not None
    # 绝不向前撞击（所有移动均为横向探测与安全退回，且净横移归零）
    assert all(m["x"] == 0.0 for m in moves)
    assert sum(m["y"] for m in moves) == pytest.approx(0.0, abs=1e-3)


def test_obstacle_avoid_api_scan_forward_and_route_integration(isolated_env, monkeypatch):
    """验证 /api/obstacle/scan、/api/tasks/avoid_forward 与 run_route(avoid_obstacles=True) 联调。"""
    import cv2
    import numpy as np

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    sent = []

    def fake_ctrl_json(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 88,
                    "chassis_pos": [0.0, 0.0, 0.0], "chassis_yaw": 0.0, "queue": {"size": 0}}
        if path == "/move":
            sent.append(body)
        return {"ok": True}

    scan_state = {"calls": 0}
    def fake_scan_frame(jpg, cfg):
        scan_state["calls"] += 1
        # 首帧报障碍，其余畅通
        if scan_state["calls"] == 1:
            return {
                "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.68,
                "blocking": [{"label": "chair", "dist_m": 0.68, "box": [240, 130, 390, 290],
                              "x_left_m": -0.14, "x_right_m": 0.12, "est_width_cm": 26.0}],
                "side_objects": [], "sectors": {"left_m": 0.35, "center_m": 0.68, "right_m": 1.85},
            }
        return {
            "blocked": False, "depth_guard_triggered": False, "nearest_m": 2.0,
            "blocking": [], "side_objects": [],
            "sectors": {"left_m": 1.8, "center_m": 2.0, "right_m": 1.9},
        }

    monkeypatch.setattr(backend_app, "ctrl_json", fake_ctrl_json)
    monkeypatch.setattr(backend_app, "latest_frame", lambda: fake_jpg)
    monkeypatch.setattr(backend_app, "_obstacle_scan_frame", fake_scan_frame)
    monkeypatch.setattr(backend_app.obstacle_avoid.time, "sleep", lambda _: None)

    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")

    # 1) /api/obstacle/scan 单帧检测与绕障推演
    r_scan = client.post("/api/obstacle/scan", json={"stop_dist_m": 0.95})
    assert r_scan.status_code == 200
    d_scan = r_scan.json()
    assert d_scan["blocked"] is True and d_scan["plan"]["action"] == "bypass" and d_scan["plan"]["side"] == "right"

    # 2) /api/tasks/avoid_forward 未确认 confirm_real 被 409 拦截
    r_no = client.post("/api/tasks/avoid_forward", json={"distance_m": 1.2})
    assert r_no.status_code == 409

    # 3) /api/tasks/avoid_forward 确认后完成绕障并写 obstacle_avoided 告警
    scan_state["calls"] = 0
    sent.clear()
    r_af = client.post("/api/tasks/avoid_forward", json={"distance_m": 1.2, "confirm_real": True})
    assert r_af.status_code == 200
    d_af = r_af.json()
    assert d_af["ok"] is True and d_af["bypasses"] == 1
    alerts = client.get("/api/alerts").json()
    assert any(a["kind"] == "obstacle_avoided" for a in alerts)

    # 4) /api/tasks/run_route 开启 avoid_obstacles + auto_return(reverse)
    scan_state["calls"] = 0
    sent.clear()
    r_rt = client.post("/api/tasks/run_route", json={
        "steps": [{"action": "forward", "value": 1.2}],
        "confirm_real": True, "avoid_obstacles": True,
        "auto_return": True, "return_mode": "reverse",
    })
    assert r_rt.status_code == 200
    d_rt = r_rt.json()
    assert d_rt["status"] == "finished" and d_rt["total_bypasses"] == 1
    # 返航倒推步骤应自动包含对应横移绕回动作（右移与左移成对出现）
    ret_steps = [s for s in d_rt["steps"] if s["phase"] == "return"]
    ret_acts = [s["action"] for s in ret_steps]
    assert "right" in ret_acts and "left" in ret_acts and "backward" in ret_acts


# -------------------- 11. 按类别检测阈值（防收纳包漏检 91%）测试 --------------------

def test_ml_per_class_threshold_resolution_and_decode_bounds():
    """验证按类别阈值解析（长短语优先、拼接短语取下界、自定义覆盖）与解码下界同步。"""
    from backend import ml

    assert ml.resolve_class_threshold("pouch") == pytest.approx(0.19)
    assert ml.resolve_class_threshold("zipper case") == pytest.approx(0.19)
    assert ml.resolve_class_threshold("storage bag") == pytest.approx(0.19)
    assert ml.resolve_class_threshold("backpack") == pytest.approx(0.20)
    assert ml.resolve_class_threshold("water bottle") == pytest.approx(0.35)
    assert ml.resolve_class_threshold("cardboard box") == pytest.approx(0.35)
    # 长短语优先：'pill box' 必须命中 0.22，而不是被 'box' (0.35) 覆盖
    assert ml.resolve_class_threshold("pill box") == pytest.approx(0.22)
    # 拼接短语取低阈值防漏检
    assert ml.resolve_class_threshold("pouch backpack") == pytest.approx(0.19)
    # 未知词回退默认 0.30；支持调用方覆盖
    assert ml.resolve_class_threshold("unknown gadget") == pytest.approx(0.30)
    assert ml.resolve_class_threshold("pouch", class_thresholds={"pouch": 0.21}) == pytest.approx(0.21)

    # 解码下界：含 pouch/zipper case 时 text_thr 必须同步降到 <= box_thr，避免空标签 ''
    rb, rt = ml.effective_decode_thresholds("water bottle . pouch . zipper case . cardboard box .")
    assert rb == pytest.approx(0.19) and rt == pytest.approx(0.19)
    # 仅刚性高置信目标时直接按 0.35 解码
    rb2, rt2 = ml.effective_decode_thresholds("water bottle . beverage carton .")
    assert rb2 == pytest.approx(0.35) and rt2 == pytest.approx(0.25)


def test_ml_detect_per_class_threshold_keeps_pouch_filters_low_box(monkeypatch):
    """验证 ml.detect() 默认按类别过滤：保住 0.21 收纳包、滤除 0.28 低分纸箱、保留 0.38 水瓶。"""
    import cv2
    import numpy as np
    from backend import ml

    _, buf = cv2.imencode(".jpg", np.zeros((360, 640, 3), dtype=np.uint8))
    fake_jpg = buf.tobytes()
    captured = {}

    class _FakeInp(dict):
        @property
        def input_ids(self):
            return "ids"

        def to(self, dev):
            return self

    class _FakeProc:
        def __call__(self, images, text, return_tensors="pt"):
            return _FakeInp()

        def post_process_grounded_object_detection(self, out, input_ids, threshold, text_threshold, target_sizes):
            captured["threshold"] = threshold
            captured["text_threshold"] = text_threshold
            raw = [
                ([100.0, 120.0, 140.0, 220.0], 0.38, "water bottle"),
                ([200.0, 140.0, 260.0, 210.0], 0.21, "zipper case"),
                ([300.0, 140.0, 360.0, 210.0], 0.18, "pouch"),
                ([400.0, 120.0, 500.0, 240.0], 0.28, "cardboard box"),
                ([510.0, 120.0, 550.0, 180.0], 0.22, ""),
            ]
            kept = [r for r in raw if r[1] >= threshold]
            return [{
                "boxes": [r[0] for r in kept],
                "scores": [r[1] for r in kept],
                "text_labels": [r[2] for r in kept],
            }]

    class _FakeModel:
        def __call__(self, **kw):
            return "out"

    monkeypatch.setattr(ml, "_gdino_model", lambda: (_FakeProc(), _FakeModel()))

    # 1) 默认调用：启用按类别阈值
    hits = ml.detect(fake_jpg, "water bottle . pouch . zipper case . cardboard box .", with_depth=False)
    assert captured["threshold"] == pytest.approx(0.19)
    assert captured["text_threshold"] == pytest.approx(0.19)
    assert [(h["label"], h["score"], h["class_threshold"]) for h in hits] == [
        ("water bottle", 0.38, 0.35),
        ("zipper case", 0.21, 0.19),
    ]

    # 2) 显式传统一 box_threshold=0.16（兼容 det_run.py 离线扫 PR 曲线）
    hits_raw = ml.detect(
        fake_jpg, "water bottle . pouch . zipper case . cardboard box .",
        box_threshold=0.16, text_threshold=0.16, with_depth=False,
    )
    assert captured["threshold"] == pytest.approx(0.16)
    assert any(h["label"] == "cardboard box" and h["score"] == 0.28 for h in hits_raw)


def test_ml_per_class_threshold_gt30_recall_gain():
    """在 30 帧真实 GT 上定量验证按类别阈值：收纳包召回 9.09% -> 66.67%，整体 Micro F1 显著提升。"""
    from collections import defaultdict
    from backend import ml
    from scripts import eval_det_gt as ev

    gt_path = os.path.join(ROOT, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl")
    det_path = os.path.join(ROOT, "results", "det_gdino_joint_gt30.jsonl")
    gt_rows = ev.load_jsonl(gt_path)
    det_rows = ev.load_jsonl(det_path)

    gt_by_cls = defaultdict(lambda: defaultdict(list))
    ign_by_img = defaultdict(list)
    for r in gt_rows:
        fn = r["file"]
        for b in r["boxes"]:
            lab = ev.normalize_label(b["label"])
            if lab == "其他":
                ign_by_img[fn].append(b["xyxy"])
            else:
                gt_by_cls[lab][fn].append(b["xyxy"])

    def _eval_mode(per_class: bool):
        det_by_cls = defaultdict(list)
        for r in det_rows:
            fn = r["file"]
            items = ml.filter_by_class_threshold(r["items"]) if per_class else [
                it for it in r["items"] if it["score"] >= 0.30
            ]
            for it in items:
                lab = ev.normalize_label(it["label"], set(gt_by_cls.keys()))
                det_by_cls[lab].append((it["score"], fn, it["box"]))
        per = {}
        tp_sum = fp_sum = gt_sum = 0
        for cls_name, gts in gt_by_cls.items():
            m = ev.prf_at_thr(det_by_cls[cls_name], gts, 0.5, 0.0, ign_by_img)
            per[cls_name] = m
            tp_sum += m["tp"]
            fp_sum += m["fp"]
            gt_sum += sum(len(v) for v in gts.values())
        p = tp_sum / max(tp_sum + fp_sum, 1)
        rec = tp_sum / max(gt_sum, 1)
        f1 = 2 * p * rec / max(p + rec, 1e-9)
        return per, {"p": p, "r": rec, "f1": f1}

    per_fixed, micro_fixed = _eval_mode(per_class=False)
    per_cls, micro_cls = _eval_mode(per_class=True)

    # 固定 0.30 下收纳包漏检 ~91%；按类别阈值下召回跃升至 66.7% (22/33)
    assert per_fixed["收纳包"]["recall"] < 0.10
    assert per_cls["收纳包"]["tp"] >= 20 and per_cls["收纳包"]["recall"] >= 0.60
    assert per_cls["收纳包"]["f1"] >= 0.55
    # 水瓶保持 50/50 满召回、0 FP
    assert per_cls["水瓶"]["tp"] == 50 and per_cls["水瓶"]["fp"] == 0
    # 整体 Micro F1 提升 >= +0.10
    assert micro_cls["f1"] - micro_fixed["f1"] >= 0.10


# ---------- Guard 1: Action Witness & Idempotent Undo (Trial by Trace + UndoBench) ----------

def test_action_witness_capture_and_idempotent_undo(tmp_path):
    """验证动作前状态见证落盘与确定性幂等回滚顺序（松爪 -> 缩臂 -> 逆序侧移 -> undo_verified）。"""
    from backend import action_witness as aw

    log_file = str(tmp_path / "witness.jsonl")
    arm = [195, -35]
    calls = []

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        calls.append((path, body))
        if path == "/state":
            return {"connected": True, "estop": False, "arm_pos": list(arm), "battery": 86,
                    "chassis_pos": [0.2, 0.0, 0.0], "chassis_yaw": 0.0, "queue": {"size": 0}}
        if path == "/arm":
            arm[0] += int(body["x_mm"])
            arm[1] += int(body["y_mm"])
        return {"ok": True}

    w = aw.capture_pre_action_witness(
        action_kind="auto_grasp",
        robot_state={"chassis_pos": [0.2, 0.0, 0.0], "chassis_yaw": 0.0,
                     "arm_pos": [75, 58], "gripper_status": "open", "battery": 86, "queue": {"size": 1}},
        z3_verdict={"ok": True, "status": "sat"},
        log_path=log_file,
    )
    assert w.z3_verdict_hash != "none" and w.queue_size == 1 and w.battery_pct == 86.0

    tracker = aw.WitnessTracker(w, log_path=log_file)
    tracker.mark_arm_extended(True)
    tracker.mark_gripper_closed(True)
    tracker.record_lateral("right", 0.35, 0.22)
    tracker.record_lateral("right", 0.20, 0.22)

    res1 = tracker.undo(fake_ctrl, reason="unit_test_fault", sleep_fn=lambda _: None)
    assert res1["ok"] is True and res1["undo_verified"] is True and res1["already_undone"] is False
    assert res1["net_lateral_residual_m"] == pytest.approx(0.0, abs=1e-4)
    # 回滚严格遵循：先松爪 -> 缩臂回 (75, 58) -> 逆序侧移 (先 -0.20 再 -0.35)
    step_kinds = [s["step"] for s in res1["steps_executed"]]
    assert step_kinds[0] == "open_gripper"
    assert step_kinds.index("retract_arm") < step_kinds.index("reverse_lateral")
    rev_moves = [s["dist_m"] for s in res1["steps_executed"] if s["step"] == "reverse_lateral"]
    assert rev_moves == [0.2, 0.35]
    assert arm == [75, 58]

    # 幂等验证：二次调用不发出任何硬件指令
    n_before = len(calls)
    res2 = tracker.undo(fake_ctrl, reason="unit_test_fault_again", sleep_fn=lambda _: None)
    assert res2["undo_verified"] is True and res2["already_undone"] is True
    assert len(calls) == n_before

    # JSONL 审计日志已同时落盘 witness 与 undo 记录
    lines = [json.loads(x) for x in open(log_file, encoding="utf-8").read().splitlines() if x.strip()]
    assert [r["event"] for r in lines] == ["pre_action_witness", "idempotent_undo"]


def test_auto_grasp_witness_and_gripper_failure_rollback(tmp_path):
    """验证机械爪未合拢时 auto_grasp 自动执行安全回滚，绝不半伸爪停机。"""
    import cv2
    import numpy as np
    from backend import auto_grasp as ag

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    arm = [75, 58]
    grabs = []

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 90,
                    "arm_pos": list(arm), "gripper_status": "open", "queue": {"size": 0}}
        if path == "/arm":
            arm[0] += int(body["x_mm"])
            arm[1] += int(body["y_mm"])
            return {"ok": True}
        if path == "/grab":
            grabs.append(body["action"])
            # 模拟闭合指令后真机回报仍为 open（夹爪未合拢故障）
            return {"ok": True, "gripper_status": "open"}
        return {"ok": True}

    def fake_detect(jpg, prompt, max_dist):
        return ([{
            "label": "pouch", "score": 0.82, "box": [280, 190, 360, 270],
            "dist_m": 0.26, "zone": "grasp_ready", "graspable": True, "est_width_cm": 12.0,
        }], [])

    ctrl = ag.AutoGraspController(
        ctrl_fn=fake_ctrl, frame_fn=lambda: fake_jpg, detect_fn=fake_detect,
        shot_dir=str(tmp_path / "grasp_undo"), root_dir=str(tmp_path),
        sleep_fn=lambda _: None,
    )
    st = ctrl.run(query="收纳包", prompt="pouch .", confirm_real=True, dry_run=False)
    assert st["status"] == "grasp_failed"
    assert st["witness"] is not None and st["witness"]["z3_verdict_hash"] != "none"
    assert st["undo"] is not None and st["undo"]["undo_verified"] is True
    # 故障回滚后机械臂必须回到安全零位 (75, 58) 且最后一次夹爪动作为 open
    assert arm == [75, 58]
    assert grabs[-1] == "open"


def test_obstacle_avoid_witness_and_shifted_lane_undo_verified(tmp_path):
    """验证绕障侧扇区堵死时 obstacle_avoid 产出动作前见证与 undo_verified=True 回滚记录。"""
    import cv2
    import numpy as np
    from backend import obstacle_avoid as oa

    _, buf = cv2.imencode(".jpg", np.full((360, 640, 3), 120, dtype=np.uint8))
    fake_jpg = buf.tobytes()

    blocked_scan = {
        "blocked": True, "depth_guard_triggered": False, "nearest_m": 0.60,
        "blocking": [{"label": "chair", "dist_m": 0.60, "box": [230, 120, 410, 290],
                      "x_left_m": -0.16, "x_right_m": 0.16, "est_width_cm": 34.0}],
        "side_objects": [], "sectors": {"left_m": 1.50, "center_m": 0.60, "right_m": 1.50},
    }

    def fake_ctrl(path, method="GET", body=None, timeout=20):
        if path == "/state":
            return {"connected": True, "mode": "real", "estop": False, "battery": 88,
                    "chassis_pos": [0.0, 0.0, 0.0], "chassis_yaw": 0.0, "queue": {"size": 0}}
        return {"ok": True}

    leg = oa.execute_avoid_forward_leg(
        total_dist_m=1.2, speed=0.28, cur_yaw=0.0,
        ctrl_fn=fake_ctrl, frame_fn=lambda: fake_jpg, scan_fn=lambda _: blocked_scan,
        shot_dir=str(tmp_path / "oa_wit"), root_dir=str(tmp_path),
        sleep_fn=lambda _: None,
    )
    assert leg["ok"] is False and leg["status"] == "blocked_by_obstacle"
    assert len(leg.get("witnesses") or []) == 1
    assert leg.get("undo") is not None and leg["undo"]["undo_verified"] is True
    assert leg["undo"]["net_lateral_residual_m"] == pytest.approx(0.0, abs=1e-4)


def test_eval_tidybot_openai_compat_client_and_think_strip(monkeypatch):
    """验证 eval_tidybot.py OpenAI 兼容客户端（适配 Betelgeuse Qwen4-35B-A3B）支持 completions、chat 回退与思维链剥离。"""
    import urllib.error
    from scripts import eval_tidybot as et

    assert et._strip_think_tags("<think>思考过程\n多行</think>\nPut bottles on table.") == "Put bottles on table."
    assert et._strip_think_tags("<think>截断未闭合") == "截断未闭合"

    # 1) completions 正常返回
    llm = et.OpenAICompatLLM("http://127.0.0.1:8088/v1", model_name="qwen4-35b-a3b", api_mode="auto")
    called = []

    def fake_post_ok(endpoint, payload):
        called.append((endpoint, payload))
        return {"choices": [{"text": ' "table")\npick_and_place("pill box", "nightstand")\n\nextra'}]}

    monkeypatch.setattr(llm, "_post_json", fake_post_ok)
    out = llm.gen('pick_and_place("water bottle",', max_new_tokens=64)
    assert called[0][0] == "/completions"
    assert '"table")' in out and "extra" not in out

    # 2) completions 报 404 时自动回退 /chat/completions 并剥离 <think>
    called.clear()

    def fake_post_fallback(endpoint, payload):
        called.append(endpoint)
        if endpoint == "/completions":
            raise urllib.error.HTTPError(url="http://x", code=404, msg="not found", hdrs=None, fp=None)
        return {"choices": [{"message": {"content": "<think>analyze</think>Put clothes in hamper."}}]}

    monkeypatch.setattr(llm, "_post_json", fake_post_fallback)
    out2 = llm.gen("Summary:", max_new_tokens=64)
    assert called == ["/completions", "/chat/completions"]
    assert out2 == "Put clothes in hamper."


def test_assess_frame_illumination_redline():
    """验证基于 5070 162 帧暗光消融标定的照度安全红线（luma < 20 触发 very_dark_stop 告警）。"""
    import io
    from PIL import Image
    from backend import ml

    def _make_jpg(val: int) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), (val, val, val)).save(buf, format="JPEG")
        return buf.getvalue()

    dark = ml.assess_frame_illumination(_make_jpg(8))
    assert dark["low_light_warning"] is True
    assert dark["status"] == "very_dark_stop"
    assert dark["mean_luma"] < ml.LOW_LIGHT_LUMA_REDLINE

    dim = ml.assess_frame_illumination(_make_jpg(35))
    assert dim["low_light_warning"] is False
    assert dim["status"] == "dim"

    ok = ml.assess_frame_illumination(_make_jpg(140))
    assert ok["low_light_warning"] is False
    assert ok["status"] == "ok"


def test_tidy_rules_openai_compat_and_fallback(monkeypatch):
    """验证 backend/ml.py tidy_rules 优先接入 LLM_API_BASE（Qwen4-35B），异常时安全回退规则归纳。"""
    import io
    import json as _json
    import urllib.request
    from backend import ml

    examples = [("矿泉水瓶", "餐桌"), ("药盒", "床头柜")]
    monkeypatch.setenv("LLM_API_BASE", "http://127.0.0.1:8088/v1")
    monkeypatch.setenv("LLM_MODEL_NAME", "qwen4-35b-a3b")
    monkeypatch.delenv("ENABLE_LLM", raising=False)

    class _FakeResp:
        def __init__(self, payload: dict):
            self._buf = _json.dumps(payload, ensure_ascii=False).encode("utf-8")

        def read(self):
            return self._buf

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    seen_urls = []

    def fake_urlopen(req, timeout=30.0):
        seen_urls.append(req.full_url)
        return _FakeResp({
            "choices": [{"message": {"content": "<think>归纳中</think>\n饮品放餐桌，常用药品放床头柜。"}}]
        })

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    res = ml.tidy_rules(examples)
    assert seen_urls == ["http://127.0.0.1:8088/v1/chat/completions"]
    assert res["rules"] == "饮品放餐桌，常用药品放床头柜。"
    assert "qwen4-35b-a3b" in res["model"]

    # 远端断开时优雅回退至规则归纳
    def fake_fail(req, timeout=30.0):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_fail)
    fb = ml.tidy_rules(examples)
    assert fb["model"] == "规则回退"
    assert "餐桌" in fb["rules"] and "床头柜" in fb["rules"]


def test_api_eval_surfaces_qwen4_and_5070_benchmarks(tmp_path, monkeypatch):
    """验证 /api/eval 接口透出最新 Qwen4-35B F3 全量实测与 5070 专项评测结果（仅隔离 DB，读取真实 results/）。"""
    monkeypatch.setattr(backend_db, "DB_PATH", str(tmp_path / "eval_api_test.db"))
    backend_db.init()
    client = TestClient(backend_app.app)
    _login(client, "admin", "admin123")
    r = client.get("/api/eval")
    assert r.status_code == 200, r.text
    data = r.json()
    assert "F3 TidyBot(96 · Qwen4-35B)" in data
    assert data["F3 TidyBot(96 · Qwen4-35B)"]["summarization_acc"] == 91.5
    assert "F3 中文场景(40 · Qwen4-35B)" in data
    assert data["F3 中文场景(40 · Qwen4-35B)"]["summarization_acc"] == 99.2
    assert "5070 12GB 显存互斥" in data
    assert "5070 暗光/模糊消融" in data







