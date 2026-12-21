#!/usr/bin/env python3
"""远程找东西推理服务（RTX 5070）：接收图片 + 查询，返回检测框/距离/标注图。

用途：Mac 作为控制端，上传一张图片，5070 跑 Grounding DINO（+可选深度），结果回传。
启动：
  ai312\\Scripts\\python.exe -m uvicorn services.infer.server:app --host 0.0.0.0 --port 8010
  # 或 Windows 一键：scripts\\start_infer_windows.ps1

接口：
  GET  /health
  POST /find   multipart: image, query, with_depth；Header: X-API-Key
  GET  /       浏览器上传页（Mac 可直接打开）
"""
import base64
import hashlib
import io
import os
import sys
import time
import traceback

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from logutil import JsonlLogger
from backend import dart_detector as dart_mod, ml, security_hygiene

RESULTS = os.path.join(ROOT, "results", "remote_find")
os.makedirs(RESULTS, exist_ok=True)
LOG = JsonlLogger(os.path.join(ROOT, "logs", "infer_requests.jsonl"))
API_KEY = os.environ.get("EPCARE_INFER_KEY", "epcare-demo-key")
MAX_BYTES = 20 * 1024 * 1024

# 中文找东西词 → Grounding DINO 英文提示
ZH2EN = {
    "拖鞋": "slippers", "纸箱": "cardboard box", "盒子": "box", "椅子": "chair",
    "水瓶": "water bottle", "水杯": "cup", "电线": "cable", "药盒": "pill box",
    "眼镜": "glasses", "老花镜": "glasses", "遥控器": "remote control", "袜子": "socks",
    "玩具": "toy", "书": "book", "包": "bag", "手机": "cell phone", "箱子": "box",
    "桶": "bin", "垃圾箱": "trash can", "瓶子": "bottle", "鞋子": "shoe",
    "书包": "backpack", "药": "medicine", "水果": "fruit", "牛奶": "milk", "零食": "snack",
    "收纳包": "pouch . zipper case . backpack", "收纳袋": "pouch . zipper case . backpack",
    "收纳盒": "storage box",
    "收纳箱": "storage box",
    "纸盒": "carton",
    "纸杯": "paper cup",
    "喷壶": "spray bottle",
    "洗洁精": "detergent bottle",
    "饮料瓶": "bottle",
    "塑料瓶": "plastic bottle",
    "拖鞋": "slippers",
    "地垫": "floor mat",
    "垃圾桶": "trash can",
    "插座": "power strip",
    "电线": "cable",
    "充电线": "cable",
    "脸盆": "basin",
    "拖把": "mop",
    "扫把": "broom",
}


ZH2EN_EXPAND = {
    "水瓶": ["water bottle", "beverage carton"],
    "收纳包": ["pouch", "zipper case", "backpack"],
    "纸箱": ["cardboard box"],
}


def to_prompt(query: str) -> str:
    """与 backend/app.py:_query_to_prompt 完全对齐的多短语同句竞争 Prompt 展开。"""
    words = [w for w in query.replace("，", " ").replace(",", " ").replace("、", " ").split() if w]
    phrases, seen = [], set()
    for w in words:
        cands = ZH2EN_EXPAND.get(w)
        if not cands:
            mapped = ZH2EN.get(w, w)
            cands = [p.strip() for p in mapped.split(".") if p.strip()]
        for p in cands:
            pl = p.lower()
            if pl not in seen:
                seen.add(pl)
                phrases.append(p)
    return " . ".join(phrases) + " ."


def _run_detector_with_vram_mutex(raw: bytes, prompt: str, detector: str = "gdino",
                                  return_mask_contact: bool = False,
                                  input_size: int = 640) -> tuple[list[dict], str]:
    """在 RTX 5070 12GB 显存单槽位互斥下运行选定检测器（gdino | dart）。"""
    det_name = (detector or "gdino").strip().lower()
    if det_name not in ("gdino", "dart"):
        raise HTTPException(400, f"不支持的 detector: {detector}（仅支持 gdino 或 dart）")
    if det_name == "dart":
        slot_key = f"dart_{dart_mod.round_to_patch14(input_size)}"
        det_obj = dart_mod.VRAM_SLOT_MANAGER.acquire(
            slot_key,
            loader=lambda: dart_mod.DartDetector(input_size=input_size).load(),
            unloader=lambda obj: obj.unload(),
        )
        items = det_obj.detect(
            raw, prompt, with_depth=True, return_mask_contact=return_mask_contact
        )
        return items, f"DART-SAM3-{det_obj.input_size}"

    dart_mod.VRAM_SLOT_MANAGER.acquire(
        "gdino",
        loader=lambda: "gdino",
        unloader=dart_mod.unload_gdino_from_ml_cache,
    )
    items = ml.detect(raw, prompt)
    return items, os.path.basename(ml.GDINO_ID)


