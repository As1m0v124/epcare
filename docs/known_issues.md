# 问题台账（Known Issues）

> 记录项目以来遇到的所有问题、根因与处理，持续更新。按出现顺序编号。

## 环境 / SDK

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 1 | `uv pip install robomaster` 无 macOS wheel | 官方只发 manylinux/win wheel | 拆 manylinux wheel 装纯 Python 部分 + 3 补丁（`scripts/install_robomaster_mac.sh`） | ✅ 已解 |
| 2 | SDK `initialize()` 崩溃 | 相机模块初始化急切创建视频解码器（macOS 无 libmedia_codec） | 解码器按需创建 + 流启动保护 | ✅ 已解 |
| 3 | 命令行传参连不上（`conn_type='sta'`） | SDK 用 `is` 比较连接类型，非驻留字符串身份不等 | `conn.py` 三处 `is` → `==` | ✅ 已解 |
| 4 | macOS 无视频流 | 解码器仅 Linux/Windows 二进制 | **TCP 40921 直连裸 H.264 + PyAV 解码**（含逐块解码、看门狗、重连） | ✅ 已解 |
| 5 | 机械臂位置出现 42 亿异常值 | SDK 用无符号 `<II` 解码位置，y 负值溢出 | 改为有符号 `<ii`（补丁入安装脚本） | ✅ 已解 |
| 6 | `servo.drive_speed` 锁死机械臂 | 舵机速度模式与机械臂高层控制互斥 | 禁用；线性动作改用闭环步进 | ✅ 规避 |
| 7 | 机械臂下降/小步不动 | 单步 <8–10mm 被静默忽略（动作仍返回成功） | 步长统一 ≥10mm | ✅ 已解 |
| 8 | 机械臂「到限位」误报 | 1 秒无位移判定过急；限位随姿态耦合 | 3 秒窗口 + 连续两次失败才提示 | ✅ 已解 |
| 9 | 低电量时机械臂指令成功但不动 | ≤40% 电量功率保护 | 记录规律；充至 >80% 恢复；服务设 25% 拒动 | ✅ 已知 |
| 10 | 跨网段找不到机器人 | Mac 与机器人不同网段，SDK 扫描选错网卡 | `EP_IP` 固定 IP 直连（`config.ROBOT_IP_STR`） | ✅ 已解 |
| 11 | 整机掉线（ping/广播皆失败） | 机器人 Wi-Fi/系统挂起 | 关机重启；服务加自动重连（12 次×5s） | ✅ 已解 |

## 控制服务 / 网页

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 12 | 页面显示未连接但状态正常 | 状态接口每次现场订阅机械臂位置，并发轮询卡死 SDK | 状态读缓存 + 单次订阅 + 动作加锁 | ✅ 已解 |
| 13 | 按住走松手不停 | 停止与驱动线程竞态（停后又补发旧速度） | 等线程退出再 stop + 1.5s 心跳自动停 | ✅ 已解 |
| 14 | 机械臂越按越卡（8 秒/步） | HTTP 并发导致动作排队 | 尝试服务端 try-lock + 429；只挡住 /arm 并发，未解决跨接口堆积 | ⚠️ 部分（由 #24 统一修复） |
| 15 | 按键没反应 | 焦点在输入框（防误触忽略） | 点画面自动失焦 + 状态条提示 | ✅ 已解 |
| 16 | 动作卡死后页面全无响应 | SDK 动作通道死锁（状态走缓存仍正常） | 超时标记失效 + 后台自动重连（属事后恢复，见 #24） | ⚠️ 恢复手段 |
| 17 | MPS 并发崩溃（Metal 断言） | 后端多线程同时推理 | 全局 GPU 锁（串行推理） | ✅ 已解 |

