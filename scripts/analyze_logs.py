#!/usr/bin/env python3
"""汇总 EPCare 运行日志：后端请求 / 前端事件 / 控制动作 / 控制审计。

用法:
  ai312\\Scripts\\python.exe scripts/analyze_logs.py
  ai312\\Scripts\\python.exe scripts/analyze_logs.py --tail 5000 --json

输出默认是 Markdown 表；--json 输出机器可读结果。
"""
import argparse
import json
import os
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIR = os.path.join(HERE, "logs")


def read_jsonl(path, tail=0):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows[-tail:] if tail else rows


def pct(values, p):
    if not values:
        return None
    vals = sorted(values)
    k = (len(vals) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 2)


def summarize_requests(rows, label):
    if not rows:
        return {"label": label, "n": 0}
    status = Counter(str(r.get("status")) for r in rows)
    paths = Counter(r.get("path", "") for r in rows)
    durations = [float(r.get("duration_ms", 0)) for r in rows if r.get("duration_ms") is not None]
    users = Counter(r.get("user") or "anonymous" for r in rows)
    return {
        "label": label, "n": len(rows),
        "status": dict(status.most_common()),
        "top_paths": dict(paths.most_common(10)),
        "p50_ms": pct(durations, 0.50), "p95_ms": pct(durations, 0.95),
        "max_ms": round(max(durations), 2) if durations else None,
        "users": dict(users.most_common(10)),
    }


def summarize_frontend(rows):
    if not rows:
        return {"n": 0}
    kinds = Counter(r.get("event", {}).get("kind", "unknown") for r in rows)
    errors = Counter()
    for r in rows:
        e = r.get("event", {})
        kind = e.get("kind", "")
        if kind in ("js_error", "api_network_error", "promise_rejection"):
            data = e.get("data") or {}
            msg = data.get("message") or data.get("error") or data.get("reason") or ""
            errors[f"{kind}: {str(msg)[:160]}"] += 1
    views = Counter((r.get("event", {}).get("data") or {}).get("view") or
                    (r.get("event", {}).get("view")) or "—" for r in rows)
    return {"n": len(rows), "kinds": dict(kinds.most_common()),
            "top_errors": dict(errors.most_common(10)),
            "views": dict(views.most_common(10))}


def summarize_actions(rows):
    if not rows:
        return {"n": 0}
    actions = Counter(r.get("action", "") for r in rows)
    outcomes = Counter(r.get("outcome", "") for r in rows)
    durations = [float(r.get("duration_ms", 0)) for r in rows if r.get("duration_ms") is not None]
    queue_max = max((int(r.get("queue_size", 0)) for r in rows), default=0)
    return {"n": len(rows), "actions": dict(actions.most_common()),
            "outcomes": dict(outcomes.most_common()),
            "p50_ms": pct(durations, 0.50), "p95_ms": pct(durations, 0.95),
            "queue_size_max": queue_max}


def summarize_audit(rows):
    if not rows:
        return {"n": 0}
    return {"n": len(rows), "events": dict(Counter(r.get("event", "") for r in rows).most_common(10))}


def summarize_infer(rows):
    if not rows:
        return {"n": 0}
    queries = Counter(r.get("query", "") for r in rows)
    durations = [float(r.get("latency_ms", 0)) for r in rows if r.get("latency_ms") is not None]
    return {"n": len(rows), "queries": dict(queries.most_common(10)),
            "p50_ms": pct(durations, 0.50), "p95_ms": pct(durations, 0.95),
            "avg_boxes": round(sum(int(r.get("n_boxes", 0)) for r in rows) / len(rows), 2),
            "with_depth": sum(1 for r in rows if r.get("with_depth")),
            "clients": dict(Counter(r.get("client") or "unknown" for r in rows).most_common(10))}


def print_md(result):
    b, f, a, au = result["backend"], result["frontend"], result["control_actions"], result["control_audit"]
    print("# EPCare 运行日志汇总\n")
    print("## 后端请求\n")
    if b.get("n"):
        print(f"- 请求 {b['n']} 条；p50 {b['p50_ms']} ms / p95 {b['p95_ms']} ms / max {b['max_ms']} ms")
        print(f"- 状态码：{b['status']}")
        print(f"- 用户：{b['users']}")
        print(f"- 高频路径：{b['top_paths']}")
    else:
        print("- 暂无 backend_requests.jsonl")
    print("\n## 前端事件\n")
    if f.get("n"):
        print(f"- 事件 {f['n']} 条；类型：{f['kinds']}")
        print(f"- 高频视图：{f['views']}")
        if f["top_errors"]:
            print("- 错误 Top：")
            for k, v in f["top_errors"].items():
                print(f"  - {v}× {k}")
    else:
        print("- 暂无 frontend_events.jsonl")
    print("\n## 控制动作\n")
    if a.get("n"):
        print(f"- 动作 {a['n']} 条；p50 {a['p50_ms']} ms / p95 {a['p95_ms']} ms；队列最大 {a['queue_size_max']}")
        print(f"- 动作分布：{a['actions']}")
        print(f"- 结果分布：{a['outcomes']}")
    else:
        print("- 暂无 control_actions.jsonl")
    print("\n## 控制审计\n")
    print(f"- 审计 {au.get('n', 0)} 条；事件：{au.get('events', {})}")
    inf = result.get("infer", {})
    print("\n## 远程推理\n")
    if inf.get("n"):
        print(f"- 请求 {inf['n']} 条；p50 {inf['p50_ms']} ms / p95 {inf['p95_ms']} ms；平均框数 {inf['avg_boxes']}")
        print(f"- query 分布：{inf['queries']}")
        print(f"- with_depth：{inf['with_depth']}；客户端：{inf['clients']}")
    else:
        print("- 暂无 infer_requests.jsonl")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--tail", type=int, default=0, help="只分析每个文件最后 N 行（0=全部）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    d = args.dir
    result = {
        "backend": summarize_requests(read_jsonl(os.path.join(d, "backend_requests.jsonl"), args.tail), "backend"),
        "control_requests": summarize_requests(read_jsonl(os.path.join(d, "control_requests.jsonl"), args.tail), "control"),
        "frontend": summarize_frontend(read_jsonl(os.path.join(d, "frontend_events.jsonl"), args.tail)),
        "control_actions": summarize_actions(read_jsonl(os.path.join(d, "control_actions.jsonl"), args.tail)),
        "control_audit": summarize_audit(read_jsonl(os.path.join(d, "control_audit.jsonl"), args.tail)),
        "infer": summarize_infer(read_jsonl(os.path.join(d, "infer_requests.jsonl"), args.tail)),
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_md(result)


if __name__ == "__main__":
    main()
