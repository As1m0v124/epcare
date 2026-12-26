"""双区决策和离线回放回归。所有数据库、夹取反馈和位置均隔离。"""
import pytest
from fastapi.testclient import TestClient

from backend import app as web, db, tidy_replay
from backend.tidy import DEFAULT_ZONES, PRESETS, select_zone
from backend.z3_ep_safety_verifier import verify
from scripts.replay_tidy import checks


def forbidden(*args, **kwargs):
    pytest.fail("联调不应访问控制服务或未授权的模型")


@pytest.mark.parametrize("family,item,case,expected,stage,ledger", list(checks()))
def test_scenarios(monkeypatch, family, item, case, expected, stage, ledger):
    monkeypatch.setattr(web, "ctrl", forbidden)
    monkeypatch.setattr(db, "conn", forbidden)
    r = tidy_replay.replay(PRESETS[family], item, DEFAULT_ZONES, case, forbidden)
    assert r["mode"] == "simulation"
    assert r["outcome"] == ("completed" if case == "normal" else "review")
    assert r["ledger"]["status"] == ledger
    assert r["decision"]["zone"] == expected
    assert r["steps"][-1]["stage"] == stage
    assert r["steps"][-1]["ok"] == (case == "normal")
    commands = r["commands"]
    if not expected:
        assert not commands
        return
    assert r["decision"]["source"] == "mapping"
    assert r["distances_m"][-1] < r["distances_m"][0]
    assert r["checks"][-1]["action"] == "grab" and r["checks"][-1]["ok"]
    gripper = [a["body"]["action"] for a in commands if a["path"] == "/grab"]
    if case in ("empty", "blocked", "dropped", "wrong_tag"):
        assert gripper == ["open", "close"]
    else:
        assert gripper == ["open", "close", "open"]
    if case != "normal":
        assert commands[-1]["path"] == "/stop"
    if ledger == "placed":
        assert r["ledger"]["new_id"] != r["ledger"]["origin_id"]
        assert r["ledger"]["zone"] == expected
        assert (r["return_error_m"] <= 0.05) == (case != "return")
    else:
        assert "new_id" not in r["ledger"] and "return_error_m" not in r


@pytest.mark.parametrize("output", ["?", "A 或 B", "C", "A\nB", "去A", "A;move", None])
def test_non_unique_or_illegal_inference_is_not_a_command(output):
    r = tidy_replay.replay(PRESETS["家庭甲"], "新物品", DEFAULT_ZONES,
                           predict=lambda _: (output, "stub"))
    assert r["decision"]["source"] == "manual"
    assert not r["commands"] and r["decision"]["zone"] is None


def test_unseen_only_explicit_inference_and_no_rerouting():
    p = PRESETS["家庭甲"]
    assert not select_zone(p, "一只瓶子", DEFAULT_ZONES)["zone"]
    assert select_zone(p, "空水瓶", DEFAULT_ZONES, forbidden)["source"] == "mapping"
    calls = []

    def predict(prompt):
        calls.append(prompt)
        return "A", "stub"

    r = select_zone(p, "一只瓶子", DEFAULT_ZONES, predict)
    assert (r["source"], r["zone"], r["model"]) == ("model", "A", "stub")
    assert p.summary in calls[0] and "一只瓶子" in calls[0]
    closed = dict(DEFAULT_ZONES, A={"enabled": False})
    assert select_zone(p, "一只瓶子", closed, predict)["zone"] is None
    assert select_zone(p, "空水瓶", closed, forbidden)["zone"] is None


