"""Replay unique *detector labels* against a local model, without any motion."""
import argparse
from collections import Counter
import json
from pathlib import Path

from backend.tidy import DEFAULT_ZONES, DEMO_EXAMPLES, Profile, select_zone
from backend.tidy_local import complete, summary_prompt


def label_counts(path):
    labels = Counter()
    frames = 0
    with path.open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            frames += 1
            for item in row["items"]:
                label = item["label"]
                if not isinstance(label, str) or not label.strip():
                    raise ValueError("检测结果存在空标签")
                labels[label] += 1
    return frames, labels


def check(archive, generate):
    frames, labels = label_counts(archive)
    result = dict(mode="archived_labels_only", source=archive.name,
                  frames=frames, label_counts=dict(labels), households=[])
    for name, mapping in DEMO_EXAMPLES.items():
        question = summary_prompt(mapping.items())
        summary, model = generate(question, summary=True)
        profile = Profile(name, 1, mapping, summary, model)
        rows = []
        for label in sorted(labels):
            calls = []

            def predict(prompt):
                raw, provider = generate(prompt)
                calls.append(dict(prompt=prompt, raw=raw, model=provider))
                return raw, provider

            d = select_zone(profile, label, DEFAULT_ZONES, predict, strategy="verified")
            if not calls or (d.get("reference_item") and len(calls) != 2):
                raise RuntimeError(f"缺少模型响应，停止核对 {label}")
            rows.append(dict(label=label, calls=calls, decision=d))
        result["households"].append(dict(profile=vars(profile), summary_prompt=question, rows=rows))
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--archive", type=Path, default=Path("results/det_gdino_joint_5070_gt30.jsonl"))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error("请选择新的输出文件")
    result = check(args.archive, lambda prompt, **kw: complete(args.port, prompt, **kw))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(result["label_counts"])
    for home in result["households"]:
        for row in home["rows"]:
            d = row["decision"]
            print(d["household"], row["label"], d.get("reference_item"), d["zone"], d["reason"])


if __name__ == "__main__":
    main()
