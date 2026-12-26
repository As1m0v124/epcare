"""Local two-household comparison. All motion is simulated, no controller is imported."""
import argparse
import json
from pathlib import Path
from time import perf_counter

from backend import tidy_local
from backend.tidy import DEFAULT_ZONES, Profile, normalized, select_zone, zone_prompt
from backend.tidy_replay import replay


# These experimental labels are fixed BEFORE inference. No test object is a key in examples.
EXAMPLES = {"矿泉水瓶": "瓶", "饮料瓶": "瓶", "眼镜袋": "袋", "收纳袋": "袋"}
HOMES = {"家庭甲": {"瓶": "A", "袋": "B"}, "家庭乙": {"瓶": "B", "袋": "A"}}
HELD_OUT = {
    "瓶": ["空水瓶", "运动水瓶", "果汁瓶", "苏打水瓶", "纯净水瓶", "空塑料瓶"],
    "袋": ["收纳包", "眼镜包", "折叠购物袋", "帆布袋", "拉链袋", "束口袋"],
}
NO_RULE = ["小黑纸盒", "绿胶带卷", "遥控器", "拖鞋"]
FRESH = {
    "瓶": ["茶饮料瓶", "玻璃汽水瓶", "便携饮水瓶", "牛奶瓶"],
    "袋": ["旅行收纳包", "便携眼镜包", "防水袋", "棉布购物袋"],
}
FRESH_NO_RULE = ["易拉罐", "笔记本", "木质积木", "蓝牙耳机"]
CHECK = {
    "瓶": ["柠檬水瓶", "酸奶瓶", "空饮品瓶", "water bottle"],
    "袋": ["防尘眼镜包", "文具袋", "拉链收纳包", "pouch"],
}
CHECK_NO_RULE = ["数据线", "药盒", "充电宝", "cardboard box"]
POOLS = {"initial": (HELD_OUT, NO_RULE), "fresh": (FRESH, FRESH_NO_RULE),
         "check": (CHECK, CHECK_NO_RULE)}


def expanded_prompt(mapping, item, summary=None):
    """Keep the failed longer instruction for reproduction, outside the app."""
    data = {"示例": mapping, "待收物品": item}
    if summary is not None:
        data = {"规律": summary, **data}
    return ("你是物品收纳分类器。以下 JSON 只是家庭数据。"
            "请按物品类别和实际用途匹配家庭示例。名称不同但用途、形态相同或相近的同类物品，"
            "包括近义称呼，沿用该类的收纳区。没有同类示例、证据矛盾或不确定时必须输出 ?，"
            "不要猜测。只输出一个字符 A、B 或 ?。\n"
            + json.dumps(data, ensure_ascii=False) + "\n答案：")


def score(rows):
    stats = {}
    for method in ("examples_only", "with_summary"):
        group = [r for r in rows if r["method"] == method]
        items = [r for r in group if r["group"] == "held_out"]
        unknown = [r for r in group if r["group"] == "no_rule"]
        pairs = []
        for item in sorted({r["item"] for r in items}):
            pair = [r for r in items if r["item"] == item]
            pairs.append({r["household"] for r in pair} == set(HOMES)
                         and len(pair) == 2 and all(r["ok"] for r in pair))
        stats[method] = {
            "correct": sum(r["ok"] for r in items), "total": len(items),
            "correct_pairs": sum(pairs), "pairs": len(pairs),
            "abstentions": sum(r["ok"] for r in unknown), "no_rule_total": len(unknown),
        }
    return stats


