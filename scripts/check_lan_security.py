#!/usr/bin/env python3
"""EPCare 局域网安全卫生一键自检脚本（scripts/check_lan_security.py）。"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import security_hygiene  # noqa: E402


def main() -> None:
    report = security_hygiene.audit_lan_security(ROOT)
    print(f"=== EPCare 局域网安全卫生自检 (PASS={report['pass_count']} WARN={report['warn_count']} FAIL={report['fail_count']}) ===")
    for item in report["checks"]:
        tag = item["status"].upper().ljust(4)
        print(f"  [{tag}] {item['check']}: {item['detail']}")
    print(f"  [OVERALL_OK] {report['ok']}")
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
