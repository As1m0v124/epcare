"""测距标定共享模块（Mac :8000 / 5070 :8010 / 离线脚本共用一套公式）。

标定文件：data/ep_ranging/calibration_lock.json
  B: 地平面几何  Z = a_B / (v - y_h)      （v = 框底边/地面接触点行号）
  C: 逆深度线性  1/Z = a_C * disp + b_C   （disp = Depth Anything V2 相对深度）
  hybrid: Z_hat = alpha*Z_B + (1-alpha)*Z_C
"""
import hashlib
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCK_PATH = os.path.join(ROOT, "data", "ep_ranging", "calibration_lock.json")

DEFAULT_LOCK = {
    "version": "builtin",
    "method_b": {"a": 90.1205, "y_h": -12.0, "absrel": 0.0304},
    "method_c": {"a": 0.84908, "b": 0.032706, "absrel": 0.0321},
    "alpha_fuse": 1.0,
    "dataset": {"files": 9, "points": 9, "sha256": ""},
}

# 不同地面的测距残差标准差（米），用于安全下界（数据来自 9 张瓷砖实测，其它为保守估计）
SURFACE_SIGMA = {"tile": 0.035, "wood": 0.045, "carpet": 0.060}


def load_lock():
    if os.path.exists(LOCK_PATH):
        try:
            d = json.load(open(LOCK_PATH, encoding="utf-8"))
            return {**DEFAULT_LOCK, **d}
        except Exception:
            pass
    return dict(DEFAULT_LOCK)


def row_to_distance(v_px, lock=None):
    """方法 B：Z = a/(v - y_h)。v 太小（贴近地平线）时返回 None。"""
    d = lock or load_lock()
    a = float(d["method_b"]["a"]); y_h = float(d["method_b"]["y_h"])
    den = float(v_px) - y_h
    if den <= 1.0:
        return None
    z = a / den
    return z if 0.05 < z < 20 else None


def depth_to_distance(disp, lock=None):
    """方法 C：1/Z = a*disp + b。"""
    d = lock or load_lock()
    a = float(d["method_c"]["a"]); b = float(d["method_c"]["b"])
    inv = a * float(disp) + b
    if inv <= 1e-4:
        return None
    z = 1.0 / inv
    return z if 0.05 < z < 20 else None


def fuse(z_b, z_c, alpha=None, lock=None):
    d = lock or load_lock()
    a = float(d.get("alpha_fuse", 0.6)) if alpha is None else float(alpha)
    if z_b and z_c:
        return a * z_b + (1 - a) * z_c
    return z_b or z_c


def safe_distance(z_hat, surface="tile", k=2.0):
    """安全下界：Z_hat - k*sigma(surface)。"""
    if z_hat is None:
        return None
    sigma = SURFACE_SIGMA.get(surface, 0.05)
    return max(0.0, z_hat - k * sigma)


def dataset_sha256(csv_path, images_dir=None):
    h = hashlib.sha256()
    if os.path.exists(csv_path):
        h.update(open(csv_path, "rb").read())
    if images_dir and os.path.isdir(images_dir):
        for fn in sorted(os.listdir(images_dir)):
            if fn.endswith(".jpg"):
                h.update(fn.encode())
                h.update(open(os.path.join(images_dir, fn), "rb").read())
    return h.hexdigest()


def write_lock(method_b, method_c=None, alpha_fuse=None, dataset=None):
    """写入标定文件（调用方负责先跑金丝雀校验）。"""
    cur = load_lock()
    doc = {
        "version": cur.get("version", "0"),
        "method_b": {"a": round(float(method_b["a"]), 4),
                     "y_h": round(float(method_b["y_h"]), 2),
                     "absrel": method_b.get("absrel")},
        "method_c": {**cur.get("method_c", {}), **(method_c or {})},
        "alpha_fuse": alpha_fuse if alpha_fuse is not None else cur.get("alpha_fuse", 1.0),
        "dataset": dataset or cur.get("dataset", {}),
    }
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    json.dump(doc, open(LOCK_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return doc
