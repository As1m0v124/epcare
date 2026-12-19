# EPCare Android（手机独立热点直连版）

基于原生 Kotlin + 同源移动端自适应 Web 控制台构建的 **EPCare 安卓端应用**（`com.epcare.robot`），完整复刻网页端 12 个功能视图与全部安全/控制能力，并支持**脱离 Mac mini，手机开热点直接配网并操控 DJI RoboMaster EP**，同时内置**双层热更新 + APK 自更新机制**方便后续持续迭代。

---

## 核心特性

1. **100% 网页功能对等 + 移动端触控适配**
   - 完整保留 `总览 / 驾驶舱 / 巡检任务 / 找东西 / 家庭收纳习惯 / 房间与地标 / 告警记录 / 数据中台 / 评测与安全 / 评测中心 / 设备与安全 / 审计日志` 全部 12 个视图与智能助手。
   - 适配手机竖屏：底部 5 键快捷导航 + 左滑全量抽屉 + `touch-action: none` 触控摇杆与机械臂连动 + 顶部常驻红底原生急停栏（`<50ms` 硬件急停）。
2. **手机独立热点直连 RoboMaster EP（无需 Mac）**
   - **DJI 官方 STA 配网二维码**：严格对齐 `robomaster-sdk` `STAConnInfo` + `simple_encrypt` + Base64 编码，并监听 **UDP `45678`** 完成自动握手并拿到小车 IP。
   - **多策略零配置发现**：自动监听 **UDP `40926`**（`robot ip ...`）+ 并行探测手机热点 `/24` 网段 **TCP `40923`** + 支持 AP 直连（`192.168.2.1`）与手动 IP。
   - **原生明文 SDK 驱动**：直连 **TCP `40923`** 控制（20Hz 按住遥控 + 10Hz 机械臂连动 + 爪子 1.5s 防堵转自动暂停 + 闭环平移/转向/自动返航）+ **UDP `40924`** 实时里程计/航向角推送。
   - **硬件 H.264 图传解码**：直连 **TCP `40921`** 原始 Annex-B H.264 视频流，使用 Android `MediaCodec` 硬件解码并实时转为内嵌 `/stream.mjpg`。
   - **本地 SQLite + C0–C5 安全门控 + LEDGER 3D 账本**：11 张表完整落盘手机本地，无网络也可独立遥控、巡检、返航、记账、演化规则。
   - **双模 & 可选 5070 视觉加速**：在「设备与安全」中可一键切换「手机独立直连」/「远程 Mac Hub (`:8000`)」，独立模式下选填 Windows RTX 5070 推理地址（`:8010`）即可启用开放词汇检测/深度图/自主夹取与避障。
3. **双层保留更新机制（方便后续快速调整）**
   - **Layer 1 · 前端界面/阈值热更新（免重装 APK）**：下载 `web_bundle_vX.Y.Z.zip` → SHA-256 校验 → 防 Zip Slip 安全解压 → 原子切换 + **一键回滚上一版本**。
   - **Layer 2 · 原生 APK 在线自更新**：检查 `update_manifest.json` `version_code` → 下载 APK → SHA-256 校验 → 通过 Android `FileProvider` 自动调起系统安装器。
   - 默认对接 GitHub（`As1m0v124/epcare` `feat/android-app`），同时可在 App 内随时改填局域网 HTTP 清单地址（如 `http://192.168.x.x:8090/update_manifest.json`）。

---

## 手机热点直连 EP 使用步骤

1. 在手机系统设置打开「个人热点」（**强烈建议使用 2.4GHz 频段**，RoboMaster EP 仅支持 2.4GHz / 部分 5GHz 信道）。
2. 打开 EPCare App（默认账号 `admin` / `admin123`，或 `caregiver1` / `care123`）。
3. 点击顶部「📡配网」→ 填入手机热点名称与密码 → 点「生成配网二维码」。
4. 将 RoboMaster EP 机身开关拨至 **组网模式（STA）**，开机后按配网按键，用小车摄像头扫描手机屏幕二维码（15–30 cm）。
5. 听到配网提示音后，App 自动收到 UDP `45678` 握手包并填充小车 IP，自动建立 TCP `40923` 控制与 TCP `40921` 硬件解码图传。
   - 若小车此前已配过该热点，直接点「🔍 扫描热点内小车」即可自动发现并一键直连。

---

## 后续迭代与热更新发布流程

### 方式 A：仅修改网页/移动端 UI、按钮、阈值（3 秒热更新，免重装 APK）

```bash
# 1. 修改 backend/static/* 或 android/web_overlay/* 后，一行打包新热更新包与清单
python scripts/build_android_web_bundle.py --version 1.0.1 --notes "优化驾驶舱手感与阈值"

# 2. 推送到 GitHub（或任意局域网静态目录 python -m http.server 8090）
git add android/app/src/main/assets/web android/dist/web_bundle_v1.0.1.zip android/update_manifest.json
git commit -m "chore(android): publish web hot-update v1.0.1"
git push origin feat/android-app
```

手机端打开「🔄更新」→「检查更新」→「⚡ 应用界面热更新」，3 秒自动重载生效。

### 方式 B：修改 Kotlin 原生驱动 / 权限 / 架构（编译新 APK）

```powershell
$env:JAVA_HOME = "C:\Users\asimov\AppData\Local\Programs\Microsoft\jdk-21.0.12.101-hotspot"
cd android
.\gradlew.bat testDebugUnitTest assembleDebug
# 产物位置：android\app\build\outputs\apk\debug\app-debug.apk
```