def test_offset_forwarded_to_grasp_contract(monkeypatch):
    original = tidy_replay.ag.z3v.verify
    detect = tidy_replay.SimulatedRobot.detect
    saved = []

    def observe(self, *args):
        items, rest = detect(self, *args)
        items[0]["box"] = [344, 140, 384, 270]  # (364-320)/640 = 0.06875
        return items, rest

    def spy(params, **kw):
        if kw["action"] == "grab":
            saved.append(params["du_px"])
        return original(params, **kw)

    monkeypatch.setattr(tidy_replay.SimulatedRobot, "detect", observe)
    monkeypatch.setattr(tidy_replay.ag.z3v, "verify", spy)
    r = tidy_replay.replay(PRESETS["家庭甲"], "空水瓶", DEFAULT_ZONES)
    assert r["outcome"] == "completed"
    assert saved == [pytest.approx(0.06875, abs=0.000051)]


@pytest.mark.parametrize("use_z3", [True, False])
def test_grab_requires_valid_offset_even_for_independent_callers(use_z3):
    data = {"d_pred": 0.28, "arm_dx_mm": 50}
    for invalid in [{}, *[{"du_px": dx} for dx in (None, "", "NaN", float("inf"),
                                                    False, -0.1201, 0.13)]]:
        res = verify({**data, **invalid}, action="grab", use_z3=use_z3)
        assert not res["ok"] and "C3_ARM_GRASP_REACH_ENVELOPE" in res["unsat_core"]
    for dx in (0, 0.06875, -0.12, 0.12):
        assert verify({**data, "du_px": dx}, action="grab", use_z3=use_z3)["ok"]
    assert verify({"d_pred": 0.62}, action="move", use_z3=use_z3)["ok"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(web, "ctrl", forbidden)
    monkeypatch.delenv("LLM_API_BASE", raising=False)
    monkeypatch.delenv("ENABLE_LLM", raising=False)
    monkeypatch.delenv("EPCARE_TIDY_QWEN_PORT", raising=False)
    with TestClient(web.app) as c:
        yield c


def login(client, user, role):
    client.cookies.set("epcare_session", web.make_session(dict(username=user, role=role)))


def trial(**kwargs):
    return {**dict(household="家庭甲", preset=True, version=1,
                   revision=0, item="空水瓶"), **kwargs}


def test_loopback_rules_and_replay(client, monkeypatch):
    from backend import tidy_local
    from backend.tidy import DEMO_EXAMPLES

    login(client, "review", "caregiver")
    monkeypatch.setenv("EPCARE_TIDY_QWEN_PORT", "18888")
    monkeypatch.setenv("LLM_API_BASE", "https://invalid.example/v1")
    monkeypatch.setattr(web.ml, "_openai_compat_rules", forbidden)
    monkeypatch.setattr(web.ml, "_local_completion", forbidden)
    calls = []

    def complete(port, prompt, summary=False):
        assert str(port) == "18888"
        calls.append(prompt)
        if summary:
            return "瓶放 A，袋放 B。", tidy_local.MODEL
        if "瓶放 A，袋放 B。" in prompt:
            assert "矿泉水瓶" in prompt and "空水瓶" not in prompt
            return "A", tidy_local.MODEL
        assert '"A"' not in prompt and '"B"' not in prompt
        return ("?" if "遥控器" in prompt else "矿泉水瓶"), tidy_local.MODEL

    monkeypatch.setattr(tidy_local, "complete", complete)
    body = dict(household="家庭甲", examples=[f"{k}:{v}" for k, v in DEMO_EXAMPLES["家庭甲"].items()])
    saved = client.post("/api/rules", json=body).json()
    assert saved["model"] == tidy_local.MODEL
    assert "空水瓶" not in calls[0]
    assert client.get("/api/tidy/setup").json()["local_qwen"]

    def run(item):
        return client.post("/api/tidy/replay", json=trial(preset=False, infer=True, item=item))

    assert run("饮料瓶").json()["decision"]["source"] == "mapping"
    assert len(calls) == 1
    r = run("空水瓶").json()
    assert r["outcome"] == "completed" and r["ledger"]["zone"] == "A"
    assert r["decision"]["source"] == "model"
    assert r["decision"]["reference_item"] == "矿泉水瓶"
    assert r["decision"]["summary_verified"] is True
    assert r["summary"] == saved["rules"]
    unknown = run("遥控器").json()
    assert unknown["decision"]["source"] == "manual" and not unknown["commands"]
    assert unknown["decision"]["model"] == tidy_local.MODEL

    def unavailable(*args, **kwargs):
        raise OSError("service down")

    monkeypatch.setattr(tidy_local, "complete", unavailable)
    assert client.post("/api/rules", json=body).status_code == 503
    err = run("空水瓶").json()
    assert err["decision"]["version"] == 1 and not err["commands"]
    assert err["decision"]["model"] is None
    assert run("饮料瓶").json()["decision"]["zone"] == "A"

    def update_during_inference(*args):
        with db.conn() as c:
            c.execute("UPDATE rule_versions SET active=0")
        return "A", tidy_local.MODEL

    monkeypatch.setattr(tidy_local, "complete", update_during_inference)
    assert run("空水瓶").status_code == 409


def test_permissions_and_layout_revisions(client):
    assert client.get("/api/tidy/setup").status_code == 401
    assert client.post("/api/tidy/replay", json=trial()).status_code == 401
    login(client, "reader", "family")
    setup = client.get("/api/tidy/setup").json()
    assert setup["tags"] == {"A": 0, "B": 1}
    layout = dict(setup["zones"], revision=setup["revision"])
    layout["A"]["enabled"] = False
    assert client.put("/api/tidy/zones", json=layout).status_code == 403
    login(client, "review", "caregiver")
    assert client.put("/api/tidy/zones", json=layout).json()["revision"] == 1
    assert client.put("/api/tidy/zones", json=layout).status_code == 409
    assert client.post("/api/tidy/choose", json=trial()).status_code == 409
    r = client.post("/api/tidy/replay", json=trial(revision=1)).json()
    assert not r["commands"] and "不可用" in r["decision"]["reason"]
    assert client.post("/api/tidy/replay", json=trial(mode="real")).status_code == 422
    assert client.post("/api/tidy/replay", json=trial(confirm_real=True)).status_code == 422
    assert client.post("/api/tidy/replay", json=trial(scenario="invalid")).status_code == 400
    assert client.put("/api/tidy/zones", json=dict(layout, C=layout["B"])).status_code == 422


def test_active_versions_and_isolation(client):
    login(client, "review", "caregiver")
    request = trial(preset=False)
    assert client.post("/api/tidy/choose", json=request).status_code == 409

    def create(lines):
        return client.post("/api/rules", json={"household": "家庭甲", "examples": lines})

    assert create(["空水瓶:A", "空水瓶:B"]).status_code == 409
    assert create(["空水瓶:B区", "收纳包:A"]).json()["version"] == 1
    result = client.post("/api/tidy/replay", json=request).json()
    assert result["decision"]["zone"] == "B"
    assert result["decision"]["summary_model"] == "规则回退"
    assert result["decision"]["model"] is None and not result["decision"]["preset"]
    assert client.post("/api/tidy/choose", json=trial()).json()["decision"]["zone"] == "A"
    assert create(["空水瓶:A", "收纳包:B"]).json()["version"] == 2
    assert client.post("/api/tidy/replay", json=request).status_code == 409
    current = dict(request, version=2)
    assert client.post("/api/tidy/choose", json=current).json()["decision"]["zone"] == "A"
    unknown = dict(current, item="玻璃瓶", infer=True)
    review = client.post("/api/tidy/replay", json=unknown).json()
    assert not review["commands"] and "不可用" in review["decision"]["reason"]
    with db.conn() as c:
        for table in ("object_ledger", "object_observations", "tasks"):
            assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        previous = c.execute("SELECT id FROM rule_versions WHERE version=1").fetchone()[0]
    assert client.post("/api/rules/rollback", json=dict(
        household="家庭甲", version_id=previous)).status_code == 200
    assert client.post("/api/tidy/choose", json=request).json()["decision"]["zone"] == "B"
