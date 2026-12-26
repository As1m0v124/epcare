"""SQLite 数据库：用户/房间/地标/任务/告警/规则/审计。"""
import hashlib
import json
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB_PATH = os.environ.get("EPCARE_DB", os.path.join(ROOT, "db", "epcare.db"))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE, salt TEXT, pwd_hash TEXT,
  role TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS rooms(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE, note TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS landmarks(
  id INTEGER PRIMARY KEY, room_id INTEGER, name TEXT, tag_id TEXT, x REAL, y REAL, created TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, kind TEXT, payload TEXT, status TEXT, result TEXT,
  created_by TEXT, created TEXT, finished TEXT);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY, room_id INTEGER, kind TEXT, description TEXT, photo TEXT,
  status TEXT, created TEXT, resolved_by TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, household TEXT, examples TEXT, rules_text TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS rule_corrections(
  id INTEGER PRIMARY KEY, household TEXT, item TEXT, predicted_place TEXT,
  correct_place TEXT, seen_count INTEGER DEFAULT 1, promoted INTEGER DEFAULT 0,
  created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS rule_versions(
  id INTEGER PRIMARY KEY, household TEXT, version INTEGER, mapping_json TEXT,
  rules_text TEXT, canary_acc REAL, active INTEGER DEFAULT 0, note TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS tidy_layout(
  id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, zones TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tidy_rule_models(
  version_id INTEGER PRIMARY KEY, model TEXT);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts TEXT, user TEXT, action TEXT, detail TEXT);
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


def conn():
    c = sqlite3.connect(DB_PATH, timeout=5.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def hash_pwd(salt, pwd):
    return hashlib.pbkdf2_hmac("sha256", pwd.encode(), bytes.fromhex(salt), 120_000).hex()


def add_user(username, pwd, role):
    salt = os.urandom(8).hex()
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO users(username, salt, pwd_hash, role, created) VALUES(?,?,?,?,?)",
                  (username, salt, hash_pwd(salt, pwd), role, now()))


def check_user(username, pwd):
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not r:
        return None
    return dict(r) if hash_pwd(r["salt"], pwd) == r["pwd_hash"] else None


def audit(user, action, detail=""):
    with conn() as c:
        c.execute("INSERT INTO audit(ts, user, action, detail) VALUES(?,?,?,?)",
                  (now(), user, action, detail))


def init():
    with conn() as c:
        c.executescript(SCHEMA)
    add_user("admin", "admin123", "admin")
    add_user("caregiver1", "care123", "caregiver")
    add_user("family1", "family123", "family")
    with conn() as c:
        if c.execute("SELECT COUNT(*) n FROM rooms").fetchone()["n"] == 0:
            c.execute("INSERT INTO rooms(name, note, created) VALUES(?,?,?)",
                      ("客厅", "演示房间", now()))
            rid = c.execute("SELECT id FROM rooms WHERE name='客厅'").fetchone()["id"]
            for i, (name, tag) in enumerate([("沙发", "TAG-SOFA"), ("电视柜", "TAG-TV"), ("门口", "TAG-DOOR")]):
                c.execute("INSERT INTO landmarks(room_id, name, tag_id, x, y, created) VALUES(?,?,?,?,?,?)",
                          (rid, name, tag, i * 1.5, 0.0, now()))


if __name__ == "__main__":
    init()
    print("初始化完成:", DB_PATH)
