"""SWS Studio 命令行入口。

    swsstudio web                # 起 Web 服务（默认 127.0.0.1:8765 并自动开浏览器）
    swsstudio web --lan          # 局域网可访问（强制 token）
    swsstudio web --port 9000 --dataset config
    swsstudio scan               # 只扫一遍工作区并打印统计（不启动服务）
"""
from __future__ import annotations

import argparse
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="swsstudio", description="SWS Studio（剪切波分裂筛查）")
    parser.add_argument("--log", default="INFO", help="日志级别（DEBUG/INFO/WARNING）")
    sub = parser.add_subparsers(dest="cmd")

    p_web = sub.add_parser("web", help="启动 Web 服务")
    p_web.add_argument("--host", default="127.0.0.1", help="绑定地址（默认仅本机）")
    p_web.add_argument("--port", type=int, default=8765)
    p_web.add_argument("--lan", action="store_true", help="绑定 0.0.0.0 供局域网访问（强制 token）")
    p_web.add_argument("--token", default=None, help="访问令牌（局域网必填；留空自动生成）")
    p_web.add_argument("--dataset", choices=["demo", "config"], default=None)
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    p_scan = sub.add_parser("scan", help="只扫描工作区并打印统计")
    p_scan.add_argument("--dataset", choices=["demo", "config"], default=None)
    p_scan.add_argument("--force", action="store_true", help="忽略缓存")

    ns = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, str(ns.log).upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cmd = ns.cmd or "web"

    if cmd == "web":
        from .web.app import run_server
        run_server(
            host=getattr(ns, "host", "127.0.0.1"),
            port=getattr(ns, "port", 8765),
            lan=getattr(ns, "lan", False),
            token=getattr(ns, "token", None),
            dataset=getattr(ns, "dataset", None),
            open_browser=not getattr(ns, "no_browser", False),
        )
        return 0

    if cmd == "scan":
        from .config import AppConfig
        from .web.services import get_service, reset_services
        cfg = AppConfig.load()
        if getattr(ns, "dataset", None):
            cfg.last_dataset = ns.dataset
        svc = get_service(cfg)
        stats = svc.scan(force=getattr(ns, "force", False),
                         progress=lambda msg, frac: print(f"[{frac*100:5.1f}%] {msg}", flush=True))
        print(stats)
        reset_services()
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
