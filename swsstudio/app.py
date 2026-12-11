"""应用入口：``python -m swsstudio`` 或 ``python -m swsstudio.app``。

桌面版（PySide6）已在 v1.0 下线；本文件只保留向后兼容的入口，
所有参数原样转交给 ``swsstudio`` CLI（默认是 ``web``）::

    python -m swsstudio.app                 # = swsstudio web
    python -m swsstudio.app --dataset demo  # 指定数据集
"""
from __future__ import annotations

import sys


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
