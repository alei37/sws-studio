"""应用入口：``python -m swsstudio`` 或 ``python -m swsstudio.app``。

CLI（也用于自检/截图）::

    python -m swsstudio.app                 # 交互界面
    python -m swsstudio.app --dataset demo  # 默认加载 demo
    python -m swsstudio.app --screenshot out.png --quit-after 4   # 离屏截图
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def _qt_app():
    from PySide6.QtWidgets import QApplication

    from .ui.theme import apply_theme

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("SWS Studio")
    app.setOrganizationName("alei37")
    # 主题来自配置（默认浅色）；坏值在 apply_theme 内部回落到默认
    from .config import AppConfig

    apply_theme(app, AppConfig.load().theme)
    return app


def main(argv: list[str] | None = None) -> int:
    """旧入口兼容：全部转到 Web 版（桌面端已在 v1.0 下线）。"""
    from .__main__ import main as cli_main
    argv = list(argv or [])
    if not argv or argv[0].startswith('-'):
        argv = ['web'] + argv
    print("提示：桌面版已下线，SWS Studio v1.0 起统一使用 Web 界面（swsstudio web）。")
    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
