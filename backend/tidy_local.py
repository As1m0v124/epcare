"""Explicitly opted-in, loopback-only Qwen for the A/B experiment."""
import json
from http.client import HTTPConnection, HTTPException

MODEL = "qwen4-35b-a3b"


class IncompleteReply(ValueError):
    """An actual generation exhausted its output budget, not a transport failure."""


def summary_prompt(pairs):
    return ("根据以下家庭示例，用一句中文归纳哪些类别的物品各放在哪个区。"
            "不要为其他物品编造规则。只输出一句话。\n"
            + json.dumps(dict(pairs), ensure_ascii=False))


def complete(port, prompt, *, summary=False, timeout=45):
    # No proxy, redirect, API credentials or user-supplied server address.
    port = int(port)
    if not 1 <= port <= 65535:
        raise ValueError("本地模型端口无效")
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 96 if summary else 12,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps(body).encode(),
                     {"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError(f"本地模型响应异常 HTTP {resp.status}")
        data = json.loads(resp.read(65536))
        choice, = data["choices"]
        content = choice["message"]["content"]
        if data["model"] == MODEL and choice.get("finish_reason") == "length":
            raise IncompleteReply("本地模型回复超长")
        if (data["model"] != MODEL or choice.get("finish_reason") != "stop"
                or not isinstance(content, str) or not content.strip()):
            raise ValueError("本地模型不匹配或回复不完整")
        return content.strip(), data["model"]
    except (HTTPException, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("本地模型回复格式错误") from exc
    finally:
        conn.close()
