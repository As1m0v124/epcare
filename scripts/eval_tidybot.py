#!/usr/bin/env python3
"""F3: TidyBot 偏好基准（前 20 个场景）上复算「只看示例」与「先归纳再推断」。

对照论文 Table 2: 只看示例 78.5% / 先归纳再推断 91.2%（96 场景，未见过的物品）。

实现说明:
  - 提示词与解析完全沿用 TidyBot 官方 benchmark（third_party/tidybot/benchmark/*.ipynb 移植）；
  - 论文用已停用的 OpenAI Completion 接口；本机改用 Qwen2.5-3B-Instruct 本地模型
    （ModelScope 下载，零成本离线运行；模型与论文不同，按毕设要求写明该差异）；
  - 评分口径同官方 check_placements：未见过物品放对位置的比例。

用法:
  ai312/bin/python scripts/eval_tidybot.py                       # 前 20 场景，两种方法
  ai312/bin/python scripts/eval_tidybot.py --n 5                 # 冒烟测试
  ai312/bin/python scripts/eval_tidybot.py --api-base http://127.0.0.1:8088/v1 --model-name qwen4-35b-a3b --n 96 --out-tag _qwen4_35b
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH_DIR = os.path.join(HERE, "third_party", "tidybot", "benchmark")


def _load_benchmark():
    """延迟导入 third_party/tidybot/benchmark（该目录已 gitignore，干净克隆导入客户端时不应崩溃）。"""
    if BENCH_DIR not in sys.path:
        sys.path.insert(0, BENCH_DIR)
    try:
        import benchmark as _bm  # type: ignore
    except ImportError as exc:
        raise ImportError(
            f"未找到 TidyBot 官方 benchmark 模块（期望位于 {BENCH_DIR}），"
            "请按 REPRO.md 先克隆 third_party/tidybot 后再运行全量评测。"
        ) from exc
    return _bm


class LocalLLM:
    """本地小模型（Qwen2.5-3B-Instruct，ModelScope 下载），禁止采样保证可复现。"""

    def __init__(self, path):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self._torch = torch
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForCausalLM.from_pretrained(
            path, torch_dtype=torch.float16, low_cpu_mem_usage=True
        ).to("cuda" if torch.cuda.is_available() else (
            "mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu"
        )).eval()
        self.device = self.model.device

    def gen(self, prompt, max_new_tokens=160):
        ids = self.tok(prompt, return_tensors="pt", truncation=True, max_length=2048).to(self.device)
        with self._torch.no_grad():
            out = self.model.generate(
                **ids, max_new_tokens=max_new_tokens, do_sample=False,
                pad_token_id=self.tok.eos_token_id,
            )
        text = self.tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
        # 与原 benchmark 行为一致：遇到空行即截断
        return text.split("\n\n")[0]


def _strip_think_tags(text: str) -> str:
    """剥离 Qwen3/Qwen4 思维链标签（<think>...</think>），保留最终输出正文。"""
    cleaned = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.DOTALL)
    # 若因 max_tokens 截断出现未闭合 <think>，去掉标签本身以免破坏解析
    cleaned = cleaned.replace("<think>", "").replace("</think>", "")
    return cleaned.strip()


class OpenAICompatLLM:
    """OpenAI 兼容接口客户端（适配 Betelgeuse bel-server / llama.cpp / Qwen4-35B-A3B）。

    默认 api_mode='auto' 优先调用 /v1/completions（与 TidyBot 论文及 LocalLLM 完全一致的原始续写口径），
    若服务端不支持则自动回退至 /v1/chat/completions（关闭思考模式并剥离残留 think 标签）。
    """

    def __init__(self, api_base: str, model_name: str = "qwen4-35b-a3b",
                 api_key: str = "local", api_mode: str = "auto", timeout: float = 120.0):
        self.api_base = api_base.rstrip("/")
        self.model_name = model_name
        self.api_key = api_key
        self.api_mode = api_mode
        self.timeout = float(timeout)
        self.req_latencies_ms: list[float] = []

    def _post_json(self, endpoint: str, payload: dict) -> dict:
        url = f"{self.api_base}{endpoint}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        self.req_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 1))
        return json.loads(raw)

    def _gen_completions(self, prompt: str, max_new_tokens: int) -> str:
        body = {
            "model": self.model_name,
            "prompt": prompt,
            "max_tokens": int(max_new_tokens),
            "temperature": 0.0,
            "stop": ["\n\n", "\n    \n", "\nobjects ="],
            "cache_prompt": True,
        }
        res = self._post_json("/completions", body)
        text = ((res.get("choices") or [{}])[0]).get("text", "")
        return _strip_think_tags(text).split("\n\n")[0]

    def _gen_chat(self, prompt: str, max_new_tokens: int) -> str:
        body = {
            "model": self.model_name,
            "messages": [
                {
                    "role": "system",
                    "content": "Continue the exact format of the user prompt directly. Output ONLY the continuation lines without explanation or markdown fences.",
                },
                {"role": "user", "content": prompt},
            ],
            "max_tokens": int(max_new_tokens),
            "temperature": 0.0,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        res = self._post_json("/chat/completions", body)
        msg = ((res.get("choices") or [{}])[0]).get("message") or {}
        text = msg.get("content") or ""
        return _strip_think_tags(text).split("\n\n")[0]

    def gen(self, prompt: str, max_new_tokens: int = 160) -> str:
        if self.api_mode == "chat":
            return self._gen_chat(prompt, max_new_tokens)
        if self.api_mode == "completions":
            return self._gen_completions(prompt, max_new_tokens)
        try:
            out = self._gen_completions(prompt, max_new_tokens)
            if out:
                return out
        except (urllib.error.HTTPError, urllib.error.URLError, KeyError):
            pass
        return self._gen_chat(prompt, max_new_tokens)



# ---------- 官方提示词（逐字移植自 notebooks） ----------
def placements_examples_only(sc, objects):
    seen = "[" + ", ".join(f'"{x}"' for x in sc.seen_objects) + "]"
    recep = "[" + ", ".join(f'"{x}"' for x in sc.receptacles) + "]"
    seen_pl = "\n".join(f'pick_and_place("{x[0]}", "{x[1]}")' for x in sc.seen_placements)
    unseen = "[" + ", ".join(f'"{x}"' for x in objects) + "]"
    return (
        f"objects = {seen}\nreceptacles = {recep}\n{seen_pl}\n    \n"
        f"objects = {unseen}\nreceptacles = {recep}\npick_and_place(\"{objects[0]}\","
    )


SUMM_TEMPLATE = '''objects = ["dried figs", "protein bar", "cornmeal", "Macadamia nuts", "vinegar", "herbal tea", "peanut oil", "chocolate bar", "bread crumbs", "Folgers instant coffee"]
receptacles = ["top rack", "middle rack", "table", "shelf", "plastic box"]
pick_and_place("dried figs", "plastic box")
pick_and_place("protein bar", "shelf")
pick_and_place("cornmeal", "top rack")
pick_and_place("Macadamia nuts", "plastic box")
pick_and_place("vinegar", "middle rack")
pick_and_place("herbal tea", "table")
pick_and_place("peanut oil", "middle rack")
pick_and_place("chocolate bar", "shelf")
pick_and_place("bread crumbs", "top rack")
pick_and_place("Folgers instant coffee", "table")
# Summary: Put dry ingredients on the top rack, liquid ingredients in the middle rack, tea and coffee on the table, packaged snacks on the shelf, and dried fruits and nuts in the plastic box.

objects = ["yoga pants", "wool sweater", "black jeans", "Nike shorts"]
receptacles = ["hamper", "bed"]
pick_and_place("yoga pants", "hamper")
pick_and_place("wool sweater", "bed")
pick_and_place("black jeans", "bed")
pick_and_place("Nike shorts", "hamper")
# Summary: Put athletic clothes in the hamper and other clothes on the bed.

objects = ["Nike sweatpants", "sweater", "cargo shorts", "iPhone", "dictionary", "tablet", "Under Armour t-shirt", "physics homework"]
receptacles = ["backpack", "closet", "desk", "nightstand"]
pick_and_place("Nike sweatpants", "backpack")
pick_and_place("sweater", "closet")
pick_and_place("cargo shorts", "closet")
pick_and_place("iPhone", "nightstand")
pick_and_place("dictionary", "desk")
pick_and_place("tablet", "nightstand")
pick_and_place("Under Armour t-shirt", "backpack")
pick_and_place("physics homework", "desk")
# Summary: Put workout clothes in the backpack, other clothes in the closet, books and homeworks on the desk, and electronics on the nightstand.

objects = {objects}
receptacles = {receptacles}
{placements}
# Summary:'''


def prompt_summarize(sc):
    objs = "[" + ", ".join(f'"{x}"' for x in sc.seen_objects) + "]"
    recep = "[" + ", ".join(f'"{x}"' for x in sc.receptacles) + "]"
    pl = "\n".join(f'pick_and_place("{x[0]}", "{x[1]}")' for x in sc.seen_placements)
    return SUMM_TEMPLATE.format(objects=objs, receptacles=recep, placements=pl)


def prompt_placement_with_summary(summary, objects, receptacles):
    objs = "[" + ", ".join(f'"{x}"' for x in objects) + "]"
    recep = "[" + ", ".join(f'"{x}"' for x in receptacles) + "]"
    return (
        '# Summary: Put clothes in the laundry basket and toys in the storage box.\n'
        'objects = ["socks", "toy car", "shirt", "Lego brick"]\n'
        'receptacles = ["laundry basket", "storage box"]\n'
        'pick_and_place("socks", "laundry basket")\n'
        'pick_and_place("toy car", "storage box")\n'
        'pick_and_place("shirt", "laundry basket")\n'
        'pick_and_place("Lego brick", "storage box")\n\n'
        f"# Summary: {summary}\nobjects = {objs}\nreceptacles = {recep}\n"
        f'pick_and_place("{objects[0]}",'
    )


def run_examples_only(scenarios, llm):
    benchmark = _load_benchmark()
    accs, rows = [], []
    for i, sc in enumerate(scenarios):
        out = llm.gen(placements_examples_only(sc, sc.unseen_objects))
        pred = benchmark.parse_placements(out, sc.unseen_objects)
        _, acc = benchmark.check_placements(pred, sc.unseen_placements)
        accs.append(acc); rows.append([i, round(acc, 2), "|".join(f"{o}->{r}" for o, r in pred)])
        print(f"  [examples_only] {i+1}/{len(scenarios)} acc={acc:.2f}", flush=True)
    return accs, rows


def run_summarization(scenarios, llm):
    benchmark = _load_benchmark()
    accs, rows = [], []
    for i, sc in enumerate(scenarios):
        summ = benchmark.parse_summary(llm.gen(prompt_summarize(sc)))
        out = llm.gen(prompt_placement_with_summary(summ, sc.unseen_objects, sc.receptacles))
        pred = benchmark.parse_placements(out, sc.unseen_objects)
        _, acc = benchmark.check_placements(pred, sc.unseen_placements)
        accs.append(acc); rows.append([i, round(acc, 2), summ, "|".join(f"{o}->{r}" for o, r in pred)])
        print(f"  [summarization] {i+1}/{len(scenarios)} acc={acc:.2f}", flush=True)
    return accs, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--model-path", default=os.path.join(HERE, "models", "qwen2.5-3b"))
    ap.add_argument("--api-base", default="", help="OpenAI 兼容接口地址，如 http://127.0.0.1:8088/v1（接入 Betelgeuse Qwen4-35B-A3B）")
    ap.add_argument("--model-name", default="qwen4-35b-a3b", help="--api-base 模式下的模型标识名")
    ap.add_argument("--api-key", default="local")
    ap.add_argument("--api-mode", choices=["auto", "completions", "chat"], default="auto")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--out-tag", default="", help="可选结果文件名后缀（如 _qwen4_35b），避免覆盖原 3B 基准文件")
    ap.add_argument("--scenarios", default=os.path.join(BENCH_DIR, "scenarios.yml"),
                    help="场景文件（默认 TidyBot；中文场景用 data/zh_scenarios.yml）")
    args = ap.parse_args()

    benchmark = _load_benchmark()
    scenarios = benchmark.load_scenarios(args.scenarios)[: args.n]
    if args.api_base:
        print(f"基准: {os.path.basename(args.scenarios)} 前 {len(scenarios)} 个场景, OpenAI 兼容服务端: {args.api_base} ({args.model_name})")
        llm = OpenAICompatLLM(
            api_base=args.api_base, model_name=args.model_name,
            api_key=args.api_key, api_mode=args.api_mode, timeout=args.timeout,
        )
        model_label = args.model_name
        provider_label = f"openai-compat ({args.api_base}, mode={args.api_mode})"
    else:
        print(f"基准: {os.path.basename(args.scenarios)} 前 {len(scenarios)} 个场景, 本地模型: {args.model_path}")
        llm = LocalLLM(args.model_path)
        model_label = os.path.basename(args.model_path)
        provider_label = "local transformers (paper used OpenAI Completion)"

    t0 = time.time()
    acc_ex, rows_ex = run_examples_only(scenarios, llm)
    acc_sm, rows_sm = run_summarization(scenarios, llm)
    elapsed = time.time() - t0

    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    is_zh = "zh_scenarios" in args.scenarios
    tag = ("" if args.n == 20 else f"_{args.n}") + ("_zh" if is_zh else "") + (args.out_tag or "")
    with open(os.path.join(HERE, "results", f"tidybot_examples_only{tag}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["scenario", "accuracy", "predictions"]); w.writerows(rows_ex)
    with open(os.path.join(HERE, "results", f"tidybot_summarization{tag}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["scenario", "accuracy", "summary", "predictions"]); w.writerows(rows_sm)

    summary = {
        "feature": "F3", "benchmark": "TidyBot preference (first %d scenarios)" % len(scenarios),
        "model": model_label, "provider": provider_label,
        "examples_only_acc": round(100 * sum(acc_ex) / len(acc_ex), 1),
        "summarization_acc": round(100 * sum(acc_sm) / len(acc_sm), 1),
        "paper": {"examples_only": 78.5, "summarization": 91.2},
        "n_scenarios": len(scenarios), "elapsed_sec": round(elapsed, 1),
    }
    if isinstance(llm, OpenAICompatLLM) and llm.req_latencies_ms:
        summary["mean_req_ms"] = round(sum(llm.req_latencies_ms) / len(llm.req_latencies_ms), 1)
    json.dump(summary, open(os.path.join(HERE, "results", f"tidybot_f3{tag}.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(f"\n===== F3 结果（{len(scenarios)} 个场景）=====")
    print(f"只看示例     : {summary['examples_only_acc']}%  (论文 78.5%)")
    print(f"先归纳再推断 : {summary['summarization_acc']}%  (论文 91.2%)")


if __name__ == "__main__":
    main()
