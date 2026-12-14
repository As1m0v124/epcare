"""技术方案一（DART 实时多类检测、掩码底边接触点与 12GB 显存单槽位互斥）自动化单测。"""
import io
import json
import os
import sys

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import dart_detector as dd
from scripts import eval_det_gt as edg
from services.infer import server as infer_server


def test_extract_mask_ground_contact_resists_outlier_and_falls_back():
    """在矩形掩码底部添加单个离群噪点像素，断言仍锁定真实物体底边中位点；空掩码安全回退。"""
    mask = np.zeros((360, 640), dtype=bool)
    # 物体主体：x=[200..260], y=[120..240]
    mask[120:241, 200:261] = True
    # 故意在底部远端加 1 个孤立毛刺噪点 (x=480, y=310)
    mask[310, 480] = True
    box = [200.0, 120.0, 480.0, 310.0]

    bx, by = dd.extract_mask_ground_contact(mask, box)
    assert 220 <= bx <= 240, f"应锁定主体中位横坐标 230 附近，而非离群点 480，实得 {bx}"
    assert 236 <= by <= 242, f"应锁定主体底边 y=240 附近，而非孤立毛刺 y=310，实得 {by}"

    # 空掩码 / 过小掩码安全回退至框底中点
    empty = np.zeros((360, 640), dtype=bool)
    empty[150:152, 300:302] = True  # 仅 4 像素 < 8
    fbx, fby = dd.extract_mask_ground_contact(empty, [100.0, 80.0, 200.0, 220.0])
    assert (fbx, fby) == (150, 220)
    assert dd.extract_mask_ground_contact(None, [100.0, 80.0, 200.0, 220.0]) == (150, 220)


def test_extract_mask_lower_depth_robust_median():
    """验证下三分之一掩码逆深度中位数可屏蔽单像素深度尖峰。"""
    mask = np.zeros((100, 100), dtype=bool)
    mask[20:80, 30:60] = True
    depth = np.full((100, 100), 1.50, dtype=np.float32)
    depth[79, 45] = 9.99  # 底部单像素异常尖峰
    d_val = dd.extract_mask_lower_depth(mask, depth, [30.0, 20.0, 60.0, 80.0])
    assert d_val == pytest.approx(1.50, abs=0.01)


def test_vram_slot_manager_enforces_single_active_heavy_model():
    """验证 12GB 显存单槽位互斥：gdino -> dart -> gdino 任意时刻仅 1 个活跃重模型且精准触发卸载。"""
    mgr = dd.VramSlotManager(vram_cap_gb=10.5)
    live = set()
    unloaded = []

    def _make_loader(name):
        def _load():
            assert len(live) == 0, f"加载 {name} 前旧模型尚未释放: {live}"
            live.add(name)
            return {"name": name}
        return _load

    def _unload(obj):
        live.discard(obj["name"])
        unloaded.append(obj["name"])

    o1 = mgr.acquire("gdino", _make_loader("gdino"), _unload)
    assert o1["name"] == "gdino" and mgr.active_name == "gdino" and len(live) == 1

    # 同槽位复用不触发卸载
    o1_again = mgr.acquire("gdino", _make_loader("gdino"), _unload)
    assert o1_again is o1 and mgr.switch_count == 0

    # 切到 dart：必须先卸 gdino 再装 dart
    o2 = mgr.acquire("dart_644", _make_loader("dart_644"), _unload)
    assert o2["name"] == "dart_644" and live == {"dart_644"}
    assert unloaded == ["gdino"] and mgr.switch_count == 1

    # 切回 gdino：必须先卸 dart
    mgr.acquire("gdino", _make_loader("gdino"), _unload)
    assert live == {"gdino"} and unloaded == ["gdino", "dart_644"] and mgr.switch_count == 2

    mgr.unload()
    assert len(live) == 0 and mgr.active_name is None


