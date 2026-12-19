"""Tests for EPCare Android web bundle sync & OTA manifest integrity."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANDROID_DIR = ROOT / "android"
ASSETS_WEB = ANDROID_DIR / "app" / "src" / "main" / "assets" / "web"
MANIFEST = ANDROID_DIR / "update_manifest.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def test_android_web_assets_preserve_all_12_views():
    html = (ASSETS_WEB / "index.html").read_text(encoding="utf-8")
    expected_views = [
        "v-dashboard", "v-cockpit", "v-patrol", "v-find",
        "v-rules", "v-rooms", "v-alerts", "v-datahub",
        "v-evalhub", "v-eval", "v-device", "v-audit",
    ]
    for vid in expected_views:
        assert f'id="{vid}"' in html, f"Missing view {vid} in Android web bundle"


def test_android_bridge_has_hotspot_pairing_and_ota_hooks():
    js = (ASSETS_WEB / "app.js").read_text(encoding="utf-8")
    for fn in (
        "startEpHotspotPair",
        "scanEpRobots",
        "connectEpDirectIp",
        "checkAppUpdate",
        "applyWebHotUpdate",
        "rollbackWebHotUpdate",
        "downloadNewApk",
        "/stream.mjpg",
    ):
        assert fn in js, f"Missing Android hook {fn} in bundled app.js"


def test_android_ota_manifest_matches_packed_bundle_sha256():
    doc = json.loads(MANIFEST.read_text(encoding="utf-8"))
    wb = doc["web_bundle"]
    version = wb["version"]
    zip_path = ANDROID_DIR / "dist" / f"web_bundle_v{version}.zip"
    assert zip_path.exists(), f"Missing packed web bundle {zip_path}"
    assert wb["sha256"] == _sha256(zip_path)
    assert doc["apk"]["version_code"] >= 1
