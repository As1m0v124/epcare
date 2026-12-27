# EPCare · 12 月 23 日现场实验索引

2026 年 12 月 27 日按 Mac 留存材料补档。现场试验和本次归档分开计时。请先看[逐轮记录](../../docs/templates/zone_trials.csv)与[停车复核](../../docs/lab_20261223_ground.md)。本次未追加抓取或搬运试次。

| 要核对的内容 | 公开证据 | 计数说明 |
|---|---|---|
| 实验目录 | [109 个文件的相对位置、字节数和 SHA-256](index.csv) | 95 张实验室照片、5 张自动抓取照片、4 张找物照片和 5 份 JSON。8 张照片与已有公开证据完全一致。其余图片留在本机 |
| 标定与抓取 | [5 份实验摘要](lab/) · [换电后复核](summary/anchor_recheck.json) | 初始测量约 115 cm。换电后 O 点改为镜头距墙约 72 cm。快速抓取计时文件记录 11.55 秒，另一次 FG2 记录 8.59 秒，两者不能混用 |
| 空车停靠与持瓶中止 | [停靠汇总](summary/empty_docking.json) · [分段停靠](summary/docking_events.csv) · [BA01 事件](summary/BA01_events.csv) · [中止后复查](summary/BA01_preflight.csv) | DA01、DB01 为空车试验。BA01 在放下前中止。BA02、TAB01 的后续结果见[晚间记录](../../docs/lab_20261223_evening.md) |
| 静止与停车 | [早期静止与传感器测试](summary/still.json) · [后续 930 次采样](ground/series.csv) · [分段计算](ground/summary.json) · [离线丢包](ground/loss_simulation.csv) | 时间段和采样方法不同。现场以只读观测和一次静止急停为限，未验证运动中实际停轮 |
| 家庭选区 | [输入](f3/predefined.json) · [本地推理摘要](f3/fresh.json) · [历史预测复算](f3/rescore.csv) · [分组得分](f3/statistics.json) · [旧帧墙标检出](f3/frames.json) | 同一水瓶、布袋在两组家庭规则下共 4/4。历史预测 352 条逐行核对，不重复计作新推理或实车试次 |
| 运行数据 | [本机业务表与任务分类统计](summary/database_counts.json) | 为归档日数据库全期存量。任务状态不能单独证明实物已归位 |

## 复核方法

- [现场脚本存档](methods/)收录 47 份脱敏文本，按原实验分目录保存。实验代码中有控制、重连、急停和特定场地假设，文件仅供审阅。主机路径、设备地址和控制地址已经替换，未向项目注册任何启动项。
- [停车候选代码与模拟测试](https://github.com/As1m0v124/epcare/tree/f22d935be6c757e2cd13b089ec89f8efa887a624/scripts/stop_feedback_review)单独存放。主线的真车控制代码保持原样。
- [证据索引](index.csv)的校验值对应本机原件。公开摘要可能删除标识符或调整排版，校验时应按本地包中 `project/` 加 `local_file` 定位。末列空白代表没有对应的公开副本。文件引用和图片编号不等于真实标签或有效训练样本。
- 本地包 `EPCare-local-materials-20261227.zip` 保留原图、过程日志、离线报告、原始脚本和 10 张业务表的只读导出。包内清单 `SHA256SUMS` 可用于校验。账号表、认证密钥、联网二维码、环境、下载缓存及第三方权重和基准数据集未打包。
