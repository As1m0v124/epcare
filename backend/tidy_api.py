"""登录后的双区管理和离线联调入口。无真机执行路径。"""
import json
import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import db, ml
from .tidy import DEFAULT_ZONES, PRESETS, TAGS, Profile, select_zone
from .tidy_replay import CASES, replay


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Zone(Input):
    name: str = Field(min_length=1, max_length=32)
    enabled: StrictBool


class Layout(Input):
    revision: int = Field(ge=0, strict=True)
    A: Zone
    B: Zone


class Choice(Input):
    household: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=1, strict=True)
    preset: StrictBool = False
    item: str = Field(min_length=1, max_length=80)
    infer: StrictBool = False
    revision: int = Field(ge=0, strict=True)


class Trial(Choice):
    scenario: str = "normal"


def _layout(c):
    row = c.execute("SELECT revision, zones FROM tidy_layout WHERE id=1").fetchone()
    if row is None:
        return 0, DEFAULT_ZONES
    return row["revision"], json.loads(row["zones"])


def _resolve(req):
    with db.conn() as c:
        revision, zones = _layout(c)
        if revision != req.revision:
            raise HTTPException(409, "收纳区已更新，请刷新")
        if req.preset:
            profile = PRESETS.get(req.household)
        else:
            rows = c.execute(
                "SELECT v.*, m.model FROM rule_versions v "
                "LEFT JOIN tidy_rule_models m ON v.id=m.version_id "
                "WHERE v.household=? AND v.active=1", (req.household,)).fetchall()
            if len(rows) > 1:
                raise HTTPException(409, "有多个生效版本，请复核")
            profile = None
            if rows:
                r = rows[0]
                try:
                    mapping = json.loads(r["mapping_json"])
                    if not isinstance(mapping, dict):
                        raise ValueError
                except (ValueError, TypeError):
                    raise HTTPException(409, "当前映射损坏，需复核") from None
                profile = Profile(r["household"], r["version"], mapping,
                                  r["rules_text"] or "", r["model"])
    if not profile or profile.version != req.version:
        raise HTTPException(409, "未找到对应的生效家庭规则，请刷新")
    return profile, zones


def _inference(req):
    if not req.infer:
        return {}
    return dict(predict=ml.predict_tidy_zone,
                strategy="verified" if os.environ.get("EPCARE_TIDY_QWEN_PORT") else "direct")


def build_router(require):
    router = APIRouter(prefix="/api/tidy")

    @router.get("/setup")
    def setup(request: Request):
        user = require(request)
        with db.conn() as c:
            revision, zones = _layout(c)
            profiles = [dict(household=p.household, version=p.version, preset=True,
                             mapping=p.mapping) for p in PRESETS.values()]
            for row in c.execute("SELECT household,version FROM rule_versions "
                                 "WHERE active=1 ORDER BY household"):
                profiles.append(dict(row, preset=False))
        return dict(revision=revision, zones=zones, tags=TAGS, profiles=profiles,
                    local_qwen=bool(os.environ.get("EPCARE_TIDY_QWEN_PORT")),
                    cases=CASES, editable=user["role"] in ("caregiver", "admin"))

    @router.put("/zones")
    def update(request: Request, layout: Layout):
        user = require(request, "caregiver")
        if layout.A.name == layout.B.name:
            raise HTTPException(400, "两个收纳区需要不同名称")
        zones = layout.model_dump(exclude={"revision"})
        with db.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            revision, _ = _layout(c)
            if layout.revision != revision:
                raise HTTPException(409, "配置已改变，请刷新后再保存")
            c.execute("INSERT OR REPLACE INTO tidy_layout(id,revision,zones) VALUES(1,?,?)",
                      (revision + 1, json.dumps(zones, ensure_ascii=False)))
        db.audit(user["username"], "tidy_layout", f"revision={revision + 1}")
        return dict(revision=revision + 1, zones=zones)

    @router.post("/choose")
    def choose(request: Request, req: Choice):
        require(request)
        profile, zones = _resolve(req)
        decision = select_zone(profile, req.item, zones, **_inference(req))
        if req.infer:
            _resolve(req)  # Reject stale versions if the layout changed during generation.
        return dict(revision=req.revision, decision=decision)

    @router.post("/replay")
    def simulate(request: Request, req: Trial):
        require(request)
        if req.scenario not in CASES:
            raise HTTPException(400, "未知回放场景")
        profile, zones = _resolve(req)
        result = replay(profile, req.item, zones, req.scenario, **_inference(req))
        if req.infer:
            _resolve(req)
        return dict(revision=req.revision, zones=zones, summary=profile.summary, **result)

    return router
