"""Validate the shared EP manifest and select the reviewed F1 points."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import math
from pathlib import Path

from PIL import Image


STATUS = {"有效", "未使用", "待核", "无效", ""}
SPLITS = {"train", "val", "test"}


def read_table(path, required):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{path} 缺少列 {sorted(missing)}")
        for i, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f"{path} 第 {i} 行列数不符")
            yield {k: v.strip() for k, v in row.items()}


def filename(name):
    parts = name.replace("\\", "/").removeprefix("images/").split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        raise ValueError(f"无效的图片相对路径 {name!r}")
    return "/".join(parts)


def checked_index(path, image_dir):
    """Check split boundaries across ALL three tasks before loading the model."""
    root = Path(image_dir).resolve()
    statuses = {"det_status", "ranging_status", "zh_status"}
    fields = {"file", "image_id", "scene_id", "batch_id", "split"}
    required = fields | statuses | {"surface", "light_condition", "valid_ranging_points"}
    used, seen, groups = {}, {}, {}
    registered, pending = 0, 0
    for row in read_table(path, required):
        registered += 1
        pending += row["ranging_status"] in ("待核", "")
        if any(row[k] not in STATUS for k in statuses):
            raise ValueError(f"{row['file']} 任务状态无效")
        if not any(row[k] == "有效" for k in statuses):
            continue
        if not all(row[k] for k in fields) or row["split"] not in SPLITS:
            raise ValueError(f"{row['file']} 有效图须填写编号、场景、批次和 train/val/test")
        name = filename(row["file"])
        file = (root / name).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise ValueError(f"找不到原图 {name}")
        with Image.open(file) as image:
            size = image.size
            digest = sha256(image.convert("RGB").tobytes()).digest()
        for key, value in (("file", name.casefold()), ("image_id", row["image_id"]),
                           ("原图像素", (size, digest))):
            if (key, value) in seen:
                raise ValueError(f"{name} 与 {seen[key, value]} 重复 {key}")
            seen[key, value] = name
        for key in ("scene_id", "batch_id"):
            group = (key, row[key])
            if groups.setdefault(group, row["split"]) != row["split"]:
                raise ValueError(f"{name} 的 {key}={row[key]} 跨组")
        used[name] = dict(row, file=name, size=size, img=str(file))
    return used, registered, pending


def reviewed_points(index, csv_path, image_dir):
    records, registered, pending = checked_index(index, image_dir)
    selected = {k: r for k, r in records.items() if r["ranging_status"] == "有效"}
    points, counts, contacts = [], Counter(), set()
    quotas = defaultdict(int, {f"{s}/{l}": 0 for s in ("瓷砖", "木地板") for l in ("正常光", "弱光")})
    for name, row in selected.items():
        group = f"{row['surface']}/{row['light_condition']}"
        if group not in quotas:
            raise ValueError(f"{name} 请核实材质和实际光照，不能按拍摄时段推定")
        quotas[group] += 1
    fields = {"file", "object", "surface", "distance_m", "u_px", "v_px"}
    for r in read_table(csv_path, fields):
        name = filename(r["file"])
        if name not in selected:
            continue
        row = selected[name]
        if not r["object"] or r["surface"] != row["surface"]:
            raise ValueError(f"{name} 物品缺失或材质不一致")
        try:
            x, y, gt = (float(r[k]) for k in ("u_px", "v_px", "distance_m"))
            u, v = round(x), round(y)
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"{name} 距离或贴地点缺失") from exc
        w, h = row["size"]
        if (not math.isfinite(gt) or gt <= 0.05 or min(x, y) < 0
                or u >= w or v >= h or (name, u, v) in contacts):
            raise ValueError(f"{name} 距离无效或接触点越界、重复")
        contacts.add((name, u, v))
        counts[name] += 1
        points.append(dict(file=name, img=row["img"], object=r["object"], surface=row["surface"],
                           light=row["light_condition"], u=u, v=v, gt=gt, split=row["split"]))
    for name, row in selected.items():
        if not counts[name] or str(counts[name]) != row["valid_ranging_points"]:
            raise ValueError(f"{name} 有效点数不符，登记 {row['valid_ranging_points']}，实际 {counts[name]}")
    return points, {
        "registered_rows": registered, "ranging_pending_rows": pending,
        "ranging_images": len(selected),
        "ranging_points": len(points), "by_condition": dict(quotas),
        "missing_images": max(0, 200 - len(selected)), "missing_points": max(0, 600 - len(points)),
        "by_split": {split: {"ids": sorted(r["image_id"] for r in selected.values() if r["split"] == split),
                             "points": sum(p["split"] == split for p in points)}
                     for split in sorted(SPLITS)},
    }