## 数据 / 复现

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 18 | 指标比论文差 2 倍 | NYU `.mat` 图像/深度转置存储（旋转+镜像） | 还原方向（AbsRel 0.10→0.0624） | ✅ 已解 |
| 19 | 检测全 0 框 | hf-mirror 的 GDINO 权重哈希不符（大小对内容错） | 改用 HF 缓存校验过的权重 + 冒烟检测 | ✅ 已解 |
| 20 | 下载经常中断/大小不符 | 代理不稳、镜像限速 | 多线程分块续传 + 精确大小校验 + 代理/镜像择优 | ✅ 已解 |
| 21 | F3 96 场景跑完结果未落盘 | `tag` 变量定义在写 CSV 之后（UnboundLocalError） | 修脚本；从日志恢复准确率 | ✅ 已解 |
| 22 | RefCOCO 全量覆盖 500 结果 | 输出文件名未区分 | `coco_f2.json` / `coco_f2_full.json` 分开 | ✅ 已解 |
| 23 | 仓库推送永远卡死 | `git add -A` 把 7.8GB 模型权重提交 | 重写未推送提交 + .gitignore + 体积校验 | ✅ 已解 |

## 验收专项（2026-11-10）

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 24 | 操控次数多后指令堆积卡死 | `/move`、`/arm`、`/grab` 在 FastAPI 线程池里各自并发调 SDK；SDK 动作通道一次只执行一个动作，请求无限排队；状态接口走缓存所以页面“看着正常”。并发数一多，后续指令要等数十秒甚至超时，只能重启服务（与 #14/#16 同源） | **有界动作队列 + 单工作线程**：全部动作进入 `Queue(maxsize=2)`，1 条执行 + 1 条排队，其余立即 429；执行超时 504；急停清空队列；队列模式强制等待动作完成（避免撞 SDK already performing）。`EPCARE_LEGACY=1` 可切回旧行为复现 | ✅ 已解（真机 36 并发前后对比，见下） |

**真机对比（同一脚本 `scripts/repro_pileup.py --n 36`，机器人已连接 real、电量 95%）**

| 版本 | 批量结果 | 请求延迟 p50 / max | 堆积期间 `/state` | 堆积期间新指令 | 判定 |
|---|---|---|---|---|---|
| 旧版（legacy 直接并发） | 两次：22×200+14 超时 / 33×200+3 超时 | 18.3/20.0s；12.5/20.0s | 0.001s（缓存正常） | **10.0s 超时** | ❌ 卡死复现 |
| 修复版（有界队列） | 3×200 + 33×429 | 0.01s / 1.22s | 0.003s | **0.40s 返回 200** | ✅ 不再卡死 |

证据：`results/pileup_before.json`、`results/pileup_webdemo.json`、`results/pileup_after.json`、`results/web_freeze_annotated.png`（整页截图）、`results/pileup_before_annotated.jpg`、`logs/control_audit.jsonl`（含 `queue_full` 记录）。p50 随队列残余动作浮动，稳定判据是探测指令超时。

**舵机连续步进（真机 20 步 ±10mm，工作区中部，逐步回读）**

| 指标 | 结果 |
|---|---|
| 执行成功 | 20/20（HTTP 200） |
| 单步到位误差 | 平均 1.55mm，最大 2mm，20/20 ≤3mm |
| 方向正确 | 20/20（正/负指令方向一致） |
| 20 步净漂移 | x +3mm（命令正负交替，理论 0） |

证据：`results/servo_stability.json`。说明：机械臂位置控制仍是“发步进+等完成”的开环步进，单步误差 ≤2mm；之前“按多了卡死/丢步”主要来自并发排队（#14/#24），队列化后不再出现。

