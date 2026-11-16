# 远程找东西：Mac 控制 + 5070 推理

> 场景：Mac 只负责上传图片/输入要找的东西/看结果；Grounding DINO（+可选深度）在 RTX 5070 上跑。
> 适用：同一 Wi-Fi / 局域网 / VPN。**不要直接暴露到公网**。

## 一、架构

```
Mac（浏览器或 CLI）
   │  POST /find  multipart: image + query
   ▼
Windows 5070  services/infer/server.py :8010
   │  backend.ml.detect()  → Grounding DINO + Depth Anything
   ▼
返回 JSON（框/分数/距离/延迟）+ 标注图 base64
```

- 服务不需要机器人、控制服务、数据库；可以单独启动；
- 复用 `backend/ml.py` 的模型封装，模型首次请求懒加载；
- 日志写 `logs/infer_requests.jsonl`（query、图片大小/hash、框数、延迟、设备）。

## 二、Windows 端启动

```powershell
cd epcare
powershell -ExecutionPolicy Bypass -File scripts\start_infer_windows.ps1
# 自定义 key：
powershell -ExecutionPolicy Bypass -File scripts\start_infer_windows.ps1 -ApiKey "my-secret"
```

脚本输出类似：

```
Browser (Mac):  http://10.81.215.183:8010/
API key:        epcare-demo-key
```

停止：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stop_infer_windows.ps1
```

> 如果 Windows 防火墙开启，需要允许 TCP 8010 入站；本机当前防火墙 profile 为关闭状态。
> `start_infer_windows.ps1` 绑定 `0.0.0.0:8010`，所以 Mac 能访问；不要改成 `127.0.0.1`。

## 三、Mac 端测试

### 方式 A：浏览器（最快）

Mac 浏览器打开：

```
http://10.81.215.183:8010/
```

- API Key 默认 `epcare-demo-key`（可在启动脚本 `-ApiKey` 改）；
- 选择图片、输入「老花镜」/「水瓶」/「拖鞋」，点「开始找」；
- 页面显示 JSON + 画框图。

### 方式 B：命令行客户端

Mac 上（需要 `requests`）：

```bash
python3 -m pip install requests
python3 scripts/mac_find_client.py \
  --server http://10.81.215.183:8010 \
  --image ~/Desktop/test.jpg \
  --query "老花镜" \
  --api-key epcare-demo-key
```

输出：终端框/分数/距离/延迟 + `results/remote_find_client/<name>_annotated.jpg` + `.json`。

### 方式 C：curl

```bash
curl -X POST http://10.81.215.183:8010/find \
  -H "X-API-Key: epcare-demo-key" \
  -F "image=@test.jpg" \
  -F "query=水瓶" \
  -F "with_depth=false"
```

## 四、返回字段

```json
{
  "ok": true,
  "query": "水瓶",
  "prompt": "water bottle .",
  "count": 2,
  "items": [
    {"label": "water bottle", "score": 0.87,
     "box": [254.4, 166.0, 280.3, 232.6],
     "dist_m": 1.02, "rel_depth": 2.39}
  ],
  "latency_ms": 860.5,
  "model": "grounding-dino-tiny",
  "device": "cuda",
  "annotated_jpg_base64": "...",
  "annotated_path": "results/remote_find/...jpg",
  "depth_png_base64": null
}
```

- `box` 是原图像素坐标 `[x1,y1,x2,y2]`；
- `dist_m` 是框底边 + 相机假设的粗估距离（阶段 2 会用 200 张测距集替换假设）；如果框底边在画面中线以上，会返回 `null`；
- `with_depth=true` 时额外返回深度图 base64；
- `latency_ms` 只算模型推理，不含上传/网络。

## 五、性能与显存（RTX 5070 12GB）

| 模型 | 显存 | 单图延迟 | 说明 |
|---|---|---|---|
| Grounding DINO tiny | ~2GB（含深度） | 0.5–1.2s | 找东西主模型 |
| + Depth Anything V2-S | 同上 | +0.1–0.3s | `with_depth` 时 |
| Qwen2.5-3B（F3） | ~6.3GB | — | 与 GDINO 可共存（约 8.3GB） |
| LocateAnything-3B | ~8GB | ~1.2s | 未接入此接口；与 Qwen 同载会接近上限 |

## 六、安全边界

- 只在内网/VPN 使用；不要做公网端口映射；
- 必须改掉默认 `epcare-demo-key`，通过 `-ApiKey` 或环境变量 `EPCARE_INFER_KEY` 设置；
- 图片上限 20MB；服务不保存原图，只保存画框后的结果图（`results/remote_find/`）；
- 跨公网建议 SSH 隧道：

```bash
ssh -L 8010:127.0.0.1:8010 user@10.81.215.183
# Mac 访问 http://127.0.0.1:8010
```

- 日志不记录图片内容，只记录大小和 SHA256 前 12 位。

## 七、常见问题

| 现象 | 处理 |
|---|---|
| Mac 打不开 `http://10.81.215.183:8010` | 确认同一 Wi-Fi；Windows 防火墙放行 TCP 8010；`ping 10.81.215.183` |
| 401 | `X-API-Key` 与启动脚本的 `-ApiKey` 不一致 |
| 422 | multipart 字段名必须是 `image` / `query` / `with_depth` |
| 首次请求很慢 | 模型懒加载（GDINO + DA），约数秒；之后 0.5–1.2s |
| CUDA OOM | 先停 Qwen/LocateAnything 等其它占显存进程；或只跑 GDINO |
| IP 变了 | 路由器固定 DHCP，或启动脚本输出的新 IP |

## 八、后续可扩展

- 接入 LocateAnything-3B 作为 `model=la` 对照；
- Mac 本地做一个拖拽页/批量测试脚本；
- 加 HTTPS（Caddy/Nginx）和更细的 token 权限；
- 把结果写回后端任务/告警，形成「远程找东西 → 任务记录」闭环。

## 五、接入主网页（2026-11-16）

现在可以直接在 EPCare 主网页（`:8000`）里上传图片测试，不必打开 5070 的独立页面。

1. 后端 `POST /api/remote_find`（multipart：`image` + `query` + `with_depth`，需登录），
   转发到 `INFER_URL`（默认 `http://10.81.215.183:8010`，可用环境变量覆盖）；`INFER_KEY` 默认 `epcare-demo-key`；
2. 后端 `GET /api/remote_find/status`：检查 5070 是否在线（不消耗 GPU）；
3. 前端「找东西」页 →「上传照片找东西（5070 远程推理）」：选图、输入要找什么、可选深度图；
4. 命令行同一链路：`ai312/bin/python scripts/webfind_upload.py --image x.jpg --query 水瓶 --depth`。

实测（实验室标定图）：水瓶 **0.92**、256ms、CUDA；整页截图见
`submission/2026-11-17/evidence/webfind_lab_page.png`。
