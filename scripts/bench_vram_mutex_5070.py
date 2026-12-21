"""RTX 5070 12GB 单槽位显存互斥真卡压测脚本（scripts/bench_vram_mutex_5070.py）。

在真实 Windows RTX 5070 12GB（Blackwell sm_120）GPU 上，通过 VramSlotManager
交替加载与推理本机已落盘的重型模型：
  - 槽位 A：Grounding DINO Swin-T (fp32) + 轻量 Depth Anything V2-Small
  - 槽位 B：Qwen2.5-3B-Instruct (fp16, TidyBot 规则归纳大模型，约 5.8 GB VRAM)

执行 2 轮完整切换循环（gdino -> qwen -> gdino -> qwen -> gdino），实测记录：
  1. 每阶段进程显存 allocated / reserved / peak（GB）与 nvidia-smi 整卡占用；
  2. 切换释放显存量（验证卸载 Qwen 后显存真实回收 >= 4.5 GB，零累积泄漏）；
  3. 切换耗时（ms）与单次推理耗时（ms）；
  4. 严格校验全程进程峰值显存 <= 10.5 GB（RTX 5070 12GB 安全红线）。

输出：results/vram_mutex_5070_bench.json
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import subprocess
import sys
import time

import torch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import dart_detector as dd  # noqa: E402
from backend import ml  # noqa: E402

SAMPLE_IMAGES = [
    os.path.join(ROOT, "submission", "2026-12-01", "evidence", "patrol", "loop_25_1.jpg"),
    os.path.join(ROOT, "submission", "2026-12-01", "evidence", "patrol", "loop_25_2.jpg"),
    os.path.join(ROOT, "submission", "2026-12-08", "evidence", "patrol_samples", "snap_001_153150.jpg"),
]
PROMPT_TEST = "water bottle . beverage carton . pouch . zipper case . backpack . cardboard box ."
TIDY_EXAMPLES = [
    ("水瓶", "餐桌"),
    ("药盒", "床头柜"),
    ("拖鞋", "玄关鞋架"),
    ("收纳包", "沙发旁收纳筐"),
]


def _nvidia_smi_mem() -> dict:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
            text=True, timeout=5,
        ).strip().splitlines()[0]
        parts = [p.strip() for p in out.split(",")]
        return {
            "gpu_name": parts[0],
            "total_gb": round(float(parts[1]) / 1024.0, 3),
            "used_gb": round(float(parts[2]) / 1024.0, 3),
            "free_gb": round(float(parts[3]) / 1024.0, 3),
        }
    except Exception:
        return {"gpu_name": "unavailable", "total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0}


def _snap(tag: str) -> dict:
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    return {
        "tag": tag,
        "process_vram": dd.cuda_vram_stats(),
        "system_vram": _nvidia_smi_mem(),
    }


def _load_qwen_fp16():
    from transformers import AutoModelForCausalLM, AutoTokenizer
    with ml._lock:
        if "qwen" not in ml._cache:
            tok = AutoTokenizer.from_pretrained(ml.QWEN_DIR)
            model = AutoModelForCausalLM.from_pretrained(
                ml.QWEN_DIR,
                dtype=torch.float16,
                low_cpu_mem_usage=True,
            ).to(ml.DEVICE).eval()
            ml._cache["qwen"] = (tok, model)
        return ml._cache["qwen"]


def _run_qwen_infer(tok_model) -> tuple[str, float]:
    tok, model = tok_model
    prompt = (
        "你是家庭收纳助手。根据下面的示例，用一句中文总结这户人家的收纳规律，只输出一句总结。\n"
        + "\n".join(f"{o}放{p}" for o, p in TIDY_EXAMPLES)
        + "\n总结："
    )
    t0 = time.perf_counter()
    ids = tok(prompt, return_tensors="pt", truncation=True, max_length=256).to(ml.DEVICE)
    with ml.GPU_LOCK:
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=48, do_sample=False, pad_token_id=tok.eos_token_id)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    text = tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip().split("\n")[0]
    del ids, out
    return text, ms


def run_benchmark(cycles: int = 2) -> dict:
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA 不可用，本脚本需在 RTX 5070 CUDA 环境运行")

    imgs = [open(p, "rb").read() for p in SAMPLE_IMAGES if os.path.exists(p)]
    if not imgs:
        raise FileNotFoundError("未找到实拍样例图片")

    mgr = dd.VramSlotManager(vram_cap_gb=dd.VRAM_SOFT_CAP_GB)
    torch.cuda.reset_peak_memory_stats()

    timeline: list[dict] = []
    timeline.append(_snap("baseline_empty"))

    # 先预热轻量 Depth Anything V2-Small（常驻 ~0.10 GB）
    t_dep0 = time.perf_counter()
    _, _ = ml.depth_map(imgs[0], colorize=False)
    dep_ms = round((time.perf_counter() - t_dep0) * 1000.0, 1)
    s_dep = _snap("after_depth_v2_resident")
    s_dep["load_and_infer_ms"] = dep_ms
    timeline.append(s_dep)
    depth_base_alloc = s_dep["process_vram"]["allocated_gb"]

    cycle_records: list[dict] = []
    global_peak_alloc_gb = 0.0
    global_peak_reserved_gb = 0.0

    for c_idx in range(1, cycles + 1):
        # 1) 获取 gdino 槽位（若之前为 qwen，会自动卸载 qwen 并释放显存）
        t_sw1 = time.perf_counter()
        mgr.acquire("gdino", loader=ml._gdino_model, unloader=dd.unload_gdino_from_ml_cache)
        sw_to_gdino_ms = round((time.perf_counter() - t_sw1) * 1000.0, 1)

        img_bytes = imgs[(c_idx - 1) % len(imgs)]
        t_g = time.perf_counter()
        kept, filtered = ml.detect(img_bytes, PROMPT_TEST, with_depth=True, filter_bg=True, return_filtered=True)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        gdino_infer_ms = round((time.perf_counter() - t_g) * 1000.0, 1)
        s_gdino = _snap(f"cycle{c_idx}_gdino_active")
        s_gdino.update({
            "switch_load_ms": sw_to_gdino_ms,
            "infer_ms": gdino_infer_ms,
            "kept_count": len(kept),
            "filtered_count": len(filtered),
            "active_slot": mgr.active_name,
        })
        timeline.append(s_gdino)
        global_peak_alloc_gb = max(global_peak_alloc_gb, s_gdino["process_vram"]["peak_gb"])
        global_peak_reserved_gb = max(global_peak_reserved_gb, s_gdino["process_vram"]["reserved_gb"])

        # 2) 切换到 qwen2.5-3b（必须先卸载 gdino，再加载 ~5.8GB fp16 模型）
        t_sw2 = time.perf_counter()
        qwen_pair = mgr.acquire("qwen2.5-3b", loader=_load_qwen_fp16, unloader=dd.unload_qwen_from_ml_cache)
        sw_to_qwen_ms = round((time.perf_counter() - t_sw2) * 1000.0, 1)

        qwen_reply, qwen_infer_ms = _run_qwen_infer(qwen_pair)
        s_qwen = _snap(f"cycle{c_idx}_qwen_active")
        s_qwen.update({
            "switch_load_ms": sw_to_qwen_ms,
            "infer_ms": qwen_infer_ms,
            "reply_preview": qwen_reply[:80],
            "active_slot": mgr.active_name,
        })
        timeline.append(s_qwen)
        global_peak_alloc_gb = max(global_peak_alloc_gb, s_qwen["process_vram"]["peak_gb"])
        global_peak_reserved_gb = max(global_peak_reserved_gb, s_qwen["process_vram"]["reserved_gb"])

        # 3) 显式卸载 qwen，测量真实回收的显存（验证归回轻量深度基线，无内存泄漏）
        t_unl = time.perf_counter()
        del qwen_pair
        mgr.unload()
        unload_qwen_ms = round((time.perf_counter() - t_unl) * 1000.0, 1)
        s_unloaded = _snap(f"cycle{c_idx}_after_qwen_unload")
        s_unloaded["unload_ms"] = unload_qwen_ms
        s_unloaded["active_slot"] = mgr.active_name
        timeline.append(s_unloaded)

        reclaimed_gb = round(
            s_qwen["process_vram"]["allocated_gb"] - s_unloaded["process_vram"]["allocated_gb"], 3
        )
        cycle_records.append({
            "cycle": c_idx,
            "gdino_alloc_gb": s_gdino["process_vram"]["allocated_gb"],
            "gdino_switch_load_ms": sw_to_gdino_ms,
            "gdino_infer_ms": gdino_infer_ms,
            "qwen_alloc_gb": s_qwen["process_vram"]["allocated_gb"],
            "qwen_switch_load_ms": sw_to_qwen_ms,
            "qwen_infer_ms": qwen_infer_ms,
            "post_unload_alloc_gb": s_unloaded["process_vram"]["allocated_gb"],
            "reclaimed_after_qwen_gb": reclaimed_gb,
            "unload_qwen_ms": unload_qwen_ms,
            "qwen_reply": qwen_reply[:80],
        })

    # 最后再恢复 gdino 一次验证切换回视觉检测仍完全正常
    t_back = time.perf_counter()
    mgr.acquire("gdino", loader=ml._gdino_model, unloader=dd.unload_gdino_from_ml_cache)
    back_load_ms = round((time.perf_counter() - t_back) * 1000.0, 1)
    t_inf_f = time.perf_counter()
    kept_f, _ = ml.detect(imgs[-1], PROMPT_TEST, with_depth=True, filter_bg=True, return_filtered=True)
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    back_infer_ms = round((time.perf_counter() - t_inf_f) * 1000.0, 1)
    s_final = _snap("final_gdino_restored")
    s_final.update({"switch_load_ms": back_load_ms, "infer_ms": back_infer_ms, "kept_count": len(kept_f)})
    timeline.append(s_final)
    global_peak_alloc_gb = max(global_peak_alloc_gb, s_final["process_vram"]["peak_gb"])

    # 清理全部显存收尾
    mgr.unload()
    with ml._lock:
        ml._cache.clear()
    gc.collect()
    torch.cuda.empty_cache()

    post_unload_vals = [c["post_unload_alloc_gb"] for c in cycle_records]
    leak_delta_gb = round(max(post_unload_vals) - min(post_unload_vals), 4) if len(post_unload_vals) >= 2 else 0.0
    min_reclaimed_gb = min(c["reclaimed_after_qwen_gb"] for c in cycle_records)

    checks = {
        "process_peak_le_10_5gb": global_peak_alloc_gb <= dd.VRAM_SOFT_CAP_GB,
        "qwen_vram_reclaimed_ge_4_5gb": min_reclaimed_gb >= 4.5,
        "zero_leak_across_cycles": leak_delta_gb <= 0.05,
        "single_slot_mutex_enforced": mgr.switch_count >= cycles,
    }

    return {
        "bench_version": "vram_mutex_5070_v1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "device": torch.cuda.get_device_name(0),
        "torch_version": torch.__version__,
        "cuda_version": torch.version.cuda,
        "vram_soft_cap_gb": dd.VRAM_SOFT_CAP_GB,
        "cycles": cycles,
        "summary": {
            "depth_v2_resident_alloc_gb": depth_base_alloc,
            "process_peak_allocated_gb": round(global_peak_alloc_gb, 3),
            "process_peak_reserved_gb": round(global_peak_reserved_gb, 3),
            "min_reclaimed_after_qwen_gb": round(min_reclaimed_gb, 3),
            "leak_delta_across_cycles_gb": leak_delta_gb,
            "slot_switches_total": mgr.switch_count,
            "unload_history": mgr.unload_history,
            "final_gdino_restore_load_ms": back_load_ms,
            "final_gdino_infer_ms": back_infer_ms,
            "all_checks_passed": all(checks.values()),
        },
        "checks": checks,
        "cycle_records": cycle_records,
        "timeline": timeline,
    }


def main():
    ap = argparse.ArgumentParser(description="RTX 5070 12GB 单槽位显存互斥真卡压测")
    ap.add_argument("--cycles", type=int, default=2)
    ap.add_argument("--out-json", default=os.path.join(ROOT, "results", "vram_mutex_5070_bench.json"))
    args = ap.parse_args()

    rep = run_benchmark(cycles=args.cycles)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    s = rep["summary"]
    print(f"=== RTX 5070 12GB 单槽位显存互斥真卡压测完成 -> {args.out_json} ===")
    print(f"  GPU / PyTorch:      {rep['device']} | torch {rep['torch_version']} (CUDA {rep['cuda_version']})")
    print(f"  DA-V2 常驻显存:     {s['depth_v2_resident_alloc_gb']:.3f} GB")
    print(f"  进程峰值显存:       allocated={s['process_peak_allocated_gb']:.3f} GB / reserved={s['process_peak_reserved_gb']:.3f} GB [上限 <= {rep['vram_soft_cap_gb']} GB]")
    print(f"  卸载 Qwen 回收显存: >= {s['min_reclaimed_after_qwen_gb']:.3f} GB | 跨轮泄漏漂移: {s['leak_delta_across_cycles_gb']:.4f} GB")
    print(f"  槽位切换历史:       {s['unload_history']} (switches={s['slot_switches_total']})")
    print(f"  全部检查通过:       {s['all_checks_passed']} ({rep['checks']})")
    sys.exit(0 if s["all_checks_passed"] else 1)


if __name__ == "__main__":
    main()