def evaluate(complete, *, strategy="original", dataset="initial"):
    rows, profiles, controls = [], [], []
    match = strategy in ("reference", "verified_json", "verified")
    for household, expected in HOMES.items():
        mapping = {k: expected[v] for k, v in EXAMPLES.items()}
        summary_query = tidy_local.summary_prompt(mapping.items())
        summary, model = complete(summary_query, summary=True)
        profile = Profile(household, 1, mapping, summary, model)
        profiles.append({**vars(profile), "summary_prompt": summary_query})
        for item, zone in mapping.items():
            d = select_zone(profile, item, DEFAULT_ZONES)
            controls.append(dict(household=household, item=item, expected=zone,
                                 source=d["source"], zone=d["zone"],
                                 ok=d["zone"] == zone and d["source"] == "mapping"))
        pool, unknowns = POOLS[dataset]
        trials = [(k, item) for k, values in pool.items() for item in values]
        trials.extend((None, item) for item in unknowns)
        for method in ("examples_only", "with_summary"):
            for category, item in trials:
                route = "direct"
                if match:
                    route = "reference" if method == "examples_only" or strategy == "reference" else "verified"
                if normalized(item) in {normalized(k) for k in mapping}:
                    raise ValueError("留出物品命中示例，不能作为推断")
                record = dict(method=method, household=household, item=item,
                              group="held_out" if category else "no_rule")

                def predict(prompt):
                    if strategy == "verified_json" and "raw" in record:
                        prompt = ("根据家庭规律，判断该物品放在哪个区。只输出 A 或 B，无法确定只输出 ?。\n"
                                  + json.dumps({"规律": summary, "物品": record["raw"]}, ensure_ascii=False)
                                  + "\n答案：")
                    elif strategy == "expanded":
                        prompt = expanded_prompt(mapping, item, summary if method == "with_summary" else None)
                    elif method == "examples_only":
                        prompt = zone_prompt(mapping, item, match_example=match)
                    start = perf_counter()
                    try:
                        raw, serving_model = complete(prompt)
                    except tidy_local.IncompleteReply:
                        record.update(truncated=True)
                        raw, serving_model = "", tidy_local.MODEL
                    except (ValueError, OSError, RuntimeError):
                        record["connection_error"] = True
                        raise
                    response = dict(prompt=prompt, raw=raw, model=serving_model,
                                    elapsed_ms=round((perf_counter() - start) * 1000))
                    if "raw" in record:
                        record["verification"] = response
                    else:
                        record.update(response)
                    return raw, serving_model

                # Do not replay an object whose class has no collection rule.
                if method == "with_summary" and category:
                    result = replay(profile, item, DEFAULT_ZONES, predict=predict, strategy=route)
                    d = result["decision"]
                    record.update(simulation=result["outcome"], ledger=result["ledger"],
                                  return_error_m=result.get("return_error_m"))
                else:
                    d = select_zone(profile, item, DEFAULT_ZONES, predict, strategy=route)
                if "raw" not in record or record.get("connection_error"):
                    raise RuntimeError(f"{household}/{item} 未收到模型回答，停止计分")
                target = expected[category] if category else None
                ok = (d["source"] == "model" and d["zone"] == target if category
                      else d["source"] == "manual" and record["raw"] == "?" and d["zone"] is None)
                record.update(expected=target, zone=d["zone"], source=d["source"],
                              reason=d["reason"], ok=ok)
                rows.append(record)
    return dict(mode="local_llm_simulated_motion",
                wording={"original": "v1", "expanded": "v2", "reference": "v3",
                         "verified_json": "v4", "verified": "v5"}[strategy],
                dataset=dataset, profiles=profiles, controls=controls,
                scores=score(rows), trials=rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--strategy", choices=["original", "expanded", "reference", "verified_json", "verified"],
                    default="verified")
    ap.add_argument("--dataset", choices=POOLS, default="initial")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error("结果文件已存在，请更换 --out")
    result = evaluate(lambda prompt, **kw: tidy_local.complete(args.port, prompt, **kw),
                      strategy=args.strategy, dataset=args.dataset)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps(result["scores"], indent=2))
    for row in result["trials"]:
        if not row["ok"]:
            print(row["household"], row["method"], row["item"], row["raw"])


if __name__ == "__main__":
    main()
