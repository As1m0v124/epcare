#!/usr/bin/env python3
"""命令行走主网页的远程找东西接口（与网页同一链路，便于批量/脚本化）。

用法:
  ai312/bin/python scripts/webfind_upload.py --image ~/Desktop/dorm.jpg --query "拖鞋" --depth
输出:
  results/webfind/<name>_annotated.jpg + <name>_result.json
"""
import argparse
import base64
import json
import os

import requests

B = os.environ.get("EPCARE_API", "http://127.0.0.1:8000")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--query", required=True)
    ap.add_argument("--depth", action="store_true")
    ap.add_argument("--out-dir", default="results/webfind")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin123")
    args = ap.parse_args()

    s = requests.Session()
    s.post(B + "/api/login", json={"username": args.user, "password": args.password},
           timeout=10).raise_for_status()
    if not os.path.exists(args.image):
        raise SystemExit(f"图片不存在: {args.image}")
    with open(args.image, "rb") as f:
        r = s.post(B + "/api/remote_find",
                   files={"image": (os.path.basename(args.image), f,
                                    "image/jpeg" if args.image.lower().endswith(("jpg", "jpeg")) else "image/png")},
                   data={"query": args.query, "with_depth": "true" if args.depth else "false"},
                   timeout=180)
    print("HTTP", r.status_code)
    if r.status_code != 200:
        print(r.text[:500])
        raise SystemExit(1)
    d = r.json()
    os.makedirs(args.out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(args.image))[0]
    ann = os.path.join(args.out_dir, base + "_annotated.jpg")
    if d.get("annotated_jpg_base64"):
        open(ann, "wb").write(base64.b64decode(d["annotated_jpg_base64"]))
    if args.depth and d.get("depth_png_base64"):
        open(os.path.join(args.out_dir, base + "_depth.png"), "wb").write(
            base64.b64decode(d["depth_png_base64"]))
    meta = {k: v for k, v in d.items() if not k.endswith("base64")}
    json.dump(meta, open(os.path.join(args.out_dir, base + "_result.json"), "w"),
              ensure_ascii=False, indent=2)
    print(f"query={d['query']} prompt={d['prompt']} count={d['count']} "
          f"latency={d['latency_ms']}ms device={d['device']}")
    for i, it in enumerate(d["items"], 1):
        print(f"  {i}. {it['label']} score={it['score']} box={it['box']} dist={it['dist_m']}")
    print("saved:", ann)


if __name__ == "__main__":
    main()
