#!/bin/bash
# 自动找机器人并连接（支持 AP 直连 / 路由组网），然后打开网页。
# 用法: bash scripts/connect_ep_auto.sh [IP]
set -u
cd "$(dirname "$0")/.."
PORT_CTRL=8001

say(){ printf "\n==> %s\n" "$*"; }

# 0) 端口占用清理
for p in $PORT_CTRL 8000; do
  pids=$(lsof -ti tcp:$p 2>/dev/null || true)
  [ -n "$pids" ] && { echo "停止端口 $p 旧实例: $pids"; kill $pids 2>/dev/null || true; }
done
sleep 1

# 1) 找 IP
IP="${1:-}"
if [ -z "$IP" ]; then
  if ping -c 1 -W 1000 192.168.2.1 >/dev/null 2>&1; then
    IP=192.168.2.1; say "AP 直连模式：192.168.2.1"
  else
    say "扫描局域网中的机器人（最多 20 秒）..."
    IP=$(ep38/bin/python - <<'PY' 2>/dev/null
from robomaster.conn import scan_robot_ip_list
try:
    ips = scan_robot_ip_list(timeout=6)
    print(ips[0] if ips else "")
except Exception:
    print("")
PY
)
    # SDK 扫描会顺带打印 "find robot sn:..., ip:x.x.x.x"，只取最后一个 IP
    IP=$(printf '%s\n' "$IP" | grep -Eo '([0-9]{1,3}\.){3}[0-9]{1,3}' | tail -1)
    if [ -z "$IP" ]; then
      for cand in 10.197.63.238 192.168.2.1; do
        if ping -c 1 -W 500 "$cand" >/dev/null 2>&1; then IP=$cand; break; fi
      done
    fi
  fi
fi

if [ -z "$IP" ]; then
  cat <<'MSG'
❌ 没找到机器人。按顺序检查：
 1. 机器人电源已开（电池按一下看灯，电量 >25%）；
 2. 机器人处于「直连模式(AP)」时：Mac 要连它的 Wi-Fi（SSID 形如 RMEP-XXXXXX，默认密码 12345678），
    连上后机器人地址是 192.168.2.1；
 3. 机器人处于「路由器模式」时：改过 Wi-Fi 密码后它连不上新密码，需要用 RoboMaster App
    重新配网（App 连机器人 → 设置 → 网络 → 填新 Wi-Fi 名称/密码）；配好后重跑本脚本；
 4. 路由器若开了「AP 隔离/客户端隔离」，同一 Wi-Fi 下也互相看不到，需要关掉。
MSG
  exit 1
fi
say "目标机器人: $IP"

# 2) 启动控制服务（EP_IP 必须传给服务进程）
EP_IP="$IP" nohup ep38/bin/python -m uvicorn services.control.server:app \
  --host 127.0.0.1 --port $PORT_CTRL > logs/control.log 2>&1 &
echo $! > logs/control.pid
sleep 4

# 3) 连接 + 校验
say "连接中..."
curl -s -m 45 -X POST http://127.0.0.1:$PORT_CTRL/connect \
  -H 'Content-Type: application/json' -d '{"mode":"real"}' || true
echo
sleep 2
STATE=$(curl -s -m 5 http://127.0.0.1:$PORT_CTRL/state || echo '{}')
echo "state: $STATE"

# 4) 后端（网页）也拉起来
if ! curl -s -m 3 http://127.0.0.1:8000/ >/dev/null 2>&1; then
  say "启动后端 :8000"
  nohup ai312/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 \
    > logs/backend.log 2>&1 &
  echo $! > logs/backend.pid
  sleep 5
fi
curl -s -m 5 -c /tmp/epcare.cookie -X POST http://127.0.0.1:8000/api/login \
  -H 'Content-Type: application/json' -d '{"username":"admin","password":"admin123"}' >/dev/null || true
open http://127.0.0.1:8000 2>/dev/null || true

if echo "$STATE" | grep -q '"connected":true'; then
  say "✅ 已连接。网页 http://127.0.0.1:8000（admin/admin123）"
else
  say "⚠️ 服务已起但未连上，看 logs/control.log；确认 IP 后可直接: bash scripts/connect_ep_auto.sh <IP>"
  exit 2
fi
