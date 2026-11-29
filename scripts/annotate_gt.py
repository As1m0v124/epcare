#!/usr/bin/env python3
"""30 张巡检帧人工 GT 框标注（鼠标拖框 + 数字键选类别）。

用法:
  ai312/bin/python scripts/annotate_gt.py --images data/patrol_frames_30 \
      --out data/gt_patrol30/gt.jsonl --labels "水瓶,盒子,收纳包,拖鞋,电线,其他"
操作:
  拖拽鼠标 = 画一个框（用当前类别）
  1..9      = 切换当前类别（与 --labels 顺序对应）
  Backspace = 删掉最后一个框
  Enter/S   = 保存这张，下一张
  ESC/Q     = 跳过这张（不保存）
  D         = 删除这张已有标注并重标
断点续标：已存在于 JSONL 的图片会自动跳过。
"""
import argparse
import json
import os
import sys

import cv2

WINDOW = "GT annotate: drag=box, 1-9=label, Enter=save, Esc=skip"


def load_done(path):
    done = set()
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                done.add(json.loads(line)["file"])
            except Exception:
                continue
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True, help="图片目录")
    ap.add_argument("--out", required=True, help="输出 JSONL")
    ap.add_argument("--labels", default="水瓶,盒子,收纳包,拖鞋,电线,其他")
    ap.add_argument("--scale", type=float, default=2.0, help="显示放大倍数（小物体更好框）")
    args = ap.parse_args()

    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    files = sorted(f for f in os.listdir(args.images)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if not files:
        sys.exit(f"目录里没有图片: {args.images}")
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    done = load_done(args.out)
    todo = [f for f in files if f not in done]
    print(f"共 {len(files)} 张，已完成 {len(files)-len(todo)}，待标 {len(todo)} 张")

    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    cv2.setWindowProperty(WINDOW, cv2.WND_PROP_TOPMOST, 1)
    cv2.moveWindow(WINDOW, 80, 80)

    S = max(1.0, float(args.scale))
    state = {"box": None, "drawing": False, "cur": labels[0], "boxes": [], "save": False, "skip": False}

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            state["box"] = [x / S, y / S, x / S, y / S]
            state["drawing"] = True
        elif event == cv2.EVENT_MOUSEMOVE and state["drawing"]:
            state["box"][2], state["box"][3] = x / S, y / S
        elif event == cv2.EVENT_LBUTTONUP and state["drawing"]:
            state["drawing"] = False
            x1, y1, x2, y2 = state["box"]
            x1, x2 = sorted((x1, x2)); y1, y2 = sorted((y1, y2))
            if x2 - x1 >= 3 and y2 - y1 >= 3:
                state["boxes"].append({"label": state["cur"],
                                       "xyxy": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)]})
            state["box"] = None

    cv2.setMouseCallback(WINDOW, on_mouse)

    saved = 0
    for idx, fn in enumerate(todo, 1):
        path = os.path.join(args.images, fn)
        img = cv2.imread(path)
        if img is None:
            print("跳过坏图:", fn)
            continue
        state.update({"boxes": [], "save": False, "skip": False, "box": None})
        while True:
            show = cv2.resize(img, None, fx=S, fy=S, interpolation=cv2.INTER_LINEAR)
            for b in state["boxes"]:
                x1, y1, x2, y2 = [int(round(v * S)) for v in b["xyxy"]]
                cv2.rectangle(show, (x1, y1), (x2, y2), (0, 0, 255), 2)
                cv2.putText(show, b["label"], (x1 + 2, max(14, y1 - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
            if state["box"]:
                x1, y1, x2, y2 = [int(round(v * S)) for v in state["box"]]
                cv2.rectangle(show, (x1, y1), (x2, y2), (0, 255, 0), 2)
            bar = f"[{idx}/{len(todo)}] {fn} | 当前类别: {state['cur']} | 框数: {len(state['boxes'])}"
            cv2.rectangle(show, (0, 0), (show.shape[1], 30), (0, 0, 0), -1)
            cv2.putText(show, bar, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0), 1)
            hint = "1-9 类别 | Backspace 删框 | Enter 保存 | Esc 跳过"
            cv2.putText(show, hint, (8, show.shape[0] - 10), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, (200, 200, 200), 1)
            cv2.imshow(WINDOW, show)
            k = cv2.waitKey(30) & 0xFF
            if k in (13, 10, ord("s"), ord("S")):
                state["save"] = True
                break
            if k == 27 or k in (ord("q"), ord("Q")):
                state["skip"] = True
                break
            if k == 8 or k == 127:
                if state["boxes"]:
                    state["boxes"].pop()
            elif ord("1") <= k <= ord("9"):
                i = k - ord("1")
                if i < len(labels):
                    state["cur"] = labels[i]
        if state["save"]:
            h, w = img.shape[:2]
            rec = {"file": fn, "width": w, "height": h, "boxes": state["boxes"]}
            with open(args.out, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            saved += 1
            print(f"  保存 {fn}: {len(state['boxes'])} 个框")
        else:
            print(f"  跳过 {fn}")
    cv2.destroyAllWindows()
    print(f"完成：本次保存 {saved} 张 → {args.out}")


if __name__ == "__main__":
    main()
