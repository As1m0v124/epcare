#!/usr/bin/env python3
"""Sync EPCare web UI into Android assets/web/ AND build hot-update web_bundle.zip + update_manifest.json.

Usage:
    python scripts/build_android_web_bundle.py --version 1.0.0 --apk-version 1.0.0 --apk-code 1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = ROOT / "backend" / "static"
OVERLAY = ROOT / "android" / "web_overlay"
ASSETS_WEB = ROOT / "android" / "app" / "src" / "main" / "assets" / "web"
DIST_DIR = ROOT / "android" / "dist"
MANIFEST_PATH = ROOT / "android" / "update_manifest.json"
RESULTS_DIR = ROOT / "results"

EVAL_SNAPSHOT_MAP = {
    "nyu_f1.json": "F1 NYU-D",
    "coco_f2.json": "F2 COCO(500)",
    "coco_f2_full.json": "F2 COCO(全量)",
    "tidybot_f3.json": "F3 TidyBot(20)",
    "tidybot_f3_96.json": "F3 TidyBot(96)",
    "tidybot_f3_96_qwen4_35b.json": "F3 TidyBot(96 · Qwen4-35B)",
    "tidybot_f3_40_zh.json": "F3 中文场景(40)",
    "tidybot_f3_40_zh_qwen4_35b.json": "F3 中文场景(40 · Qwen4-35B)",
    "da2k.json": "F1 DA-2K",
    "refcoco.json": "F2 RefCOCO",
    "ledger_3d_eval.json": "LEDGER 3D 记忆评测",
    "ledger_real_frames_5070.json": "LEDGER 真实巡检序列(5070)",
    "sim2real_stress_report.json": "Sim2Real 20场景压测",
    "vram_mutex_5070_bench.json": "5070 12GB 显存互斥",
    "lowlight_blur_robustness_5070.json": "5070 暗光/模糊消融",
    "dart_5070_ablation_summary.json": "F2 DART(SAM3) 5070 全消融",
    "mask_ranging_ablation_dart_5070.json": "F1 DART 像素掩码接触点消融",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_eval_snapshot() -> dict:
    out = {}
    for fn, label in EVAL_SNAPSHOT_MAP.items():
        p = RESULTS_DIR / fn
        if p.exists():
            try:
                out[label] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return out


def sync_web_assets(version: str) -> None:
    if ASSETS_WEB.exists():
        shutil.rmtree(ASSETS_WEB)
    ASSETS_WEB.mkdir(parents=True, exist_ok=True)

    # 1. Copy base CSS + append mobile responsive overlay
    base_css = (WEB_SRC / "app.css").read_text(encoding="utf-8")
    mob_css = (OVERLAY / "mobile.css").read_text(encoding="utf-8")
    (ASSETS_WEB / "app.css").write_text(base_css + "\n\n" + mob_css, encoding="utf-8")

    # 2. Copy base JS + append Android bridge overlay
    base_js = (WEB_SRC / "app.js").read_text(encoding="utf-8")
    bridge_js = (OVERLAY / "android_bridge.js").read_text(encoding="utf-8")
    (ASSETS_WEB / "app.js").write_text(base_js + "\n\n" + bridge_js, encoding="utf-8")

    # 3. Copy index.html with mobile viewport lock & version meta
    html = (WEB_SRC / "index.html").read_text(encoding="utf-8")
    if 'name="epcare-web-version"' not in html:
        html = html.replace(
            "</head>",
            f'  <meta name="epcare-web-version" content="{version}">\n</head>',
            1,
        )
    (ASSETS_WEB / "index.html").write_text(html, encoding="utf-8")

    # 4. Bundle offline eval snapshot for mobile dashboard & eval views
    snap = build_eval_snapshot()
    (ASSETS_WEB / "eval_snapshot.json").write_text(
        json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 5. Stamp bundle metadata
    (ASSETS_WEB / "bundle_meta.json").write_text(
        json.dumps(
            {
                "version": version,
                "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": "backend/static + android/web_overlay",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def pack_zip(version: str) -> tuple[Path, str]:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = DIST_DIR / f"web_bundle_v{version}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(ASSETS_WEB.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(ASSETS_WEB).as_posix()
                zf.write(file_path, arcname=rel)
    return zip_path, sha256_file(zip_path)


def write_manifest(
    web_version: str,
    web_sha: str,
    apk_version: str,
    apk_code: int,
    base_url: str,
    apk_sha: str,
    notes: str,
) -> None:
    base = base_url.rstrip("/")
    doc = {
        "schema_version": 1,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "web_bundle": {
            "version": web_version,
            "min_app_version_code": 1,
            "url": f"{base}/android/dist/web_bundle_v{web_version}.zip",
            "sha256": web_sha,
            "notes": notes or f"移动端同步前端热更新包 v{web_version}",
        },
        "apk": {
            "version_code": apk_code,
            "version_name": apk_version,
            "url": f"https://github.com/As1m0v124/epcare/releases/download/android-v{apk_version}/epcare-v{apk_version}.apk",
            "sha256": apk_sha,
            "notes": f"EPCare Android v{apk_version}（手机热点独立直连 + H.264 图传 + 双层 OTA）",
        },
    }
    MANIFEST_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="1.0.0", help="Web hot-update bundle semver")
    ap.add_argument("--apk-version", default="1.0.0", help="APK versionName")
    ap.add_argument("--apk-code", type=int, default=1, help="APK versionCode")
    ap.add_argument(
        "--base-url",
        default="https://raw.githubusercontent.com/As1m0v124/epcare/feat/android-app",
        help="Base raw URL (or LAN HTTP server URL) hosting android/dist/",
    )
    ap.add_argument("--apk-sha256", default="", help="Optional SHA-256 of release APK")
    ap.add_argument("--notes", default="", help="Release notes for manifest")
    args = ap.parse_args()

    sync_web_assets(args.version)
    zip_path, web_sha = pack_zip(args.version)
    write_manifest(
        web_version=args.version,
        web_sha=web_sha,
        apk_version=args.apk_version,
        apk_code=args.apk_code,
        base_url=args.base_url,
        apk_sha=args.apk_sha256,
        notes=args.notes,
    )
    print(f"[OK] Synced assets -> {ASSETS_WEB}")
    print(f"[OK] Packed bundle -> {zip_path} ({zip_path.stat().st_size} bytes, sha256={web_sha[:16]}...)")
    print(f"[OK] Manifest      -> {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
