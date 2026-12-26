import json
from pathlib import Path

import pytest

from backend import tidy_local
from backend.tidy import DEMO_EXAMPLES
from scripts import eval_tidy_zones as bench
from scripts.check_tidy_labels import label_counts


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/lab_20261226_qwen"


@pytest.mark.parametrize("pool", bench.POOLS)
def test_saved_trials_match_inputs_and_evidence(pool):
    # Independently score expected zones. Never infer success from "completed".
    saved = json.loads((ARCHIVE / f"v5_{pool}.json").read_text(encoding="utf-8"))
    known, unknown = bench.POOLS[pool]
    labels = {name: kind for kind, names in known.items() for name in names}
    keys = set()
    for row in saved["trials"]:
        method, home, item = row["method"], row["household"], row["item"]
        key = (method, home, item)
        assert key not in keys
        keys.add(key)
        assert home in bench.HOMES and method in ("examples_only", "with_summary")
        assert item in labels or item in unknown
        assert row["prompt"] == bench.zone_prompt(DEMO_EXAMPLES[home], item, match_example=True)
        if item in labels:
            expected = bench.HOMES[home][labels[item]]
            assert row["expected"] == expected
            assert row["ok"] == (row["zone"] == expected and row["source"] == "model")
            if method == "with_summary" and row["ok"]:
                assert DEMO_EXAMPLES[home][row["raw"]] == row["verification"]["raw"] == expected
                assert row["simulation"] == "completed" and row["ledger"]["zone"] == expected
        else:
            assert row["ok"] == (row["raw"] == "?" and row["source"] == "manual" and row["zone"] is None)
    assert len(keys) == 4 * (len(labels) + len(unknown))
    assert bench.score(saved["trials"]) == saved["scores"]


@pytest.mark.parametrize("name", ["labels_5070", "labels_patrol"])
def test_archived_detector_labels_count_once_per_household(name):
    saved = json.loads((ARCHIVE / f"{name}.json").read_text(encoding="utf-8"))
    n, labels = label_counts(ROOT / "results" / saved["source"])
    assert n == saved["frames"] and dict(labels) == saved["label_counts"]
    assert len(saved["households"]) == 2
    for home in saved["households"]:
        assert sorted(r["label"] for r in home["rows"]) == sorted(labels)
        for row in home["rows"]:
            d = row["decision"]
            assert d["item"] == row["label"] and d["preset"] is False
            if d["zone"] is not None:
                assert d["summary_verified"] and len(row["calls"]) == 2
            else:
                assert d["source"] == "manual"


@pytest.mark.parametrize("replies,reason", [
    (["A"], "示例原名"), (["空水瓶"], "示例原名"), (["矿泉水瓶", "B"], "未能确认"),
    (["矿泉水瓶", "?"], "未能确认"), (["?"], "人工确认"),
])
def test_mismatch_never_triggers_simulated_motion(replies, reason):
    from backend.tidy import DEFAULT_ZONES, Profile
    from backend.tidy_replay import replay
    profile = Profile("家庭甲", 1, DEMO_EXAMPLES["家庭甲"], "瓶在A，袋在B。", "stub")
    values = iter(replies)
    result = replay(profile, "空水瓶", DEFAULT_ZONES, strategy="verified",
                    predict=lambda _: (next(values), "stub"))
    assert not result["commands"] and result["decision"]["zone"] is None
    assert reason in result["decision"]["reason"]


def test_holdouts_do_not_overlap_any_examples_or_earlier_pool():
    labels = {bench.normalized(k) for k in bench.EXAMPLES}
    for known, unknown in bench.POOLS.values():
        for name in [k for group in known.values() for k in group] + unknown:
            label = bench.normalized(name)
            assert label not in labels
            labels.add(label)


@pytest.mark.parametrize("issue", ["model", "truncated", "empty", "malformed", "redirect", None])
def test_loopback_transport(monkeypatch, issue):
    closed = []

    class Fake:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 18888)

        def request(self, method, url, body, headers):
            assert method == "POST" and url == "/v1/chat/completions"
            assert "Authorization" not in headers
            assert json.loads(body)["messages"] == [{"role": "user", "content": "test"}]

        def getresponse(self):
            self.status = 302 if issue == "redirect" else 200
            return self

        def read(self, size):
            if issue == "malformed":
                return b"{}"
            return json.dumps({
                "model": "else" if issue == "model" else tidy_local.MODEL,
                "choices": [{"finish_reason": "length" if issue == "truncated" else "stop",
                             "message": {"content": "" if issue == "empty" else "A"}}],
            }).encode()

        def close(self):
            closed.append(True)

    monkeypatch.setattr(tidy_local, "HTTPConnection", Fake)
    if issue:
        with pytest.raises(ValueError):
            tidy_local.complete("18888", "test")
    else:
        assert tidy_local.complete(18888, "test") == ("A", tidy_local.MODEL)
    assert closed == [True]


def test_unknown_does_not_count_as_correct_if_service_failed():
    def unavailable(prompt, summary=False):
        if summary:
            return "rule", "stub"
        raise OSError("offline")

    with pytest.raises(RuntimeError, match="停止计分"):
        bench.evaluate(unavailable)


def test_holdout_and_pairing(monkeypatch):
    # Only one unseen item and one out-of-scope item per home for this test.
    monkeypatch.setitem(bench.POOLS, "initial", ({"瓶": ["运动水瓶"]}, ["纸盒"]))
    queries = []

    def fake(prompt, summary=False):
        if summary:
            assert "运动水瓶" not in prompt and "纸盒" not in prompt
            return "generated", "stub"
        data = json.loads(prompt.splitlines()[1])
        assert set(data) <= {"示例", "规律", "待收物品"}
        queries.append(data)
        # Always choosing A should not be scored as a successful household pair.
        return ("A" if data["待收物品"] == "运动水瓶" else "?"), "stub"

    result = bench.evaluate(fake)
    assert {p["household"]: p["mapping"] for p in result["profiles"]} == DEMO_EXAMPLES
    assert len(queries) == 8 and sum("规律" in d for d in queries) == 4
    for stats in result["scores"].values():
        assert (stats["correct"], stats["total"]) == (1, 2)
        assert (stats["correct_pairs"], stats["pairs"]) == (0, 1)
        assert stats["abstentions"] == 2
    assert len(result["controls"]) == 8 and all(c["ok"] for c in result["controls"])
