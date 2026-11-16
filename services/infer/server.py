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
from backend import ml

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
    "收纳包": "storage bag", "收纳袋": "storage bag",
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


def to_prompt(query: str) -> str:
    words = [w for w in query.replace("，", " ").replace("、", " ").split() if w]
    return " . ".join(ZH2EN.get(w, w) for w in words) + " ."


app = FastAPI(title="EPCare Remote Inference")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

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
<label>API Key</label><input id="key" type="password" value="epcare-demo-key">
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
    return {"ok": True, "service": "epcare-infer", "model": os.path.basename(ml.GDINO_ID),
            "device": ml.DEVICE, "api_key_required": True}


@app.get("/diagnose")
def diagnose(request: Request):
    """环境自检：模型目录、版本、设备。用于远程排查 500。"""
    if request.headers.get("x-api-key") != API_KEY:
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
    }


@app.post("/find")
async def find(request: Request, image: UploadFile = File(...), query: str = Form("水瓶"),
               with_depth: bool = Form(False)):
    if request.headers.get("x-api-key") != API_KEY:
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
        items = ml.detect(raw, prompt)
    except Exception as e:
        tb = traceback.format_exc()
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
        with open(os.path.join(ROOT, "logs", "infer_errors.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%dT%H:%M:%S')}] query={query!r} image_bytes={len(raw)}\n{tb}\n")
        raise HTTPException(500, f"detect 失败: {type(e).__name__}: {str(e)[:400]}")
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    draw = ImageDraw.Draw(img)
    for it in items:
        x1, y1, x2, y2 = [int(v) for v in it["box"]]
        draw.rectangle([x1, y1, x2, y2], outline="red", width=3)
        label = f'{it["label"]} {it["score"]:.2f}'
        draw.text((x1 + 3, max(0, y1 - 14)), label, fill="red")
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

    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "client": request.client.host if request.client else None,
        "query": query, "prompt": prompt, "image_bytes": len(raw), "image_sha256": digest,
        "n_boxes": len(items), "latency_ms": latency_ms, "with_depth": bool(with_depth),
        "model": os.path.basename(ml.GDINO_ID), "device": ml.DEVICE,
    }
    LOG.write(record)
    return {
        "ok": True, "query": query, "prompt": prompt, "count": len(items), "items": items,
        "latency_ms": latency_ms, "model": os.path.basename(ml.GDINO_ID), "device": ml.DEVICE,
        "annotated_jpg_base64": annotated,
        "annotated_path": os.path.relpath(out_path, ROOT),
        "depth_png_base64": depth_b64,
    }
