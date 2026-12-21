"""W9 真机 5 次闭环验收与弱光/地毯补采编排脚本（scripts/real_robot_w9_runner.py）。

用途：
1. 返车后在单次护膝真机时段内，按固定协议顺序执行并结构化记录：
   - `grasp`：5 次 `auto_grasp` 自主视觉抓取闭环（默认覆盖水瓶/收纳包）
   - `avoid`：5 次 `avoid_forward` 自主大件绕障闭环
   - `dark_guard`：5 次 `luma < 20` 遮光照度识别校验（仅验证分类，不验证底盘停车）
   - `capture`：弱光 / 地毯测距补采入库（仅调用 `/api/data-hub/capture` 存图，绝不覆盖只读 `calibration_lock.json`）
2. 无小车周自检模式（`--dry-run-sim`）：
   - 完全离线验证编排逻辑、数据结构、安全前置检查与汇总表生成；
   - 默认只输出到终端（绝不写入伪造的真机 `results/real_robot_w9_trials.json`）。

示例：
    # 无小车周验证脚本编排逻辑（不产生假真机数据）
    python scripts/real_robot_w9_runner.py --dry-run-sim

    # 真机上线后执行全套验收并落盘 JSON + Markdown 对照表
    python scripts/real_robot_w9_runner.py --base-url http://127.0.0.1:8000 \\
        --username admin --password <密码> --suite all --trials 5 --confirm-real
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_JSON = os.path.join(ROOT, "results", "real_robot_w9_trials.json")


@dataclass
class TrialRecord:
    suite: str
    trial_idx: int
    target_or_case: str
    ok: bool
    status: str
    elapsed_s: float
    detail: str = ""
    extra: dict = field(default_factory=dict)


class ApiClient:
    """零第三方依赖的 :8000 Cookie 会话 HTTP 客户端。"""

    def __init__(self, base_url: str, timeout: float = 90.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request_json(self, path: str, method: str = "GET", body: dict | None = None) -> dict:
        url = self.base_url + path
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"HTTP {e.code} {method} {path}: {msg}") from e

    def login(self, username: str, password: str) -> dict:
        return self.request_json("/api/login", "POST", {"username": username, "password": password})


class OfflineDryRunClient:
    """无小车周离线干跑桩：仅用于验证编排器状态机与报告格式，严禁充当真机结果。"""

    def login(self, username: str, password: str) -> dict:
        return {"ok": True, "username": username, "role": "admin"}

    def request_json(self, path: str, method: str = "GET", body: dict | None = None) -> dict:
        body = body or {}
        if path == "/api/control/state":
            return {"connected": True, "mode": "dry_run_sim", "battery": 88, "estop": False}
        if path == "/api/tasks/auto_grasp":
            return {
                "ok": True,
                "task_id": 9001,
                "status": "finished",
                "phase": "DONE",
                "mode": "dry_run_sim",
                "message": f"[dry-run-sim] 演练抓取 {body.get('query', '')}",
                "z3_checks": [{"action": "grab", "ok": True, "status": "SAT"}],
            }
        if path == "/api/tasks/avoid_forward":
            return {
                "ok": True,
                "task_id": 9002,
                "status": "finished",
                "bypasses": 1,
                "remaining_m": 0.0,
                "mode": "dry_run_sim",
                "reason": "[dry-run-sim] 演练绕障回中线",
            }
        if path == "/api/eval-hub/test-illumination":
            luma = float(body.get("synthetic_luma", 8.0))
            warn = luma < 20.0
            return {
                "ok": True,
                "source": "dry_run_sim_dark_cover",
                "mean_luma": luma,
                "low_light_warning": warn,
                "redline_luma": 20.0,
                "status": "very_dark_stop" if warn else "ok",
                "advice": "照度低于 20 红线，触发停行告警" if warn else "照度正常",
            }
        if path == "/api/data-hub/capture":
            tag = body.get("tag", "w9")
            return {"ok": True, "file": f"{tag}_dry_run_sim.jpg"}
        raise RuntimeError(f"Unsupported dry-run path: {path}")


def preflight_safety_check(client, allow_non_real: bool = False) -> dict:
    st = client.request_json("/api/control/state", "GET")
    if not st.get("connected"):
        raise RuntimeError("机器人未连接，请先在 :8000 连接真机（STA）后再运行。")
    mode = str(st.get("mode") or "")
    if not allow_non_real and mode != "real":
        raise RuntimeError(f"当前控制模式为 {mode!r} 而非 'real'（若仅离线验证请用 --dry-run-sim 或显式 --allow-replay）。")
    if st.get("estop"):
        raise RuntimeError("机器人正处于急停状态（estop=True），请现场确认安全后解除急停。")
    bat = st.get("battery")
    if bat is not None and float(bat) < 25.0:
        raise RuntimeError(f"电量过低（{bat}% < 25%），拒绝启动真机验收闭环。")
    return st


def _prompt_if_needed(interactive: bool, prompt_text: str) -> None:
    if not interactive:
        return
    ans = input(f"\n[人工现场确认] {prompt_text}（回车继续，输入 q 中止）> ").strip().lower()
    if ans in ("q", "quit", "exit"):
        raise KeyboardInterrupt("操作员手动中止验收")


def run_grasp_trials(
    client,
    trials: int,
    surface: str,
    confirm_real: bool,
    interactive: bool,
    targets: list[str] | None = None,
) -> list[TrialRecord]:
    plan = targets or ["水瓶", "收纳包", "水瓶", "收纳包", "纸箱"]
    out: list[TrialRecord] = []
    for idx in range(1, trials + 1):
        query = plan[(idx - 1) % len(plan)]
        _prompt_if_needed(interactive, f"第 {idx}/{trials} 轮自动夹取：请将【{query}】置于 EP 前方 0.7–1.2m 地面，确认急停可用")
        t0 = time.perf_counter()
        try:
            r = client.request_json(
                "/api/tasks/auto_grasp",
                "POST",
                {
                    "query": query,
                    "surface": surface,
                    "max_dist_m": 2.2,
                    "max_iters": 8,
                    "scan_if_missing": True,
                    "dry_run": not confirm_real,
                    "drop_after": True,
                    "confirm_real": confirm_real,
                    "sync": True,
                },
            )
            elapsed = round(time.perf_counter() - t0, 2)
            ok = bool(r.get("ok") or r.get("status") == "finished")
            out.append(
                TrialRecord(
                    suite="auto_grasp",
                    trial_idx=idx,
                    target_or_case=query,
                    ok=ok,
                    status=str(r.get("status", "unknown")),
                    elapsed_s=elapsed,
                    detail=str(r.get("message", ""))[:180],
                    extra={"task_id": r.get("task_id"), "phase": r.get("phase"), "z3_checks": len(r.get("z3_checks") or [])},
                )
            )
        except Exception as e:
            out.append(
                TrialRecord(
                    suite="auto_grasp",
                    trial_idx=idx,
                    target_or_case=query,
                    ok=False,
                    status="error",
                    elapsed_s=round(time.perf_counter() - t0, 2),
                    detail=str(e)[:180],
                )
            )
    return out


def run_avoid_trials(
    client,
    trials: int,
    surface: str,
    confirm_real: bool,
    interactive: bool,
    distance_m: float = 1.5,
) -> list[TrialRecord]:
    out: list[TrialRecord] = []
    for idx in range(1, trials + 1):
        _prompt_if_needed(interactive, f"第 {idx}/{trials} 轮大件避障：请在 EP 前方 0.9m 放置大纸箱并留出 ≥0.6m 侧向通道")
        t0 = time.perf_counter()
        try:
            r = client.request_json(
                "/api/tasks/avoid_forward",
                "POST",
                {
                    "distance_m": distance_m,
                    "speed": 0.30,
                    "stop_dist_m": 0.95,
                    "max_lateral_m": 0.75,
                    "surface": surface,
                    "rejoin_centerline": True,
                    "dry_run": not confirm_real,
                    "confirm_real": confirm_real,
                },
            )
            elapsed = round(time.perf_counter() - t0, 2)
            ok = bool(r.get("ok") or r.get("status") == "finished")
            out.append(
                TrialRecord(
                    suite="obstacle_avoid",
                    trial_idx=idx,
                    target_or_case=f"box_bypass_{surface}_{distance_m}m",
                    ok=ok,
                    status=str(r.get("status", "unknown")),
                    elapsed_s=elapsed,
                    detail=str(r.get("reason", ""))[:180],
                    extra={
                        "task_id": r.get("task_id"),
                        "bypasses": r.get("bypasses", 0),
                        "remaining_m": r.get("remaining_m"),
                    },
                )
            )
        except Exception as e:
            out.append(
                TrialRecord(
                    suite="obstacle_avoid",
                    trial_idx=idx,
                    target_or_case=f"box_bypass_{surface}_{distance_m}m",
                    ok=False,
                    status="error",
                    elapsed_s=round(time.perf_counter() - t0, 2),
                    detail=str(e)[:180],
                )
            )
    return out


def run_dark_guard_trials(client, trials: int, interactive: bool, dry_run_sim: bool = False) -> list[TrialRecord]:
    out: list[TrialRecord] = []
    for idx in range(1, trials + 1):
        _prompt_if_needed(interactive, f"第 {idx}/{trials} 轮暗光红线验证：请遮挡摄像头或关灯使画面极暗（luma < 20）")
        t0 = time.perf_counter()
        try:
            payload = {"synthetic_luma": 8} if dry_run_sim else {}
            r = client.request_json("/api/eval-hub/test-illumination", "POST", payload)
            elapsed = round(time.perf_counter() - t0, 3)
            triggered = bool(r.get("low_light_warning")) and r.get("status") == "very_dark_stop"
            out.append(
                TrialRecord(
                    suite="dark_guard_luma20",
                    trial_idx=idx,
                    target_or_case="luma_lt_20_stop",
                    ok=triggered,
                    status=str(r.get("status", "unknown")),
                    elapsed_s=elapsed,
                    detail=f"luma={r.get('mean_luma')} (redline<{r.get('redline_luma')}) · {r.get('advice', '')}",
                    extra={"mean_luma": r.get("mean_luma"), "source": r.get("source"),
                           "verification_scope": "illumination_only", "motion_stop_verified": False},
                )
            )
        except Exception as e:
            out.append(
                TrialRecord(
                    suite="dark_guard_luma20",
                    trial_idx=idx,
                    target_or_case="luma_lt_20_stop",
                    ok=False,
                    status="error",
                    elapsed_s=round(time.perf_counter() - t0, 3),
                    detail=str(e)[:180],
                )
            )
    return out


def run_capture_batch(client, count: int, tag: str, interactive: bool) -> list[TrialRecord]:
    out: list[TrialRecord] = []
    for idx in range(1, count + 1):
        _prompt_if_needed(interactive, f"第 {idx}/{count} 张弱光/地毯测距补采：摆好目标距离（如 0.6/1.0/1.4/1.8/2.2m）")
        t0 = time.perf_counter()
        try:
            r = client.request_json("/api/data-hub/capture", "POST", {"tag": f"{tag}_{idx:02d}"})
            out.append(
                TrialRecord(
                    suite="dark_carpet_capture",
                    trial_idx=idx,
                    target_or_case=tag,
                    ok=bool(r.get("file")),
                    status="captured",
                    elapsed_s=round(time.perf_counter() - t0, 3),
                    detail=str(r.get("file", "")),
                )
            )
        except Exception as e:
            out.append(
                TrialRecord(
                    suite="dark_carpet_capture",
                    trial_idx=idx,
                    target_or_case=tag,
                    ok=False,
                    status="error",
                    elapsed_s=round(time.perf_counter() - t0, 3),
                    detail=str(e)[:180],
                )
            )
    return out


def summarize_trials(records: list[TrialRecord], mode: str, is_dry_run_sim: bool) -> dict:
    by_suite: dict[str, dict] = {}
    for rec in records:
        st = by_suite.setdefault(rec.suite, {"passed": 0, "total": 0, "avg_s": 0.0, "_sum_s": 0.0})
        st["total"] += 1
        if rec.ok:
            st["passed"] += 1
        st["_sum_s"] += float(rec.elapsed_s)
    for st in by_suite.values():
        st["pass_rate_pct"] = round(100.0 * st["passed"] / st["total"], 1) if st["total"] else 0.0
        st["avg_s"] = round(st["_sum_s"] / st["total"], 2) if st["total"] else 0.0
        del st["_sum_s"]

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode,
        "dry_run_sim": bool(is_dry_run_sim),
        "real_robot_verified": (not is_dry_run_sim) and mode == "real",
        "summary_by_suite": by_suite,
        "trials": [asdict(r) for r in records],
    }


def format_markdown_summary(report: dict) -> str:
    lines = [
        f"### W9 验收汇总（mode={report['mode']}, real_robot_verified={report['real_robot_verified']}）",
        "",
        "| 验收项 | 通过 / 总轮次 | 通过率 | 平均耗时 (s) |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for suite, st in report["summary_by_suite"].items():
        lines.append(f"| `{suite}` | {st['passed']}/{st['total']} | {st['pass_rate_pct']}% | {st['avg_s']} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="EPCare W9 真机 5 次闭环验收与弱光/地毯补采编排脚本")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000", help="EPCare 后端地址")
    ap.add_argument("--username", default="admin", help="登录用户名")
    ap.add_argument("--password", default="admin123", help="登录密码")
    ap.add_argument("--suite", choices=["all", "grasp", "avoid", "dark_guard", "capture"], default="all")
    ap.add_argument("--trials", type=int, default=5, help="每类闭环验证轮次（默认 5）")
    ap.add_argument("--surface", choices=["tile", "wood", "carpet"], default="tile")
    ap.add_argument("--capture-tag", default="w9_carpet_dim", help="补采图片文件名前缀")
    ap.add_argument("--confirm-real", action="store_true", help="真机现场安全确认（实际触发底盘与机械臂动作）")
    ap.add_argument("--allow-replay", action="store_true", help="允许在 replay 模式下演练调用")
    ap.add_argument("--non-interactive", action="store_true", help="不逐轮等待回车确认")
    ap.add_argument("--dry-run-sim", action="store_true", help="无小车周离线编排自检（绝不覆写真机结果文件）")
    ap.add_argument("--out", default="", help="输出 JSON 路径（真机模式默认 results/real_robot_w9_trials.json）")
    args = ap.parse_args(argv)

    interactive = (not args.non_interactive) and (not args.dry_run_sim)
    if args.dry_run_sim:
        client = OfflineDryRunClient()
    else:
        client = ApiClient(args.base_url)

    client.login(args.username, args.password)
    state = preflight_safety_check(client, allow_non_real=(args.dry_run_sim or args.allow_replay))

    records: list[TrialRecord] = []
    if args.suite in ("all", "grasp"):
        records.extend(run_grasp_trials(client, args.trials, args.surface, args.confirm_real, interactive))
    if args.suite in ("all", "avoid"):
        records.extend(run_avoid_trials(client, args.trials, args.surface, args.confirm_real, interactive))
    if args.suite in ("all", "dark_guard"):
        records.extend(run_dark_guard_trials(client, args.trials, interactive, dry_run_sim=args.dry_run_sim))
    if args.suite in ("all", "capture"):
        records.extend(run_capture_batch(client, args.trials, args.capture_tag, interactive))

    report = summarize_trials(records, mode=str(state.get("mode", "unknown")), is_dry_run_sim=args.dry_run_sim)
    print(format_markdown_summary(report))

    out_path = args.out
    if not out_path and not args.dry_run_sim:
        out_path = DEFAULT_OUT_JSON
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"\n[SAVED] {out_path}")
    else:
        print("\n[DRY-RUN-SIM] 编排自检完成，未写入真机结果文件（严守无车周不造数红线）。")

    all_ok = all(r.ok for r in records)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
