#!/usr/bin/env python3
"""导出 Antigravity 某个会话为项目可提交的脱敏 Markdown（按本地日期切分，不覆盖其它主机记录）。

从 ~/.gemini/antigravity/brain/<conv_id>/.system_generated/logs/transcript_full.jsonl 读取：
- 保留：用户 <USER_REQUEST> 正文、助手可见文字、关键工具调用名与简短参数、工具报错摘要；
- 剔除：thinking（内部推理）、系统提示/元数据/模型切换通知、常规冗长工具输出、UI 进度工具（update_focus/update_steps）、其它项目会话；
- 自动脱敏 Token/API Key/密码、把家目录与 file:/// 路径替换为 ~。

用法:
  ai312/Scripts/python.exe scripts/export_antigravity_session.py \
    --conv-id 1fc15c31-e8c8-47fa-96de-c6ee37de89dd \
    --host 5070 --before-date 2026-12-09 --split-by-day --update-index

Mac 侧补导同法：
  ai312/bin/python scripts/export_antigravity_session.py \
    --conv-id <Mac侧会话ID> --host mac --split-by-day --update-index
"""
import argparse
import json
import os
import re
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

HOME = os.path.expanduser("~")
DEFAULT_BRAIN_DIR = os.path.join(HOME, ".gemini", "antigravity", "brain")

USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
NOISE_TOOLS = {"update_focus", "update_steps"}
UNRELATED_WORDS = (
    "NapCat", "MC服务器", "MC 服务器", "MCSManager", "果冻猫",
    "AstrBot", "RedSkill", "jellycat", "Titanic", "titanic",
    "kaggle", "bc2f22fb-5479-4fd9-b882-eb96dcf79468",
)


def redact(s: str) -> str:
    s = str(s)
    home_fwd = HOME.replace("\\", "/")
    home_esc = HOME.replace("\\", "\\\\")
    for variant in (
        f"file:///{home_fwd}",
        f"file://{home_fwd}",
        HOME,
        home_esc,
        home_fwd,
    ):
        if variant:
            s = s.replace(variant, "~")
    # 兜底清理其它大小写/反斜杠形式的 Windows 家目录前缀
    s = re.sub(r"(?i)file:///+[a-z]:/users/[^/\s)\"']+", "~", s)
    s = re.sub(r"(?i)[a-z]:(?:\\\\|\\|/)users(?:\\\\|\\|/)[^\\/\s)\"']+", "~", s)
    s = re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[REDACTED_API_KEY]", s)
    s = re.sub(r"gh[pousr]_[A-Za-z0-9]{16,}", "[REDACTED_GITHUB_TOKEN]", s)
    s = re.sub(r"github_pat_[A-Za-z0-9_]{16,}", "[REDACTED_GITHUB_TOKEN]", s)
    s = re.sub(r"AKIA[0-9A-Z]{16}", "[REDACTED_AWS_KEY]", s)
    s = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._-]{10,}", r"\1[REDACTED]", s)
    s = re.sub(r"(?i)(--password\s+)\S+", r"\1[REDACTED]", s)
    for w in UNRELATED_WORDS:
        s = s.replace(w, "[其它项目]")
    return s


def parse_local_dt(ts_str: str, tz_offset_h: int = 8) -> datetime | None:
    if not ts_str:
        return None
    try:
        s = ts_str.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        tz = timezone(timedelta(hours=tz_offset_h))
        return dt.astimezone(tz)
    except Exception:
        return None


def extract_user_text(content) -> str:
    if not isinstance(content, str):
        return ""
    m = USER_REQ_RE.search(content)
    txt = m.group(1).strip() if m else content.strip()
    if "<SYSTEM_MESSAGE>" in txt or txt.startswith("The following is a <SYSTEM_MESSAGE>"):
        return ""
    return txt


def format_tool_call(tc: dict) -> str | None:
    name = str(tc.get("name") or "tool")
    if name in NOISE_TOOLS:
        return None
    args = tc.get("args") or {}
    raw = json.dumps(args, ensure_ascii=False)
    if any(skip in raw for skip in ("agent-sessions", "transcript.jsonl", "transcript_full.jsonl", ".gemini/antigravity/brain")):
        return None
    clean = redact(raw).replace("`", "'").replace("\r", " ").replace("\n", " ")
    if len(clean) > 260:
        clean = clean[:260] + " …"
    return f"> 工具 `{name}`：`{clean}`"


def extract_generic_error(content) -> str | None:
    if not isinstance(content, str):
        return None
    if not re.search(r"Command exited with code [1-9]|Traceback \(most recent call last\)|Encountered error", content):
        return None
    if any(skip in content for skip in ("agent-sessions", "transcript.jsonl", "transcript_full.jsonl")):
        return None
    # 提取最关键的报错末行
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    err_lines = [l for l in lines if re.search(r"Error|Exception|FAILED|fatal:|Command exited with code [1-9]", l)]
    summary = " | ".join(err_lines[-2:]) if err_lines else lines[-1]
    summary = redact(summary).replace("\n", " ")
    if len(summary) > 300:
        summary = summary[:300] + " …"
    return f"> 工具报错：{summary}"


def load_transcript(conv_id: str, brain_dir: str) -> tuple[str, list[dict]]:
    logs_dir = os.path.join(brain_dir, conv_id, ".system_generated", "logs")
    full_p = os.path.join(logs_dir, "transcript_full.jsonl")
    compact_p = os.path.join(logs_dir, "transcript.jsonl")
    src = full_p if os.path.exists(full_p) else compact_p
    if not os.path.exists(src):
        raise SystemExit(f"找不到会话日志：{src}")
    entries = []
    with open(src, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except Exception:
                continue
    return src, entries


def render_day_entries(entries: list[dict], tz_offset_h: int = 8) -> tuple[list[str], dict]:
    lines: list[str] = []
    stats = {"messages": len(entries), "user": 0, "assistant": 0, "tool": 0, "error": 0}
    for obj in entries:
        etype = obj.get("type")
        dt = parse_local_dt(obj.get("created_at", ""), tz_offset_h)
        t_tag = dt.strftime("%H:%M:%S") if dt else ""

        if etype == "USER_INPUT":
            body = extract_user_text(obj.get("content"))
            if not body:
                continue
            stats["user"] += 1
            lines += [f"## 用户（{t_tag}）" if t_tag else "## 用户", "", redact(body), ""]

        elif etype == "PLANNER_RESPONSE":
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                stats["assistant"] += 1
                lines += [f"## 助手（{t_tag}）" if t_tag else "## 助手", "", redact(content.strip()), ""]
            tcs = obj.get("tool_calls") or []
            rendered_tools = []
            for tc in tcs:
                if isinstance(tc, dict):
                    tl = format_tool_call(tc)
                    if tl:
                        stats["tool"] += 1
                        rendered_tools.append(tl)
            if rendered_tools:
                lines += rendered_tools + [""]

        elif etype == "GENERIC":
            err = extract_generic_error(obj.get("content"))
            if err:
                stats["error"] += 1
                lines += [err, ""]

    return lines, stats


def update_index_md(index_path: str, new_rows: list[tuple[str, dict, str, str]]):
    """非破坏式更新 agent-sessions/INDEX.md：保留全部已有 ZCode/Mac 行，按文件名去重追加或刷新。"""
    existing_lines = []
    if os.path.exists(index_path):
        existing_lines = open(index_path, encoding="utf-8").read().splitlines()

    table_rows = []
    header_lines = []
    footer_lines = []
    in_table = False
    passed_table = False
    for line in existing_lines:
        if line.startswith("|"):
            in_table = True
            table_rows.append(line)
        else:
            if in_table:
                passed_table = True
                in_table = False
            if passed_table:
                footer_lines.append(line)
            else:
                header_lines.append(line)

    if len(table_rows) < 2:
        header_lines = ["# Agent 对话记录索引", "", "- 只含本 302 毕设项目；按消息日期切分，每天一个目录。", ""]
        table_rows = [
            "| 日期 | 消息数 | 用户 | 助手 | 工具调用 | 文件 |",
            "|---|---|---|---|---|---|",
        ]

    # 以文件名列作为唯一键，更新或追加新行
    row_by_file = OrderedDict()
    for r in table_rows[2:]:
        parts = [c.strip() for c in r.strip("|").split("|")]
        if len(parts) >= 6:
            fk = parts[5].strip("` ")
            row_by_file[fk] = r

    for day, st, rel_file, host_tag in new_rows:
        label = f"{day} ({host_tag})"
        row_str = f"| {label} | {st['messages']} | {st['user']} | {st['assistant']} | {st['tool']} | `{rel_file}` |"
        row_by_file[rel_file] = row_str

    # 按日期前缀排序保持时间线清晰
    sorted_rows = sorted(row_by_file.values(), key=lambda r: r.split("|")[1].strip()[:10])
    out_lines = header_lines + table_rows[:2] + sorted_rows
    if footer_lines:
        out_lines += footer_lines
    else:
        out_lines += ["", "> 说明：包含 Mac 与 Windows RTX 5070 双主机的 ZCode / Antigravity 本项目对话归档（均已脱敏）。"]
    open(index_path, "w", encoding="utf-8").write("\n".join(out_lines).rstrip() + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conv-id", required=True, help="Antigravity 会话 UUID")
    ap.add_argument("--brain-dir", default=DEFAULT_BRAIN_DIR)
    ap.add_argument("--host", default="5070", help="主机标识（如 5070 / mac）")
    ap.add_argument("--title", default="epcare")
    ap.add_argument("--from-date", default="", help="起始日期 YYYY-MM-DD（含）")
    ap.add_argument("--to-date", default="", help="结束日期 YYYY-MM-DD（含）")
    ap.add_argument("--before-date", default="", help="严格早于该日期 YYYY-MM-DD（不含，避免导出当前导出指令本身）")
    ap.add_argument("--tz-offset", type=int, default=8, help="本地时区偏移小时（默认 +8）")
    ap.add_argument("--split-by-day", action="store_true", help="按本地日期拆到 agent-sessions/<YYYY-MM-DD>/")
    ap.add_argument("--out-root", default="agent-sessions")
    ap.add_argument("--update-index", action="store_true", help="非破坏式更新 agent-sessions/INDEX.md")
    args = ap.parse_args()

    if not re.match(r"^[0-9a-fA-F-]{8,64}$", args.conv_id):
        raise SystemExit("conv-id 格式不对")

    src, entries = load_transcript(args.conv_id, args.brain_dir)
    days: OrderedDict[str, list[dict]] = OrderedDict()
    for obj in entries:
        dt = parse_local_dt(obj.get("created_at", ""), args.tz_offset)
        if not dt:
            continue
        day = dt.strftime("%Y-%m-%d")
        if args.from_date and day < args.from_date:
            continue
        if args.to_date and day > args.to_date:
            continue
        if args.before_date and day >= args.before_date:
            continue
        days.setdefault(day, []).append(obj)

    if not days:
        raise SystemExit("筛选范围内没有可导出的消息")

    new_index_rows = []
    for day, group in days.items():
        body, st = render_day_entries(group, args.tz_offset)
        if st["user"] == 0 and st["assistant"] == 0:
            continue
        out_dir = os.path.join(args.out_root, day)
        os.makedirs(out_dir, exist_ok=True)
        fname = f"antigravity-{args.title}-{args.host}-{day}.md"
        out_md = os.path.join(out_dir, fname)
        header = [
            f"# {args.title} · Antigravity 对话记录（{day} · {args.host}）",
            "",
            f"- 会话 ID：`{args.conv_id}`",
            f"- 工具与主机：Antigravity（{args.host}）",
            f"- 当日统计：用户 {st['user']} 条、助手文本 {st['assistant']} 条、工具调用 {st['tool']} 次（报错 {st['error']} 次）",
            "- 范围：仅本 302 毕设项目；已剔除 thinking、系统提示、元数据、常规冗长工具输出与其它项目。",
            "- 说明：由 `scripts/export_antigravity_session.py` 脱敏导出。",
            "",
        ]
        open(out_md, "w", encoding="utf-8").write("\n".join(header + body).rstrip() + "\n")

        meta_name = f"antigravity-{args.host}-metadata.json"
        meta = {
            "tool": "antigravity",
            "host": args.host,
            "conversation_id": args.conv_id,
            "date": day,
            "source": redact(src),
            "events": st["messages"],
            "user_turns": st["user"],
            "assistant_texts": st["assistant"],
            "tool_calls": st["tool"],
            "tool_errors": st["error"],
            "excluded": ["thinking", "system_message", "metadata", "noise_ui_tools", "tool outputs (non-error)"],
        }
        json.dump(meta, open(os.path.join(out_dir, meta_name), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)

        readme_p = os.path.join(out_dir, "README.md")
        if not os.path.exists(readme_p):
            readme = (
                f"# agent-sessions / {day}\n\n"
                f"本目录是 302 毕设项目在 Antigravity（{args.host}）里的对话脱敏导出。\n\n"
                f"- 会话：`{args.conv_id}`\n"
                f"- 文件：`{fname}`\n"
                f"- 统计：用户 {st['user']} 条、助手文本 {st['assistant']} 条、工具调用 {st['tool']} 次（报错 {st['error']} 次）\n"
            )
            open(readme_p, "w", encoding="utf-8").write(readme)

        rel_file = f"{day}/{fname}"
        new_index_rows.append((day, st, rel_file, f"Antigravity-{args.host}"))
        print(f"  {day}: {out_md} ({os.path.getsize(out_md)/1024:.1f} KB) | user={st['user']} asst={st['assistant']} tool={st['tool']} err={st['error']}")

    if args.update_index and new_index_rows:
        idx_p = os.path.join(args.out_root, "INDEX.md")
        update_index_md(idx_p, new_index_rows)
        print(f"已更新索引：{idx_p}（新增/刷新 {len(new_index_rows)} 行）")


if __name__ == "__main__":
    main()
