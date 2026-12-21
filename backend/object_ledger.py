"""LEDGER 第一视角持久 3D 物体记忆账本（backend/object_ledger.py）。

参考论文：LEDGER — Never Look Back: Understanding Persistence in 3D Object Memory
from Egocentric Videos (arXiv:2610.10538, MIT)。

核心能力：
1. 相机极坐标 (dist_m, bbox_center_u_norm) + 机器人世界位姿 (x_r, y_r, yaw_r)
   -> EP 锚点世界平面坐标 (X_w, Y_w, Z_w)；
2. 同类物体跨帧 3D 欧氏距离关联（<= 0.35 m 合并 + 指数移动平均坐标平滑），消除重复告警；
3. 视锥体持久性校验（Persistence Verification）：已知 present 物体落入当前相机视锥
   (dist in [0.45, 1.80] m, |bearing| <= 0.35 * hfov_rad) 但连续 2 帧未检出 ->
   自动翻转为 moved_or_cleared 并记录 cleared_ts；身后/视锥外物体不受影响；
4. 自然语言时空问答（"水瓶在哪" / "电线收走了吗"）+ 定向复巡航点规划。
"""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Callable, Iterable, Literal

from . import db

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CAMERA_FOV_LOCK_PATH = os.path.join(ROOT, "data", "ep_ranging", "camera_fov_lock.json")

ObjectStatus = Literal["present", "moved_or_cleared", "stale"]

DEFAULT_HFOV_RAD = 1.15
DEFAULT_MERGE_RADIUS_M = 0.35
DEFAULT_EMA_ALPHA = 0.35
DEFAULT_MISS_THRESHOLD = 2
DEFAULT_FRUSTUM_MIN_M = 0.45
DEFAULT_FRUSTUM_MAX_M = 1.80
DEFAULT_FRUSTUM_HALF_RATIO = 0.35
DEFAULT_STALE_AFTER_S = 7200.0
DEFAULT_FULL_PATROL_DIST_M = 19.0

# 规范化类别映射：将中英文/别名归一到统一的中文物体类别，避免不同检测器词表分裂 ID
LABEL_CANONICAL_MAP: dict[str, str] = {
    # 水瓶类
    "水瓶": "水瓶", "瓶子": "水瓶", "饮料瓶": "水瓶", "塑料瓶": "水瓶", "矿泉水瓶": "水瓶",
    "water bottle": "水瓶", "plastic bottle": "水瓶", "bottle": "水瓶", "beverage carton": "水瓶",
    # 收纳包类
    "收纳包": "收纳包", "小包": "收纳包", "拉链包": "收纳包", "包": "收纳包", "书包": "收纳包",
    "pouch": "收纳包", "zipper case": "收纳包", "storage bag": "收纳包", "backpack": "收纳包", "bag": "收纳包",
    # 纸箱/盒子类
    "纸箱": "纸箱", "纸盒": "纸箱", "箱子": "纸箱", "盒子": "纸箱", "快递箱": "纸箱",
    "收纳盒": "收纳盒", "收纳箱": "收纳盒",
    "cardboard box": "纸箱", "box": "纸箱", "carton": "纸箱", "storage box": "收纳盒",
    # 药盒类
    "药盒": "药盒", "药": "药盒", "药品": "药盒", "药瓶": "药盒",
    "pill box": "药盒", "medicine": "药盒",
    # 电线/插座类
    "电线": "电线", "充电线": "电线", "数据线": "电线", "线缆": "电线",
    "cable": "电线", "wire": "电线", "cord": "电线",
    "插座": "插座", "插线板": "插座", "power strip": "插座",
    # 拖鞋/鞋子
    "拖鞋": "拖鞋", "鞋子": "拖鞋", "鞋": "拖鞋",
    "slippers": "拖鞋", "slipper": "拖鞋", "shoe": "拖鞋", "shoes": "拖鞋",
    # 眼镜
    "眼镜": "眼镜", "老花镜": "眼镜", "glasses": "眼镜", "eyeglasses": "眼镜",
    # 水杯
    "水杯": "水杯", "杯子": "水杯", "纸杯": "水杯", "cup": "水杯", "mug": "水杯", "paper cup": "水杯",
    # 遥控器 / 手机 / 书 / 垃圾桶 / 椅子 / 地垫
    "遥控器": "遥控器", "remote control": "遥控器", "remote": "遥控器",
    "手机": "手机", "cell phone": "手机", "phone": "手机",
    "书": "书", "book": "书",
    "垃圾桶": "垃圾桶", "垃圾箱": "垃圾桶", "trash can": "垃圾桶", "bin": "垃圾桶",
    "椅子": "椅子", "chair": "椅子",
    "地垫": "地垫", "floor mat": "地垫", "mat": "地垫",
    "喷壶": "喷壶", "spray bottle": "喷壶",
    "脸盆": "脸盆", "basin": "脸盆",
    "拖把": "拖把", "mop": "拖把",
    "扫把": "扫把", "broom": "扫把",
}

