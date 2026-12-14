"""FastAPI 应用：路由 + 静态前端 + WebSocket 任务进度。

启动：
    swsstudio web [--host 127.0.0.1] [--port 8765] [--lan] [--token TOKEN] [--dataset config]

安全：默认只绑 127.0.0.1；``--lan``/``--host 0.0.0.0`` 时必须提供 token，
     请求头 ``X-SWS-Token`` 或查询参数 ``?token=`` 二者其一。
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import AppConfig
from .services import get_service, reset_services

LOG = logging.getLogger("swsstudio.web")

STATIC_DIR = Path(__file__).parent / "static"


class WebState:
    """应用级状态：配置 + 服务 + token。"""

    def __init__(self, cfg: AppConfig, *, token: str | None = None,
                 dataset: str | None = None):
        if dataset:
            cfg.last_dataset = dataset
        self.cfg = cfg
        self.token = token or ""
        self.svc = get_service(cfg)


def create_app(cfg: AppConfig | None = None, *, token: str | None = None,
               dataset: str | None = None) -> FastAPI:
    cfg = cfg or AppConfig.load()
    state = WebState(cfg, token=token, dataset=dataset)
    # 临时目录钉在 cache_dir 下：导出/测量工作目录绝不能落到数据盘（$TMPDIR 被改也不怕）
    try:
        import tempfile
        cache = Path(cfg.cache_dir).expanduser()
        cache.mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = str(cache / "tmp")
        Path(tempfile.tempdir).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    from .. import __version__

    app = FastAPI(title="SWS Studio", version=__version__,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.sws = state
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    # ---------------------------------------------------------- 鉴权
    @app.middleware("http")
    async def _auth(request: Request, call_next):
        tok = app.state.sws.token
        if tok and not request.url.path.startswith(("/assets", "/favicon")):
            given = (request.headers.get("x-sws-token")
                     or request.query_params.get("token")
                     or request.cookies.get("sws_token"))   # 同源链接/新标签页只能靠 cookie
            if given != tok:
                return JSONResponse({"detail": "token 无效"}, status_code=401)
        return await call_next(request)

    from .routes import (check_routes, config_routes, export_routes, map_routes,
                         measure_routes, plot_routes, record_routes, review_routes,
                         workspace_routes)

    for r in (workspace_routes.router, record_routes.router, plot_routes.router,
              measure_routes.router, check_routes.router, review_routes.router,
              map_routes.router, export_routes.router, config_routes.router):
        app.include_router(r, prefix="/api")

    @app.get("/api/health")
    def health():
        svc = app.state.sws.svc
        return {"ok": True, "version": app.version,
                "records": len(svc.records), "dataset": svc.dataset_label()}

    # ---------------------------------------------------------- WebSocket 任务
    @app.websocket("/ws/jobs")
    async def ws_jobs(ws: WebSocket):
        import asyncio

        tok = app.state.sws.token
        await ws.accept()                 # 必须先 accept：握手期直接 close 会变成 HTTP 403
        if tok:
            given = ws.headers.get("x-sws-token") or ws.query_params.get("token")
            if given != tok:
                await ws.close(code=4401)  # 前端据此提示「token 失效」并停止重连
                return
        loop = asyncio.get_running_loop()
        svc = app.state.sws.svc

        def listener(payload: dict) -> None:
            try:
                asyncio.run_coroutine_threadsafe(ws.send_json(payload), loop)
            except Exception:  # noqa: BLE001
                pass

        svc.add_job_listener(listener)
        try:
            while True:
                msg = await ws.receive_text()
                if msg == "ping":
                    await ws.send_json({"type": "pong"})
        except Exception:  # noqa: BLE001 - 客户端断开
            pass
        finally:
            svc.remove_job_listener(listener)

    # ---------------------------------------------------------- 静态前端
    if (STATIC_DIR / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")

        @app.get("/")
        def index():
            return FileResponse(str(STATIC_DIR / "index.html"))

        _STATIC_ROOT = STATIC_DIR.resolve()

        @app.get("/{path:path}")
        def spa(path: str):
            # ⚠ 拼错的 /api/* 不该被当成前端路由兜底成 200 HTML（伪成功，脚本会误判）
            if path == "api" or path.startswith("api/"):
                raise HTTPException(status_code=404, detail=f"未知接口：/{path}")
            # 只允许命中静态根内部的真实文件（防路径穿越）；其余一律回 index.html 交给前端路由
            try:
                f = (STATIC_DIR / path).resolve()
                if f.is_file() and (_STATIC_ROOT == f.parent or _STATIC_ROOT in f.parents):
                    return FileResponse(str(f))
            except (OSError, ValueError):
                pass
            return FileResponse(str(STATIC_DIR / "index.html"))
    else:
        @app.get("/")
        def index_missing():
            return JSONResponse(
                {"detail": "前端未构建：运行 scripts/build_web.sh（或 pnpm -C frontend build）"},
                status_code=503)
    return app


def make_token() -> str:
    return secrets.token_urlsafe(18)


def run_server(host: str = "127.0.0.1", port: int = 8765, *, lan: bool = False,
               token: str | None = None, dataset: str | None = None,
               open_browser: bool = True) -> None:
    """启动 uvicorn（阻塞）。``lan=True`` 绑定 0.0.0.0 并强制 token。"""
    import socket

    import uvicorn

    if lan:
        host = "0.0.0.0"
    exposed = host not in ("127.0.0.1", "localhost")
    if token is None:
        token = os.environ.get("SWSSTUDIO_TOKEN") or (make_token() if exposed else "")
    if dataset is None:
        dataset = os.environ.get("SWSSTUDIO_DATASET") or None
    if exposed and not token:
        raise SystemExit("绑定非本机地址必须提供 token（--token 或 SWSSTUDIO_TOKEN）")

    app = create_app(dataset=dataset, token=token)
    cfg = app.state.sws.cfg
    urls = [f"http://127.0.0.1:{port}"]
    if exposed:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if not ip.startswith("127."):
                    urls.append(f"http://{ip}:{port}")
        except OSError:
            pass
    print("=" * 72)
    print("SWS Studio Web")
    for u in urls:
        print(f"  本机/局域网访问：{u}" + (f"?token={token}" if token else ""))
    print(f"  数据根：{cfg.data_roots}  |  MFAST：{cfg.mfast_root}")
    print(f"  判定库：{cfg.db_path}")
    if token:
        print(f"  访问令牌：{token}（请求头 X-SWS-Token 或 ?token=）")
        if not os.environ.get("SWSSTUDIO_TOKEN"):
            print("  ⚠ 本次令牌是随机生成的（重启即变）：要固定就在环境变量 SWSSTUDIO_TOKEN 里设一个。")
    print("=" * 72)
    if open_browser and not exposed:
        try:
            import threading
            import webbrowser
            url = urls[0]
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
        except Exception:  # noqa: BLE001
            pass
    try:
        uvicorn.run(app, host=host, port=int(port), log_level="info", access_log=False)
    finally:
        reset_services()