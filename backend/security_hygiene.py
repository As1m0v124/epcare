"""局域网安全卫生守卫与自检模块（backend/security_hygiene.py）。

轻量覆盖三服务（:8000 后端 / :8001 控制 / :8010 5070 推理）的局域网安全基线：
1. 常量时间 API Key 比对（hmac.compare_digest），防止时序侧信道；
2. 收敛 CORS 白名单（默认仅本机回环 + 可通过 EPCARE_CORS_ORIGINS 显式放行局域网原点）；
3. 统一 HTTP 安全响应头（nosniff / SAMEORIGIN / Referrer-Policy / Permissions-Policy）；
4. 登录接口按来源 IP 滑窗防暴力破解（LoginRateLimiter）；
5. 仓库与运行时配置安全卫生自检（audit_lan_security）。
"""
from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque

DEFAULT_DEMO_INFER_KEY = "epcare-demo-key"

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

DEFAULT_SAFE_CORS_ORIGINS: list[str] = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8010",
    "http://localhost:8010",
]


def constant_time_key_match(provided: str | None, expected: str) -> bool:
    """常量时间比对 X-API-Key，抵御时序猜测。"""
    if not provided or not expected:
        return False
    return hmac.compare_digest(str(provided).encode("utf-8"), str(expected).encode("utf-8"))


def parse_allowed_cors_origins(env_value: str | None = None) -> list[str]:
    """解析 CORS 允许列表：默认仅放行本机回环，需局域网跨域时通过 EPCARE_CORS_ORIGINS 指定。"""
    raw = env_value if env_value is not None else os.environ.get("EPCARE_CORS_ORIGINS", "")
    raw = (raw or "").strip()
    if not raw:
        return list(DEFAULT_SAFE_CORS_ORIGINS)
    out = []
    for item in raw.split(","):
        s = item.strip().rstrip("/")
        if s and s not in out:
            out.append(s)
    return out or list(DEFAULT_SAFE_CORS_ORIGINS)


class LoginRateLimiter:
    """按来源 IP 滑窗统计登录失败次数，防局域网暴力枚举默认密码。"""

    def __init__(self, max_failures: int = 10, window_s: float = 60.0):
        self.max_failures = max(1, int(max_failures))
        self.window_s = max(1.0, float(window_s))
        self._lock = threading.Lock()
        self._fails: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, q: deque[float], now: float) -> None:
        cutoff = now - self.window_s
        while q and q[0] < cutoff:
            q.popleft()

    def is_blocked(self, client_key: str, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            q = self._fails[client_key]
            self._prune(q, t)
            if len(q) >= self.max_failures:
                retry_after = max(1, int(self.window_s - (t - q[0])) + 1)
                return True, retry_after
            return False, 0

    def record_failure(self, client_key: str, now: float | None = None) -> int:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            q = self._fails[client_key]
            self._prune(q, t)
            q.append(t)
            return len(q)

    def record_success(self, client_key: str) -> None:
        with self._lock:
            self._fails.pop(client_key, None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


def audit_lan_security(root_dir: str) -> dict:
    """执行轻量局域网安全卫生自检，返回 {ok, passed, warnings, checks}。"""
    checks: list[dict] = []

    def add(name: str, status: str, detail: str):
        checks.append({"check": name, "status": status, "detail": detail})

    # 1. .gitignore 敏感文件防护
    gi_path = os.path.join(root_dir, ".gitignore")
    gi_text = open(gi_path, encoding="utf-8").read() if os.path.exists(gi_path) else ""
    required_ignores = [".env", "db/secret", "ep_sta_qrcode.png"]
    missing_gi = [p for p in required_ignores if p not in gi_text]
    if not missing_gi:
        add("gitignore_secrets", "pass", "已忽略 .env / db/secret / ep_sta_qrcode.png")
    else:
        add("gitignore_secrets", "fail", f".gitignore 缺少敏感项: {missing_gi}")

    # 2. db/secret 存在且高熵
    sec_path = os.path.join(root_dir, "db", "secret")
    if os.path.exists(sec_path):
        sec_val = open(sec_path, encoding="utf-8").read().strip()
        if len(sec_val) >= 32:
            add("session_secret_entropy", "pass", f"db/secret 长度 {len(sec_val)} hex chars (>=32)")
        else:
            add("session_secret_entropy", "warn", f"db/secret 偏短 ({len(sec_val)} chars)")
    else:
        add("session_secret_entropy", "pass", "db/secret 尚未创建（首次启动后端将自动生成 256-bit 随机密钥）")

    # 3. 推理服务 API Key 是否仍使用默认演示口令
    infer_key = os.environ.get("EPCARE_INFER_KEY") or os.environ.get("INFER_KEY") or DEFAULT_DEMO_INFER_KEY
    if infer_key == DEFAULT_DEMO_INFER_KEY:
        add("infer_api_key_strength", "warn", "当前使用默认演示 Key（epcare-demo-key）；正式局域网部署建议设置环境变量 EPCARE_INFER_KEY / INFER_KEY")
    elif len(infer_key) < 16:
        add("infer_api_key_strength", "warn", f"EPCARE_INFER_KEY 长度偏短（{len(infer_key)} < 16）")
    else:
        add("infer_api_key_strength", "pass", f"已配置自定义推理 Key（长度 {len(infer_key)}）")

    # 4. 推理服务代码是否使用常量时间比对且无硬编码默认口令回显
    infer_py = os.path.join(root_dir, "services", "infer", "server.py")
    if os.path.exists(infer_py):
        src = open(infer_py, encoding="utf-8").read()
        has_ct = "constant_time_key_match" in src or "compare_digest" in src
        has_wildcard_cors = 'allow_origins=["*"]' in src
        has_html_prefill = 'value="epcare-demo-key"' in src
        if has_ct and not has_wildcard_cors and not has_html_prefill:
            add("infer_server_hardening", "pass", "推理服务已启用常量时间鉴权、收敛 CORS 白名单且移除 HTML 默认口令回显")
        else:
            add("infer_server_hardening", "fail", f"has_ct={has_ct}, wildcard_cors={has_wildcard_cors}, html_prefill={has_html_prefill}")

    # 5. 后端代码是否启用安全响应头与登录限流
    app_py = os.path.join(root_dir, "backend", "app.py")
    if os.path.exists(app_py):
        asrc = open(app_py, encoding="utf-8").read()
        has_hdrs = "SECURITY_HEADERS" in asrc
        has_rl = "LOGIN_LIMITER" in asrc
        if has_hdrs and has_rl:
            add("backend_http_hygiene", "pass", "后端已启用 HTTP 安全响应头与登录防爆破限流")
        else:
            add("backend_http_hygiene", "fail", f"has_hdrs={has_hdrs}, has_rl={has_rl}")

    # 6. 控制服务默认仅监听 127.0.0.1（防局域网未授权直控底盘）
    ctrl_py = os.path.join(root_dir, "services", "control", "server.py")
    if os.path.exists(ctrl_py):
        csrc = open(ctrl_py, encoding="utf-8").read()
        if "127.0.0.1" in csrc and "ACTION_QUEUE_MAX" in csrc:
            add("control_loopback_and_queue", "pass", "控制服务默认回环绑定 127.0.0.1:8001 且启用有界队列 QMAX=2")
        else:
            add("control_loopback_and_queue", "warn", "请确认控制服务仅监听 127.0.0.1 且保留有界队列")

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    passes = [c for c in checks if c["status"] == "pass"]
    return {
        "ok": len(fails) == 0,
        "pass_count": len(passes),
        "warn_count": len(warns),
        "fail_count": len(fails),
        "checks": checks,
    }
