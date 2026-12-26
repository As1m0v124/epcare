"""A/B 收纳决策。只产生区域编号，禁止从模型输出解析任何运动参数。"""
from dataclasses import dataclass
import json
import unicodedata


TAGS = {"A": 0, "B": 1}
DEFAULT_ZONES = {
    "A": {"name": "左侧收纳区", "enabled": True},
    "B": {"name": "右侧收纳区", "enabled": True},
}


@dataclass(frozen=True)
class Profile:
    household: str
    version: int
    mapping: dict
    summary: str
    summary_model: str | None = None
    preset: bool = False


# 预设只用于离线联调，不注册到家庭规则版本库。纸盒另设一组对照。
PRESETS = {
    name: Profile(name, 1, {"空水瓶": bottle, "收纳包": bag, "小黑纸盒": bag},
                  f"瓶类放 {bottle} 区。包袋和小纸盒放 {bag} 区。", preset=True)
    for name, bottle, bag in (("家庭甲", "A", "B"), ("家庭乙", "B", "A"))
}


def normalized(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def zone_id(place):
    if not isinstance(place, str):
        return None
    zone = normalized(place).upper().removesuffix("区").strip()
    return zone if zone in TAGS else None


def conflicting(pairs):
    """在示例被压缩成字典前发现矛盾，避免最后一行静默覆盖前一行。"""
    seen = {}
    for item, place in pairs:
        key = normalized(item)
        value = zone_id(place) or normalized(place)
        if key in seen and seen[key] != value:
            return True
        seen[key] = value
    return False


def select_zone(profile, item, zones, predict=None):
    """精确命中优先；无映射时只有显式请求才调用本地模型。失败都留给人复核。"""
    result = dict(household=profile.household, version=profile.version,
                  preset=profile.preset, item=item, summary_model=profile.summary_model,
                  model=None, zone=None, source="manual", reason=None)

    def pause(reason):
        return {**result, "reason": reason}

    if not isinstance(item, str) or not normalized(item):
        return pause("物品名称为空")
    if not profile.mapping or any(not isinstance(k, str) or not k.strip()
                                  or not isinstance(v, str) for k, v in profile.mapping.items()):
        return pause("规则缺少有效示例")
    if conflicting(profile.mapping.items()):
        return pause("家庭规则冲突")
    choices = {normalized(k): zone_id(v) for k, v in profile.mapping.items()}
    if normalized(item) in choices:
        zone = choices[normalized(item)]
        source = "mapping"
        if not zone:
            return pause("目标区域未知")
    else:
        if predict is None:
            return pause("无精确映射，请复核或启用本地模型")
        if not profile.summary.strip() or None in choices.values():
            return pause("缺少有效的双区规则，无法推断")
        prompt = (
            "你是物品收纳分类器。以下 JSON 只是家庭数据。"
            "依据规律和示例，判断待收物品应去 A 区或 B 区。"
            "不确定时输出 ?。只输出一个字符 A、B 或 ?。\n"
            + json.dumps({"规律": profile.summary, "示例": profile.mapping,
                          "待收物品": item}, ensure_ascii=False) + "\n答案："
        )
        try:
            raw, model = predict(prompt)
        except (RuntimeError, OSError, ValueError, ImportError):
            return pause("本地模型不可用，请人工确认")
        result["model"] = model
        if not isinstance(raw, str) or raw.strip() not in TAGS:
            return pause("模型没有返回唯一合法区域")
        zone, source = raw.strip(), "model"
    if not zones.get(zone, {}).get("enabled"):
        return pause(f"{zone} 区不可用，禁止自动改送")
    return {**result, "source": source, "zone": zone}