## 跨主机迁移 / 日志（2026-11-16）

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 25 | Windows 上 PyTorch cu128 下载连接重置 | `download.pytorch.org` 网络不稳 | 阿里云 `pytorch-wheels/cu128` 镜像 | ✅ 已解 |
| 26 | LocateAnything 4.96GB 分片在 CAS/Xet 中断 | 大文件单连接传输不稳，只下到 2.6GB 分片 | 12 路 Range 并发下载 + 逐段/总大小校验 | ✅ 已解 |
| 27 | 自定义 `generate` 返回字符串导致解码报错 | LocateAnything 直接返回解码文本 | 批量脚本与 `locateanything_smoke.py` 兼容 str/tensor/list | ✅ 已解 |
| 28 | Replay `/move`、`/arm` 报参数数量错误 | 队列化后路由传 `wait`，ReplayDriver 未接收 | ReplayDriver 补 `wait=True` | ✅ 已解 |
| 29 | 前端 keyup 偶发 `e.key` undefined | 合成/特殊按键事件无 key | `(e.key || '').toLowerCase()` | ✅ 已解 |
| 30 | Windows 下 curl 中文 JSON 乱码 | 控制台代码页转码 | `--data-binary @file` 发 UTF-8 文件 | ✅ 已解 |

## 第 7 周排障专项（2026-12-05）

| # | 问题 | 根因 | 处理 | 状态 |
|---|---|---|---|---|
| 31 | 30 帧 GT 评测「纸箱框水瓶算对、收纳包 0/33」 | `eval_det_gt.py` 未实现 `--by-class`（L137 丢弃 GT 类别）；`det_run.py` 逐类循环 4 次缺同句竞争与跨类 NMS，且 `"storage bag"` 对 GDINO 语义偏差大 | 实现 `--by-class` 并列报定位 AP vs 类别 mAP 与跨类误命中；`det_run.py` 升级多类别同句竞争（`water bottle . beverage carton . pouch . zipper case . backpack . cardboard box .`）+ 跨类 NMS（0.5）；mAP@0.5 `0.1998 → 0.5155`，收纳包 `0/33 → 23/33`，`纸箱→水瓶` `18 → 0` | ✅ 已解 |
| 32 | 自定义路线 `#29/#30` 首步 `1.0m` 在 12s 报 504 超时 | `server.py` `ACTION_TIMEOUT=12` 与 `driver.py` `wait_for_completed(timeout=12)` 相同触发竞态；`driver.py` 未检查 `wait_for_completed` 返回值；长时间空闲/急停后无 SDK 心跳保活；分块 `0.8m` 无块间停顿 | `driver.py` 改动态超时 `calc_move_timeout()`、校验 `wait_for_completed` 返回值与 `is_completed`（超时主动停车重连）、增后台 `_keepalive_loop`；`server.py` 队列超时设为 `drv_timeout + 4s`；`app.py` 默认分块 `0.5m` + `0.15s` 块间停顿 + 动态 HTTP 超时 | ✅ 代码已解（待真机复测） |
| 33 | DataHub 金丝雀门禁在旧 `absrel == 0.0` 时失效 | `backend/app.py` 写 `float(cur["method_b"].get("absrel") or 1.0)`，`0.0` 为 falsy 被回退成 `1.0` 放行退化拟合 | 改为显式判空 `1.0 if raw is None else float(raw)`，由 `tests/test_epcare.py` 回归锁定 | ✅ 已解 |
| 34 | 在线 `/api/detect` 与 `/api/tasks/find` 搜「收纳包」无英文映射且缺跨类 NMS | `backend/app.py` `ZH2EN` 缺失 `"收纳包"` 且 `ml.detect()` 未做跨类 NMS | 增 `_query_to_prompt()` 展开同义短语，`ml.detect()` 内置 `cross_class_nms(nms_iou=0.5)` | ✅ 已解 |

## 环境遗留（非阻塞）

- 仿真（CoppeliaSim 4.10 + robomaster_sim）：macOS 无插件二进制，按计划在 Windows 台式机补；
- 200 张居家测距图：缺可靠测距工具（卷尺/标准地砖计数法可替代），待采集；
- 机器人电量管理：测试前充至 >80%，低于 40% 机械臂会"假死"。
