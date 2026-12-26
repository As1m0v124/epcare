import csv
import json
import sys

import numpy as np
from PIL import Image
import pytest

from scripts import eval_ep_ranging as evaluator
from scripts.ranging_index import reviewed_points


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def dataset(tmp_path):
    rows, points = [], []
    images = tmp_path / "images"
    images.mkdir()
    for i, split in enumerate(["train", "train", "val", "test", "test"]):
        name = f"frame{i}.png"
        Image.new("RGB", (64, 48), (i, 0, 0)).save(images / name)
        rows.append(dict(image_id=str(i), file=f"images/{name}", scene_id=f"s{i}", batch_id=f"b{i}",
                         split=split, surface="瓷砖", light_condition="正常光", ranging_status="有效",
                         valid_ranging_points="3", det_status="", zh_status="待核"))
        for j in range(3):
            points.append(dict(file=name, object=f"物品{j}", distance_m=round(10 / (6 + j), 3),
                               u_px=5, v_px=36 + j, surface="瓷砖"))
    rows[-1]["ranging_status"] = "待核"
    rows[-1]["zh_status"] = "有效"
    return rows, points


def save(tmp_path, dataset):
    rows, points = dataset
    index, csvfile = tmp_path / "index.csv", tmp_path / "measurements.csv"
    write_csv(index, rows)
    write_csv(csvfile, points)
    return index, csvfile, tmp_path / "images"


@pytest.mark.parametrize("field", ["image_id", "batch_id", "scene_id", "pixel"])
def test_cross_task_leakage_is_blocked(tmp_path, dataset, field):
    rows, points = dataset
    if field == "pixel":
        (tmp_path / rows[-1]["file"]).write_bytes((tmp_path / rows[0]["file"]).read_bytes())
    else:
        rows[-1][field] = rows[0][field]
    with pytest.raises(ValueError, match="重复|跨组"):
        reviewed_points(*save(tmp_path, dataset))


@pytest.mark.parametrize("issue", ["duplicate", "negative", "nan", "missing", "bounds", "light", "count"])
def test_reviewed_must_match_measurements(tmp_path, dataset, issue):
    rows, points = dataset
    if issue == "duplicate":
        points[1] = dict(points[0])
    elif issue == "negative":
        points[0]["distance_m"] = -1
    elif issue == "nan":
        points[0]["distance_m"] = "nan"
    elif issue == "missing":
        points[0]["v_px"] = ""
    elif issue == "bounds":
        points[0]["u_px"] = 64
    elif issue == "light":
        rows[0]["light_condition"] = "白天"
    elif issue == "count":
        rows[0]["valid_ranging_points"] = 2
    with pytest.raises(ValueError):
        reviewed_points(*save(tmp_path, dataset))


def test_evaluator_uses_only_manifest_train_and_test(tmp_path, dataset, monkeypatch):
    from backend import ml
    index, _, _ = save(tmp_path, dataset)
    called = []

    def depth(raw, colorize):
        import io
        with Image.open(io.BytesIO(raw)) as im:
            called.append(im.getpixel((0, 0))[0])
        return None, np.tile(np.arange(48)[:, None], (1, 64))

    monkeypatch.setattr(ml, "depth_map", depth)
    args = ["ep", "--data", str(tmp_path), "--index", str(index)]
    monkeypatch.setattr(sys, "argv", [*args, "--check-only"])
    evaluator.main()
    assert not called
    out = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", [*args, "--out", str(out)])
    evaluator.main()
    assert called == [0, 1, 3]
    result = json.loads(out.read_text(encoding="utf-8"))
    s = result["split"]
    assert s["train_points"] == 6 and s["test_points"] == 3
    assert s["audit"]["by_split"]["val"]["ids"] == ["2"]
    assert s["audit"]["ranging_points"] == 12
    assert s["audit"]["missing_images"] == 196 and s["audit"]["missing_points"] == 588
    assert result["C_depth_calibrated"]["n"] == 3
    assert "自检" in result["note"]


def test_index_refuses_implicit_resplit(tmp_path, dataset, monkeypatch):
    dataset[0][3]["split"] = "val"
    index, _, _ = save(tmp_path, dataset)
    args = ["ep", "--data", str(tmp_path), "--index", str(index), "--out", str(tmp_path / "a.json")]
    for extra in ([], ["--test-every", "2"]):
        monkeypatch.setattr(sys, "argv", args + extra)
        with pytest.raises(SystemExit) as e:
            evaluator.main()
        assert e.value.code == 2
