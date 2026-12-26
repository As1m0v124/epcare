"""从仓库根目录执行 python -m scripts.replay_tidy。无 SDK 和真机连接。"""
import json
import sys

from backend.tidy import DEFAULT_ZONES, PRESETS
from backend.tidy_replay import replay


def checks():
    for household, targets in (("家庭甲", "ABB"), ("家庭乙", "BAA")):
        for item, target in zip(("空水瓶", "收纳包", "小黑纸盒"), targets):
            yield household, item, "normal", target, "返航", "placed"
    for case, stage, ledger in (
        ("unknown", "选区", "unchanged"), ("conflict", "选区", "unchanged"),
        ("empty", "抓取", "unchanged"), ("blocked", "运输", "needs_review"),
        ("dropped", "运输", "needs_review"), ("wrong_tag", "停靠", "needs_review"),
        ("release", "放置", "needs_review"), ("outside", "放置", "needs_review"),
        ("hidden_tag", "放置", "needs_review"), ("return", "返航", "placed"),
    ):
        yield "家庭甲", "空水瓶", case, None if stage == "选区" else "A", stage, ledger


def main():
    rows = []
    for family, item, case, expected, end, ledger in checks():
        r = replay(PRESETS[family], item, DEFAULT_ZONES, case)
        d, last = r["decision"], r["steps"][-1]
        passed = (d["zone"] == expected and last["stage"] == end
                  and r["outcome"] == ("completed" if case == "normal" else "review")
                  and r["ledger"]["status"] == ledger)
        rows.append(dict(household=family, version=d["version"], item=item, scenario=case,
                         source=d["source"], expected_zone=expected, zone=d["zone"],
                         last_stage=last["stage"], detail=last["detail"],
                         outcome=r["outcome"], ledger=r["ledger"]["status"],
                         checks=[c["status"] for c in r.get("checks", [])], passed=passed))
    print(json.dumps(dict(mode="simulation", passed=sum(r["passed"] for r in rows),
                          total=len(rows), trials=rows), ensure_ascii=False, indent=2))
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
