# LESSONS.md · 错题本

> 规则（毕设要求）：每晚复盘记录，标注出现次数 **Seen N×**；
> 同一条教训在 **3 个不同的日子**出现，升级为硬规则（写进流程，不再靠记性）。

---

## L1 · 数据集的存储方向必须肉眼验证
**Seen 1×（10-25）**
NYU `nyu_depth_v2_labeled.mat` 的图像与深度都是转置存储（等价旋转+镜像）。
没还原时模型一直在看「侧翻」的图，AbsRel 0.06 → 0.10+，差了两倍。
**做法**：换任何数据集，先画一张「原图 + 真值 + 预测」三联图确认方向和内容合理，
再开始跑全量评测。

## L2 · 不要用 `命令 | tail` 偷懒，退出码会被吞
**Seen 2×（10-25 下载、10-25 提交）**
`curl/pip/git ... | tail -2` 的退出码是 `tail` 的，长任务失败看起来像成功。
**做法**：长任务必须校验**产物本身**（文件大小 / 结果 json / `exit=$?` 单独打印），
绝不能只看管道最后一行。

## L3 · 模型权重文件"大小对"不等于"内容对"
**Seen 1×（10-25）**
hf-mirror 下载的 Grounding DINO 权重字节数与官方一致，但 SHA256 不符 → 检测全 0。
**做法**：权重下载后对比官方 SHA256；加载后用**已知图片+已知类别**做冒烟检测
（person 应能检出），有输出才算模型正常。

## L4 · 读第三方库源码比猜 API 快
**Seen 2×（10-25 SDK 视频流、10-25 机械臂订阅）**
- 视频流：以为 macOS 无解，读源码发现是 TCP 40921 裸 H.264，PyAV 直接解；
- 机械臂位置：订阅回调收到的是**单个元组**，拆成两个参数会静默失败（位置全 None）。
**做法**：SDK/库行为异常时，先打开对应源文件看实现（site-packages 里就有），
比查文档/试错快得多。

## L5 · 仓库里绝不提交大文件（模型/数据/缓存）
**Seen 1×（10-25）**
未加 `.gitignore` 就 `git add -A`，把 7.8GB 权重塞进提交，导致推送永远卡死。
**做法**：新仓库第一件事写 `.gitignore`（venv、模型、数据、缓存、日志、大图）；
push 前 `git rev-list origin/main..HEAD --objects | cat-file --batch-check` 估算体积。

## L6 · 平台/协议假设要先测再写结论
**Seen 1×（10-25）**
先写「RTMP 是备选方案」，实测发现 EP 的 1935 端口直接拒绝——假设浪费了一个小时。
**做法**：任何"应该能用"的通道，先用一个 5 分钟探测（端口/头部字节/最小示例）验证，
再写进方案和文档。

## L7 · transformers 大版本 API 会改名
**Seen 1×（10-25）**
`post_process_grounded_object_detection(box_threshold=...)` 在 5.x 改为 `threshold=`；
`labels` 将变为整数 id（应使用 `text_labels`）。
**做法**：升级/换库先用 `inspect.signature` 看参数名；报错信息里没提示就查模块签名。

## L8 · 交互延迟来自架构选择，不是网络
**Seen 1×（10-31）**
网页"卡"的根因是 HTTP 轮询抓图（1 帧/秒）和同步等待动作完成（数秒），不是 Wi-Fi。
**做法**：实时画面用 MJPEG/WebSocket 推流；控制指令默认非阻塞，完成状态靠状态轮询/事件回传。
**检查**：任何"卡顿"先量两端延迟（抓图周期 vs 指令响应），再决定改架构还是改网络。

## L9 · 换主机先固定「环境三件套」，再谈结果
**Seen 1×（11-16）**
同一份代码换到 Windows/5070 后，设备选择（MPS→CUDA）、模型路径、启动脚本、中文编码全都会变；
不先固定 Python/torch/transformers 版本，跑出来的数字不可比。
**做法**：新主机先 `scripts/check_env.py` + 版本快照；依赖用 `requirements-*.txt` 冻结；
每次换机把设备/版本/路径写进 `docs/reproducibility.md`。

## L10 · 冒烟评测必须带 tag，别覆盖正式结果
**Seen 1×（11-16）**
`eval_gdino_coco500.py --limit 20` 仍写 `results/coco_f2.json`，把正式 500 张 AP 43.4 覆盖成 20 张 AP 45.6。
**做法**：小规模跑一律 `--tag _smoke`；`eval_da2k.py`/`eval_refcoco.py` 没有 tag，跑前备份；
提交前 `git status` 检查 `results/` 是否被意外修改。

## L11 · 第三方模型的 `generate` 不一定返回 token ids
**Seen 1×（11-16）**
LocateAnything 的自定义 `generate` 直接返回解码后的字符串；按常规 `tok.batch_decode(out)` 会报
`TypeError: argument 'ids': Can't extract str to Vec`。
**做法**：接第三方模型先看 modeling 文件的 `generate` 返回类型；解析层同时兼容 str/tensor/list。

## L12 · 大文件下载失败，用「分段并发 + 总大小校验」而不是反复重试
**Seen 1×（11-16）**
LocateAnything 4.96GB 分片在 CAS/Xet 处反复中断，单连接只有 ~200–700KB/s。
**做法**：先 `stat` 已下载大小，按剩余字节切 8–16 段并发 Range 下载，逐段校验长度后拼接，
最后核对文件总大小；失败只重下缺段，不从头再来。
