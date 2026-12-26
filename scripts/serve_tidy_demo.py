"""用临时数据库在回环地址启动双区演示，只开放登录、规则、回放与页面资源。"""
import argparse
import gc
import os
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    import uvicorn
    from fastapi.responses import JSONResponse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qwen-port", type=int, help="本机 Betelgeuse 端口。显式启用甲乙两户的真实归纳和推断")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="epcare-tidy-") as root:
        # db 和 ml 在导入时读取配置。用独立进程启动，禁止复用实验室会话、数据和远程推理。
        os.environ["EPCARE_DB"] = str(Path(root) / "demo.db")
        os.environ.pop("LLM_API_BASE", None)
        os.environ.pop("EPCARE_TIDY_QWEN_PORT", None)
        if args.qwen_port is not None:
            os.environ["EPCARE_TIDY_QWEN_PORT"] = str(args.qwen_port)
        from backend import app as web
        web.SECRET = os.urandom(32)
        if args.qwen_port is not None:
            from backend.tidy import DEMO_EXAMPLES
            web.db.init()
            for home, examples in DEMO_EXAMPLES.items():
                lines = [f"{item}:{zone}" for item, zone in examples.items()]
                web.save_rules({"household": home, "examples": lines}, "local-demo")
        allowed = {
            "/", "/api/login", "/api/logout", "/api/me", "/api/client-log",
            "/static/app.js", "/static/app.css", "/static/tidy.js", "/static/tidy.css",
            "/api/rules", "/api/rules/correct", "/api/rules/evolution",
            "/api/rules/evolve", "/api/rules/rollback",
            "/api/tidy/setup", "/api/tidy/zones", "/api/tidy/choose", "/api/tidy/replay",
        }

        @web.app.middleware("http")
        async def local_only(request, call_next):
            if request.method == "GET" and request.url.path == "/api/control/state":
                return JSONResponse({"connected": False, "mode": "simulation", "estop": False})
            if request.url.path not in allowed:
                return JSONResponse({"detail": "双区演示未开放此接口"}, status_code=403)
            return await call_next(request)

        try:
            uvicorn.run(web.app, host="127.0.0.1", port=18826, access_log=False)
        finally:
            # SQLite 的连接上下文负责提交事务，Windows 需要在清理临时目录前释放句柄。
            gc.collect()


if __name__ == "__main__":
    main()
