"""LEDGER 第一视角 3D 持久物体记忆账本单元测试（tests/test_object_ledger.py）。

覆盖：
1. 几何投影对称性（光轴正前、左偏/右偏符号、机器人旋转航向）
2. 同物 0.15 m 合并去重 vs 0.90 m 同类分离 vs 0.15 m 异类分离 + 中英同义词归一
3. 视锥消失状态翻转（连续 2 帧空检测翻转 moved_or_cleared，身后物体保持 present）
4. 超时 stale 与重新发现恢复 present
5. /api/ledger/* 与 /api/assistant 集成（含 ENABLE_LEDGER_3D 开关向后兼容）
"""
from __future__ import annotations

import math
import os
import sqlite3
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import app as backend_app  # noqa: E402
from backend import db  # noqa: E402
from backend import object_ledger as ol  # noqa: E402


@pytest.fixture()
def isolated_ledger(tmp_path):
    db_file = str(tmp_path / "ledger_unit.db")

    def _conn():
        c = sqlite3.connect(db_file, timeout=5.0)
        c.row_factory = sqlite3.Row
        return c

    return ol.ObjectLedger(conn_factory=_conn)


@pytest.fixture()
def authed_client(tmp_path, monkeypatch):
    db_file = str(tmp_path / "app_ledger.db")
    monkeypatch.setattr(db, "DB_PATH", db_file)
    db.init()
    client = TestClient(backend_app.app)
    r = client.post("/api/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    return client


def test_project_to_world_xy_symmetry():
    """验证正前方 u=0.5 投影为 (x+d, y)，左右偏角符号与右手系严格对称。"""
    center = ol.WorldObservation(
        label_zh="水瓶", score=0.9, robot_x_m=1.0, robot_y_m=0.5,
        robot_yaw_rad=0.0, dist_m=1.2, bbox_center_u_norm=0.5, hfov_rad=1.15,
    )
    assert ol.project_to_world_xy(center) == (2.2, 0.5)

    left = ol.WorldObservation(
        label_zh="水瓶", score=0.9, robot_x_m=0.0, robot_y_m=0.0,
        robot_yaw_rad=0.0, dist_m=1.0, bbox_center_u_norm=0.25, hfov_rad=1.15,
    )
    right = ol.WorldObservation(
        label_zh="水瓶", score=0.9, robot_x_m=0.0, robot_y_m=0.0,
        robot_yaw_rad=0.0, dist_m=1.0, bbox_center_u_norm=0.75, hfov_rad=1.15,
    )
    lx, ly = ol.project_to_world_xy(left)
    rx, ry = ol.project_to_world_xy(right)
    assert lx == rx and lx > 0.9
    assert ly > 0.0 and ry < 0.0
    assert math.isclose(ly, -ry, abs_tol=1e-3)

    # 机器人左转 90 deg（yaw = +pi/2）时，正前方物体应落在 +y 方向
    turned = ol.WorldObservation(
        label_zh="药盒", score=0.85, robot_x_m=0.0, robot_y_m=0.0,
        robot_yaw_rad=math.pi / 2.0, dist_m=1.5, bbox_center_u_norm=0.5,
    )
    tx, ty = ol.project_to_world_xy(turned)
    assert abs(tx) <= 1e-3 and math.isclose(ty, 1.5, abs_tol=1e-3)


def test_merge_same_and_split_far_or_diff_class(isolated_ledger):
    """同类 0.15 m 合并为同一 ID；同类 0.90 m 与异类 0.15 m 保持独立 ID。"""
    # 第 1 帧：水瓶在 (1.0, 0.0)
    r1 = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("水瓶", 0.85, 0.0, 0.0, 0.0, 1.0, 0.5, ts=100.0)],
        ts=100.0, verify_frustum=False,
    )
    assert len(r1["created_ids"]) == 1
    bottle_id = r1["created_ids"][0]

    # 第 2 帧：同义英文标签 water bottle 在 (1.15, 0.0)（距离 0.15 m <= 0.35 m）-> 必须合并
    r2 = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("water bottle", 0.91, 0.0, 0.0, 0.0, 1.15, 0.5, ts=105.0, label_en="water bottle")],
        ts=105.0, verify_frustum=False,
    )
    assert r2["created_ids"] == []
    assert r2["merged_ids"] == [bottle_id]
    obj = isolated_ledger.get_object(bottle_id)
    assert obj["obs_count"] == 2
    assert 1.0 < obj["x_m"] < 1.15

    # 第 3 帧：同类水瓶在 (1.95, 0.0)（距离约 0.90 m > 0.35 m）-> 必须独立新 ID
    r3 = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("水瓶", 0.80, 0.0, 0.0, 0.0, 1.95, 0.5, ts=110.0)],
        ts=110.0, verify_frustum=False,
    )
    assert len(r3["created_ids"]) == 1
    assert r3["created_ids"][0] != bottle_id

    # 第 4 帧：异类「收纳包」在 (1.10, 0.0)（距离第一个水瓶仅 ~0.05 m）-> 必须独立新 ID
    r4 = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("pouch", 0.78, 0.0, 0.0, 0.0, 1.10, 0.5, ts=115.0)],
        ts=115.0, verify_frustum=False,
    )
    assert len(r4["created_ids"]) == 1
    assert isolated_ledger.get_object(r4["created_ids"][0])["label_zh"] == "收纳包"
    assert len(isolated_ledger.list_objects()) == 3


