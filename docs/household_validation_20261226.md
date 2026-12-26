# 双区收纳实验｜2026 年 12 月 26 日晚

空水瓶在家庭甲选 A、家庭乙选 B，收纳包的去向相反。没有提供纸盒示例时，两户均暂停并请人确认。**本机 Qwen4-35B 实际生成了家庭规律和选区依据。画面、抓取、搬运、位置更新和返航使用软件回放。** 本轮没有连接 EP，没有写入实验室账本。

![网页中，同一空水瓶匹配到矿泉水瓶。家庭甲选左 A，家庭乙选右 B](lab_20261226_qwen/f3ui-bottle.png)

[空水瓶逐步记录](lab_20261226_qwen/f3ui-bottle.json) · [收纳包截图](lab_20261226_qwen/f3ui-pouch.png)及[记录](lab_20261226_qwen/f3ui-pouch.json) · [纸盒暂停截图](lab_20261226_qwen/f3ui-box.png)及[记录](lab_20261226_qwen/f3ui-box.json)

## 如何判断一次选区是否正确

两户各有四条示例。家庭甲把矿泉水瓶、饮料瓶放 A，把眼镜袋、收纳袋放 B。家庭乙交换两个区。两套示例均未直接写入空水瓶、收纳包和小黑纸盒。旧页面的“对比甲乙预设”仍用于检查精确映射，纸盒的预设去向只在该模式下生效。

1. 本地模型为每户生成一句规则。选区时先查已登记的精确映射，命中单列。
2. 遇到新名称时，模型先看四个示例名称和待收名称，选出同类示例。这一步看不到家庭身份、示例区域或预期答案。
3. 模型再只看该户归纳出的规则和匹配到的示例名称，回答应放在哪个区。程序与家属登记的示例核对，二者一致且区域可用才允许回放。示例缺失、回复不合法、结果冲突、选区过程中规则或区域版本变化均需复核。
4. 用实验前定义的瓶类与袋类目标逐项打分。两户都正确才算该物品的换区对照通过。错误和拒答都进入分母。无规则测试单独统计，只有模型明确回答 `?` 且系统未选区才算正确拒答。

## 三批测试结果

| 数据和逐条对话 | 同类名称选区 | 同物换区 | 无规则时拒答 | 正确选区并完成模拟归位 |
|---|---:|---:|---:|---:|
| [第一组](lab_20261226_qwen/v5_initial.json)含空水瓶、收纳包 | 24/24 | 12/12 | 8/8 | 24/24 |
| [第二组](lab_20261226_qwen/v5_fresh.json)含旅行收纳包、牛奶瓶 | 16/16 | 8/8 | 8/8 | 16/16 |
| [第三组](lab_20261226_qwen/v5_check.json)含 water bottle、pouch | 16/16 | 8/8 | 8/8 | 16/16 |
| 合计 | **56/56** | **28/28** | **24/24** | **56/56** |

28 个同类名称与 12 个未覆盖名称均为实验设计的文本标签。每个名称在甲乙各测一次。同一批的两个方法使用相同标签。三批都用于开发复测，不能当作独立盲测。示例匹配后直接查询区域的对照组也取得 56/56 和 24/24，目前没有证据说明增加归纳复核提高了准确率。其价值在于能指出匹配依据、发现示例与模型解释之间的冲突。仍需采集新物品、新家庭和真实视觉误识别条件下的数据。

## 调试中出现了什么问题

下表只用第一组对照，统一使用同一台 RTX 5070、同一份量化权重和 2048 上下文配置。分母为 24 次已覆盖类别的问答与 8 次规则未覆盖的问答。不同版本单列，未合并成更多样本。

