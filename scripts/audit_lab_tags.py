"""复查 12/23 仓库留图。只比较可审阅原帧，不把特选样本当作运行期检出率。"""
import csv
from pathlib import Path

import cv2


ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "docs/lab_20261223_evidence"
# 依据人工审阅及场地表，面墙左 A / 右 B。已画框的 01 不再作为检测输入。
REVIEW = {
    "01": ("空载参考", None, "已绘制标注，排除"),
    "02": ("小黑盒放置后", [0, 1], "双标无遮挡"),
    "03": ("携瓶途中", [0, 1], "瓶盖靠近 A，B 靠近右画沿"),
    "04": ("两物放置后", [0, 1], "A 靠近左画沿"),
    "05": ("折返找物", [], "画面内无墙标"),
    "06": ("夹起空瓶", [], "画面内无墙标"),
    "07": ("BA02 放置后", [0, 1], "瓶口与 A 标下缘重叠"),
    "08": ("TAB01 放置后", [0, 1], "瓶盖与 B 标右下部重叠"),
}


def audit_frames():
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    detector = cv2.aruco.ArucoDetector(dictionary)
    rows = []
    for key, (phase, expected, note) in REVIEW.items():
        path, = PHOTOS.glob(f"{key}_*.jpg")
        seen = []
        if expected is not None:
            img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if img is None:
                raise ValueError(path)
            corners, ids, _ = detector.detectMarkers(img)
            if ids is not None:
                seen = sorted((round(float(box[0, :, 0].mean()), 1), int(idx))
                              for box, idx in zip(corners, ids.flatten()))
        decoded = [i for _, i in seen]
        missing = [i for i in expected or [] if i not in decoded]
        unexpected = [i for i in decoded if i not in (expected or [])]
        order_error = len(decoded) != len(set(decoded)) or decoded != sorted(decoded)
        rows.append(dict(file=path.name, phase=phase, opencv=cv2.__version__,
                         expected=" ".join(map(str, expected or [])),
                         decoded_x_px=" ".join(f"{i}@{x}" for x, i in seen),
                         missing=" ".join(map(str, missing)),
                         unexpected=" ".join(map(str, unexpected)),
                         result=("排除" if expected is None else
                                 "需复核" if unexpected or order_error else
                                 "漏检" if missing else "相符"),
                         note=note))
    return rows


if __name__ == "__main__":
    rows = audit_frames()
    import sys
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