def test_frustum_persistence_flip_and_behind_protection(isolated_ledger):
    """正前方 (1.0, 0.0) 连续 2 帧空检测翻转 moved_or_cleared；身后 (-1.0, 0.0) 保持 present。"""
    # 前方物体 (1.0, 0.0)
    r_front = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("电线", 0.88, 0.0, 0.0, 0.0, 1.0, 0.5, ts=200.0)],
        ts=200.0, verify_frustum=False,
    )
    front_id = r_front["created_ids"][0]

    # 身后物体 (-1.0, 0.0)：机器人朝向 pi 时在前方 1.0m 观测到
    r_back = isolated_ledger.ingest_frame(
        0.0, 0.0, math.pi,
        [ol.WorldObservation("药盒", 0.90, 0.0, 0.0, math.pi, 1.0, 0.5, ts=205.0)],
        ts=205.0, verify_frustum=False,
    )
    back_id = r_back["created_ids"][0]
    assert isolated_ledger.get_object(back_id)["x_m"] == -1.0

    # 机器人在 (0, 0, yaw=0) 面向前方提交第 1 帧空检测：miss_streak=1，尚未翻转
    m1 = isolated_ledger.ingest_frame(0.0, 0.0, 0.0, [], ts=210.0, verify_frustum=True)
    assert front_id in m1["missed_ids"]
    assert back_id not in m1["frustum_checked_ids"]
    assert m1["cleared_ids"] == []
    assert isolated_ledger.get_object(front_id)["status"] == "present"

    # 第 2 帧空检测：front_id 翻转为 moved_or_cleared，back_id 仍为 present
    m2 = isolated_ledger.ingest_frame(0.0, 0.0, 0.0, [], ts=215.0, verify_frustum=True)
    assert m2["cleared_ids"] == [front_id]
    front_rec = isolated_ledger.get_object(front_id)
    back_rec = isolated_ledger.get_object(back_id)
    assert front_rec["status"] == "moved_or_cleared"
    assert front_rec["cleared_ts"] == 215.0
    assert back_rec["status"] == "present"
    assert back_rec["miss_streak"] == 0

    # 自然语言问答确认状态
    q_wire = isolated_ledger.query_natural("电线收走了吗？")
    assert q_wire["matched"] is True
    assert "已移走/收走" in q_wire["reply"]
    q_pill = isolated_ledger.query_natural("药盒还在吗？")
    assert q_pill["matched"] is True
    assert "仍在位" in q_pill["reply"]