| 版本及原始记录 | 同类选对 | 无规则拒答 | 观察 |
|---|---:|---:|---|
| [v1](lab_20261226_qwen/history/v1_initial.json) 直接回答 A/B | 22/24 | 8/8 | 家庭甲对收纳包、眼镜包答问号 |
| [v2](lab_20261226_qwen/history/v2_initial.json) 加长说明 | 16/24 | 8/8 | 有放错区的情况，回放走完也不能记选区成功 |
| [v3](lab_20261226_qwen/history/v3_initial.json) 同时给规律和物品名 | 17/24 | 8/8 | 模型有时复述待收物品，程序拒绝未登记的示例 |
| [v4](lab_20261226_qwen/history/v4_initial.json) 分两次询问，JSON 复核 | 20/24 | 8/8 | 家庭乙的矿泉水瓶被复核为 A，程序按冲突中止 |
| [v5](lab_20261226_qwen/v5_initial.json) 分两次询问，用中文短句复核 | 24/24 | 8/8 | 用两户 8 条已知示例核对提问格式，再重跑各组 |

另存[早期 DFlash 试验](lab_20261226_qwen/history/first_run_dflash.json)。早期配置下仅给示例、直接回答 A/B 时，未覆盖名称只有 2/8 次拒答，换配置后为 3/8。不同推理配置和不同调用次序可能影响输出。一次服务重启中断和一次输出截断导致的未完成开发试跑没有计分。其余完整开发结果见[历次对照](lab_20261226_qwen/history/)。

## 检测器输出能否接入

读取[5070 归档](../results/det_gdino_joint_5070_gt30.jsonl)和[巡检归档](../results/det_gdino_30.jsonl)的原始 `label`。每份文件内按标签去重，跨文件共 6 个名称。两份中重复的标签不增加类别数。这里只重放名称，没有重新运行视觉模型，不评判框是否正确。

| 原始标签 | 家庭甲 | 家庭乙 | 证据 |
|---|---|---|---|
| water bottle | A | B | [5070 对话](lab_20261226_qwen/labels_5070.json) |
| storage bag | B | A | 两份归档均符合 |
| cardboard box、cable、chair、slippers | 人工复核 | 人工复核 | [巡检对话](lab_20261226_qwen/labels_patrol.json) |

拒绝选区不等于已完成不可抓物拍照告警。纸盒如要参与真机搬运，先由实验负责人明确两户的纸盒去向。不要把纸盒自动归到袋类。

## 如何复跑

在项目 Python 环境中，先启动本机 Betelgeuse。使用已有的 Qwen4-35B-A3B UD-IQ4_XS 两个权重分片。服务只监听回环地址，下面使用实验端口 18888。采样温度为 0，关闭思考输出。完整命令需在仓库根目录执行。

```powershell
.\scripts\start_betelgeuse_qwen4.ps1 -Port 18888 -CtxSize 2048 -MoeCacheMiB 1024 -NoDraft
```

另开终端，以下命令将结果写进本地输出目录。已存在的结果受保护，再次运行请换输出名。

```powershell
python -m scripts.eval_tidy_zones --port 18888 --strategy verified --dataset initial --out outputs/f3-initial.json
python -m scripts.eval_tidy_zones --port 18888 --strategy verified --dataset fresh --out outputs/f3-fresh.json
python -m scripts.eval_tidy_zones --port 18888 --strategy verified --dataset check --out outputs/f3-check.json
python -m scripts.check_tidy_labels --port 18888 --out outputs/labels-5070.json
python -m scripts.check_tidy_labels --port 18888 --archive results/det_gdino_30.jsonl --out outputs/labels-patrol.json
python -m scripts.serve_tidy_demo --qwen-port 18888
```

前四个实验版本的 `--strategy` 分别是 `original`、`expanded`、`reference`、`verified_json`。最后一条命令在临时库中生成两户规则。打开本机 `http://127.0.0.1:18826/#tidy`，进入“家庭收纳习惯”，保留本地 Qwen 选项，点“对比甲乙生效规则”。不带端口启动时仍可用原来的预设对照。演示结束前导出 JSON。

## 下一次真机试验

保留实验室已通过停车保护的版本。对齐标签和物品后，从统一基准点 O 开始，保持物品、场地和程序一致，只换家庭。先录下空水瓶从甲到 A、乙到 B 的两次完整尝试。把实际识别名称、规则版本、匹配示例、模型判断、墙标、落点、账本、返航偏差、干预和视频时间码填入[逐轮记录表](templates/zone_trials.csv)。本页所有回放均不计入真机成功率。