app = FastAPI(title="EPCare Remote Inference")
app.add_middleware(
    CORSMiddleware,
    allow_origins=security_hygiene.parse_allowed_cors_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["X-API-Key", "Content-Type"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for k, v in security_hygiene.SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response

INDEX_HTML = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>EPCare 远程找东西</title>
<style>
body{font-family:system-ui,Segoe UI,Arial;margin:24px;background:#f5f6f8;color:#222}
.panel{background:#fff;border:1px solid #ddd;border-radius:10px;padding:16px;max-width:920px}
input,button{font-size:15px;padding:8px;margin:4px 0}
input[type=text]{width:100%;box-sizing:border-box}
button{cursor:pointer;background:#1f6feb;color:#fff;border:0;border-radius:6px;padding:9px 16px}
pre{background:#0d1117;color:#c9d1d9;padding:12px;border-radius:8px;overflow:auto;max-height:260px}
img{max-width:100%;border-radius:8px;margin-top:10px}
.small{color:#666;font-size:13px}
</style></head><body>
<div class="panel">
<h2>EPCare 远程找东西（5070 推理）</h2>
<p class="small">上传一张图片 + 输入要找的东西（中文或英文），推理在本机 GPU，结果回显在这里。</p>
<label>API Key</label><input id="key" type="password" value="" placeholder="请输入 X-API-Key（见 EPCARE_INFER_KEY）">
<label>找什么</label><input id="query" type="text" value="水瓶" placeholder="例如：老花镜 / 水瓶 / 拖鞋">
<label>图片</label><input id="file" type="file" accept="image/*">
<button onclick="run()">开始找</button>
<div id="msg" class="small"></div>
<pre id="out">等待上传…</pre>
<img id="annot" style="display:none">
</div>
<script>
async function run(){
  const f=document.getElementById('file').files[0];
  if(!f){document.getElementById('msg').textContent='请选择图片';return;}
  const fd=new FormData();
  fd.append('image',f); fd.append('query',document.getElementById('query').value);
  document.getElementById('msg').textContent='推理中…';
  try{
    const r=await fetch('/find',{method:'POST',headers:{'X-API-Key':document.getElementById('key').value},body:fd});
    const j=await r.json();
    document.getElementById('msg').textContent='HTTP '+r.status+' · '+((j.latency_ms)||'?')+' ms';
    document.getElementById('out').textContent=JSON.stringify(j,null,2);
    if(j.annotated_jpg_base64){
      const img=document.getElementById('annot'); img.src='data:image/jpeg;base64,'+j.annotated_jpg_base64; img.style.display='block';
    }
  }catch(e){document.getElementById('msg').textContent='失败：'+e;}
}
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return INDEX_HTML


@app.get("/health")
def health():
    return {
        "ok": True, "service": "epcare-infer", "model": os.path.basename(ml.GDINO_ID),
        "device": ml.DEVICE, "api_key_required": True,
        "using_default_key": API_KEY == security_hygiene.DEFAULT_DEMO_INFER_KEY,
        "supported_detectors": ["gdino", "dart"],
        "dart_status": dart_mod.is_dart_available(),
        "vram_slot": dart_mod.VRAM_SLOT_MANAGER.status(),
    }


@app.get("/diagnose")
def diagnose(request: Request):
    """环境自检：模型目录、版本、设备。用于远程排查 500。"""
    if not security_hygiene.constant_time_key_match(request.headers.get("x-api-key"), API_KEY):
        raise HTTPException(401, "X-API-Key 不正确")
    import torch, transformers
    def _chk(p):
        if not os.path.isdir(p):
            return {"path": os.path.relpath(p, ROOT), "exists": False}
        files = sorted(os.listdir(p))
        size = sum(os.path.getsize(os.path.join(p, f)) for f in files if os.path.isfile(os.path.join(p, f)))
        return {"path": os.path.relpath(p, ROOT), "exists": True, "files": len(files),
                "size_mb": round(size / 1e6, 1)}
    return {
        "ok": True, "device": ml.DEVICE,
        "cuda": {"available": torch.cuda.is_available(),
                 "name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None},
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "python": sys.version.split()[0]},
        "models": {"depth_id": ml.DEPTH_ID.replace(ROOT, ""), "gdino_id": ml.GDINO_ID.replace(ROOT, ""),
                   "depth_dir": _chk(os.path.join(ROOT, "models", "Depth-Anything-V2-Small")),
                   "gdino_dir": _chk(os.path.join(ROOT, "models", "grounding-dino-tiny"))},
        "loaded_cache": sorted(ml._cache.keys()),
        "dart_status": dart_mod.is_dart_available(),
        "vram_slot": dart_mod.VRAM_SLOT_MANAGER.status(),
    }


@app.post("/find")
async def find(request: Request, image: UploadFile = File(...), query: str = Form("水瓶"),
               with_depth: bool = Form(False), detector: str = Form("gdino"),
               return_mask_contact: bool = Form(False), input_size: int = Form(640)):
    if not security_hygiene.constant_time_key_match(request.headers.get("x-api-key"), API_KEY):
        raise HTTPException(401, "X-API-Key 不正确")
    raw = await image.read()
    if not raw:
        raise HTTPException(400, "图片为空")
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "图片过大（上限 20MB）")
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        raise HTTPException(400, "无法解析图片")
    query = (query or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    prompt = to_prompt(query)
    t0 = time.perf_counter()
    try:
        items, model_tag = _run_detector_with_vram_mutex(
            raw, prompt, detector=detector,
            return_mask_contact=return_mask_contact, input_size=input_size,
        )
    except HTTPException:
        raise
    except (FileNotFoundError, RuntimeError) as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        tb = traceback.format_exc()
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
        with open(os.path.join(ROOT, "logs", "infer_errors.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%dT%H:%M:%S')}] detector={detector} query={query!r} image_bytes={len(raw)}\n{tb}\n")
        raise HTTPException(500, f"detect 失败: {type(e).__name__}: {str(e)[:400]}")
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    draw = ImageDraw.Draw(img)
    for it in items:
        x1, y1, x2, y2 = [int(v) for v in it["box"]]
        draw.rectangle([x1, y1, x2, y2], outline="red", width=3)
        label = f'{it["label"]} {it["score"]:.2f}'
        draw.text((x1 + 3, max(0, y1 - 14)), label, fill="red")
        mb = it.get("mask_bottom_xy")
        if mb and len(mb) == 2:
            mx, my = int(mb[0]), int(mb[1])
            draw.ellipse([mx - 4, my - 4, mx + 4, my + 4], fill="lime", outline="black")
    digest = hashlib.sha256(raw).hexdigest()[:12]
    name = f"{int(time.time())}_{digest}.jpg"
    out_path = os.path.join(RESULTS, name)
    img.save(out_path, quality=92)
    annotated = base64.b64encode(open(out_path, "rb").read()).decode()

    depth_b64 = None
    if with_depth:
        png, _ = ml.depth_map(raw, colorize=True)
        if png:
            depth_b64 = base64.b64encode(png).decode()

    vram = dart_mod.cuda_vram_stats()
    illum = ml.assess_frame_illumination(raw)
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "client": request.client.host if request.client else None,
        "detector": detector, "query": query, "prompt": prompt,
        "image_bytes": len(raw), "image_sha256": digest,
        "n_boxes": len(items), "latency_ms": latency_ms, "with_depth": bool(with_depth),
        "model": model_tag, "device": ml.DEVICE, "vram_peak_gb": vram.get("peak_gb"),
        "mean_luma": illum["mean_luma"], "low_light_warning": illum["low_light_warning"],
    }
    LOG.write(record)
    return {
        "ok": True, "detector": detector, "query": query, "prompt": prompt,
        "count": len(items), "items": items,
        "latency_ms": latency_ms, "model": model_tag, "device": ml.DEVICE,
        "vram": vram,
        "illumination": illum,
        "annotated_jpg_base64": annotated,
        "annotated_path": os.path.relpath(out_path, ROOT),
        "depth_png_base64": depth_b64,
    }
