# 运行日志说明（前端 / 后端 / 控制服务）

> 目标：程序运行时每个关键动作都有日志可查，出问题能回答「谁、在什么时候、做了什么、花了多久、结果如何」。
> 所有日志都是 JSONL（一行一个 JSON），默认写到仓库 `logs/`（已 gitignore，不入库）。

## 一、日志文件

| 文件 | 来源 | 内容 |
|---|---|---|
| `logs/backend_requests.jsonl` | 后端 `backend/app.py` 中间件 | 每个 HTTP 请求：方法、路径、状态码、耗时、用户、角色、IP、UA、request_id |
| `logs/frontend_events.jsonl` | 前端 `backend/static/index.html` → `POST /api/client-log` | 导航、API 调用、登录、JS 异常、Promise 未处理、网络错误 |
| `logs/control_requests.jsonl` | 控制服务 `services/control/server.py` 中间件 | 控制服务每个 HTTP 请求：方法、路径、状态码、耗时、IP |
| `logs/control_actions.jsonl` | 控制服务 `submit_action()` | 每个机器人动作：动作名、参数、队列长度、结果、耗时、模式（replay/real） |
| `logs/control_audit.jsonl` | 控制服务 `driver.audit()`（原有） | 安全审计：connect/move/arm/grab/stop/estop/queue_full 等 |
| `logs/infer_requests.jsonl` | 远程推理 `services/infer/server.py` | query、prompt、图片大小/hash、框数、延迟、设备（不记录图片内容） |
| `logs/control.log` / `logs/backend.log` | 启动脚本重定向 | uvicorn 标准输出/错误（启动、堆栈） |

## 二、字段示例

### 后端请求

```json
{"ts":"2026-11-16T16:42:38","request_id":"14678cfd87f8","method":"POST",
 "path":"/api/control/move","query":"","status":500,"duration_ms":7.61,
 "user":"admin","role":"admin","client":"127.0.0.1","ua":"python-requests/2.34.2"}
```

- `request_id` 同时写入响应头 `X-Request-ID`；前端 `api` 事件会带上同一个 `rid`，可把前后端串起来。

### 前端事件

```json
{"ts":"2026-11-16T08:42:42.593Z","client":"25b06db2-...","kind":"js_error",
 "view":"dashboard","data":{"message":"Uncaught TypeError: ...","source":"http://127.0.0.1:8000/","line":391,"col":54}}
```

`kind` 取值：

- `nav`：切换页面（`data.view`）
- `api`：`api()` 发出的请求（`method/path/status/ms/rid`）
- `api_network_error`：网络层失败（服务未启动/断网）
- `login` / `logout`
- `js_error`：`window.onerror`
- `promise_rejection`：未处理的 Promise 拒绝

> 前端日志不包含请求体；登录只记录成功/失败，不记录密码。

### 控制动作

```json
{"ts":"2026-11-16T16:42:38","action_id":"0156c40fb16e","action":"move",
 "args":["0.05","0.0","0.0","True"],"queue_size":0,"queue_after":0,
 "outcome":"ok","duration_ms":0.08,"mode":"replay"}
```

`outcome`：`ok` / `queue_full` / `timeout` / `http_429` / `http_504` / `error:TypeError` 等。

### 远程推理

```json
{"ts":"2026-11-16T17:16:46","client":"10.81.215.183","query":"水瓶",
 "prompt":"water bottle .","image_bytes":46898,"image_sha256":"f89c5305470d",
 "n_boxes":1,"latency_ms":2293.0,"with_depth":false,
 "model":"grounding-dino-tiny","device":"cuda"}
```

## 三、日志轮转

`logutil.JsonlLogger` 默认单文件 10MB、保留 5 份备份：

- `xxx.jsonl` → `xxx.jsonl.1` → … → `xxx.jsonl.5`
- 写入失败不会影响主流程（日志异常被捕获）。

如需调整，在创建 logger 时传 `max_bytes` / `backups`。

## 四、分析

```powershell
# 汇总（请求量、状态码、p50/p95、前端错误、控制动作、队列）
ai312\Scripts\python.exe scripts\analyze_logs.py

# 只看最近 5000 行
ai312\Scripts\python.exe scripts\analyze_logs.py --tail 5000

# 机器可读
ai312\Scripts\python.exe scripts\analyze_logs.py --json
```

常用排查：

```bash
# 所有 5xx
grep '"status": 5' logs/backend_requests.jsonl

# 某个 request_id 的前后链路
grep '14678cfd87f8' logs/backend_requests.jsonl logs/frontend_events.jsonl

# 控制队列满 / 超时
grep -E '"outcome": "(queue_full|timeout)"' logs/control_actions.jsonl

# 前端 JS 错误
grep '"kind": "js_error"' logs/frontend_events.jsonl
```

## 五、一次可复现的日志实验

1. 启动 replay：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 replay
```

2. 浏览器打开 `http://127.0.0.1:8000`，登录 `admin/admin123`；
3. 依次点「数据看板 → 实时驾驶舱 → 巡检任务」，输入「水瓶」检测一次，按一下急停再解除；
4. 停止服务；
5. 运行 `scripts/analyze_logs.py`，应能看到：
   - 后端请求数与 200/4xx 状态；
   - 前端 `nav` 事件与 `api` 事件；
   - 控制动作 `move/grab/arm`（如触发）；
   - 控制审计 `estop/clear_estop`。

## 六、边界与隐私

- 不记录请求体/密码/图片内容；只记录路径、状态、耗时、用户；
- `client` 只记录 IP，不记录浏览器指纹；
- 日志默认留在本机 `logs/`，不入 git；需要提交分析结论时，只提交汇总 JSON/截图，不提交原始日志；
- 真机日志可能包含动作参数（位移/角度），属于实验数据，可按需归档到 `archive/`。

## 七、已知限制

- 前端 `sendBeacon` 在页面关闭时可能被浏览器丢弃最后一批事件；常规操作由 2 秒批量 flush 覆盖；
- `stream.mjpg` 是长连接，中间件只在连接建立/结束时记录，不按帧记录；
- 日志写入是同步追加，极端高并发下可能成为瓶颈；当前单机/单用户规模足够。
