#!/usr/bin/env python3
"""检查 EPCare 本机环境是否可复现运行。

用法:
  ai312\\Scripts\\python.exe scripts/check_env.py --profile ai312
  ep38\\Scripts\\python.exe  scripts/check_env.py --profile ep38
  .venv-la\\Scripts\\python.exe scripts/check_env.py --profile la

退出码: 0 = 核心检查通过；1 = 有关键项失败。
"""
import argparse
import glob
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check_import(name):
    try:
        mod = importlib.import_module(name)
        return True, getattr(mod, "__version__", "ok")
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def check_models():
    out = {}
    for d in ("Depth-Anything-V2-Small", "grounding-dino-tiny", "qwen2.5-3b", "LocateAnything-3B"):
        p = os.path.join(HERE, "models", d)
        out[d] = {"present": os.path.isdir(p), "path": p}
    return out


def check_data():
    coco = os.path.join(HERE, "data", "coco", "val2017")
    da2k = os.path.join(HERE, "data", "DA-2K", "DA-2K", "annotations.json")
    ref = glob.glob(os.path.join(HERE, "data", "RefCOCO", "*.parquet"))
    nyu = os.path.join(HERE, "data", "NYUv2", "nyu_depth_v2_labeled.mat")
    return {
        "coco_val2017_images": len(os.listdir(coco)) if os.path.isdir(coco) else 0,
        "da2k_annotations": os.path.exists(da2k),
        "refcoco_parquets": len(ref),
        "nyu_mat_bytes": os.path.getsize(nyu) if os.path.exists(nyu) else 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", choices=["ai312", "ep38", "la"], default="ai312")
    args = ap.parse_args()

    result = {"profile": args.profile, "python": sys.version.split()[0],
              "python_exe": sys.executable, "checks": {}, "warnings": []}
    critical = False

    if args.profile == "ep38":
        for name in ("robomaster", "av", "cv2", "numpy"):
            ok, ver = check_import(name)
            result["checks"][name] = {"ok": ok, "version": ver}
            critical = critical or not ok
    else:
        for name in ("torch", "torchvision", "transformers", "PIL", "numpy", "cv2"):
            ok, ver = check_import(name)
            result["checks"][name] = {"ok": ok, "version": ver}
            critical = critical or not ok
        if args.profile == "ai312":
            ok, ver = check_import("multipart")
            result["checks"]["multipart"] = {"ok": ok, "version": ver}
            if not ok:
                result["warnings"].append("python-multipart missing: remote inference /find will fail")
        if args.profile == "la":
            for name in ("accelerate", "peft", "decord", "lmdb", "tokenizers", "huggingface_hub"):
                ok, ver = check_import(name)
                result["checks"][name] = {"ok": ok, "version": ver}
                critical = critical or not ok
        try:
            import torch
            cuda = torch.cuda.is_available()
            cap = torch.cuda.get_device_capability(0) if cuda else None
            result["cuda"] = {"available": cuda, "capability": cap,
                              "device": torch.cuda.get_device_name(0) if cuda else None}
            if not cuda:
                critical = True
        except Exception as e:
            result["cuda"] = {"error": repr(e)}
            critical = True

    result["models"] = check_models()
    result["data"] = check_data()
    missing_models = [k for k, v in result["models"].items() if not v["present"]]
    if missing_models:
        result["warnings"].append("missing models: " + ", ".join(missing_models))
    if result["data"]["nyu_mat_bytes"] < 2_000_000_000:
        result["warnings"].append("NYU mat missing or incomplete")

    result["ok"] = not critical
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not critical else 1


if __name__ == "__main__":
    raise SystemExit(main())
