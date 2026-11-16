#!/usr/bin/env python3
"""LocateAnything-3B 在 RTX 5070 12GB 上的最小可跑测试。

用途：只验证“模型能加载 + 单图能出框 + 显存占用”，不做精度评测。
默认 BF16、单图、最大边 512（12GB 的稳妥设置）；OOM 时先降 --max-side，再用 4-bit/GGUF。

先装环境（Windows/Linux 均可，Python 3.11）:
  pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
  pip install -r requirements-locateanything.txt
  huggingface-cli login          # 需要在 HF 页面接受 NVIDIA 非商用许可
  huggingface-cli download nvidia/LocateAnything-3B --local-dir models/LocateAnything-3B

运行:
  python scripts/locateanything_smoke.py \
    --model models/LocateAnything-3B \
    --image results/patrol/loop_24_1.jpg \
    --query "water bottle" --max-side 512

输出:
  results/locateanything_smoke.jpg / .json
"""
import argparse
import json
import os
import re
import sys

BOX_RE = re.compile(r"<box><(\d+)><(\d+)><(\d+)><(\d+)></box>")


def parse_boxes(text, w, h):
    boxes = []
    for x1, y1, x2, y2 in BOX_RE.findall(text):
        x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
        # 模型输出归一化到 [0,1000]
        px = [round(x1 / 1000 * w, 1), round(y1 / 1000 * h, 1),
              round(x2 / 1000 * w, 1), round(y2 / 1000 * h, 1)]
        boxes.append({"norm": [x1, y1, x2, y2], "box_px": px})
    return boxes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="nvidia/LocateAnything-3B", help="本地目录或 HF id")
    ap.add_argument("--image", default="results/patrol/loop_24_1.jpg")
    ap.add_argument("--query", default="water bottle", help="英文描述；模型不支持中文指代")
    ap.add_argument("--max-side", type=int, default=512, help="图片最长边；12GB 建议 512")
    ap.add_argument("--max-new-tokens", type=int, default=96)
    ap.add_argument("--out", default="results/locateanything_smoke")
    args = ap.parse_args()

    import torch
    if not torch.cuda.is_available():
        raise SystemExit("未检测到 CUDA。先确认 nvidia-smi 正常，且装的是 cu128 的 torch。")
    print("torch", torch.__version__, "| GPU", torch.cuda.get_device_name(0),
          "| capability", torch.cuda.get_device_capability(0))

    from PIL import Image, ImageDraw
    from transformers import AutoModel, AutoProcessor, AutoTokenizer

    img = Image.open(args.image).convert("RGB")
    if max(img.size) > args.max_side:
        img.thumbnail((args.max_side, args.max_side), Image.LANCZOS)
    w, h = img.size
    print("image", args.image, "->", img.size, "| query:", args.query)

    tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    proc = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    kwargs = dict(trust_remote_code=True, torch_dtype=torch.bfloat16, device_map="cuda")
    try:
        model = AutoModel.from_pretrained(args.model, attn_implementation="sdpa", **kwargs).eval()
    except TypeError:
        model = AutoModel.from_pretrained(args.model, **kwargs).eval()

    prompt_text = f"Locate all the instances that matches the following description: {args.query}."
    messages = [{"role": "user", "content": [
        {"type": "image", "image": img},
        {"type": "text", "text": prompt_text},
    ]}]
    prompt = proc.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = proc(images=[img], text=prompt, return_tensors="pt")

    gen_inputs = {}
    for k, v in inputs.items():
        if torch.is_tensor(v):
            gen_inputs[k] = v.to("cuda")
        elif k == "image_grid_hws":
            gen_inputs[k] = torch.tensor(v).to("cuda")
    print("input keys:", list(gen_inputs))

    with torch.inference_mode():
        out = model.generate(**gen_inputs, tokenizer=tok, use_cache=True,
                             max_new_tokens=args.max_new_tokens,
                             generation_mode="hybrid",
                             repetition_penalty=1.1, do_sample=False)
    # LocateAnything 的 generate 直接返回已解码字符串；兼容普通 tensor 返回
    if isinstance(out, str):
        text = out
    elif torch.is_tensor(out):
        text = tok.batch_decode(out, skip_special_tokens=True)[0]
    elif isinstance(out, (list, tuple)) and out and isinstance(out[0], str):
        text = out[0]
    else:
        text = str(out)
    print("raw output:", text[:800])

    boxes = parse_boxes(text, w, h)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    draw = ImageDraw.Draw(img)
    for b in boxes:
        draw.rectangle(b["box_px"], outline="red", width=3)
    img.save(args.out + ".jpg", quality=92)
    meta = {"model": args.model, "image": args.image, "query": args.query,
            "image_size": [w, h], "raw_output": text, "boxes": boxes,
            "gpu": torch.cuda.get_device_name(0),
            "max_memory_allocated_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2)}
    json.dump(meta, open(args.out + ".json", "w"), ensure_ascii=False, indent=2)
    print(f"boxes: {len(boxes)} | 显存峰值 {meta['max_memory_allocated_gb']} GB")
    print("saved", args.out + ".jpg", args.out + ".json")


if __name__ == "__main__":
    main()
