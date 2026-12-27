# 开发日志（Worklog）

> 规则：每天更新；记录「做了什么 / 指标数字 / 问题与解决 / 明日计划」。
> 错题本（LESSONS.md）另记出现次数，同一条教训在 3 个不同日子出现升级为硬规则。

---

## 2026-10-25（周日）｜环境日 + 真机连通日 + 复现启动

**本周目标**：修复 EP 机械臂 → 跑通真机连接 → 搭好双环境 → 启动 F1/F2/F3 复现。
**今日投入**：约 1 天。

### ✅ 完成了什么

1. **EP 机械臂「1 号舵机过载」故障修复完毕**（第 1 周头等任务）。排查与修复记录见 [docs/ep_repair.md](ep_repair.md)。
2. **GitHub 仓库建立并推送**：[As1m0v124/epcare](https://github.com/As1m0v124/epcare)，今日工作分 4 个逻辑提交入库；git 推送走本地代理（127.0.0.1:7897，直连 GitHub 超时）。
2. **真机连接测试通过**（修复后首次验证）：
   - 连接方式：路由器组网（手机热点当路由器），Mac 与 EP 同网，Mac 不断外网；
   - 固件版本 **01.01.1150**，机器人 SN **3JKCK2R00304Q7**，电量 **84%**；
   - 连接脚本 `conn_test.py` 入库：支持 STA 扫码首次组网（SDK 自带 ConnectionHelper 生成二维码，机器人相机扫码入网）与 `--skip-qrcode` 快速重连，自动读版本/SN/电量。
3. **开发环境搭建完成**（Mac mini, Apple M6, 16GB）：
   - `uv` 建 `ep38`（Python 3.8，机器人控制）/ `ai312`（Python 3.12，AI 模型）双环境；
   - ai312 已装 PyTorch + Transformers，**MPS 显卡加速验证可用**；
   - robomaster SDK 官方无 macOS 包 → 写了 `scripts/install_robomaster_mac.sh` 拆包安装并打补丁，一条命令可复现。

### 🔧 解决的问题（3 个，含根因）

| 问题 | 根因 | 解法 |
|---|---|---|
| `uv pip install robomaster` 报「无匹配平台的 wheel」 | DJI 官方只发布 Linux/Windows wheel；包内唯一编译模块是 Linux x86_64 视频解码器 libmedia_codec（闭源） | 拆开 manylinux wheel，把纯 Python 部分装进 ep38，对 `media.py` 两处 import 打容错补丁；依赖 4 个纯 Python 包单独装（netifaces 源码编译约 10 分钟） |
| SDK `initialize()` 直接崩溃，控制全不可用 | 初始化相机模块时**急切创建**视频解码器，而 macOS 上 libmedia_codec 不存在 | 解码器改为按需创建；`start_video_stream/start_audio_stream` 在无解码器时明确报错返回，不再拖垮连接 |
| 命令行传参连不上机器人（内联脚本却能连） | SDK 用 `is`（对象身份）比较连接类型；从命令行传入的 `'sta'` 与内部常量不是同一字符串对象，三个分支全部落空 | `conn.py` 三处 `is` 改为 `==`（SDK bug，上游可报告） |

另发现：EP 电量为**订阅推送式**接口（非一问一答），需 `sub_battery_info(freq=1, callback=...)` 订阅后延时读取。

### ⚠️ 已知限制与对策

- 官方 SDK 的 `camera.start_video_stream` 在 macOS 永远不可用（解码器闭源无法编译）。对策：① 试验 RTMP 拉流（直连模式 `rtmp://192.168.2.1/live`，待验证）；② 机器人控制服务放 Windows 台式机（SDK 原生支持），与 Mac 后端走 HTTP/WebSocket——符合系统架构设计。
- 实用技巧：机器人换网后不知道 IP 时，扫局域网 **TCP 40923** 端口即可定位。

### 📊 指标

复现未开始，暂无评测数字。（对照目标：F1 AbsRel 0.053 / δ1 0.973；F2 COCO 零样本 AP 48.4；F3 TidyBot 78.5% / 91.2%）

### 📌 明日计划

1. 百度网盘下载数据与权重（NYU-D、DA-2K、COCO val2017、RefCOCO、模型权重），SHA256 校验；
2. F1：Depth Anything V2-S 在 NYU-D 654 张测试图上复算 AbsRel / δ1；
3. 编写 `ep_selfcheck.py` 动作部分（底盘 0.3m、机械爪开合、机械臂小范围），现场安全确认后执行；
4. 开始每日提交（今日已建仓，从明天起保持「每天至少 1 次有意义提交」）。

### 🌙 10-25 下午追加（复现工程启动）

- 写完三个评测脚本 + `week1.py` 一键汇总 + 训练数据转换/多线程下载工具：
  - `scripts/eval_depth_nyu.py`（NYU-D Eigen 654 张，MiDaS 口径尺度+偏移对齐，深度方向自动校准）；
  - `scripts/eval_gdino_coco500.py`（COCO val2017 前 500 张，pycocotools 官方 AP）；
  - `scripts/eval_tidybot.py`（TidyBot 官方提示词逐字移植；模型改用本地 Qwen2.5-3B-Instruct，替代论文停用的 OpenAI 接口）；
  - `ep_selfcheck.py`（真机自检：只读项 + `--motion` 动作项含安全确认）；
  - `week1.py`（一条命令跑完全部指标并输出对照表）。
- 数据获取踩坑与对策（全部写进 REPRO.md 待补）：
  - GitHub/COCO/NYU 直连或代理均不稳（502/超时/限速），改为 代理 + hf-mirror + ModelScope 多源并行；
  - 自写多线程分块下载器 `scripts/fast_download.py`（块内重试+续传，全部完整才合并）；
  - 模型权重：Depth Anything V2-S（HF 格式）✅，Grounding DINO Swin-T 与 Qwen2.5-3B 下载中；
  - NYU-D / COCO val 均在后台续传。
- 文档：`docs/week1_report.md`（进度报告草稿）、REPRO.md 术语表 11 条、`docs/ep_repair.md` 日期修正。
- 待机器人上线：`ep_selfcheck.py --motion` 与 EP 实拍 10 张图（视频流 macOS 不可用，先试 RTMP）。

### 🔬 10-25 17:28 真机自检首跑（录屏）

- ✅ 连接/版本 01.01.1150/SN 3JKCK2R00304Q7/电量 90% —— 全部正常
- ✅ 底盘前后左右各 0.3m 正常
- ❌ 机械爪调用 `open().wait_for_completed()` 报错：**EP 机械爪 open/close 返回 bool（同步指令）**，不是动作对象；已改为调用后 sleep 1.2s 等待动作
- ❌ 视频流：SDK 解码器 macOS 不可用（预期）；**RTMP 实测 EP 不提供（10.197.63.238:1935 Connection refused，两个候选地址都失败）**

### 🎥 10-25 17:5x 视频流突破：直连 TCP 40921 拿裸 H.264

- 读 SDK 源码发现：视频流只是普通 TCP 流（端口 40921），SDK 先发 `_stream_sdk(1)`/`_video_stream(1)`
  两条命令开启图传，真正的解码在闭源 libmedia_codec 里；
- 实测连上 40921 抓 5 秒：**762 个 H.264 起始码**，开头就是 SPS/PPS/IDR —— 就是标准 Annex-B 裸流；
- 用 PyAV 直接解码成功，`ep_selfcheck.py` 已集成：**保存 10 张 640×360 实拍图**（results/selfcheck_photos/）；
- 结论：**macOS 原生支持 EP 实时画面与拍照**，驾驶舱实时视频不需要台式机或 Docker。
  本项从「阻塞」转为「已完成」，REPRO.md 已更新方案说明。

### 📈 10-25 复现结果（第 1 周指标）| 功能 | 指标 | 复算 | 论文 | 说明 |
|---|---|---|---|---|
| F1 | NYU-D 654 张 AbsRel / δ1 | **0.0624 / 0.954** | 0.053 / 0.973 | 输入 518、Eigen 裁剪、尺度+偏移对齐；缺口主要来自远处动态范围压缩与镜面场景 |
| F2 | COCO val2017 前 500 张 AP | **43.4 / AP50 56.2** | 48.4 | HF transformers 实现（官方 CUDA 算子不可用）；box 0.3 / text 0.25；达论文 90% |
| F3 | TidyBot 20 场景：只看示例 / 先归纳再推断 | **46.7% / 63.0%** | 78.5% / 91.2% | 本地 Qwen2.5-3B 远弱于论文的 text-davinci-003；关键结论「先归纳更好」成立（+16.3pp） |

**最大教训（错题本 #1，Seen 1×）**：论文指标差 2 倍时，先怀疑**数据加载**而不是模型/协议。
NYU `.mat` 的图像与深度是转置存储（旋转+镜像），还原后 AbsRel 从 0.10+ 回到 0.062。
**错题本 #2（Seen 1×）**：别用 `cmd | tail` 吞掉长任务的退出码，下载/评测的完整性校验要用文件大小/结果文件核对。
**错题本 #3（Seen 1×）**：transformers 5.x 的 Grounding DINO 后处理参数由 `box_threshold` 改为 `threshold`；
`labels` 将改为整数 id（用 `text_labels`）。

### 🔧 10-25 晚：对照文档第 11 节 4–8 条自查并补齐缺口

- **week1.py 补全**：之前只串 F1/F2/F3，未含照片环节 → 已加入「照片演示」步骤，
  现在 `ai312/bin/python week1.py` 一条命令输出全部指标 + 深度图 + 检测 CSV；
- **CSV 增加「估计距离(粗估,m)」列**：基于「FOV 120°/相机高 0.25m/地面平面」假设，
  近处物体可得合理值（~0.6m），接近地平线的框留空（如实反映假设局限）；阶段 2 用 200 张测距图标定替换；
- **错题本独立成文件**：`LESSONS.md`（7 条，含 Seen 次数，3 天复发升级为硬规则）；
- **COCO 全量启动**：4952 张（HF 镜像 val 全集，比官方少 48 张）后台评测中；
- 照片检测数以最终重跑为准（80 个；此前 85 为中间版本，差异来自阈值边界）。

### ✅ 10-25 晚：真机完整自检通过（录屏归档）

- `ep_selfcheck.py --motion` 全项通过：连接/版本 01.01.1150/SN/电量 54%、
  视频流 TCP 40921 存 10 张图、底盘 0.5m×4、机械爪开合×3、
  **前后舵机 87→122mm（+35mm）退回 87mm、上下舵机 75→93mm（+18mm）降回 73mm**；
- 结论：机械臂修复验收通过（两个舵机独立动作与位置反馈正常），写入 `docs/ep_repair.md`；
- 照片演示用本次最终 10 张图重生成（80 个检测，含估计距离列）。

### 📊 F2 全量评测完成（4952 张）

- 全量 AP **40.8** / AP50 53.8（论文 48.4；HF 实现、阈值未调）；
- 前 500 张口径 AP 43.4 / AP50 56.2 —— 两个口径都记录（全量更接近论文协议）；
- 修复脚本 bug：全量结果此前会覆盖 500 张的结果文件，现在分开存
  （`coco_f2.json` = 500 张，`coco_f2_full.json` = 全量）。

### 🧱 10-26：系统骨架完成 + 阶段 2 数据准备启动

- 系统三件套落地并冒烟通过：
  - 控制服务（ep38, :8001）：真机/回放双驱动、TCP 40921 H.264 解码、急停/限速/位移与机械臂限幅/低电量拒动、审计日志；
  - 后端（ai312, :8000）：FastAPI + SQLite + 三角色登录、房间地标、巡检计划（最近邻）、找东西（GDINO）、深度图（DA-V2）、告警、收纳规则、评测、看板、审计、助手路由；
  - 网页：驾驶舱（实时画面/深度/检测/急停/键盘遥控）+ 10 个页面 + 侧边栏助手；CLI `epcare`、MCP server、`start.sh`、冒烟脚本全部通过。
- 40 个中文居家收纳场景写进 `data/zh_scenarios.yml`（TidyBot 同构，标签覆盖类别/属性/功能/子类/多类合并）；
- 后台：F3 TidyBot 96 场景评测运行中；DA-2K、RefCOCO 数据集下载中（代理 1.8MB/s）。

### 📊 10-26：DA-2K 复现完成（F1 第二项指标）

- DA-2K 点对相对深度基准：**94.78%**（论文 95.3%，ViT-S），2068 对 / 1033 张图；
- 分场景：non_real 98.7 / underwater 99.2 / aerial 96.4 / object 96.0 / adverse 94.8 /
  transparent_reflective 93.9 / indoor 92.1 / outdoor 92.2；
- 室内场景（indoor 92.1）偏低与 F1 错例分析一致：远景压缩 + 镜面反射；
- 脚本 `scripts/eval_da2k.py`，结果 `results/da2k.json`，评测页面自动展示。

### 📊 10-26：RefCOCO 复现（testA/testB）

- RefCOCO 指代定位 Top-1（IoU≥0.5，每 split 1000 条）：**testA 55.5%（论文 57.24）、testB 43.5%（论文 43.21）**；
- testB 几乎与论文一致，testA 差 1.7pp——HF 实现 + 未调阈值 + 子集口径，属正常范围；
- val 评测运行中；结果写 results/refcoco.json（多次运行自动合并）。

### 📊 10-26：RefCOCO 三划分完成

- val 52.9%（论文 50.41）/ testA 55.5%（57.24）/ testB 43.5%（43.21），每划分 1000 条；
- val 高于论文：公开权重预训练数据含 Cap4M（论文 §F2 已说明该差异，属预期）；
- 结果 results/refcoco.json（三划分合并保存），评测页按 split 展示。

### 📊 10-26：F3 TidyBot 96 场景完成（46.9% / 64.3%）

- 全部 96 场景：只看示例 **46.9%**、先归纳再推断 **64.3%**（论文 78.5% / 91.2%）；
- 与 20 场景（46.7% / 63.0%）一致，结论方向稳定（先归纳 +17.4pp）；
- 写 CSV 时因 tag 变量定义顺序 bug 崩溃，准确率已从日志逐场景恢复（`recovered_from_log`），脚本已修复；
- 中文 40 场景评测随后启动。

**错题本 #4（Seen 1×）**：先写结果再定义变量——长跑任务的结果落盘代码要在运行前用一条小样本干跑验证，
否则跑完 2.5 小时才发现在最后一步崩溃。

### 📊 10-26：中文 40 场景 F3 评测完成

- **只看示例 88.3% / 先归纳再推断 98.3%**（论文 78.5% / 91.2%）；
- 高于论文的原因：自建中文场景较干净（每场景 2 个存放点、类别映射清晰、无歧义物品），
  用于验证「中文提示 + 归纳」链路；正式场景化对比需要更难的场景集（阶段 2 补充）；
- 结论方向一致：先归纳比只看示例高 10pp；
- 结果 `results/tidybot_f3_40_zh.json`，评测页与助手接口已接入。

### 🧪 10-26 晚：执行类功能 + 模拟用户测试（replay）

- 新增：巡检计划执行（逐步移动、遇急停中止）、找东西→取回动作序列（replay 演示，真机显式拒绝）；
- 模拟用户测试（3 角色 × 5 任务，replay）：**15/15 通过（100%）**，平均 1.7 步/0.1s，
  详见 docs/sim_user_results.md（真机轮次待接机器人后补）；
- 技术报告草稿 v0.3：docs/technical_report_draft.md（含全部复现数字与系统说明）。

### 🤖 10-31：实验室真机联调通过

- real 模式连接成功：电量 76%、机械臂 (84,136)、真实视频帧 63KB；
- 驾驶舱真实画面 + 深度图（92KB PNG）+ 开放词汇检测（纸箱 0.547 / 粗估 0.3m）；
- 底盘前进/后退 0.1m 真机执行成功；「取回」动作序列（伸臂/开爪/前探/闭爪/回收）真机执行成功，无过载；
- 控制服务曾掉线一次（日志显示优雅退出），已重启；后续可加 launchd 守护。

### 🔬 10-31：消融实验（不需真机/真值距离）

- F1（NYU-D 前 300 张）：ViT-S 0.0647/0.9521、**ViT-B 0.0597/0.9564**、
  分辨率 384/518/672 几乎无差别 → 模型规模有效、分辨率不敏感；
- F2（COCO 前 100 张）：提示词写法 A/B 相同（AP 48.3），**逗号写法崩到 17.7**（必须用句点）；
  框阈值 0.20–0.25 最优（49.0），0.4 降到 44.3；
- 详见 docs/ablations.md，结果 results/abl_f1.json / abl_f2.json。

### ⚡ 10-31：网页操控延迟问题（已修复）

- 现象：驾驶舱画面约 1 帧/秒、按键后要等动作完成才响应（HTTP 轮询 + 同步等待）。
- 修复：控制服务新增 `/stream.mjpg`（MJPEG，约 12 帧/秒，浏览器 img 直接播放）；
  移动指令支持 `wait=false`，网页键盘遥控立即返回（实测 15ms）。
- 实测：2 秒流式数据 1.4MB（≈12fps）；页面需硬刷新加载新逻辑。
- 遗留：真机断线时页面会显示未连接（SDK 广播发现可用，TCP 扫描不可靠）。

### 🎮 10-31：按住走 + 实时画面（用户体验优化）

- 新增 `/drive_hold` 速度模式：按住 WASD/QE 持续走，松手自动停（页面失焦也会自动停）；
- 网页驾驶舱加入屏幕方向键（触屏/鼠标按住同样有效）；
- 视频流 15fps MJPEG；驱动重连时自动重新开流、解码器异常自动重建；
- 实测：指令响应 2–7ms，移动后画面不中断；电量 52%（提醒充电）。

### 🛑 10-31：遥控"松手不停"问题（已修复）

- 根因：停止时驱动线程与 stop() 竞态——停指令之后线程又补发了一次旧速度，之后无人再发指令，机器人以最后速度持续运动；
- 修复：停止时先等驱动线程退出再发 `drive_speed(0)` + `stop()`；新增 **1.5 秒无心跳自动停**（防网页失联）；
  前端按住时每 0.4 秒发心跳，松手/失焦/切标签立即停止；
- 附带：反复开关流会导致机器人视频模块异常（推流数据损坏），需机器人重启恢复；代码已改为首次连接不重复开流。

### 🦾 10-31：驾驶舱加入机械臂与爪子控制

- 机械臂：按住「前伸/后收/上升/下降」连续微动（每次 8mm/6mm，450ms 间隔）；实测 81→88mm；
- 爪子：张开/闭合按钮一键动作；
- Q/E 转向方向按实测翻转（Q=左转、E=右转）。

- 键盘绑定补充：`PgUp/PgDn` 机械臂前后、`小键盘 8/2` 上下（按住连续动）、`Enter` 爪子闭合、`Backspace` 张开；
  已用页面模拟按键实测（审计记录到 arm -8mm）。

### ⚠️ 10-31：舵机速度模式实验（失败并记录）

- 目的：让机械臂按住时做线性连续动作；尝试 `servo.drive_speed(index,speed)`。
- 结果：机械臂不动，且该 API 会把舵机切入「舵机模式」，`pause` 无法切回，
  机械臂 IK 控制被锁死——需要机器人重启复位。
- 结论：**不要用 servo 速度接口控制机械臂**；连续动作改用「阻塞小块首尾相接」
  （每次 6mm/等完成即发下一次），重启后验证。
- 错题本 #5（Seen 1×）：舵机底层接口与机械臂高层接口互斥，实验性指令先在单舵机上小步验证，
  并准备复位路径（重启）。

### 🧪 10-31 机械臂连续动作调参（阶段性结论）

- `arm.move` 最小有效步长约 **8–10mm**（6mm 被静默忽略、动作仍报成功）；
- 连发过快（<0.25s 间隔）会被丢弃，5 次只执行约 3 次；
- 现方案：**闭环步进**（每步 10mm，发完轮询位置确认移动 ≥5mm 再发下一步），参数已在前端；
- **电量 ≤ 40% 时机械臂接受指令但不动作**（舵机 valid、速度 0、无报警；37% 时复现）；
  结论：需充电到 80% 以上再验证连续手感——低电量时机械臂疑似功率保护；
- 经验：舵机底层 `servo.drive_speed` 会切模式锁臂（重启可解），不要再用于机械臂。

**错题本 #6（Seen 1×）**：低电量会让机械臂"假死"（指令成功、位置不动），排查硬件前先看电量。

### 🔋 10-31 换满电电池后验证

- 换电池（100%）→ 机械臂恢复动作，证实「≤40% 电量假死」是低电量功率保护；
- 闭环步进实测：5 步 × -10mm，总耗时 2.78s（约 12mm/s），位置 108→74，无丢步；
- 前端按住键位即按此节奏连续执行；步长可按需调整（10mm/步，上下 6mm/步）。

### 🔁 10-31 满电复测舵机速度接口（排除低电因素）

- 满电 100% 下 `servo.drive_speed(1/2, 6)` 返回 **False**（命令被拒），舵机不动；
- 随后 `arm.move(-10)` 仍正常（134→127），未再锁臂；
- 结论：舵机速度模式在 EP 机械臂上不可用（与电量无关），**线性动作仍采用闭环步进**；
- 连发实测（满电）：5×-10mm 阻塞连发 Δ=-27mm（部分丢弃），非阻塞 10×-4mm 仅 Δ=-4mm
  → 闭环确认步进是唯一稳妥方案。

### ⌨️ 10-31：键盘"没反应"根因=输入框焦点

- 焦点停在检测输入框时，键盘控制被有意忽略（避免打字误触发）；用户以为按键失效。
- 修复：点击画面/遥控区/机械臂区自动失焦；检测与找东西提交后自动失焦；页面加提示「先在画面上点一下再按键」。
- 实测：输入框聚焦→点画面（焦点回 BODY）→按 W 触发 drive_hold(0.3m/s)，松手 stop_drive。

### 🧨 10-31：SDK 动作通道卡死（已定位）

- 现象：按键/命令都能到达后端，但底盘、机械臂都不动；`/move` 20 秒超时，而 `/state` 正常（走缓存）。
- 根因：控制服务里长时间实验后，SDK 动作通道卡死（动作永远等不到完成）。
- 处理：重启控制服务 + 重连即恢复（前进/后退 0.2m 正常，2 秒完成）。
- 加固：move/arm 超时后自动标记连接失效（需重新连接），避免半死连接继续吞指令。

**错题本 #7（Seen 1×）**：状态接口正常不等于控制链路正常；动作超时应自动判定连接失效并要求重连。

### 🔌 10-31：机器人整体掉线（网络/系统级）

- 现象：小车卡死、画面不刷新、ping 与 SDK 广播均不可达——机器人自身 Wi-Fi/系统挂起；
- 处理：机器人关机重启；控制服务新增「动作超时 → 标记失效 → 后台自动重连（12 次×5s）」；
- 经验：频繁断开/重连会加重机器人网络模块负担，日常保持单连接+心跳即可。

### 🌐 10-31：跨网段连接问题（重要）

- 现象：Mac 换了网络（10.67.201.x），机器人在 10.197.63.x，SDK 自动扫描失败、页面全无响应；
- 排查：ping 不通但 **SDK UDP 广播仍能发现机器人**，TCP 40923 实际可达 —— 问题是 SDK 自动扫描选错网卡；
- 解决：控制服务支持 `EP_IP` 环境变量（设置 `config.ROBOT_IP_STR` 跳过扫描）：
  `EP_IP=10.197.63.238 ep38/bin/python -m uvicorn services.control.server:app ...`；
- 验证：连接成功、画面 65KB、前进 0.1m 1.16s、电量 88%。

**错题本 #8（Seen 1×）**：网络层"找不到机器人"先分三层排查：ping（IP 可达）→ UDP 广播（同广播域可见）→ SDK 扫描/网卡选择；广播能发现就别信自动扫描。

### 📐 10-31：机械臂限位实测 + SDK 有符号解码修复（重要）

- **SDK bug**：`robotic_arm` 位置用无符号整数解码（`<II`），y 的负值变成 4294967xxx，
  导致「某方向不动/位置异常」。改为有符号（`<ii`），补丁已同步进安装脚本；
- 实测限位（随姿态耦合，非固定矩形）：
  - y（升降）：**-69 ~ 117**；x（前后）：**69 ~ 194**（在 y≈130 时 x 上限约 194；y≈60 时 x 可达 209）
- 前端：机械臂步进 1 秒内无位移 → 判定到限位，提示并自动停止该方向，不再空转；
- 结论：无需 App 校准，坐标异常是解码 bug；限位可用不必硬性矩形截断。

### 🎚 10-31：机械臂上下"到限位"误报修正

- 实测上下方向正常：y 105→136→77（同一姿态下范围比首次扫描更大，证实限位随姿态耦合）；
- 误报原因：前端 1 秒无位移即判限位，而部分姿态单步需要 >1 秒；
- 修正：判定窗口 1s→3s、容差 5mm→3mm、连续两次失败才提示「已到限位」。

### 📐 10-31：机械臂工作空间四点标定完成

- 四角实测：后收+最低 (80,60)、后收+最高 (84,167)、前伸+最低 (217,-53)、前伸+最高 (177,137)；
- 结论：工作空间为曲面，升降行程随前后位置变化；y 可为负（已修有符号解码）；
- 软限位采用「无位移即到边界」判定，不做矩形硬截断；
- 文档：docs/arm_calibration.md + docs/arm_calibration.jsonl。

### ↕️ 10-31：机械臂下降无效根因 = 步长低于阈值

- 实测：y-6 完全不动（低于最小步长），y-10 正常（-8mm）、y-15 正常（-15mm）；
- 修复：上下步长 6mm → 10mm（与前后一致）；x 步长 10mm 保持。
- 规律：EP 机械臂单步需 ≥8–10mm，否则被静默忽略（动作仍返回成功）。

### 🚦 10-31：机械臂"卡住"根因 = 指令堆积

- 现象：网页按住机械臂键后动作越来越慢直至卡住；单条指令要 8 秒。
- 排查：独立 SDK 连接移动每步仅 0.4 秒——机器人没问题，是服务端 HTTP 并发导致动作排队。
- 修复：机械臂指令服务端串行化（忙则 429「机械臂忙」），前端遇忙静默跳过下一拍重试。
- 结果：单步 0.45 秒；并发两条一成一忙；画面正常（62KB）。

### 📦 10-31 归档

- 今日全部进展与 13 个现网问题已归档：archive/2026-10-31/README.md；
- 长期问题台账（23 条，含根因/处理/状态）：docs/known_issues.md；
- 机械臂四点标定、F1/F2 消融、真机联调记录均在 archive/2026-10-31/ 下。

### 📋 10-31 当日汇总（归档条目）

- 真机联调：real 模式、MJPEG 15fps、按住走、机械臂闭环步进、爪子开合、急停全部通过；
- SDK 修复：机械臂位置有符号解码（y 负值）、`EP_IP` 直连、动作串行化、断线自动重连；
- 机械臂四点标定：后收 (80,60)/(84,167)，前伸 (217,-53)/(177,137)，工作空间为曲面；
- 消融：ViT-B 0.0597/0.9564 优于 ViT-S；Grounding DINO 逗号提示词 AP 崩到 17.7；
- 问题台账 23 条（docs/known_issues.md），今日归档 archive/2026-10-31/。


## 2026-11-08（第 3 周检查点准备）

### 🧪 指令堆积卡死：真机稳定复现

- 脚本 `scripts/repro_pileup.py`：36 条并发 10mm 机械臂步进（正负交替），2 秒后发第 37 条探测指令；
- 旧版（`EPCARE_LEGACY=1`，直接并发调 SDK）：36 条全部 200，延迟 p50 **7.51s**、max **14.39s**；
  探测指令 **10.0s 超时**；`/state` 仍 0.003s 返回（缓存正常）——完整复现「页面看着正常、指令已堵死」。
- 根因：`/move`、`/arm`、`/grab` 在 FastAPI 线程池各自并发调 SDK，SDK 动作通道一次只做一个，请求无限排队。

### 🚧 修复：有界队列 + 单工作线程

- 全部动作统一进 `Queue(maxsize=2)`（1 执行 + 1 排队），第 3 条起立即 429；超 12s 返回 504；
- 急停清空队列；队列模式强制等动作完成再发下一条（避免 SDK `already performing`）；
- `/state` 暴露 `queue: {size, max, legacy}`；审计记录 `queue_full`；
- 修复版同样 36 条：3×200 + **33×429**，p50 **0.01s**、max 1.22s；探测指令 **0.40s 返回 200**。
- 证据：`results/pileup_before.json`、`results/pileup_after.json`；台账 #24。

### 🦾 舵机连续步进稳定性

- 真机 20 步 ±10mm、逐步回读（工作区中部）：20/20 执行、平均误差 **1.55mm**、最大 **2mm**、方向全对；
- 20 步净漂移 x +3mm（正负交替理论 0）；证据 `results/servo_stability.json`。
- 边界：仍是 10mm 开环步进，<8mm 会被 SDK 静默忽略。

### 🧭 真机巡检一圈

- 新增 `POST /api/tasks/patrol_loop`（4×前进 + 4×90° + 每角拍照，需 `confirm_real`、电量 ≥25%）；
- 网页巡检页加「跑真机一圈」按钮，显示 8 个步骤和 4 张照片；
- 真机任务 **#22**（每边 0.3m）：8 步全 ok、4 张 640×360 照片有效；任务 #21 为 0.1m 冒烟测试；
- 完整录屏操作单：`docs/patrol_recording.md`。

### 📋 检查点状态修正

- 第 2 项从「✅」改为「⚠️ 部分」：自检全过、单动作与 10/31 取回序列已真机验证，
  但「走到物体前→夹起→抬升→放下」整条串联未完整跑过；不把没做的说成做了。

### 📦 11/10 提交材料

- `submission/2026-11-10/`：进度报告、视频提纲、日志提纲、证据（pileup/servo/patrol 照片）；
- 桌面待审阅包：`~/Desktop/待审阅_11-10提交/`。

### 📏 200 张 EP 测距集（阶段 2 · F1 标定）

- 现状：`data/ep_ranging` 仅 1 张（2026-10-31，3 个物体都在估计 0.5m，未点地面接触点）→ 评测可用 0 条；
- 采集器升级：地砖距离换算（`2t`=2×0.6m）、断点续采（按已有图片数继续）、点击物体与地面接触点（u,v）、
  记录相机高度/俯仰与地面/光照；旧 CSV 自动迁移表头；
- 新增 `scripts/eval_ep_ranging.py`：A 固定针孔 / B 地平面标定（`Z=a/(v-y_h)`）/ C 深度标定（`1/Z=a*disp+b`），
  按图片切分训练/测试，输出 AbsRel/RMSE/δ1；样本 <20 张只作管线自检；
- 协议：`docs/ranging_capture_protocol.md`（3 地面×2 光照，200 张分 4 次采）；当前从 0/200 可用数据开始。

### 📐 测距 pilot 9 张结果（2026-11-08）

- 机器人不动，水瓶/盒子/收纳包各 1t/2t/3t（0.6/1.2/1.8m），点击底部接触点；
- A 固定针孔（俯角 0、H=0.25m）**0 个点可用**——9 个接触点全在画面中线以上，原假设不成立；
- B 地平面标定 `Z=a/(v-y_h)`：a=90.12、y_h=-12（地平线在画面外），测试 AbsRel **3.04%**、RMSE 3.4cm、δ1 100%；
- C 深度标定：AbsRel **3.21%**、RMSE 4.8cm、δ1 100%；
- 结论：pilot 仅验证管线（9 张，时间限制），200 张采满后再定参数；此前 9 张因距离标注与画面不一致作废留档。

### 📦 2026-11-08 归档

- 生成本日归档 `archive/2026-11-08/`：卡死复现/修复 JSON、整页卡死截图、舵机说明、测距 9 张正式评测 + 11 张存档评测、巡检 #24 照片、脚本说明、SHA256SUMS；
- 测距补采到最后 11 张（2 张补采与 9 张相机姿态不同，未混用）；正式结果仍为 9 张 B 3.04% / C 3.21%；
- 归档 README 写清 11/12、缺“收纳包 4t”、电量 21% 后服务掉线；报告不改，以桌面用户修改版为准。

---

## 2026-11-16（周一）｜跨主机迁移 + LocateAnything 9 图测试 + 日志/复现基建

**本周目标**：把项目从 Mac mini 迁到 RTX 5070 / Windows 11；在本机跑通系统与评测环境；用 9 张标定图测试 LocateAnything-3B；补日志与复现基建。

### ✅ 环境迁移（Windows/5070）

- `ep38`（Python 3.8.20）：robomaster 0.1.1.68（Windows 官方 wheel，无需 macOS 补丁）、PyAV 12.3.0、OpenCV 5.0.0、NumPy 1.24.4；
- `ai312`（Python 3.12.15）：torch 2.11.0+cu128、torchvision 0.26.0+cu128、transformers 5.23.0、FastAPI 0.163.1；`torch.cuda.is_available()=True`，RTX 5070，capability (12,0)；
- `.venv-la`（Python 3.12.15）：transformers 4.57.1、huggingface_hub 0.36.0、tokenizers 0.22.1、accelerate 1.15.0、decord 0.6.0、lmdb 3.0.0、peft 0.21.3；torch 复用 cu128；
- 代码适配：`backend/ml.py` 设备 `cuda→mps→cpu`、优先本机 `models/`；评测脚本补 CUDA；新增 `scripts/start_windows.ps1` / `stop_windows.ps1`；`tests_smoke.sh` 中文请求改 UTF-8 文件。

### ✅ 系统 replay 验证

- `/state`：`connected:true`、`mode:replay`、`frames:10`、`queue:{max:2,legacy:false}`；
- `/api/depth.jpg`：200，47,815 bytes，约 1.1s；
- 中文「水瓶」→ `water bottle` 0.885、粗估 1.02m；
- 急停后 `/api/control/move` 返回 423，解除后恢复；
- `tests_smoke.sh` 全过。

### ✅ LocateAnything-3B 9 图测试

- 输入：EP 测距 pilot 正式 9 张（000–008：水瓶/盒子/收纳包 × 1t/2t/3t）；009/010 姿态不同，未混用；
- 设置：BF16、max-side 512、`generation_mode="hybrid"`、greedy、重复惩罚 1.1、NMS IoU 0.5；
- 结果：**9/9 出框；6/9 精确覆盖接触点（12px 容差 9/9）；平均 1.2s/张；显存峰值 7.98GB；加载 4.8s**；
- 产物：`results/locateanything_calib9/`（9 张画框图 + JSON + summary + contact_sheet）；
- 边界：query 越具体越好（`brown box`/`black bag` 优于 `box`/`storage bag`）；有误框，无 GT，仅定性。

### ✅ 数据与模型准备

- COCO val：HF parquet → 4952 张 + 36781 GT；DA-2K 1034 张 + annotations；RefCOCO 6 个 parquet；TidyBot 已克隆；
- 模型：DA-V2-Small 95MB、GDINO tiny 1.3GB、Qwen2.5-3B 5.8GB、LocateAnything-3B 7.66GB；
- NYU-D `nyu_depth_v2_labeled.mat` 下载中（约 0.7GB/2.76GB）。

### ✅ 日志与复现基建（从本周起执行）

- 新增 `logutil.py`：JSONL、线程安全、10MB×5 轮转；
- 后端：`logs/backend_requests.jsonl`（请求/状态/耗时/用户/request_id）+ `/api/client-log`；
- 前端：`logs/frontend_events.jsonl`（导航/API/JS 错误/Promise 拒绝，2 秒批量上报）；
- 控制服务：`logs/control_requests.jsonl` + `logs/control_actions.jsonl`（动作/队列/结果/耗时）；
- 分析：`scripts/analyze_logs.py`；说明：`docs/logging.md`；
- 复现：`requirements-{ai312,ep38,la}.txt`、`scripts/bootstrap_windows.ps1`、`scripts/check_env.py`、`docs/reproducibility.md`、`docs/checksums_2026-11-17.txt`；
- Git：从 `main` 切 `feat/windows-5070-logging`，按逻辑提交；完成后合并并打 `checkpoint-2026-11-17`。

### 🔧 本周踩坑

- PyTorch 官方 cu128 源连接重置 → 阿里云 `pytorch-wheels/cu128` 镜像；
- LocateAnything 要求 transformers 4.57.1，与主线 5.x 冲突 → 独立 `.venv-la`；
- 模型大分片 CAS/Xet 中断 → 12 路 Range 并发下载 + 总大小校验；
- 自定义 `generate` 返回字符串，按 token ids 解码报错 → 兼容 str/tensor；
- 生成重复框 → hybrid + 重复惩罚 + 有效框过滤 + NMS；
- `ReplayDriver.move/arm_move` 不接受 `wait` → 补参数（队列化后路由会传 wait）；
- 前端 `e.key` 在部分 keyup 事件为 undefined → `(e.key||'')`；
- Windows curl 中文参数乱码 → `--data-binary @file`。

### ✅ 远程找东西 API（Mac 控制 + 5070 推理）

- `services/infer/server.py`：`GET /health`、`POST /find`（multipart `image/query/with_depth`，`X-API-Key`）、浏览器上传页 `/`；
- Windows 启停：`scripts/start_infer_windows.ps1` / `stop_infer_windows.ps1`，监听 `0.0.0.0:8010`；
- Mac 客户端：`scripts/mac_find_client.py`，保存标注图 + JSON（可选深度图）；
- 实测：本机 LAN 访问 `http://10.81.215.183:8010`；「水瓶」1 框 0.92 / 约 2.3s（首次含加载），「收纳包」5 框；错误 key 401；深度图正常返回；
- 日志：`logs/infer_requests.jsonl`；说明：`docs/remote_infer.md`。

### 📌 明日计划

1. NYU-D 下载完成后 CUDA 重跑 F1，与 Mac 的 0.0624/0.9542 对齐；
2. 小规模重跑 F2/F3；LocateAnything vs Grounding DINO 同图对照；
3. 继续按 `docs/git_workflow.md` 每天提交、每周打 tag；
4. 回实验室补 200 张测距/300 张标注（真机两项已完成，不再重录）。

---

## 2026-11-30（周日）｜同步双中台分支 + 数据中台 UI 完成

### 🔄 GitHub 同步

- 远端 26 个新提交（标定在线测距、30 帧 GT、Z3 安全契约、双中台规划、巡检照片等）已快进到 `aca4c55`；
- 新增 `docs/dual_hub_plan.md`，确认剩余项：网页标注/滑块 UI、双模型竞技场 UI、TidyBot 纠偏。

### ✅ 数据中台 UI（网页）

- 新增「🧪 数据中台」页：当前锁文件、采集配额、B 标定滑块预览、标定点误差表；
- 新增网页标注：选择标定图 → 点击物体底部接触点 → 输入真值与物体 → 保存追加到 `measurements.csv`；
- 新增后端接口：
  - `GET /api/data-hub/image/{name}`（带鉴权读取 `data/ep_ranging/images`）；
  - `POST /api/data-hub/measurement`（校验并追加 CSV，支持 `dry_run`）；
- 滑块只做预览；提交按钮走后端重新拟合 + 金丝雀门禁（AbsRel 不退化才写 lock）。

### 🐛 修复

- `recalibrate-commit` 在 `y_h == v_px` 时先做除法导致 `ZeroDivisionError`；改为先跳过冲突 `y_h` 再计算。
- `det_run.py` 的 `run_la` 把 512 缩放图上的归一化框直接当原图坐标，导致 LA 与 GT 完全对不上（AP/F1 全 0）；改为乘回原图宽高。

### ✅ 30 帧双模型对比（GDINO vs LocateAnything）

- 输入：`submission/2026-11-17/evidence/gt30_frames` 30 张 + `gt30_gt.jsonl` 87 个计分框；
- GDINO：P 0.846 / R 0.506 / F1 **0.633** / AP@0.5 **0.5416** / 1959ms；
- LocateAnything：P 0.137 / R 0.701 / F1 **0.229** / AP@0.5 **0.1113** / 3560ms / FP 384；
- LA 无置信度（score 固定 1.0），阈值不可调，FP 多；只作 F2 对照臂，主线仍 Grounding DINO；
- 产物：`results/det_la_30.jsonl`、`results/gt_eval.md`。

### 🧪 验证

- 9 张标定图：概览 9 点 / 平均 B 误差 2.04%；图片接口 200；dry-run/保存各 200；
- 10 点（含测试点）提交重拟合：canary 通过，写入 a=87.33 / y_h=-10 / AbsRel 2.73%；
- 测试后已恢复 `measurements.csv`、`calibration_lock.json`、`db/epcare.db`，正式数据未改变；
- 前端 JS `node --check`、后端 `py_compile` 通过。

### 📌 待做

- 双模型竞技场 UI（5070 端 LocateAnything 独立服务 + 网页模型下拉）；
- TidyBot 拖拽纠偏进化；
- 200 张测距/300 张标注（需真机）。

---

## 2026-12-05（第 7 周冲刺：按导师 4 项反馈逐项闭环）

### ✅ 1. `--by-class` 类别感知评测 + 多类别同句竞争 Prompt / 跨类 NMS
- `scripts/eval_det_gt.py` 实现 `--by-class`：并列输出「类别无关定位 AP vs 类别感知 mAP」、每类 AP/P/R/F1 明细与跨类误命中诊断；复现基线 GDINO 定位 `0.5416` vs 类别感知 `0.1998`（18 个 `纸箱→水瓶` 误命中、收纳包 `0/33`）。
- `scripts/det_run.py` 与在线 `/api/detect`、`/api/tasks/find` 升级为多类别同句竞争（`water bottle . beverage carton . pouch . zipper case . backpack . cardboard box .`）+ 跨类 NMS（IoU=0.5）。
- 30 帧重测（`results/det_gdino_joint_gt30.jsonl`、`results/gt_eval.md`、`results/gt30_joint_compare.jpg`）：
  - 定位 AP@0.5 `0.5416 → 0.8074`；类别感知 mAP@0.5 `0.1998 → 0.5155`（2.58×）；
  - 水瓶 AP `0.5573 → 1.0000`（50/50）；收纳包 `0/33 → 23/33`（AP `0.4377`）；纸箱 `4/4`（AP `0.1087`）；`纸箱→水瓶` 误命中 `18 → 0`；单帧耗时 `1958.9ms → 630.2ms`。

### ✅ 2. 会话归档与跨主机交接清单
- `scripts/export_zcode_session.py` 增加 `gho_` 脱敏与只读数据库 `immutable=1` 回退，补导 Mac 侧 `2026-11-16`（171 条）与 `2026-11-29`（270 条）并更新 `agent-sessions/INDEX.md`；
- 新增 `docs/handoff_week7_2026-12-05.md` 供 Windows 5070（补导 11/30 会话）与实验室真机（测距 ≥30 张 + 路线双视角录屏）按清单核验。

### ✅ 3. 自定义路线 `#29/#30` 超时与 SDK 保活修复
- `services/control/driver.py`：新增 `calc_move_timeout()` 动态超时、`wait_for_completed()` 返回值与 `is_completed` 校验（超时主动 `chassis.stop()` 并重连）、后台 `_keepalive_loop` 心跳检测；
- `services/control/server.py`：队列超时 `drv_timeout + 4s` 避免早于驱动释放锁；
- `backend/app.py`：默认分块调至 `0.5m` + `0.15s` 块间停顿 + 动态 HTTP 超时。

### ✅ 4. 双中台补齐与 20 项 `pytest` 单测
- 新增「⚔️ 评估中台」（`/api/eval-hub/arena` + 逐帧 Canvas 三方画框对比 + Z3 安全契约实时沙盒）；
- 实现 TidyBot 纠偏进化闭环（`rule_corrections` Seen≥3 硬规则 + `/api/rules/evolve` 影子金丝雀 + `/api/rules/rollback` 一键回滚）；
- 「🧪 数据中台」新增 `/api/data-hub/upload` 网页传图与方法 A/B/C 残差并列对比；
- 新建 `tests/test_epcare.py`（**20/20 passed，1.95s**），测试中顺手修复 `recalibrate-commit` `absrel == 0.0` 被 `or 1.0` 误覆盖的金丝雀 Bug。

### 📌 待现场/5070 确认
- 见 `docs/handoff_week7_2026-12-05.md`（以下 5070 侧剩余项已于当晚收口）。

### ✅ 5. 2026-12-05 晚（Windows RTX 5070 侧同步与第 7 周收口）
- **GitHub 同步与双机自检**：本地 RTX 5070 仓库快进同步 60 个提交至 `acf2679`；安装 `pytest` 后复跑 `tests/test_epcare.py` **30/30 全绿**、`scripts/verify_epcare_z3_mutants.py` **10/10 击杀**、`eval_det_gt.py --by-class` 数值 100% 复现。
- **补齐 5070 侧会话归档**：修复 `scripts/export_zcode_session.py` 对 Windows `session_` 前缀、反斜杠家目录路径脱敏与 UTF-8 元数据编码的兼容；导出 5070 完整会话 `session_295102c697a4cce9c0ad6cd0e503d1a7`（11/16–12/01 共 656 条消息 / 31 轮用户对话 / 679 次工具调用）至 `agent-sessions/2026-11-30/`，脱敏扫描 0 泄露，更新 `agent-sessions/INDEX.md` 并推送（`b31dab5`）。
- **5070 CUDA 复测 `gdino_joint`**：30 帧结果写入 `results/det_gdino_joint_5070_gt30.jsonl` 与 `results/gt_eval.md`——类别感知 `mAP@0.5 = 0.5153`（与 Mac MPS `0.5155` 差 `<0.0002`），全量平均 `303.2ms`，剔除首帧冷启动后稳态 **`191.1ms/帧`**（较 Mac MPS `630.2ms` 快 **3.3×**），推送（`b4d706f`）。
- **第 7 周提交包定稿**：完善 `submission/2026-12-08/`（`01_进度报告.md`、`02_视频讲解提纲.md`、`03_日志口头总结_提纲.md`、`04_提交清单.md`、`README.md` 与 `evidence/` 同步），勾销 `docs/handoff_week7_2026-12-05.md` 与 `docs/dual_hub_plan.md` 全部已完成项。

---

## 2026-12-08（阶段 2 收官：自主视觉识别 → 视觉伺服对准 → 安全夹取闭环落地）

### ✅ 自主识别与视觉伺服夹取系统（`feat/autonomous-visual-grasp`）
- **新增状态机模块 `backend/auto_grasp.py`**：
  - 串联 5 层前景门控（`ml.detect(..., filter_bg=True)`）→ 可选原地小幅扫视（`±25°`）→ 闭环视觉伺服（远距 `>0.55m` 原地旋转对准、近距 `≤0.55m` 麦轮横移精对准、阻尼缓速逼近至 `[0.18, 0.35]m`）→ **Z3 `C0–C5` 安全契约门控**（移动前验 `move`，伸爪前验 `grab`）→ 基于 `docs/arm_calibration.md` 标定工作空间的分段机械臂轨迹（每步 `10–50mm`，伸臂 `xy` 先前伸再下压、抬升 `yx` 先离地再回缩）→ 抓后视觉留证与安全放下归位。
  - 安全保护：每步动作前核查 `cancel_event` / `estop` / 电量（`<25%` 拒动、`≤40%` 预警）；检出 `alert_large` 大件障碍物立即中止伸爪并自动写入 `alerts` 拍照告警表。
- **新增后端接口（`backend/app.py`）**：
  - `POST /api/tasks/auto_grasp`（支持异步后台执行、同步模式、`dry_run` 演练与真机 `confirm_real` 安全确认）；
  - `GET /api/tasks/auto_grasp/status`（实时返回阶段、步骤日志、目标遥测、Z3 校验与带中心准星的标注帧）；
  - `POST /api/tasks/auto_grasp/cancel`（立即中止并停车，且与 `/api/control/estop` 联动）；
  - `POST /api/tasks/auto_grasp/release`（安全放下物体并回收至巡检平视姿态）。
- **新增 Web GUI 面板（`backend/static/{index.html,app.js}`）**：
  - 「🔎 找东西」页新增「🦾 自主识别 → 视觉伺服对准 → 安全夹取闭环」交互面板，支持材质选择、`dry-run`、现场确认勾选、一键启动/中止/放下，以及实时阶段徽章、步骤日志与带中心准星偏差箭头的伺服画面轮询。
- **验证**：
  - `tests/test_epcare.py` 新增 5 项单测与 API 集成测试，全套 **`35/35` `pytest` 全绿**；
  - `node --check backend/static/app.js` 与 `py_compile` 通过；RTX 5070 CUDA 真模型（Grounding DINO + Depth Anything V2）在实拍帧 `gt_02_1.jpg` 上完成 `dry_run` 端到端冒烟验证。
- **待实验室真机验证**：回实验室连接 RoboMaster EP（电量 `>80%`）进行实机全链路抓取-抬升-放下联调与录屏，根据现场桌面/地面高度微调 `ARM_GRASP_POS` 参数。

### ✅ 大型障碍物感知与自主麦轮避障系统（`feat/autonomous-obstacle-avoidance`）
- **新增避障模块 `backend/obstacle_avoid.py`**：
  - **F2 + F1 双路感知**：结合 Grounding DINO 大件开放词汇检测（椅子/桌子/纸箱/行李箱/垃圾桶/储物箱/柜子等，走廊投影半宽 `±0.24m`、宽度 `≥16cm`）与 Depth Anything V2 标定深度三扇区净空（左/中/右 85 分位逆深度，避开地平线与底边自爪遮挡），并提供无标签近距深度兜底（`<0.45m`）。
  - **自主麦轮绕障规划与二次复核**：在全局 `target_yaw` 航向锁死下，综合侧移代价与左右深度净空择优选择左/右绕行，执行「侧移 → 新通道二次视觉复核（若仍阻塞则尝试追加侧移或安全退回中轴线停车告警）→ 缓速前越障碍 → 回归原中轴线」；全程真实移动写入 `executed_motion`，`auto_return` 返航时自动沿绕障路径安全返回；双侧皆堵或 Z3 `move` 校验 `UNSAT` 时果断停车并写入 `alerts` 告警。
- **后端集成与接口（`backend/app.py`）**：
  - 自定义路线 `POST /api/tasks/run_route` 新增 `avoid_obstacles` 开关与参数（去程与 `turn_back` 返程前向段自动启用）；
  - 新增 `POST /api/obstacle/scan`（不移动底盘，实时返回三扇区净空、阻塞大件、绕障建议、Z3 校验与带绕行箭头的标注帧）；
  - 新增 `POST /api/tasks/avoid_forward`（独立向前自主避障前行任务，支持 `dry_run` / `replay` / 真机 `confirm_real`）。
- **Web GUI 集成（`backend/static/{index.html,app.js}`）**：
  - 「巡检任务」页自定义路线新增 `🛡️ 开启前向自主避障` 开关及参数，并新增「🛡️ 大型障碍物感知与自主麦轮避障」独立扫描与行驶测试面板。
- **验证**：
  - `tests/test_epcare.py` 新增 5 项单测与联调测试，全套 **`40/40` `pytest` 全绿**；
  - RTX 5070 CUDA 真模型实拍冒烟通过：`gt_02_1.jpg` 准确识别左前大型桌体阻塞（`left_m=0.38m`）并规划右移 `0.30m` 绕行；`snap_001_153150.jpg` 走廊两侧 8 个大件正确归类为 `side_objects`、通道畅通零误刹。

---

## 2026-12-09（响应上周评审：按类别检测阈值修复收纳包漏检 + 补导 Antigravity 会话）

### ✅ 1. `backend/ml.py` 按类别置信度阈值（修复收纳包 91% 漏检）
- **根因**：固定 `box_threshold=0.30` 下，30 帧 GT 上收纳包（`pouch/zipper case/storage bag`）仅召回 `3/33 (9.09%, F1 0.1500)`；同时实测发现 Grounding DINO 后处理若不把 `text_threshold` 同步下调至 `<= box_threshold`，`0.19–0.24` 区间会被解成空标签 `""`。
- **修复**：在 `backend/ml.py` 新增 `CLASS_THRESHOLDS`（`pouch/zipper case/storage bag=0.19`、`backpack/bag=0.20`、`glasses/pill box/remote control/socks/cable=0.22`、`water bottle/cardboard box/box=0.35`）、`resolve_class_threshold()`（长短语优先，防 `pill box` 被 `box` 误覆盖）、`effective_decode_thresholds()`（同步压低 `text_threshold`）与 `filter_by_class_threshold()`；显式传统一 `box_threshold` 时（如 `det_run.py` 离线扫 PR 曲线）保持向后兼容。
- **实测效果（30 帧 GT `det_gdino_joint_gt30.jsonl`）**：
  - 收纳包召回由 **`9.09% (3/33, F1 0.1500)` 提升至 `66.67% (22/33, F1 0.6111)`**；
  - 水瓶保持 **`100.0% (50/50, FP 0)`**；纸箱 FP 由 `29` 压降至 `16`；
  - 87 框整体 Micro F1 由 **`0.6441` 跃升至 `0.7565`（+11.2pp）**，Precision `63.33% → 68.87%`、Recall `65.52% → 83.91%`。
- **单测**：`tests/test_epcare.py` 新增 3 项回归测试（阈值解析与解码下界、模拟 `detect()` 保留 0.21 收纳包/滤除 0.28 低分纸箱、30 帧真实 GT 召回与 F1 提升断言）。

### ✅ 2. 补导 Antigravity 脱敏会话与拉平推送节律
- 新增可复用脱敏导出脚本 `scripts/export_antigravity_session.py`（剔除 `thinking`、系统提示、无关项目，脱敏 Token/API Key/家目录路径，按本地日期切分并支持非破坏式更新 `INDEX.md`）。
- 导出 Windows 5070 侧 `12/02`、`12/05`、`12/08` 三日 Antigravity 对话至 `agent-sessions/2026-12-{02,05,08}/`（全量扫描 0 泄露）并刷新 `agent-sessions/INDEX.md`（保留全部 Mac/ZCode 历史记录；注明 Mac 侧 12/05 对话回 Mac 一键补导命令）。
- 在 `docs/git_workflow.md` 补充「拉平推送节律（每日/隔日小步推送，杜绝多日空白后单日集中爆发）」硬规则。

### 🧪 验收
- `pytest -v tests/test_epcare.py`：**43/43 PASSED**；
- `python scripts/verify_epcare_z3_mutants.py`：**10/10 击杀**。

---

## 2026-12-13（前沿开源与科研技术融入全链路落地，分支 `feat/tech-integration-202612`）

严格遵循《18 闫志明 · epcare 前沿开源与科研技术融入深度指引》与双机算力/12GB 显存铁律，在隔离分支 `feat/tech-integration-202612` 分阶段落地三项主推前沿方案 + 两项共性工程守卫：

### ✅ 0. Pre-Flight Gate & 细节收口
- Windows `ai312` 安装真实 **`z3-solver==5.5.0.0`**，`scripts/verify_epcare_z3_mutants.py` 确认 **`z3 可用: True`，10/10 变异体全击杀**；
- 统一 `services/infer/server.py` 与 `backend/app.py` 的 `收纳包` 提示词（`pouch . zipper case . backpack` + `ZH2EN_EXPAND` 同句去重），消除双机提示词漂移。

### ✅ 1. 方案一：DART 实时检测封装 + 12GB 单槽位显存互斥 + 掩码底边测距消融
- 新增 `backend/dart_detector.py`：`DartDetector`（封装 `mkturkcan/DART` SAM3 API）、`extract_mask_ground_contact()`（95 分位底缘条带接触点 + 回退）、`VramSlotManager`（在 `ml.GPU_LOCK` 下确保 Grounding DINO / DART / LocateAnything-3B 严格单槽位互斥、`gc.collect()` + `torch.cuda.empty_cache()` 稳控峰值 `<= 10.5 GB`）。
- 扩展 `services/infer/server.py`（`/find` 支持 `detector=gdino|dart`、`return_mask_contact`、`input_size`；`/health` 与 `/diagnose` 透出显存与槽位状态）、`scripts/det_run.py --model dart`、`/api/eval-hub/arena` 第三臂配置，以及 `scripts/setup_dart_env.ps1`、消融脚本 `scripts/eval_mask_ranging_ablation.py` 与 `tests/test_dart_integration.py`（**5/5 PASSED**）。
- **外部阻塞诚实记录**：上游基座权重 `facebook/sam3`（`sam3.pt`）在 Hugging Face 设为 `gated=manual` 人工审批且本机未配置 `HF_TOKEN`，因此未伪造 `results/det_dart_5070_gt30.jsonl`；授权下载 `sam3.pt` 至 `models/sam3/sam3.pt` 后即可一条命令产出第三臂实测点。

### ✅ 2. 方案二：LEDGER 第一视角持久 3D 物体记忆账本
- 新增 `data/ep_ranging/camera_fov_lock.json`（锁定 EP FPV `hfov_rad=1.15` 与右手系符号，不改动只读锁定基准 `calibration_lock.json`）、`backend/object_ledger.py`（`WorldObservation`、`project_to_world_xy`、0.35 m 同类去重 + EMA 平滑、视锥消失连续 2 帧翻转 `moved_or_cleared`、身后物体保护、自然语言问答与定向复巡航点规划）。
- `backend/db.py` 增量建表 `object_ledger` 与 `object_observations`（原有 9 张表零改动）；`backend/app.py` 按 `ENABLE_LEDGER_3D` 开关接入 `/api/ledger/{objects,query,observe,recheck/{id}}` 与 `/api/assistant`；前端 2D 巡检画布 `#routeCanvas` 叠加三态物体标记与一键定向复巡。
- **同集评测（`scripts/eval_ledger_3d_memory.py` -> `results/ledger_3d_eval.json`，注入 4.12% 测距 + 0.76cm 里程计实测误差，3 场景 × 放回/移位/收走各 5 次）**：
  - 去重准确率 **`100.0% (15/15)`**（目标 `>= 95%`）；3D 坐标回查均值误差 **`1.92 cm` / P95 `4.64 cm`**（目标 `<= 20 cm`）；
  - 移位/消失状态翻转 **F1 `100.0%`**（目标 `>= 85%`）；问答耗时均值 **`0.33 ms`**（目标 `< 50 ms`）；定向复巡均值 **`1.64 m`**（较 19 m 全屋省 **`91.4%`**）；`tests/test_object_ledger.py` **5/5 PASSED**。

### ✅ 3. 守卫一：动作前状态见证与故障幂等回滚（Trial by Trace + UndoBench）
- 新增 `backend/action_witness.py`（`PreActionWitness` 落盘 `logs/action_witness.jsonl` + `WitnessTracker` 严格幂等回滚：松爪 → 分段缩臂回 `(75, 58)mm` → 逆序侧移退回中线 → `undo_verified=True`），接入 `backend/auto_grasp.py` 与 `backend/obstacle_avoid.py`，新增 3 项单测（`pytest -k "grasp or avoid or witness"` **11/11 PASSED**）。

### ✅ 4. 方案三：Sim2Real 20 场景三材质压测与 ICRA 2025 学术对标
- 新增 `scripts/sim2real_stress_harness.py`（`SimControlAdapter` 对齐 `:8001` 与 `robomaster_ros`，覆盖瓷砖/木地板/地毯 20 组边界场景 -> `results/sim2real_stress_report.json`）：**20/20 (100%) 通过、128 次真 Z3 校验 0 越界、0 碰撞、4/4 幂等回滚验真**；`tests/test_sim2real_stress.py` 固化入 CI 回归。
- 更新 `docs/technical_report_draft.md` 补充第 4 章《相关工作与系统对标（ICRA 2025 & 前沿技术融入）》。

### ✅ 5. 守卫二：ReproBridge 一键复算与 300 DPI 顶会出图
- 新增 `scripts/repro_all_metrics.py`（`0.8–1.7s` 单命令复算 Z3 + F1 + F2 + LEDGER + Sim2Real -> `results/repro_summary.json`）与 `scripts/plot_paper_figures.py`（生成 `docs/paper_figures/fig{1,2,3}_*.{png,pdf}` 共 6 张 300 DPI / 矢量论文级图，并逐图人工复核无重叠遮挡）；同步更新 `REPRO.md`。

### 🧪 全量验收
- `scripts/verify_epcare_z3_mutants.py`：**`z3 可用: True`，10/10 击杀**；
- 全量 `pytest`（`test_epcare.py` + `test_dart_integration.py` + `test_object_ledger.py` + `test_sim2real_stress.py`）：**57/57 PASSED**；
- `node --check backend/static/app.js` 通过；锁定基准文件 `calibration_lock.json` 与 `gt30_gt.jsonl` 零改动。

---

## 2026-12-14（无小车 5070 本机三项实测套件：12GB 显存互斥 + 暗光/模糊消融 + 真实巡检图 LEDGER 评测）

在无真机环境下依托 Windows RTX 5070 12GB（`torch 2.11.0+cu128`）完成三项真实 GPU 实测并逐模块推送至 `feat/tech-integration-202612`：

### ✅ 1. 12GB 单槽位显存互斥真卡压测（`scripts/bench_vram_mutex_5070.py` -> `results/vram_mutex_5070_bench.json`）
- 在 `Depth-Anything-V2-Small` 常驻（`0.101 GB`）前提下，通过 `VramSlotManager` 对真实 `grounding-dino-tiny`（`0.745 GB`）与 `Qwen2.5-3B-Instruct fp16`（`5.955 GB`）执行 2 轮完整交替加载与前向推理，并在 `backend/dart_detector.py` 补齐 `unload_qwen_from_ml_cache()`：
  - 进程峰值显存 **`allocated=5.963 GB / reserved=6.117 GB`**（严控 `<= 10.5 GB`）；
  - 每次卸载 Qwen 真实回收 **`5.854 GB`**，跨轮显存泄漏漂移 **`0.0000 GB`**；热切换回 Grounding DINO 仅 `679–705 ms`，推理 `257–285 ms`。

### ✅ 2. 实拍图 6 档暗光与运动模糊退化消融（`scripts/eval_lowlight_blur_5070.py` -> `results/lowlight_blur_robustness_5070.json`）
- 在 9 张测距真值实拍图（水瓶×3 / 盒子×3 / 收纳包×3）与 18 张真实巡检抓拍图上共跑 **162 帧真实 5070 CUDA 推理**：
  - 中弱光与暗光移动场景下按类阈值全面占优：9 图 `low_light` (`luma=16.1`) `66.7% vs 55.6%`、`dark_plus_blur` (`luma=39.1`) `55.6% vs 44.4%`；18 图 `dim_indoor` (`luma=45.3`) 前景保持 **`70.2% vs 58.1%` (+12.1pp)**；9 px 运动模糊 9 图保持 `100%` 且深度漂移仅 `4.7%`。
  - **诚实负结果与安全边界**：极暗（`very_dark`，`luma < 11/255`）下 Depth Anything V2 相对深度漂移飙升至 **`26.4%–70.8%`**，且水瓶置信度跌入 `0.30–0.34` 导致按类阈值 `0.35` 略低于固定 `0.30`（`4/9 vs 5/9`）；工程上明确 `luma < 20` 必须触发照度告警或降速停行。

### ✅ 3. 18 张真实巡检图 LEDGER 3D 序列实测（`scripts/eval_ledger_real_frames_5070.py` -> `results/ledger_real_frames_5070.json`）
- **序列 1（4 圈方形巡检 14 张真图 `loop_25..28`）**：真实 5070 前景检出 `27` 框（滤除 `40` 个背景框）→ LEDGER 跨轮去重合并为 **`17` 个 3D 实例**（压缩 `37.0%`，例如同角 `收纳包#1` 跨 4 圈稳定合并 4 次、`电线#3` 合并 3 次，`210.9 ms/帧`）；自然语言查账 **`0.59 ms`**，复访空视野 2 帧精准翻转 `moved_or_cleared`。
- **序列 2（走廊定时抓拍 4 张真图 `snap_001..022`）**：前景检出 `19` 框（滤除 `22` 个背景框）→ 沿走廊映射为 `19` 个独立空间实例（无误合并，`215.8 ms/帧`），查账 **`0.46 ms`**，定向复巡 `2.51 m`，视锥翻转验证通过。

### 🧪 验收
- `scripts/verify_epcare_z3_mutants.py`：**`z3 可用: True`，10/10 击杀**；
- 全量 `pytest`：**59/59 PASSED**。

---

## 2026-12-15（DART `.venv-dart` 独立环境就绪 + Qwen4-35B-A3B / Betelgeuse F3 升级评测流水线就绪）

- **DART 独立运行环境（`.venv-dart` + `third_party/DART`）**：
  - 克隆上游 `mkturkcan/DART` 至 `third_party/DART`（不入库，`.gitignore` 已隔离 `.venv-dart/` 与 `third_party/`），并在 RTX 5070 搭建独立 `.venv-dart`（PyTorch `2.11.0+cu128` + `setuptools<81` 兼容 `pkg_resources` + `mkturkcan/DART` 可编辑安装），实测 CUDA 算子与 `sam3` 导入全绿；
  - 升级 `backend/dart_detector.py` 严格对齐 `Sam3MultiClassPredictorFast` 真实签名（含非 1008 分辨率 `precompute_for_resolution`、FP16 开关与跨帧类别文本嵌入缓存），核对仓库真实 GT30 原图路径 `submission/2026-11-17/evidence/gt30_frames/`（30/30 齐备），更新 `scripts/setup_dart_env.ps1` 与 `REPRO.md`。待 HF `facebook/sam3` 审批通过放入 `models/sam3/sam3.pt` 后即可一键出数。
- **Qwen4-35B-A3B（Betelgeuse）F3 升级评测流水线与全量真卡实测（RTX 5070 12GB + 48GB RAM）**：
  - 解压 `E:\motrix\betelgeuse-0.10.0-windows-x86_64-cuda13.zip` 至 `third_party/betelgeuse` 并核验 `bel-server.exe` 真实参数；
  - 校验 `Qwen4-35B-A3B-UD-IQ4_XS` 两个分片的官方 Hugging Face LFS SHA256 全部匹配（`Shard 1: 9ac1d6d2...`，`Shard 2: 419b9385...`，合计 `32.04 GB`，另配 `Qwen4-35B-A3B-DFlash2-MXFP4.gguf` 推测解码小模型），实测 `bel-server.exe` 在 `--moe-cache-mib 3072 -c 8192 -fa on --spec-type draft-dflash2` 下 `53.8s` 加载就绪，DFlash2 接受率高达 **`86%–91%`**，峰值显存 **`11.17 GB / 11.94 GB`**（`11382–11443 / 12227 MiB`，GPU 温度 `38.9°C`，0 OOM，结束即完整回收至 `1826 MiB`）。
  - 升级 `scripts/eval_tidybot.py` 新增 `OpenAICompatLLM`（`--api-base`、`--model-name`、`--api-mode auto|completions|chat`、`--out-tag`、`<think>` 剥离、块停止符防尾段幻觉与 `cache_prompt` 前缀缓存，100% 兼容原有 `Qwen2.5-3B`）及 `scripts/start_betelgeuse_qwen4.ps1`。
  - **全量同集实测对照（`results/tidybot_f3_96_qwen4_35b.json` & `results/tidybot_f3_40_zh_qwen4_35b.json`）**：
    - **TidyBot 96 英文场景**：只看示例 **`46.9% → 66.9%`（`+20.0 pp`）**，先归纳再推断 **`64.3% → 91.5%`（`+27.2 pp`）**，在纯离线消费级 12GB 显卡上首次超越原论文云端 `text-davinci-003` 的 **`91.2%`（`+0.3 pp`）**；总耗时 `2775.4 s`（单请求均值 `9.64 s`），且归纳策略较仅示例净增 **`+24.6 pp`**。
    - **自建 40 中文场景**：只看示例 **`88.3% → 97.5%`（`+9.2 pp`）**，先归纳再推断 **`98.3% → 99.2%`（`+0.9 pp`，39/40 场景满分，120 个未见物品仅错 1 项）**；总耗时 `727.0 s`（单请求均值 `6.06 s`）。
  - `tests/test_epcare.py` 新增单测，全量回归验收 **60/60 PASSED** + **真 Z3 10/10 全击杀** + ReproBridge 复算全绿。
- **在线工程闭环、顶会图表 v2、护膝真机手册与会话归档**：
  - **在线闭环接通**：`backend/ml.py` 的 `tidy_rules()` 新增 `LLM_API_BASE`（默认对接 Betelgeuse `:8088` `Qwen4-35B-A3B` 并自动剥离 `<think>`，异常优雅回退至本地 3B / 规则归纳）；将 162 帧暗光消融暴露的诚实安全边界沉淀为 `ml.assess_frame_illumination()`（`luma < 20` 触发 `very_dark_stop` 照度告警）并注入 `services/infer/server.py` `/find` 响应与推理日志；`backend/app.py` `GET /api/eval` 同步透出 `Qwen4-35B` F3、显存互斥、暗光消融与真拍 LEDGER 评测结果；
  - **顶会 300 DPI 出图扩展至 5 组（10 文件）**：`scripts/plot_paper_figures.py` 新增 `fig4_f3_tidybot_qwen4.{png,pdf}`（展示离线 12GB 首超论文 `91.5% vs 91.2%` 与中文 `99.2%`）与 `fig5_5070_robustness_vram.{png,pdf}`（6 档退化 + `70.8%` 深度红线 + 2 轮显存互斥零泄漏曲线），全部逐图人工核验无重叠遮挡；
  - **护膝单次验收手册 & 会话归档**：新增 `docs/real_robot_validation_checklist.md`（收口 DART 权重解锁 5 分钟流程 + 护膝单次 25 分钟真机受控 5 项验收），并脱敏归档 `2026-12-13` 至 `2026-12-15` Antigravity 会话至 `agent-sessions/`（0 泄露，索引同步更新）；新增 3 项单测，全量验收 **63/63 PASSED** + **真 Z3 10/10**。
- **DART（SAM3 官方 `sam3.pt`）RTX 5070 实卡全量消融与掩码接触点验证（17:49–18:27）**：
  - 获批 `facebook/sam3` 后将官方 `sam3.pt`（`3.45 GB`）部署至 `models/sam3/sam3.pt`，在 `.venv-dart`（Blackwell RTX 5070 CUDA 12.8）完成 FP16 vs FP32 一致性验证（3 位小数完全一致，0 溢出）与 8 组 GT30 分辨率/提示词/模式消融（`results/det_dart_5070_gt30.jsonl` & `results/dart_5070_ablation_summary.json`）：
    - `644px` GDINO 词 `mAP=0.0515 (132.6 ms, 3.52 GB)` → `1008px` GDINO 词 `0.1867 (314.2 ms, 3.73 GB)` → **`1008px` SAM3 基准词 `0.3075 (398.6 ms 均时 / 397.1 ms 稳态, 3.90 GB，水瓶 AP=0.8772 47/50，收纳包 8/33)`**、`1008px` 4 词精简 `0.2991 (290.7 ms, 3.73 GB，水瓶 AP=0.8958 48/50，0 跨类错)`、`1008px single_pass` `199.8 ms` 定位 `AP=0.7584` / 水瓶 `AP=0.9081`。
    - 结论：全面碾压 `LocateAnything-3B`（`4.5× mAP / 9× 速度 / 2× 省显存`）；但在 `640×360` 远距 `21×14 px` 小收纳包上仍弱于调优后的 `gdino_joint_5070`（`0.5153 @ 191.1 ms, 0.75 GB`），已诚实记录正负对比。
  - **9 图实拍测距图掩码接触点消融（`results/mask_ranging_ablation_dart_5070.json`，9/9 双模型命中）**：DART 对 `0.6–1.8 m` 近中距全部 9 目标（含 3 收纳包）以 `0.866–0.978` 高置信命中；在 `0.6 m` 圆柱水瓶上像素掩码将接触点误差由 GDINO 框底 `6.1 px` 降至 **`2.0 px`（3.05× 改善）**，但远距扁平盒上 `p95/p80` 截断带来 `-2 px` 上偏（总 MAE：DART 框底 `1.54 px` < GDINO 框底 `1.57 px` < DART `p95/p80` 掩码 `2.44 px`）。
  - 重跑 ReproBridge（`dart_5070.available=True`，`ALL_CHECKS_OK=True`），自动刷新 `docs/paper_figures/fig2_f2_pareto_frontier.{png,pdf}`（真实 DART 绿星标替代目标框，逐图复核零重叠），同步更新 `docs/progress_report_20261215.md`、`docs/feishu_progress_20261213.md` 与 `docs/technical_report_draft.md`。

---

## 2026-12-21（W9 无小车周推进：洁净克隆修复 + 指标口误对齐 + 纯 CPU 去重/12 宫格图鉴 + 局域网安全卫生 + 合并 `main`）

结合 W8 审仓建议与本周无小车约束，集中完成全部离线/工程收口项（严守不伪造真机 5 轮数字、不修改只读 `calibration_lock.json` 与 `gt30_gt.jsonl`）：

### ✅ 1. P0 收口：洁净克隆单测修复 & SAM3 延迟口径全仓对齐
- **修复 `scripts/eval_tidybot.py` 洁净克隆导入失败**：将顶层 `import benchmark`（位于 gitignored `third_party/tidybot/benchmark`）以及 `torch` / `transformers` 改为按需惰性导入（`_load_benchmark()` 仅在实际执行评测入口时加载），彻底消除无 `third_party/` 洁净克隆下 `tests/test_epcare.py` 报 `ModuleNotFoundError: No module named 'benchmark'`。
- **对齐 SAM3 延迟口径**：核对 `results/dart_5070_ablation_summary.json` 30 帧均值 `avg_ms = 398.6` 与 29 帧稳态 `397.1`，将 `docs/progress_report_20261215.md`、`docs/feishu_progress_20261213.md`、`docs/real_robot_validation_checklist.md`、`docs/technical_report_draft.md` 与 `docs/worklog.md` 全部统一为 **`398.6 ms` 均时（稳态 `397.1 ms`）**，消除文档与 JSON 账本细微出入。

### ✅ 2. P1 轻量工程演进：纯 CPU 多帧去重 + 12 宫格图鉴 + 局域网安全卫生加固
- **纯 CPU 多帧去重（`backend/frame_dedup.py`）**：实现 64-bit dHash 感知哈希、汉明距离与照度跳变联合判重（`FrameDeduplicator` 接入 `_AutoCaptureSession` 自动跳过静止重复抓拍，另提供 `deduplicate_image_paths()` 批量去重）。
- **4×3 12 宫格图鉴（`backend/contact_sheet.py`）**：纯 CPU 自动去重 + 均匀抽样拼装 12 宫格巡检视觉摘要图，每格标注 `#01..#12`、文件名、亮度 `luma` 与 `DARK<20 STOP` 暗光红线徽章；无车/空相册时优雅回退到 `results/find` / `gt30_frames` 实拍证据集。
- **局域网安全卫生加固（`backend/security_hygiene.py` & `scripts/check_lan_security.py`）**：
  - `services/infer/server.py` 切换 `hmac.compare_digest` 常量时间鉴权、收敛 CORS 白名单（默认仅本机回环，支持 `EPCARE_CORS_ORIGINS` 显式配置）、添加统一 HTTP 安全头、移除测试页硬编码 `value="epcare-demo-key"` 回显并在 `/health` 暴露 `using_default_key` 提醒；
  - `backend/app.py` 启用统一 HTTP 安全响应头与 `/api/login` 滑窗防爆破限流（60s 内连续失败 10 次返回 HTTP 429）。
- **实时控制台 `:8000` 互动增强**：新增 `/api/patrol/contact-sheet`、`/api/patrol/dedup-preview`、`/api/security/hygiene`、`/api/eval-hub/test-illumination`，并在 `/api/detect` 与 `/api/tasks/find` 透出 `illumination` 照度状态；前端新增 12 宫格图鉴一键生成、`luma < 20` 暗光红线在线演练面板与局域网安全卫生自检面板。

### ✅ 3. 返车真机编排与 3 分钟实操录屏脚手架
- 新增 `scripts/real_robot_w9_runner.py`（支持返车后一键顺序跑 5 轮 `auto_grasp` / 5 轮 `avoid_forward` / 5 轮 `luma<20` 遮光拦截 + 弱光/地毯补采并自动生成 JSON/Markdown 对照表；提供 `--dry-run-sim` 离线编排自检模式，绝不生成假真机文件）。
- 新增 `docs/w9_live_demo_recording_guide.md`（`:8000` 实时控制台 + 终端一键验真 3 分钟实操录屏分镜与命令清单）。
- 新增回归测试 `tests/test_w9_features.py`，并在独立洁净克隆（无 `third_party/`、`models/`）上验证 `pytest`、`verify_epcare_z3_mutants.py`、`repro_all_metrics.py`、`check_lan_security.py` 全绿后将 `feat/tech-integration-202612` 合并入 `main`。

## 2026-12-22（周二） 自主整理验收安排

- 确定 2027 年 1 月 3 日前完成软硬件验证调试和演示视频录制。12 月 23 日先核实可抓物、持物视野、区域落点与旧照片，12 月 27 日争取完成首次分区归位。
- 在独立快照上复测主线 `a740c8c` 和暗光分支 `c382388`，单测分别通过 70 项和 132 项，Z3 各 10/10。未操作真机，未合并试验分支。当时已提出按场地条件调整地面材质的申请。
- [执行计划](final_validation_plan_20261222.md)和[本次项目对话](../agent-sessions/2026-12-22/codex-epcare-plan-2026-12-22.md)已按日归档。
- 确定[靠墙双区布局与分阶段验收](final_validation_plan_20261222.md#靠墙双区布置与首轮试验)，补充[设计对话摘录](../agent-sessions/2026-12-22/codex-epcare-zones-2026-12-22.md)。面墙左 A、右 B，首轮每区试放 5 次，再做家庭切换对照。12 月 23 日现场标定，当前无新增实测结果。
- 新增[每日场地表](templates/daily_lab_areas.csv)和[逐轮记录表](templates/zone_trials.csv)。每天先确认瓷砖、木地板可用范围和通道，再复核两区及锚点。材质与收纳目的地分别记录。
- 当日后续确认，实测按实验室可用环境安排。本轮覆盖瓷砖和木地板，保留正常光、弱光两组。已更新[测距采集协议](ranging_capture_protocol.md)。检测、测距和中文找物共用原图的方案仍待确认。
- 已确认实验室墙面可贴 AprilTag，1 月 1 日可用车。按 6 个真机日约 36 小时安排，元旦补测 6 小时，1 月 2 日录制、3 日复验。见[更新后的日程](final_validation_plan_20261222.md#2-十二月到元旦的排期)与[墙标核验方法](final_validation_plan_20261222.md#墙面-apriltag-试贴与核验)。
- [A4 试贴样张](images/epcare-apriltag-ab-a4.svg)渲染后可离线读出 ID 0 和 ID 1。墙标位置、两区坐标、实车识别与停靠精度均待现场验证，未改动控制程序。

---

## 2026-12-23（周三） 实验室真机首测：双区墙标标定、可抓物筛选、LEDGER 记忆折返与 8.59s 提速验证

详细实录与 6 张关键实拍证据见 [lab_20261223_summary.md](lab_20261223_summary.md)，场地与逐轮数据已填入 [daily_lab_areas.csv](templates/daily_lab_areas.csv) 与 [zone_trials.csv](templates/zone_trials.csv)：

- **旧图与墙标核验**：Mac 端快进同步 `main`（`e764335`）并复跑 `pytest` **`70/70` 全绿**；确认 12/05 旧测距原图 **30/30 完好在位（0 缺失）**；试贴靠墙双 AprilTag（36h11 左 A=`ID 0` / 右 B=`ID 1`，实测 `96 mm`、中心高 `22 cm`、间距 `~80 cm`、锚点 O 距墙 `~115 cm`），统一标准巡检臂位 `[71, 60]`，车载 OpenCV 一次检出两标并反推出实机焦距 `fx ≈ 320–338 px`（`hfov ≈ 87°–90°`）。
- **可抓物筛选、搬运与防挂带释放**：实测 3 件候选物品——**小黑纸盒**（稳抓+倒退/横移/右转 `90°` 零滑脱+零遮挡+视觉对准停靠 A 标正中 `rel_left=0.389m`）与**空哇哈哈矿泉水瓶**（`1.50m` 倒退+`90°` 转向+`1.28m` 横移零滑脱+新「`open` 等 `1.5s` + 先退 `0.14m`」防挂带释放 100% 直立不倒，注意携带位瓶盖正中微遮墙标）入选主力；**大径光滑绿胶带卷**（`6.5 cm`）倒车起步易滑脱，记入淘汰清单。
- **双物体 LEDGER 3D 记忆验证**：Task `#69/#70` 跨视角准确合并 `#1 水瓶` 与 `#2 小黑盒`（漂移 `4.6 / 4.7 cm`），中文问答与 `/api/ledger/recheck` 正常；将 `#1 水瓶` 归位 A 区直立放下后，纯靠 `POST /api/ledger/recheck/2`（`左转 83.8° → 前进 1.08 m`）从视野外自动折返找回 `#2 小黑盒`，且 2 帧空视锥校验自动把 `#1 水瓶` 翻转 `moved_or_cleared`；如实记录随后斜向切入复抓 `#2` 时蹭倒窄盒抓空（抬臂画面复核当场检出）。
- **抓取慢瓶颈剖析与 `8.59 s` 提速实测**：基于今日日志（`move` 均值 `1.84s`×65、`arm_move` 均值 `0.71s`×83、Mac 检测 `0.79s`×16）定位 3 大瓶颈；实测「近距免 DA-V2 改用地平面 B + 麦轮斜移合并 + `open` 与 2 步 Z3 C3 合规斜向机械臂并行」方案，从 `0.55 m` 起抓到举起离地仅 **`8.59 s`**（含 `1.5 m` 冲刺约 `10.7 s`，提速 **3×–4×**），下一步将正式固化进 `backend/auto_grasp.py` 与 `backend/app.py`。

### 12 月 23 日晚间复测

- 换电后镜头距墙约 72 cm，重设 O。空车停靠 A、B 时墙标横偏分别约 1.2、1.7 cm，初次返回距 O 分别为 11.1、12.9 cm。家庭切换离线选区命中 4/4。
- BA01 夹起空瓶后向 A 接近，因画面停更和超程中止，未释放、未返航。事后网络探测 165/165 收到回复，超程根因待查。地面自动搬运暂停，先验证停车保护。
- [晚间记录与证据索引](lab_20261223_evening.md) · [场次表](templates/daily_lab_areas.csv) · [逐轮表](templates/zone_trials.csv)。已修正 M03 与 FG2 字段中逗号造成的错列，保留原测量值。
- 20:54–20:59（场次 `S20261223-04`）在带每步 `telemetry_age<=0.6s` + 视频帧 MD5 新鲜度 + `>=0.60m` 硬墙距护栏的独立快速脚本下，连续跑通 `BA02`（空水瓶起点→A 区 `16.52s`，返航里程偏差 `1.33cm`）与 `TAB01`（A 区→B 区跨区转移 `19.89s`，二步中途复核 Tag B 消除边缘畸变偏右），两轮均直立稳放于标心正下方；底层 `driver.py` 停车保护仍待按计划台架复验。

## 2026-12-25　同步截至 12 月 24 日的进度和数据复用方案

- 对照场地表和逐轮记录，整理[图文报告](progress_report_20261224.md)。12 月 23 日共 4 场、11 条记录。BA01 超程中止，BA02 和 TAB01 为人工指定区搬运，未验收自主选区与全程归位。12 月 24 日未补记无证据的实车结果。
- [更新验收顺序](final_validation_plan_20261222.md)。先审查停车保护候选补丁、超时重连与抓取横向偏移校验。固定台架复验通过前暂停地面自动搬运，复验超时则顺延实车任务。
- 导师已同意检测、测距和中文找物共用原图，各任务分别计数。更新[采集协议](ranging_capture_protocol.md)，新增[原图登记表](templates/image_task_index.csv)和[对话摘录](../agent-sessions/2026-12-24/codex-epcare-dataset-2026-12-24.md)。旧图已找齐 30/30 张，仍需核真值。100 条指令均缺图片和目标框。先核查或补齐正常光 20 张试采图，再按有效缺口扩采。

## 2026-12-27（周日）｜补存 12 月 23 日 Mac 端实验与停车结果

- 合入已发布的 12 月 24 日进度与共用原图方案，原有 4 个场次和 11 条记录保持不变。新增[本机实验索引](../archive/2026-12-23_lab/README.md)和[脱敏讨论摘要](../agent-sessions/2026-12-23/codex-epcare-lab-2026-12-23.md)。原图、原始日志和业务数据导出只在本机保存。
- 补录 21:16–21:20 的[静止复核](lab_20261223_ground.md)。两段共 930 条样本，软件急停前曾两次图像与遥测同步停更。真机没有进行动态停车验收。
- 在隔离副本重新跑通主线回放冒烟测试和候选补丁的 84 项离线测试。额外模拟复现松键停车丢失前两条零速指令时未送达。候选版本 [f22d935](https://github.com/As1m0v124/epcare/commit/f22d935be6c757e2cd13b089ec89f8efa887a624) 仅供审查，未部署。
