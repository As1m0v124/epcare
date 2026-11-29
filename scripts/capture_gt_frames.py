#!/usr/bin/env python3
"""重新采集用于人工 GT 的检测帧：多组摆位 × 多个视角。

用法（机器人已连接 real）:
  ai312/bin/python scripts/capture_gt_frames.py --out data/gt_frames --layouts 6 --per-layout 5 --turn 18

流程（每组）:
  1. 弹窗提示「摆好物体后开始」，你摆好水瓶/纸箱/收纳包/拖鞋/电线；
  2. 自动拍 N 张，每张之间原地右转 --turn 度（默认 18°），得到不同视角；
  3. 6 组 × 5 张 = 30 张，全程不动位置，只转视角。

输出: <out>/gt_01_1.jpg ...；同时写 capture_meta.json（组数/角度/时间/电量）。
"""
import argparse
import json
import os
import subprocess
import time

import requests

CTRL = os.environ.get("EPCARE_CONTROL", "http://127.0.0.1:8001")


def ask(prompt, default="", hidden=False):
    esc = lambda x: str(x).replace("\\", "\\\\").replace('"', '\\"')
    extra = " with hidden answer" if hidden else ""
    script = (f'display dialog "{esc(prompt)}" default answer "{esc(default)}" '
              f'buttons {{"退出","开始本组"}} default button "开始本组" with title "GT 采帧"{extra}')
    out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True).stdout
    if "gave up" in out or "button returned:退出" in out:
        return None
    return out


def grab():
    r = requests.get(CTRL + "/frame.jpg", timeout=6)
    if r.status_code != 200 or len(r.content) < 10000:
        raise RuntimeError(f"画面不可用（{r.status_code}, {len(r.content)} 字节）")
    return r.content


def state():
    return requests.get(CTRL + "/state", timeout=4).json()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/gt_frames")
    ap.add_argument("--layouts", type=int, default=6)
    ap.add_argument("--per-layout", type=int, default=5)
    ap.add_argument("--turn", type=float, default=18.0, help="每张之间右转角度")
    ap.add_argument("--settle", type=float, default=1.2)
    ap.add_argument("--start-layout", type=int, default=1, help="文件编号起始组（续拍用）")
    args = ap.parse_args()

    st = state()
    if not st.get("connected"):
        raise SystemExit("机器人未连接：先 bash scripts/connect_ep_auto.sh")
    if st.get("battery") is not None and st["battery"] < 25:
        raise SystemExit(f"电量过低（{st['battery']}%）")
    os.makedirs(args.out, exist_ok=True)
    total_need = args.layouts * args.per_layout
    have = len([f for f in os.listdir(args.out) if f.endswith(".jpg")])
    print(f"目标 {total_need} 张，目录已有 {have} 张；电量 {st.get('battery')}%")

    meta = {"layouts": args.layouts, "per_layout": args.per_layout, "turn_deg": args.turn,
            "battery_start": st.get("battery"), "sessions": []}
    saved = 0
    for L in range(args.start_layout, args.start_layout + args.layouts):
        hint = "先把机器人转向【没有人的空墙一侧】，物体摆成弧形（0.8–2m）确保转动时都在画面里。\n" if L == args.start_layout and args.start_layout > 1 else ""
        if ask(f"{hint}第 {L} 组：摆好物体后点「开始本组」\n"
               f"（水瓶/纸箱/收纳包/拖鞋/电线）\n"
               f"要求：离画面边缘≥20cm；物体之间留 10cm 不遮挡；"
               f"距机器人 0.5–2.5m；别压在夹爪正前方。\n"
               f"本组拍 {args.per_layout} 张，每张原地右转（顺时针）{args.turn:g}°。") is None:
            print("已退出")
            break
        for k in range(1, args.per_layout + 1):
            if state().get("estop"):
                raise SystemExit("急停中，已停止采集")
            jpg = grab()
            fn = os.path.join(args.out, f"gt_{L:02d}_{k}.jpg")
            open(fn, "wb").write(jpg)
            saved += 1
            print(f"  保存 {fn} ({len(jpg)} 字节)", flush=True)
            if k < args.per_layout:
                requests.post(CTRL + "/move",
                              json={"x": 0, "y": 0, "z": -args.turn, "z_speed": 45},
                              timeout=20)
                time.sleep(args.settle)
        meta["sessions"].append({"layout": L, "shots": args.per_layout,
                                 "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})

    json.dump(meta, open(os.path.join(args.out, "capture_meta.json"), "w"),
              ensure_ascii=False, indent=2)
    print(f"完成：本次保存 {saved} 张 → {args.out}")


if __name__ == "__main__":
    main()