def test_infer_server_prompt_alignment_and_dart_routing(monkeypatch, tmp_path):
    """验证 services/infer/server.py 收纳包提示词与 app.py 对齐，且 POST /find 支持 detector=dart。"""
    # 1) 提示词漂移修复核验
    p_bag = infer_server.to_prompt("收纳包")
    assert "pouch" in p_bag and "zipper case" in p_bag and "backpack" in p_bag
    assert "storage bag" not in p_bag

    # 2) 使用模拟 DART 检测器验证 POST /find detector=dart & return_mask_contact=true
    monkeypatch.setattr(infer_server, "RESULTS", str(tmp_path))
    fake_mgr = dd.VramSlotManager()
    monkeypatch.setattr(dd, "VRAM_SLOT_MANAGER", fake_mgr)

    class _FakeDart:
        input_size = 644

        def load(self):
            return self

        def unload(self):
            pass

        def detect(self, raw, prompt, with_depth=True, return_mask_contact=False):
            return [{
                "label": "zipper case", "score": 0.78,
                "box": [120.0, 140.0, 200.0, 220.0],
                "mask_bottom_xy": [160, 216] if return_mask_contact else None,
                "mask_area_px": 4200, "dist_m": 0.72, "rel_depth": 1.65,
                "detector": "dart",
            }]

    monkeypatch.setattr(dd, "DartDetector", lambda input_size=640: _FakeDart())

    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (120, 130, 140)).save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()

    client = TestClient(infer_server.app)
    r = client.post(
        "/find",
        headers={"X-API-Key": infer_server.API_KEY},
        files={"image": ("test.jpg", jpg_bytes, "image/jpeg")},
        data={"query": "收纳包", "detector": "dart", "return_mask_contact": "true", "input_size": "640"},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["detector"] == "dart" and d["model"] == "DART-SAM3-644"
    assert d["count"] == 1 and d["items"][0]["mask_bottom_xy"] == [160, 216]
    assert fake_mgr.active_name == "dart_644"


def test_dart_jsonl_contract_compatible_with_eval_det_gt(tmp_path):
    """验证模拟 det_dart JSONL 与 scripts/eval_det_gt.py --by-class 口径 100% 兼容。"""
    gt_path = os.path.join(ROOT, "submission", "2026-12-01", "evidence", "gt30_gt.jsonl")
    gt_rows = edg.load_jsonl(gt_path)
    assert len(gt_rows) == 30

    # 用前 3 帧 GT 构造标准 DART 格式 JSONL（附带 mask_bottom_xy 与 mask_area_px）
    dart_jsonl = tmp_path / "det_dart_mock.jsonl"
    out_rows = []
    for r in gt_rows:
        items = []
        for b in r["boxes"]:
            if b["label"] == "其他":
                continue
            x1, y1, x2, y2 = b["xyxy"]
            en_lab = {"水瓶": "water bottle", "收纳包": "zipper case", "纸箱": "cardboard box"}.get(b["label"], b["label"])
            items.append({
                "label": en_lab, "raw_label": en_lab, "score": 0.85,
                "box": [x1, y1, x2, y2],
                "mask_bottom_xy": [int((x1 + x2) / 2), int(y2)],
                "mask_area_px": int(max(1, (x2 - x1) * (y2 - y1) * 0.7)),
            })
        out_rows.append({"file": r["file"], "model": "dart_644", "latency_ms": 62.5, "items": items})
    dart_jsonl.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in out_rows) + "\n", encoding="utf-8")

    # 校验 eval_det_gt.py 解析与类别感知评估全绿
    loaded = edg.load_jsonl(str(dart_jsonl))
    classes = ["水瓶", "收纳包", "纸箱"]
    gts_by_cls = {c: {} for c in classes}
    ignores = {}
    for r in gt_rows:
        ignores[r["file"]] = [b["xyxy"] for b in r["boxes"] if b["label"] == "其他"]
        for c in classes:
            gts_by_cls[c][r["file"]] = [b["xyxy"] for b in r["boxes"] if b["label"] == c]
    dets_labeled = [
        (it["score"], r["file"], it["box"], edg.normalize_label(it["label"], classes))
        for r in loaded for it in r["items"]
    ]
    bc = edg.eval_by_class(dets_labeled, gts_by_cls, classes, 0.5, 0.3, ignores)
    assert bc["mAP"] == pytest.approx(1.0, abs=1e-4)
    assert bc["per_class"]["收纳包"]["ap"] == pytest.approx(1.0, abs=1e-4)


def test_unload_qwen_from_ml_cache_and_vram_bench_report():
    """验证 Qwen 缓存卸载钩子可用，且 5070 真卡显存互斥压测报告满足 <=10.5GB 与零泄漏。"""
    from backend import ml

    with ml._lock:
        ml._cache["qwen"] = ("fake_tok", "fake_model")
    dd.unload_qwen_from_ml_cache()
    with ml._lock:
        assert "qwen" not in ml._cache

    bench_p = os.path.join(ROOT, "results", "vram_mutex_5070_bench.json")
    assert os.path.exists(bench_p)
    rep = json.load(open(bench_p, encoding="utf-8"))
    s = rep["summary"]
    assert s["all_checks_passed"] is True
    assert s["process_peak_allocated_gb"] <= 10.5
    assert s["min_reclaimed_after_qwen_gb"] >= 4.5
    assert s["leak_delta_across_cycles_gb"] <= 0.05

