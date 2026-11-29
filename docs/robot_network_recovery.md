# 机器人连不上时的恢复步骤（换过 Wi-Fi 密码后最常见）

现象：Mac 能上网，但扫描不到机器人；`ping 10.197.63.238` 不通；`scan_robot_ip_list` 返回空。

原因（最常见）：机器人是「路由器模式(STA)」，保存的还是旧 Wi-Fi 名称/密码；路由器密码一改，它连不上，
于是既不在局域网里，也不会出现在扫描结果中。

## 方案 0：扫码重新组网（换过 Wi-Fi 密码时最快）

```bash
cd ~/ep-project
ep38/bin/python scripts/ep_sta_qr_connect.py
```

1. 弹窗填 Wi-Fi 名称（默认 `ciallo`）和密码（隐藏输入）；
2. 脚本生成二维码并用预览铺满屏幕；
3. 机器人拨【路由器模式】→ 开机 → 按中控【连接按键】→ 相机对准二维码（20–30cm，屏幕亮度调高，2.4GHz 更稳）；
4. 入网后脚本打印机器人 IP，例如 `10.224.172.238`；接着：

```bash
bash scripts/connect_ep_auto.sh 10.224.172.238
```

实测（2026-11-16）：19 秒入网，IP `10.224.172.238`，`connected:true`、电量 49%、画面正常。

## 方案 A：直连模式（最稳，不需要路由器）

1. 机器人开机；
2. 用 RoboMaster App（手机）连机器人 → 设置 → 网络 → 切到「直连模式 / AP」；
   （或机器人机身上的模式开关，视固件而定）
3. Mac 的 Wi-Fi 连 `RMEP-XXXXXX`（默认密码 `12345678`）；
4. 终端：
```bash
cd ~/ep-project && bash scripts/connect_ep_auto.sh 192.168.2.1
```

## 方案 B：重新配网（继续用路由器）

1. 手机 App 先按方案 A 连上机器人（直连模式）；
2. App → 设置 → 网络 → 选家里的 Wi-Fi，填**新密码**，保存；
3. 机器人切回路由器模式，等 20–40 秒；
4. Mac 连同一个 Wi-Fi（注意别连「访客网络」，多数访客网络开了客户端隔离），然后：
```bash
cd ~/ep-project && bash scripts/connect_ep_auto.sh
```

## 方案 C：已知 IP

```bash
bash scripts/connect_ep_auto.sh 10.x.x.x
```

## 排查清单

- 电池电量 <25% 时服务会拒绝动作；先充电；
- 路由器「AP 隔离/客户端隔离」会让同网设备互不可见，需要关闭；
- 机器人刚开机要等 20–40 秒网络就绪；
- 连上后 `/state` 应是 `connected:true, mode:real`，网页右上显示「已连接(real)」。
