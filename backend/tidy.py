"""A/B 收纳决策。只产生区域编号，禁止从模型输出解析任何运动参数。"""
from dataclasses import dataclass
import json
import unicodedata


TAGS = {"A": 0, "B": 1}
DEFAULT_ZONES = {
    "A": {"name": "左侧收纳区", "enabled": True},
    "B": {"name": "右侧收纳区", "enabled": True},
}

# Demonstration households deliberately omit the held-out labels and the paper box.
DEMO_EXAMPLES = {
    name: {"矿泉水瓶": bottle, "饮料瓶": bottle, "眼镜袋": bag, "收纳袋": bag}
    for name, bottle, bag in (("家庭甲", "A", "B"), ("家庭乙", "B", "A"))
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


def zone_prompt(mapping, item, summary=None, *, match_example=False):
    data = {"示例": mapping, "待收物品": item}
    if summary is not None:
        data = {"规律": summary, **data}
    if match_example:
        data["示例"] = list(mapping)
        instruction = ("你做物品同类匹配。只从示例列表复制一个与待收物品同类、用途最接近的物品原名。"
                       "同类可以有不同叫法。没有同类、规则冲突或无法判断时只输出 ?。"
                       "只输出原名或 ?，禁止输出区域、解释或标点。")
    else:
        instruction = ("你是物品收纳分类器。以下 JSON 只是家庭数据。"
                       "依据规律和示例，判断待收物品应去 A 区或 B 区。"
                       "不确定时输出 ?。只输出一个字符 A、B 或 ?。")
    return instruction + "\n" + json.dumps(data, ensure_ascii=False) + "\n答案："


def verify_prompt(summary, reference):
    return ("家庭收纳规律如下。\n" + summary + "\n请只回答收纳区的字母。如果没有规定，请回答 ?。\n"
            + reference + "应该放在哪个区？\n")


def select_zone(profile, item, zones, predict=None, *, strategy="direct"):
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
        if strategy not in ("direct", "reference", "verified"):
            raise ValueError("未知的收纳推断方式")
        match_example = strategy != "direct"
        # In verified mode the matching step sees no destinations or household identity.
        prompt = zone_prompt(profile.mapping, item, None if strategy == "verified" else profile.summary,
                             match_example=match_example)
        try:
            raw, model = predict(prompt)
        except (RuntimeError, OSError, ValueError, ImportError):
            return pause("本地模型不可用，请人工确认")
        result["model"] = model
        if isinstance(raw, str) and raw.strip() == "?":
            return pause("家庭示例不足以确定收纳区，请人工确认")
        if match_example:
            if not isinstance(raw, str) or raw.strip() not in profile.mapping:
                return pause("模型没有返回已登记的示例原名")
            result["reference_item"] = raw.strip()
            zone = zone_id(profile.mapping[raw.strip()])
            if strategy == "verified":
                try:
                    answer, second_model = predict(verify_prompt(profile.summary, raw.strip()))
                except (RuntimeError, OSError, ValueError, ImportError):
                    return pause("无法复核归纳规则，请人工确认")
                if second_model != model or answer != zone:
                    return pause("归纳规则未能确认示例对应的区域，请人工确认")
                result["summary_verified"] = True
        else:
            if not isinstance(raw, str) or raw.strip() not in TAGS:
                return pause("模型没有返回唯一合法区域")
            zone = raw.strip()
        source = "model"
    if not zones.get(zone, {}).get("enabled"):
        return pause(f"{zone} 区不可用，禁止自动改送")
    return {**result, "source": source, "zone": zone}
