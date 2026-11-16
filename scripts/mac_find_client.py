#!/usr/bin/env python3
"""Mac/Linux/Windows 客户端：上传一张图片到远程推理服务，保存结果。

用法（Mac）:
  python3 scripts/mac_find_client.py \
    --server http://10.81.215.183:8010 \
    --image ~/Desktop/test.jpg \
    --query "老花镜" \
    --api-key epcare-demo-key

输出:
  - 终端：检测框/分数/距离/延迟
  - 本地：<image>_annotated.jpg + <image>_result.json
"""
import argparse
import base64
import json
import os
import sys

try:
    import requests
except ImportError:
    raise SystemExit("需要 requests：python3 -m pip install requests")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=os.environ.get("EPCARE_INFER_URL", "http://127.0.0.1:8010"),
                    help="推理服务地址，例如 http://10.81.215.183:8010")
    ap.add_argument("--image", required=True)
    ap.add_argument("--query", default="水瓶", help="中文或英文，例如 老花镜 / water bottle")
    ap.add_argument("--api-key", default=os.environ.get("EPCARE_INFER_KEY", "epcare-demo-key"))
    ap.add_argument("--with-depth", action="store_true", help="同时返回深度图")
    ap.add_argument("--out", default="", help="标注图输出路径（默认 results/remote_find_client/）")
    args = ap.parse_args()

    if not os.path.exists(args.image):
        raise SystemExit(f"图片不存在: {args.image}")
    url = args.server.rstrip("/") + "/find"
    with open(args.image, "rb") as f:
        r = requests.post(
            url,
            headers={"X-API-Key": args.api_key},
            files={"image": (os.path.basename(args.image), f, "image/jpeg")},
            data={"query": args.query, "with_depth": "true" if args.with_depth else "false"},
            timeout=180,
        )
    print("HTTP", r.status_code)
    try:
        data = r.json()
    except Exception:
        print(r.text[:1000])
        return 1
    if r.status_code != 200:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 1

    print(f"query={data['query']} prompt={data['prompt']} count={data['count']} "
          f"latency={data['latency_ms']}ms model={data['model']} device={data['device']}")
    for i, it in enumerate(data["items"], 1):
        print(f"  {i}. {it['label']} score={it['score']} box={it['box']} dist={it.get('dist_m')}")

    stem = os.path.splitext(os.path.basename(args.image))[0]
    out = args.out or os.path.join("results", "remote_find_client", stem + "_annotated.jpg")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    if data.get("annotated_jpg_base64"):
        open(out, "wb").write(base64.b64decode(data["annotated_jpg_base64"]))
    if data.get("depth_png_base64"):
        depth_out = os.path.splitext(out)[0] + "_depth.png"
        open(depth_out, "wb").write(base64.b64decode(data["depth_png_base64"]))
        print(f"saved: {depth_out}")
    json_path = os.path.splitext(out)[0] + ".json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved: {out}")
    print(f"saved: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