def test_stale_and_reactivation(isolated_ledger):
    """超时物体标记为 stale，再次观测后自动恢复 present。"""
    r = isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("收纳包", 0.82, 0.0, 0.0, 0.0, 1.2, 0.5, ts=1000.0)],
        ts=1000.0, verify_frustum=False,
    )
    oid = r["created_ids"][0]
    marked = isolated_ledger.refresh_stale(now_ts=10000.0, stale_after_s=3600.0)
    assert marked == 1
    assert isolated_ledger.get_object(oid)["status"] == "stale"

    # 再次在原处观测到 -> 恢复 present
    isolated_ledger.ingest_frame(
        0.0, 0.0, 0.0,
        [ol.WorldObservation("收纳包", 0.86, 0.0, 0.0, 0.0, 1.22, 0.5, ts=10050.0)],
        ts=10050.0, verify_frustum=False,
    )
    rec = isolated_ledger.get_object(oid)
    assert rec["status"] == "present"
    assert rec["obs_count"] == 2


def test_ledger_api_and_assistant_flag_compat(authed_client, monkeypatch):
    """验证 /api/ledger/* 全链路与 /api/assistant 在 ENABLE_LEDGER_3D 开关下的行为。"""
    # 写入一个水瓶观测
    resp = authed_client.post(
        "/api/ledger/observe",
        json={
            "robot_x_m": 0.0, "robot_y_m": 0.0, "robot_yaw_rad": 0.0,
            "observations": [
                {"label_zh": "水瓶", "score": 0.91, "dist_m": 1.35, "bbox_center_u_norm": 0.45}
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["created_ids"]) == 1
    oid = body["created_ids"][0]

    # 列表查询
    lst = authed_client.get("/api/ledger/objects")
    assert lst.status_code == 200
    assert lst.json()["count"] == 1
    assert lst.json()["counts"]["present"] == 1

    # 自然语言查询接口
    q = authed_client.get("/api/ledger/query", params={"q": "早上放的水瓶在哪"})
    assert q.status_code == 200
    assert q.json()["matched"] is True
    assert q.json()["recheck_obj_id"] == oid

    # 定向复巡航点规划接口
    rc = authed_client.post(f"/api/ledger/recheck/{oid}", json={"robot_x_m": 0.0, "robot_y_m": 0.0, "robot_yaw_rad": 0.0})
    assert rc.status_code == 200
    plan = rc.json()
    assert plan["ok"] is True
    assert any(s["action"] == "forward" for s in plan["steps"])
    assert plan["steps"][-1]["action"] == "photo"
    assert plan["saved_vs_full_patrol_ratio"] > 0.8

    # ENABLE_LEDGER_3D=0 时，「帮我找水瓶」保持原有 action=find 向后兼容
    monkeypatch.setenv("ENABLE_LEDGER_3D", "0")
    a_off = authed_client.get("/api/assistant", params={"q": "帮我找水瓶"})
    assert a_off.status_code == 200
    assert a_off.json()["action"] == "find"

    # ENABLE_LEDGER_3D=1 时，「水瓶在哪」优先由 LEDGER 3D 账本秒答
    monkeypatch.setenv("ENABLE_LEDGER_3D", "1")
    a_on = authed_client.get("/api/assistant", params={"q": "水瓶在哪"})
    assert a_on.status_code == 200
    assert a_on.json()["action"] == "ledger"
    assert a_on.json()["recheck_obj_id"] == oid


def test_ledger_real_frames_5070_report_valid():
    """验证 RTX 5070 18 张真实巡检图像序列 LEDGER 实测报告完整有效。"""
    import json

    rep_p = os.path.join(ROOT, "results", "ledger_real_frames_5070.json")
    assert os.path.exists(rep_p)
    rep = json.load(open(rep_p, encoding="utf-8"))
    s1 = rep["sequence_1_square_4laps_14frames"]
    s2 = rep["sequence_2_corridor_4snaps"]
    assert s1["frames_count"] == 14 and s1["raw_foreground_detections"] > 0
    assert s1["merged_events"] > 0 and s1["dedup_compression_ratio"] > 0.0
    assert s1["frustum_flip_probe"]["flip_verified"] is True
    assert s1["query_probe"]["elapsed_ms"] < 50.0
    assert s2["frames_count"] == 4 and s2["raw_foreground_detections"] > 0
    assert s2["frustum_flip_probe"]["flip_verified"] is True

