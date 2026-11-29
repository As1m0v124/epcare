#!/usr/bin/env python3
"""用机器人摄像头扫码，把 EP 加入当前 Wi-Fi（换过 Wi-Fi 密码后用这个重新组网）。

流程：
  1. 弹窗输入 Wi-Fi 名称/密码（也可用 --ssid/--password 传入）；
  2. 生成二维码并放大显示在屏幕上；
  3. 机器人拨到【路由器模式】开机，按一下中控【连接按键】，相机对准屏幕二维码（20–30cm）；
  4. 脚本等待机器人入网（最长 6 分钟），成功后打印机器人 IP。

用法（ep38 环境）:
  ep38/bin/python scripts/ep_sta_qr_connect.py
  ep38/bin/python scripts/ep_sta_qr_connect.py --ssid "ciallo" --password "xxxx"
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = os.path.join(HERE, "ep_sta_qrcode.png")


def ask(prompt, default="", hidden=False):
    esc = lambda x: str(x).replace("\\", "\\\\").replace('"', '\\"')
    extra = " with hidden answer" if hidden else ""
    script = (f'display dialog "{esc(prompt)}" default answer "{esc(default)}" '
              f'buttons {{"取消","确定"}} default button "确定" with title "EP 组网"{extra}')
    out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True).stdout
    if "gave up" in out or "button returned:取消" in out:
        return None
    import re
    m = re.search(r"text returned:(.*?)(?:, gave up:true)?$", out, re.S)
    return m.group(1) if m else ""


def show_big(png):
    subprocess.run(["open", "-a", "Preview", png], check=False)
    time.sleep(1.5)
    # 按屏幕大小铺满（二维码要够大，机器人 20–30cm 才扫得上）
    subprocess.run(["osascript", "-e",
                    'tell application "Finder" to set b to bounds of window of desktop'], check=False)
    subprocess.run(["osascript", "-e",
                    'tell application "Finder" to get bounds of window of desktop'], check=False)
    subprocess.run(["osascript", "-e", """
tell application "Preview"
  activate
  set bounds of front window to {0, 0, 1440, 900}
end tell"""], check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ssid", default="")
    ap.add_argument("--password", default="")
    ap.add_argument("--timeout", type=float, default=360)
    args = ap.parse_args()

    ssid, pwd = args.ssid, args.password
    if not ssid:
        ssid = ask("Wi-Fi 名称（2.4GHz 更稳；手机热点记得开最大兼容性）", "ciallo")
        if ssid is None:
            sys.exit("已取消")
    if not pwd:
        pwd = ask(f"Wi-Fi「{ssid}」的密码", "", hidden=True)
        if pwd is None:
            sys.exit("已取消")
    ssid, pwd = ssid.strip(), pwd.strip()
    if not ssid or not pwd:
        sys.exit("SSID/密码不能为空")

    from robomaster.conn import ConnectionHelper, scan_robot_ip_list
    from MyQR import myqr

    helper = ConnectionHelper()
    payload = helper.build_qrcode_string(ssid=ssid, password=pwd)
    myqr.run(words=payload, level="H", save_name=PNG)
    show_big(PNG)
    print(f"二维码已显示（{PNG}）。SSID={ssid}")
    print("现在：机器人拨到【路由器模式】→ 开机 → 按一下中控【连接按键】→ 相机对准屏幕二维码。")
    print(f"等待入网（最长 {int(args.timeout)} 秒）...", flush=True)

    t0 = time.time()
    ok = False
    try:
        ok = helper.wait_for_connection()
    except Exception as e:
        print("等待过程出错:", type(e).__name__, e)
    dt = time.time() - t0
    if not ok:
        print(f"❌ {int(dt)} 秒后仍未入网。检查：2.4GHz/最大兼容性、SSID/密码、是否先按连接键再扫码。")
        sys.exit(2)

    print(f"✅ 机器人已入网（{int(dt)} 秒）")
    ips = []
    for _ in range(3):
        ips = scan_robot_ip_list(timeout=6) or []
        if ips:
            break
    if ips:
        print("机器人 IP:", ", ".join(ips))
        open(os.path.join(HERE, "logs", "last_robot_ip.txt"), "w").write(ips[0] + "\n")
        print(f"下一步: bash scripts/connect_ep_auto.sh {ips[0]}")
    else:
        print("已入网但扫描不到 IP（可能路由器开了客户端隔离）。")
        print("请在路由器后台看 EP 的 IP，或先用直连模式；然后: bash scripts/connect_ep_auto.sh <IP>")


if __name__ == "__main__":
    main()