STATUS_ZH = {
    "present": "在位",
    "moved_or_cleared": "已移走/收走",
    "stale": "超时未复核",
}


def load_camera_fov_lock(path: str = CAMERA_FOV_LOCK_PATH) -> dict:
    """读取 EP 相机水平视场角与视锥/关联锁定配置。"""
    default_cfg = {
        "hfov_rad": DEFAULT_HFOV_RAD,
        "bearing_sign": -1,
        "image_width_px": 640,
        "image_height_px": 360,
        "frustum": {
            "min_dist_m": DEFAULT_FRUSTUM_MIN_M,
            "max_dist_m": DEFAULT_FRUSTUM_MAX_M,
            "half_angle_ratio": DEFAULT_FRUSTUM_HALF_RATIO,
        },
        "association": {
            "merge_radius_m": DEFAULT_MERGE_RADIUS_M,
            "ema_alpha": DEFAULT_EMA_ALPHA,
            "miss_threshold": DEFAULT_MISS_THRESHOLD,
            "stale_after_s": DEFAULT_STALE_AFTER_S,
        },
    }
    if path and os.path.exists(path):
        try:
            loaded = json.load(open(path, encoding="utf-8"))
            if isinstance(loaded, dict):
                merged = dict(default_cfg)
                merged.update(loaded)
                return merged
        except Exception:
            pass
    return default_cfg


def canonical_label_zh(label: str) -> str:
    """将中英文类别或检测短语规范化为统一中文类别。"""
    raw = (label or "").strip()
    if not raw:
        return "未知物体"
    low = raw.lower().strip(" .")
    if low in LABEL_CANONICAL_MAP:
        return LABEL_CANONICAL_MAP[low]
    if raw in LABEL_CANONICAL_MAP:
        return LABEL_CANONICAL_MAP[raw]
    # 子串回退（长词优先，避免 "水瓶" 被单字抢先）
    for key in sorted(LABEL_CANONICAL_MAP.keys(), key=len, reverse=True):
        if len(key) >= 2 and key in low:
            return LABEL_CANONICAL_MAP[key]
    return raw


def _wrap_rad(rad: float) -> float:
    return (rad + math.pi) % (2.0 * math.pi) - math.pi


@dataclass(frozen=True)
class WorldObservation:
    label_zh: str
    score: float
    robot_x_m: float
    robot_y_m: float
    robot_yaw_rad: float
    dist_m: float
    bbox_center_u_norm: float     # 框中心归一化横坐标 [0.0, 1.0]，0.5 为光轴正中
    hfov_rad: float = DEFAULT_HFOV_RAD
    ts: float = 0.0
    task_id: int = 0
    photo_path: str = ""
    label_en: str = ""
    z_m: float = 0.0


def project_to_world_xy(obs: WorldObservation) -> tuple[float, float]:
    """将相机前向测距与水平像素偏角投射至 EP 锚点世界平面坐标 (X_w, Y_w)。"""
    # 图像右侧 u > 0.5 对应机器人顺时针偏角（负 yaw 增量，右手系 +x 向前 / +y 向左）
    bearing_rad = -(obs.bbox_center_u_norm - 0.5) * obs.hfov_rad
    world_angle = obs.robot_yaw_rad + bearing_rad
    wx = obs.robot_x_m + obs.dist_m * math.cos(world_angle)
    wy = obs.robot_y_m + obs.dist_m * math.sin(world_angle)
    return round(wx, 3), round(wy, 3)


