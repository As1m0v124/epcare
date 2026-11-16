"""统一 JSONL 运行日志：线程安全、按大小轮转、只依赖标准库。

用法：
    from logutil import JsonlLogger
    log = JsonlLogger("logs/backend_requests.jsonl", max_bytes=10 * 1024 * 1024, backups=5)
    log.write({"ts": "...", "event": "..."})

说明：
- 每行一个 JSON，便于 grep / jq / pandas 分析；
- 单文件超过 max_bytes 时轮转为 .1/.2/...，最多保留 backups 份；
- 写入失败不抛异常，避免因为日志问题影响主流程。
"""
import json
import os
import threading


class JsonlLogger:
    def __init__(self, path, max_bytes=10 * 1024 * 1024, backups=5):
        self.path = path
        self.max_bytes = max_bytes
        self.backups = backups
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    def _rotate(self):
        if not os.path.exists(self.path):
            return
        try:
            if os.path.getsize(self.path) < self.max_bytes:
                return
        except OSError:
            return
        for i in range(self.backups - 1, 0, -1):
            src = f"{self.path}.{i}"
            dst = f"{self.path}.{i + 1}"
            if os.path.exists(src):
                os.replace(src, dst)
        try:
            os.replace(self.path, self.path + ".1")
        except OSError:
            pass

    def write(self, record):
        try:
            line = json.dumps(record, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            line = json.dumps({"ts": record.get("ts"), "event": "serialize_error",
                               "raw": str(record)[:2000]}, ensure_ascii=False)
        with self._lock:
            try:
                self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass
