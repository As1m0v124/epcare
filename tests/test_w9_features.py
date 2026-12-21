"""W9 无小车周工程收口与新增模块回归测试（tests/test_w9_features.py）。

覆盖：
1. 洁净克隆防回归：无 third_party/tidybot/benchmark 时 scripts/eval_tidybot.py 正常导入；
2. SAM3 延迟口径对齐：results/dart_5070_ablation_summary.json (398.6 ms) 与核心文档一致；
3. 纯 CPU 多帧去重（backend/frame_dedup.py）；
4. 纯 CPU 4x3 12 宫格图鉴与暗光红线统计（backend/contact_sheet.py）；
5. 局域网安全卫生模块（常量时间比对、CORS 收敛、登录滑窗限流、仓库审计）；
6. 后端新端点与安全响应头（/api/patrol/contact-sheet, /api/patrol/dedup-preview,
   /api/security/hygiene, /api/eval-hub/test-illumination, HTTP 429 限流）；
7. W9 真机 5 轮编排脚本（--dry-run-sim 离线验证不产生假真机文件 + 安全前置拦截）。
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import app as backend_app
from backend import contact_sheet, db as backend_db, frame_dedup, security_hygiene
from scripts import real_robot_w9_runner


def _make_pattern_jpg(kind: str, luma: int = 120, size=(160, 90)) -> bytes:
    im = Image.new("RGB", size, (luma, luma, luma))
    dr = ImageDraw.Draw(im)
    if kind == "bars_v":
        for x in range(0, size[0], 16):
            dr.rectangle([x, 0, x + 7, size[1]], fill=(min(255, luma + 70), luma, max(0, luma - 50)))
    elif kind == "bars_h":
        for y in range(0, size[1], 12):
            dr.rectangle([0, y, size[0], y + 5], fill=(max(0, luma - 50), min(255, luma + 70), luma))
    elif kind == "diag":
        dr.polygon([(0, 0), (size[0], 0), (0, size[1])], fill=(min(255, luma + 90), 40, 40))
    elif kind == "circle":
        dr.ellipse([20, 10, size[0] - 20, size[1] - 10], fill=(220, 220, 40))
    elif kind == "checker":
        for x in range(0, size[0], 20):
            for y in range(0, size[1], 15):
                if ((x // 20) + (y // 15)) % 2 == 0:
                    dr.rectangle([x, y, x + 19, y + 14], fill=(240, 240, 240))
    elif kind == "box_left":
        dr.rectangle([8, 12, 65, 80], fill=(245, 245, 245))
    elif kind == "box_right":
        dr.rectangle([95, 12, 152, 80], fill=(245, 245, 245))
    elif kind == "solid":
        pass
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_eval_tidybot_clean_clone_import_without_benchmark(tmp_path):
    """洁净克隆中无 third_party/tidybot 时，导入 scripts/eval_tidybot.py 不应抛 ModuleNotFoundError。"""
    probe = (
        "import importlib.abc, sys, os\n"
        "class BlockThirdParty(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname in ('benchmark', 'torch', 'transformers'):\n"
        "            raise ModuleNotFoundError(f'blocked in clean-clone test: {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, BlockThirdParty())\n"
        f"sys.path.insert(0, {ROOT!r})\n"
        "import scripts.eval_tidybot as et\n"
        "assert hasattr(et, 'OpenAICompatLLM')\n"
        "assert hasattr(et, '_load_benchmark')\n"
        "try:\n"
        "    et._load_benchmark()\n"
        "    raise AssertionError('expected ImportError when benchmark missing')\n"
        "except ImportError:\n"
        "    pass\n"
        "print('CLEAN_CLONE_IMPORT_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "CLEAN_CLONE_IMPORT_OK" in proc.stdout


def test_sam3_latency_aligned_with_ablation_json():
    """SAM3 1008px 全集基准平均延迟 398.6 ms 应与主汇报文档一致。"""
    ablation_path = os.path.join(ROOT, "results", "dart_5070_ablation_summary.json")
    data = json.load(open(ablation_path, encoding="utf-8"))
    runs = data.get("gt30_arms") or []
    best = [r for r in runs if r.get("name") == "dart_5070_1008_canon_official"]
    assert best, "missing dart_5070_1008_canon_official in dart_5070_ablation_summary.json"
    avg_ms = float(best[0]["avg_ms"])
    assert avg_ms == pytest.approx(398.6, abs=0.1)

    for rel in (
        "docs/progress_report_20261215.md",
        "docs/feishu_progress_20261213.md",
        "docs/technical_report_draft.md",
        "docs/real_robot_validation_checklist.md",
        "docs/worklog.md",
    ):
        txt = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        assert "398.6" in txt, f"{rel} should reference canonical 398.6 ms avg latency"


def test_frame_dedup_stream_and_batch(tmp_path):
    """纯 CPU 64-bit dHash 流式与批处理去重应准确剔除静止重复帧并保留显著变化/照度突变帧。"""
    f_bars_v = _make_pattern_jpg("bars_v", luma=120)
    f_bars_h = _make_pattern_jpg("bars_h", luma=120)
    f_dark = _make_pattern_jpg("bars_h", luma=8)

    h1, l1 = frame_dedup.compute_dhash64(f_bars_v)
    h2, _ = frame_dedup.compute_dhash64(f_bars_v)
    h3, _ = frame_dedup.compute_dhash64(f_bars_h)
    assert frame_dedup.hamming_distance64(h1, h2) == 0
    assert frame_dedup.hamming_distance64(h1, h3) > 6
    assert l1 > 60

    dedup = frame_dedup.FrameDeduplicator(max_hamming=6, min_luma_delta=5.0, max_skip_streak=3)
    assert dedup.check(f_bars_v)["reason"] == "first_frame"
    assert dedup.check(f_bars_v)["keep"] is False
    assert dedup.check(f_bars_v)["keep"] is False
    assert dedup.check(f_bars_v)["keep"] is False
    # 达到 max_skip_streak=3 后心跳保底保留
    assert dedup.check(f_bars_v)["reason"] == "heartbeat_keep"
    # 结构变化保留
    assert dedup.check(f_bars_h)["reason"] == "visual_change"
    # 亮度突变（暗光场景）保留
    r_dark = dedup.check(f_dark)
    assert r_dark["keep"] is True and r_dark["reason"] in ("luma_shift", "visual_change")
    assert dedup.stats()["skipped"] == 3

    # 批处理去重 + 均匀抽样
    paths = []
    specs = [
        ("01_v.jpg", "bars_v", 120),
        ("02_v_dup.jpg", "bars_v", 120),
        ("03_v_dup2.jpg", "bars_v", 120),
        ("04_h.jpg", "bars_h", 120),
        ("05_diag.jpg", "diag", 120),
        ("06_circle.jpg", "circle", 120),
        ("07_checker.jpg", "checker", 120),
    ]
    for fn, kind, luma in specs:
        p = tmp_path / fn
        p.write_bytes(_make_pattern_jpg(kind, luma=luma))
        paths.append(str(p))

    batch = frame_dedup.deduplicate_image_paths(paths, max_hamming=6, max_keep=3)
    assert batch["total"] == 7
    assert batch["dropped_count"] == 2
    assert batch["kept_count"] == 5
    assert batch["sampled_count"] == 3


def test_contact_sheet_12grid_generation_and_dark_badge(tmp_path):
    """4x3 12 宫格图鉴应产出合法 JPEG 并准确计数暗光红线帧（luma < 20）。"""
    specs = [
        ("f01.jpg", "bars_v", 120),
        ("f02_dup.jpg", "bars_v", 120),
        ("f03_dup.jpg", "bars_v", 120),
        ("f04.jpg", "bars_h", 120),
        ("f05.jpg", "diag", 130),
        ("f06.jpg", "circle", 110),
        ("f07.jpg", "checker", 100),
        ("f08.jpg", "box_left", 95),
        ("f09.jpg", "box_right", 95),
        ("f10_dark.jpg", "solid", 8),
        ("f11_dim.jpg", "solid", 36),
    ]
    paths = []
    for fn, kind, luma in specs:
        p = tmp_path / fn
        p.write_bytes(_make_pattern_jpg(kind, luma=luma))
        paths.append(str(p))

    jpg, meta = contact_sheet.build_12grid_contact_sheet(paths, title="Test 12-Grid", dedup=True, max_hamming=6)
    assert len(jpg) > 2000
    im = Image.open(io.BytesIO(jpg))
    assert im.size == (4 * 320 + 5 * 12, 54 + 3 * 180 + 4 * 12)
    assert meta["total_input"] == len(specs)
    assert meta["dropped_duplicates"] >= 2
    assert meta["dark_frames"] >= 1
    assert meta["displayed"] <= 12


def test_security_hygiene_helpers_and_repo_audit():
    """局域网安全卫生工具与本仓库自检应全量通过（0 fail）。"""
    assert security_hygiene.constant_time_key_match("secret-123", "secret-123") is True
    assert security_hygiene.constant_time_key_match("secret-124", "secret-123") is False
    assert security_hygiene.constant_time_key_match("", "secret-123") is False

    default_cors = security_hygiene.parse_allowed_cors_origins("")
    assert "http://127.0.0.1:8000" in default_cors
    assert "*" not in default_cors
    custom_cors = security_hygiene.parse_allowed_cors_origins("http://192.168.1.5:8000/, http://10.0.0.2:8000")
    assert custom_cors == ["http://192.168.1.5:8000", "http://10.0.0.2:8000"]

    rl = security_hygiene.LoginRateLimiter(max_failures=3, window_s=60.0)
    assert rl.is_blocked("1.2.3.4", now=100.0)[0] is False
    for i in range(3):
        rl.record_failure("1.2.3.4", now=100.0 + i)
    blocked, retry_s = rl.is_blocked("1.2.3.4", now=105.0)
    assert blocked is True and retry_s > 0
    rl.record_success("1.2.3.4")
    assert rl.is_blocked("1.2.3.4", now=106.0)[0] is False

    audit = security_hygiene.audit_lan_security(ROOT)
    assert audit["ok"] is True, f"LAN security audit failed: {audit}"
    assert audit["fail_count"] == 0


def test_w9_backend_endpoints_security_contact_sheet_and_illumination(tmp_path, monkeypatch):
    """验证 W9 后端安全头、登录限流、12 宫格图鉴、去重预览、安全自检与暗光红线接口。"""
    db_file = tmp_path / "w9_test.db"
    monkeypatch.setattr(backend_db, "DB_PATH", str(db_file))
    backend_db.init()
    backend_app.LOGIN_LIMITER.reset()

    try:
        client = TestClient(backend_app.app)

        # 1. 静态首页携带 HTTP 安全响应头且包含 W9 新前端控件
        r_home = client.get("/")
        assert r_home.status_code == 200
        for hk, hv in security_hygiene.SECURITY_HEADERS.items():
            assert r_home.headers.get(hk) == hv
        assert "generatePatrolContactSheet" in r_home.text
        assert "ehTestIllum" in r_home.text
        assert "loadSecurityHygiene" in r_home.text

        # 2. 登录滑窗限流（临时调低 max_failures 验证 429）
        monkeypatch.setattr(backend_app.LOGIN_LIMITER, "max_failures", 3)
        for _ in range(3):
            r_bad = client.post("/api/login", json={"username": "admin", "password": "wrong"})
            assert r_bad.status_code == 401
        r_429 = client.post("/api/login", json={"username": "admin", "password": "wrong"})
        assert r_429.status_code == 429
        backend_app.LOGIN_LIMITER.reset()

        # 3. 正常登录
        r_ok = client.post("/api/login", json={"username": "admin", "password": "admin123"})
        assert r_ok.status_code == 200

        # 4. 局域网安全卫生自检接口
        r_sec = client.get("/api/security/hygiene")
        assert r_sec.status_code == 200
        assert r_sec.json()["ok"] is True

        # 5. 暗光红线在线演练接口（luma=8 拦截 vs luma=120 正常）
        r_dark = client.post("/api/eval-hub/test-illumination", json={"synthetic_luma": 8})
        assert r_dark.status_code == 200
        d_dark = r_dark.json()
        assert d_dark["low_light_warning"] is True
        assert d_dark["status"] == "very_dark_stop"
        assert d_dark["mean_luma"] < 20.0

        r_bright = client.post("/api/eval-hub/test-illumination", json={"synthetic_luma": 120})
        assert r_bright.status_code == 200
        assert r_bright.json()["low_light_warning"] is False
        assert r_bright.json()["status"] == "ok"

        # 6. 纯 CPU 去重预览 + 12 宫格图鉴接口（自动回退到仓库 GT30/实拍目录）
        r_dp = client.post("/api/patrol/dedup-preview", json={"max_hamming": 6})
        assert r_dp.status_code == 200
        dp = r_dp.json()
        assert dp["ok"] is True and dp["total"] >= 1 and dp["sampled_count"] <= 12

        r_cs = client.get("/api/patrol/contact-sheet?dedup=true&max_hamming=6")
        assert r_cs.status_code == 200
        assert "image/jpeg" in r_cs.headers.get("content-type", "")
        assert int(r_cs.headers["X-Dedup-Total"]) >= 1
        im = Image.open(io.BytesIO(r_cs.content))
        assert im.width > 600 and im.height > 400
    finally:
        backend_app.LOGIN_LIMITER.reset()


def test_real_robot_w9_runner_dry_run_and_safety_guards():
    """无车周离线干跑应通过且不生成假真机结果文件；前置安全检查应拒绝非真机/低电/急停。"""
    default_json = real_robot_w9_runner.DEFAULT_OUT_JSON
    existed_before = os.path.exists(default_json)

    rc = real_robot_w9_runner.main(["--dry-run-sim", "--suite", "all", "--trials", "2"])
    assert rc == 0
    if not existed_before:
        assert not os.path.exists(default_json), "dry-run-sim must NOT create fake real_robot_w9_trials.json"

    class FakeCtrl:
        def __init__(self, state):
            self._state = state

        def request_json(self, path, method="GET", body=None):
            return self._state

    with pytest.raises(RuntimeError, match="而非 'real'"):
        real_robot_w9_runner.preflight_safety_check(
            FakeCtrl({"connected": True, "mode": "replay", "battery": 80, "estop": False}),
            allow_non_real=False,
        )
    with pytest.raises(RuntimeError, match="急停"):
        real_robot_w9_runner.preflight_safety_check(
            FakeCtrl({"connected": True, "mode": "real", "battery": 80, "estop": True}),
        )
    with pytest.raises(RuntimeError, match="电量过低"):
        real_robot_w9_runner.preflight_safety_check(
            FakeCtrl({"connected": True, "mode": "real", "battery": 18, "estop": False}),
        )