def is_in_camera_frustum(
    obj_x_m: float,
    obj_y_m: float,
    robot_x_m: float,
    robot_y_m: float,
    robot_yaw_rad: float,
    hfov_rad: float = DEFAULT_HFOV_RAD,
    min_dist_m: float = DEFAULT_FRUSTUM_MIN_M,
    max_dist_m: float = DEFAULT_FRUSTUM_MAX_M,
    half_angle_ratio: float = DEFAULT_FRUSTUM_HALF_RATIO,
) -> tuple[bool, float, float]:
    """判断世界坐标 (obj_x_m, obj_y_m) 是否落入当前相机有效视锥内。

    返回 (in_frustum, dist_m, rel_bearing_rad)。
    """
    dx = float(obj_x_m) - float(robot_x_m)
    dy = float(obj_y_m) - float(robot_y_m)
    dist = math.hypot(dx, dy)
    if dist < min_dist_m or dist > max_dist_m:
        bearing = _wrap_rad(math.atan2(dy, dx) - float(robot_yaw_rad)) if dist > 1e-6 else 0.0
        return False, round(dist, 4), round(bearing, 4)
    bearing = _wrap_rad(math.atan2(dy, dx) - float(robot_yaw_rad))
    max_bearing = float(half_angle_ratio) * float(hfov_rad)
    return abs(bearing) <= max_bearing, round(dist, 4), round(bearing, 4)


def _format_ts_human(ts: float) -> str:
    if not ts or ts <= 0:
        return "未知时间"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))


def _infer_room_hint(c, wx: float, wy: float) -> str:
    """结合 rooms/landmarks 表，为世界坐标生成最近地标语义描述。"""
    try:
        rows = c.execute(
            "SELECT l.name AS lm_name, l.x AS lx, l.y AS ly, r.name AS room_name "
            "FROM landmarks l LEFT JOIN rooms r ON l.room_id = r.id"
        ).fetchall()
    except Exception:
        return ""
    best = None
    for r in rows:
        if r["lx"] is None or r["ly"] is None:
            continue
        d = math.hypot(wx - float(r["lx"]), wy - float(r["ly"]))
        if best is None or d < best[0]:
            best = (d, r["room_name"] or "", r["lm_name"] or "")
    if best is None or best[0] > 3.5:
        return ""
    d, rname, lname = best
    prefix = f"{rname}·" if rname else ""
    return f"{prefix}{lname}旁({d:.2f}m)"


class ObjectLedger:
    """SQLite 持久 3D 物体记忆账本。"""

    def __init__(
        self,
        conn_factory: Callable = db.conn,
        fov_lock_path: str = CAMERA_FOV_LOCK_PATH,
    ):
        self._conn_factory = conn_factory
        self._fov_lock_path = fov_lock_path

    def _cfg(self) -> dict:
        return load_camera_fov_lock(self._fov_lock_path)

    @contextmanager
    def _open_db(self):
        c = self._conn_factory()
        try:
            with c:
                yield c
        finally:
            try:
                c.close()
            except Exception:
                pass

    def ensure_tables(self, c) -> None:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS object_ledger(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              object_uid TEXT UNIQUE,
              label_zh TEXT NOT NULL,
              label_en TEXT DEFAULT '',
              status TEXT NOT NULL DEFAULT 'present',
              x_m REAL NOT NULL,
              y_m REAL NOT NULL,
              z_m REAL NOT NULL DEFAULT 0.0,
              room_hint TEXT DEFAULT '',
              score REAL DEFAULT 0.0,
              obs_count INTEGER DEFAULT 1,
              miss_streak INTEGER DEFAULT 0,
              first_seen_ts REAL NOT NULL,
              last_seen_ts REAL NOT NULL,
              cleared_ts REAL,
              last_task_id INTEGER DEFAULT 0,
              last_photo TEXT DEFAULT '',
              meta_json TEXT DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS object_observations(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              object_id INTEGER NOT NULL,
              label_zh TEXT NOT NULL,
              score REAL DEFAULT 0.0,
              wx_m REAL NOT NULL,
              wy_m REAL NOT NULL,
              wz_m REAL NOT NULL DEFAULT 0.0,
              dist_m REAL NOT NULL,
              bbox_u_norm REAL NOT NULL,
              robot_x_m REAL NOT NULL,
              robot_y_m REAL NOT NULL,
              robot_yaw_rad REAL NOT NULL,
              ts REAL NOT NULL,
              task_id INTEGER DEFAULT 0,
              photo_path TEXT DEFAULT '');
            CREATE INDEX IF NOT EXISTS idx_object_ledger_status ON object_ledger(status);
            CREATE INDEX IF NOT EXISTS idx_object_ledger_label ON object_ledger(label_zh);
            CREATE INDEX IF NOT EXISTS idx_object_obs_object_id ON object_observations(object_id);
            """
        )

    def ingest_frame(
        self,
        robot_x_m: float,
        robot_y_m: float,
        robot_yaw_rad: float,
        observations: Iterable[WorldObservation],
        ts: float | None = None,
        task_id: int = 0,
        photo_path: str = "",
        hfov_rad: float | None = None,
        merge_radius_m: float | None = None,
        ema_alpha: float | None = None,
        miss_threshold: int | None = None,
        verify_frustum: bool = True,
    ) -> dict:
        """摄入单帧（含 0 个或多个检测观测），完成跨帧去重融合与视锥消失校验。"""
        cfg = self._cfg()
        assoc = cfg.get("association", {})
        frustum = cfg.get("frustum", {})
        eff_hfov = float(hfov_rad if hfov_rad is not None else cfg.get("hfov_rad", DEFAULT_HFOV_RAD))
        eff_radius = float(merge_radius_m if merge_radius_m is not None else assoc.get("merge_radius_m", DEFAULT_MERGE_RADIUS_M))
        eff_alpha = float(ema_alpha if ema_alpha is not None else assoc.get("ema_alpha", DEFAULT_EMA_ALPHA))
        eff_miss_thr = int(miss_threshold if miss_threshold is not None else assoc.get("miss_threshold", DEFAULT_MISS_THRESHOLD))
        f_min = float(frustum.get("min_dist_m", DEFAULT_FRUSTUM_MIN_M))
        f_max = float(frustum.get("max_dist_m", DEFAULT_FRUSTUM_MAX_M))
        f_ratio = float(frustum.get("half_angle_ratio", DEFAULT_FRUSTUM_HALF_RATIO))

        frame_ts = float(ts if ts and ts > 0 else time.time())
        obs_list = list(observations)

        created_ids: list[int] = []
        merged_ids: list[int] = []
        matched_ids: set[int] = set()
        frustum_checked: list[int] = []
        missed_ids: list[int] = []
        cleared_ids: list[int] = []

        with self._open_db() as c:
            self.ensure_tables(c)
            existing_rows = [
                dict(r)
                for r in c.execute("SELECT * FROM object_ledger ORDER BY id ASC").fetchall()
            ]
            by_id = {r["id"]: r for r in existing_rows}

            # 1) 跨帧同类欧氏距离关联（<= merge_radius_m 合并并 EMA 平滑）
            for obs in obs_list:
                obs_ts = float(obs.ts if obs.ts and obs.ts > 0 else frame_ts)
                obs_task = int(obs.task_id or task_id or 0)
                obs_photo = obs.photo_path or photo_path or ""
                canon_zh = canonical_label_zh(obs.label_zh)
                wx, wy = project_to_world_xy(obs)
                wz = round(float(obs.z_m), 3)

                best_id = None
                best_dist = float("inf")
                for oid, row in by_id.items():
                    if oid in matched_ids:
                        continue
                    if row["label_zh"] != canon_zh:
                        continue
                    d = math.hypot(wx - float(row["x_m"]), wy - float(row["y_m"]))
                    if d <= eff_radius and d < best_dist:
                        best_dist = d
                        best_id = oid

                if best_id is not None:
                    row = by_id[best_id]
                    new_x = round((1.0 - eff_alpha) * float(row["x_m"]) + eff_alpha * wx, 3)
                    new_y = round((1.0 - eff_alpha) * float(row["y_m"]) + eff_alpha * wy, 3)
                    new_z = round((1.0 - eff_alpha) * float(row["z_m"]) + eff_alpha * wz, 3)
                    new_count = int(row["obs_count"]) + 1
                    new_score = round(max(float(row["score"]), float(obs.score)), 4)
                    hint = _infer_room_hint(c, new_x, new_y) or row["room_hint"]
                    c.execute(
                        """
                        UPDATE object_ledger
                        SET status='present', x_m=?, y_m=?, z_m=?, room_hint=?,
                            score=?, obs_count=?, miss_streak=0, last_seen_ts=?,
                            cleared_ts=NULL, last_task_id=?, last_photo=?
                        WHERE id=?
                        """,
                        (
                            new_x, new_y, new_z, hint, new_score, new_count,
                            obs_ts, obs_task, obs_photo, best_id,
                        ),
                    )
                    row.update({
                        "status": "present", "x_m": new_x, "y_m": new_y, "z_m": new_z,
                        "room_hint": hint, "score": new_score, "obs_count": new_count,
                        "miss_streak": 0, "last_seen_ts": obs_ts, "cleared_ts": None,
                    })
                    matched_ids.add(best_id)
                    merged_ids.append(best_id)
                    target_id = best_id
                else:
                    uid = f"obj_{uuid.uuid4().hex[:10]}"
                    hint = _infer_room_hint(c, wx, wy)
                    cur = c.execute(
                        """
                        INSERT INTO object_ledger(
                          object_uid, label_zh, label_en, status, x_m, y_m, z_m, room_hint,
                          score, obs_count, miss_streak, first_seen_ts, last_seen_ts,
                          cleared_ts, last_task_id, last_photo, meta_json
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            uid, canon_zh, obs.label_en or "", "present",
                            wx, wy, wz, hint, round(float(obs.score), 4),
                            1, 0, obs_ts, obs_ts, None, obs_task, obs_photo, "{}",
                        ),
                    )
                    target_id = int(cur.lastrowid)
                    by_id[target_id] = {
                        "id": target_id, "object_uid": uid, "label_zh": canon_zh,
                        "label_en": obs.label_en or "", "status": "present",
                        "x_m": wx, "y_m": wy, "z_m": wz, "room_hint": hint,
                        "score": round(float(obs.score), 4), "obs_count": 1,
                        "miss_streak": 0, "first_seen_ts": obs_ts, "last_seen_ts": obs_ts,
                        "cleared_ts": None,
                    }
                    matched_ids.add(target_id)
                    created_ids.append(target_id)

                c.execute(
                    """
                    INSERT INTO object_observations(
                      object_id, label_zh, score, wx_m, wy_m, wz_m, dist_m,
                      bbox_u_norm, robot_x_m, robot_y_m, robot_yaw_rad, ts, task_id, photo_path
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        target_id, canon_zh, round(float(obs.score), 4), wx, wy, wz,
                        round(float(obs.dist_m), 4), round(float(obs.bbox_center_u_norm), 4),
                        round(float(obs.robot_x_m), 4), round(float(obs.robot_y_m), 4),
                        round(float(obs.robot_yaw_rad), 5), obs_ts, obs_task, obs_photo,
                    ),
                )

            # 2) 视锥体消失校验（Persistence Verification）
            if verify_frustum:
                for oid, row in by_id.items():
                    if oid in matched_ids:
                        continue
                    if row["status"] != "present":
                        continue
                    in_f, _d, _b = is_in_camera_frustum(
                        row["x_m"], row["y_m"],
                        robot_x_m, robot_y_m, robot_yaw_rad,
                        hfov_rad=eff_hfov,
                        min_dist_m=f_min, max_dist_m=f_max, half_angle_ratio=f_ratio,
                    )
                    if not in_f:
                        continue
                    frustum_checked.append(oid)
                    new_miss = int(row["miss_streak"]) + 1
                    missed_ids.append(oid)
                    if new_miss >= eff_miss_thr:
                        c.execute(
                            "UPDATE object_ledger SET status='moved_or_cleared', miss_streak=?, cleared_ts=? WHERE id=?",
                            (new_miss, frame_ts, oid),
                        )
                        cleared_ids.append(oid)
                    else:
                        c.execute(
                            "UPDATE object_ledger SET miss_streak=? WHERE id=?",
                            (new_miss, oid),
                        )

        return {
            "ingested": len(obs_list),
            "created_ids": created_ids,
            "merged_ids": merged_ids,
            "frustum_checked_ids": frustum_checked,
            "missed_ids": missed_ids,
            "cleared_ids": cleared_ids,
            "ts": frame_ts,
        }

    def match_observation(self, obs: WorldObservation, since: str | None = None,
                          now_ts: float | None = None) -> dict | None:
        """Find a single recent same-class object near the new position, without ingesting it."""
        assoc = self._cfg().get("association", {})
        radius = float(assoc.get("merge_radius_m", DEFAULT_MERGE_RADIUS_M))
        now = time.time() if now_ts is None else now_ts
        cutoff = now - float(assoc.get("stale_after_s", DEFAULT_STALE_AFTER_S))
        if since:
            cutoff = max(cutoff, time.mktime(time.strptime(since, "%Y-%m-%dT%H:%M:%S")))
        x, y = project_to_world_xy(obs)
        with self._open_db() as c:
            self.ensure_tables(c)
            rows = c.execute(
                "SELECT id,object_uid,x_m,y_m,obs_count,last_seen_ts FROM object_ledger WHERE status='present' AND label_zh=? "
                "AND last_seen_ts BETWEEN ? AND ? AND miss_streak=0",
                (canonical_label_zh(obs.label_zh), cutoff, now),
            )
            match = None
            for row in rows:
                offset = math.hypot(row["x_m"] - x, row["y_m"] - y)
                if offset <= radius:
                    if match is not None:
                        return None
                    match = {"id": row["id"], "offset_m": round(offset, 3),
                             "revision": (row["object_uid"], row["obs_count"], row["last_seen_ts"])}
        return match

    def refresh_stale(self, now_ts: float | None = None, stale_after_s: float | None = None) -> int:
        """将超过阈值久未复核的 present 物体标记为 stale。"""
        cfg = self._cfg()
        thr = float(
            stale_after_s
            if stale_after_s is not None
            else cfg.get("association", {}).get("stale_after_s", DEFAULT_STALE_AFTER_S)
        )
        t_now = float(now_ts if now_ts is not None else time.time())
        cutoff = t_now - thr
        with self._open_db() as c:
            self.ensure_tables(c)
            cur = c.execute(
                "UPDATE object_ledger SET status='stale' WHERE status='present' AND last_seen_ts < ?",
                (cutoff,),
            )
            return int(cur.rowcount)

    def _enrich_row(self, row: dict) -> dict:
        out = dict(row)
        out["status_zh"] = STATUS_ZH.get(out.get("status", ""), out.get("status", ""))
        out["first_seen_str"] = _format_ts_human(out.get("first_seen_ts", 0))
        out["last_seen_str"] = _format_ts_human(out.get("last_seen_ts", 0))
        out["cleared_str"] = _format_ts_human(out["cleared_ts"]) if out.get("cleared_ts") else None
        return out

    def list_objects(
        self,
        status: str | None = None,
        label: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if status and status in ("present", "moved_or_cleared", "stale"):
            clauses.append("status=?")
            params.append(status)
        if label:
            canon = canonical_label_zh(label)
            clauses.append("(label_zh=? OR label_en LIKE ?)")
            params.extend([canon, f"%{label}%"])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM object_ledger {where} ORDER BY last_seen_ts DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self._open_db() as c:
            self.ensure_tables(c)
            rows = [self._enrich_row(dict(r)) for r in c.execute(sql, params).fetchall()]
        return rows

    def get_object(self, obj_id: int, include_observations: bool = True) -> dict | None:
        with self._open_db() as c:
            self.ensure_tables(c)
            r = c.execute("SELECT * FROM object_ledger WHERE id=?", (int(obj_id),)).fetchone()
            if not r:
                return None
            item = self._enrich_row(dict(r))
            if include_observations:
                obs_rows = c.execute(
                    "SELECT * FROM object_observations WHERE object_id=? ORDER BY ts DESC LIMIT 30",
                    (int(obj_id),),
                ).fetchall()
                item["observations"] = [dict(x) for x in obs_rows]
            return item

    def delete_object(self, obj_id: int) -> bool:
        with self._open_db() as c:
            self.ensure_tables(c)
            c.execute("DELETE FROM object_observations WHERE object_id=?", (int(obj_id),))
            cur = c.execute("DELETE FROM object_ledger WHERE id=?", (int(obj_id),))
            return cur.rowcount > 0

    def extract_target_label(self, q: str) -> str | None:
        """从自然语言问句中抽取目标物体规范类别。"""
        text = (q or "").strip()
        low = text.lower()
        for key in sorted(LABEL_CANONICAL_MAP.keys(), key=len, reverse=True):
            if key in text or key in low:
                return LABEL_CANONICAL_MAP[key]
        # 若账本中已有自定义类别，也做一次直接匹配
        with self._open_db() as c:
            self.ensure_tables(c)
            labels = [r["label_zh"] for r in c.execute("SELECT DISTINCT label_zh FROM object_ledger").fetchall()]
        for lb in sorted(labels, key=len, reverse=True):
            if lb and lb in text:
                return lb
        return None

    def query_natural(self, q: str, now_ts: float | None = None) -> dict:
        """回答跨回合时空问答（例如「早上放的水瓶在哪」「电线收走了吗」）。"""
        t0 = time.perf_counter()
        text = (q or "").strip()
        target = self.extract_target_label(text)
        is_cleared_q = any(k in text for k in ("收走", "拿走", "清理", "移走", "还在吗", "还在不在", "不见"))
        intent = "check_cleared" if is_cleared_q else "locate"

        if target:
            matches = self.list_objects(label=target, limit=20)
        elif any(k in text for k in ("账本", "物体记忆", "3d记忆", "3D记忆", "有什么物体", "所有物体")):
            matches = self.list_objects(limit=20)
        else:
            matches = []

        # 排序：present 优先于 stale 优先于 moved_or_cleared，其次按最近观测时间降序
        prio = {"present": 0, "stale": 1, "moved_or_cleared": 2}
        matches.sort(key=lambda r: (prio.get(r["status"], 9), -float(r["last_seen_ts"])))
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if not matches:
            return {
                "matched": False,
                "query": text,
                "target_label": target,
                "intent": intent,
                "objects": [],
                "best": None,
                "recheck_obj_id": None,
                "reply": f"3D 物体账本中暂无「{target or text}」的观测记录，可派 EP 前往巡检定位。",
                "elapsed_ms": elapsed_ms,
            }

        best = matches[0]
        loc_desc = f"坐标 ({best['x_m']:.2f}m, {best['y_m']:.2f}m)"
        if best.get("room_hint"):
            loc_desc = f"{best['room_hint']}，{loc_desc}"
        seen_t = best["last_seen_str"]

        if best["status"] == "present":
            if intent == "check_cleared":
                reply = (
                    f"「{best['label_zh']}」目前仍在位（未收走），位于{loc_desc}，"
                    f"最近观测 {seen_t}（累计观测 {best['obs_count']} 次）。可一键派 EP 定向复巡核实。"
                )
            else:
                reply = (
                    f"「{best['label_zh']}」当前在位，位于{loc_desc}，"
                    f"最近看到于 {seen_t}（累计 {best['obs_count']} 次观测）。可点击定向复巡直接前往。"
                )
        elif best["status"] == "moved_or_cleared":
            clr_t = best.get("cleared_str") or seen_t
            reply = (
                f"「{best['label_zh']}」已在 {clr_t} 经视锥复核确认【已移走/收走】"
                f"（原记录位置：{loc_desc}，原最后可见于 {seen_t}）。如需再确认可定向复巡原位。"
            )
        else:
            reply = (
                f"「{best['label_zh']}」最近记录于{loc_desc}（{seen_t}），"
                f"当前状态为【超时未复核】，建议派 EP 定向复巡确认是否仍在原地。"
            )

        return {
            "matched": True,
            "query": text,
            "target_label": target or best["label_zh"],
            "intent": intent,
            "objects": matches,
            "best": best,
            "recheck_obj_id": best["id"],
            "reply": reply,
            "elapsed_ms": elapsed_ms,
        }

    def build_recheck_route(
        self,
        obj_id: int,
        robot_x_m: float = 0.0,
        robot_y_m: float = 0.0,
        robot_yaw_rad: float = 0.0,
        standoff_m: float = 0.55,
        speed: float = 0.30,
        turn_speed: float = 60.0,
    ) -> dict | None:
        """基于目标 3D 坐标生成直奔该物体的定向复巡路线步骤（兼容 /api/tasks/run_route）。"""
        obj = self.get_object(obj_id, include_observations=False)
        if not obj:
            return None
        dx = float(obj["x_m"]) - float(robot_x_m)
        dy = float(obj["y_m"]) - float(robot_y_m)
        direct_dist = math.hypot(dx, dy)
        target_angle = math.atan2(dy, dx) if direct_dist > 1e-4 else float(robot_yaw_rad)
        delta_rad = _wrap_rad(target_angle - float(robot_yaw_rad))
        delta_deg = round(math.degrees(delta_rad), 1)

        steps: list[dict] = []
        if abs(delta_deg) >= 3.0:
            steps.append({
                "action": "turn_left" if delta_deg > 0 else "turn_right",
                "value": round(abs(delta_deg), 1),
                "turn_speed": float(turn_speed),
            })
        travel_m = max(0.0, round(direct_dist - float(standoff_m), 2))
        if travel_m >= 0.05:
            steps.append({
                "action": "forward",
                "value": travel_m,
                "speed": float(speed),
            })
        steps.append({"action": "photo"})

        saved_ratio = round(max(0.0, 1.0 - (travel_m / DEFAULT_FULL_PATROL_DIST_M)), 4)
        return {
            "object_id": obj["id"],
            "label_zh": obj["label_zh"],
            "status": obj["status"],
            "target_xy_m": [obj["x_m"], obj["y_m"]],
            "robot_pose": {
                "x_m": round(float(robot_x_m), 3),
                "y_m": round(float(robot_y_m), 3),
                "yaw_rad": round(float(robot_yaw_rad), 4),
            },
            "direct_dist_m": round(direct_dist, 3),
            "travel_dist_m": travel_m,
            "standoff_m": float(standoff_m),
            "turn_deg": delta_deg,
            "saved_vs_full_patrol_ratio": saved_ratio,
            "steps": steps,
        }


def observations_from_detections(
    items: Iterable[dict],
    robot_x_m: float,
    robot_y_m: float,
    robot_yaw_rad: float,
    img_w: int = 640,
    img_h: int = 360,
    hfov_rad: float | None = None,
    ts: float = 0.0,
    task_id: int = 0,
    photo_path: str = "",
    row_to_dist_fn: Callable[[float], float | None] | None = None,
) -> list[WorldObservation]:
    """将 /api/tasks/find 或 ml.detect 输出的检测框列表转为 WorldObservation 列表。"""
    cfg = load_camera_fov_lock()
    eff_hfov = float(hfov_rad if hfov_rad is not None else cfg.get("hfov_rad", DEFAULT_HFOV_RAD))
    w = max(1, int(img_w))
    out: list[WorldObservation] = []
    for it in items:
        box = it.get("box")
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        x1, y1, x2, y2 = [float(v) for v in box]
        dist_m = it.get("dist_m")
        if dist_m is None and row_to_dist_fn is not None:
            # 优先使用掩码底边接触点（若由 DART 提供），否则使用框底边 y2
            contact = it.get("mask_contact_px")
            v_px = float(contact[1]) if (isinstance(contact, (list, tuple)) and len(contact) == 2) else y2
            dist_m = row_to_dist_fn(v_px)
        if dist_m is None or not (0.05 < float(dist_m) < 12.0):
            continue
        contact = it.get("mask_contact_px")
        if isinstance(contact, (list, tuple)) and len(contact) == 2:
            u_norm = max(0.0, min(1.0, float(contact[0]) / w))
        else:
            u_norm = max(0.0, min(1.0, ((x1 + x2) * 0.5) / w))
        raw_label = str(it.get("label_zh") or it.get("label") or "").strip()
        out.append(
            WorldObservation(
                label_zh=canonical_label_zh(raw_label),
                score=float(it.get("score", 0.0)),
                robot_x_m=float(robot_x_m),
                robot_y_m=float(robot_y_m),
                robot_yaw_rad=float(robot_yaw_rad),
                dist_m=float(dist_m),
                bbox_center_u_norm=u_norm,
                hfov_rad=eff_hfov,
                ts=float(ts),
                task_id=int(task_id),
                photo_path=str(photo_path),
                label_en=str(it.get("label") or ""),
            )
        )
    return out
