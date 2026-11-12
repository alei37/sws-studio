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
    parser = argparse.ArgumentParser(description="SWS Studio — 剪切波分裂人眼筛查")
    parser.add_argument("--dataset", choices=["demo", "config"], default=None,
                        help="不指定 = 用上次用的数据集（配置里记着）")
    parser.add_argument("--screenshot", default=None, help="离屏截图输出路径（不进入事件循环）")
    parser.add_argument("--quit-after", type=float, default=None,
                        help="截图前等待秒数（等待后台测量完成）")
    parser.add_argument("--log", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(level=getattr(logging, args.log.upper(), logging.INFO), format=LOG_FORMAT)
    if args.screenshot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from .ui.main_window import MainWindow

    app = _qt_app()
    win = MainWindow(dataset=args.dataset)
    win.show()

    if args.screenshot:
        from PySide6.QtCore import QTimer

        # 记录表就绪后选第一条，触发自动 EV 测量；等待若干秒后截图退出。
        # 真实数据扫描要几十秒 ⇒ 轮询等待，不能只试一次。
        def _pick_first() -> None:
            if win.table.rowCount() > 0:
                win.table.selectRow(0)
                win.move_record(0)
                return True
            return False

        def _poll() -> None:
            if not _pick_first():
                QTimer.singleShot(500, _poll)

        QTimer.singleShot(300, _poll)

        delay_ms = int((args.quit_after or 3.0) * 1000)

        def _grab() -> None:
            path = Path(args.screenshot)
            path.parent.mkdir(parents=True, exist_ok=True)
            pm = win.grab()
            pm.save(str(path))
            logging.getLogger(__name__).info("截图已保存: %s (%d×%d)", path, pm.width(), pm.height())
            app.quit()

        QTimer.singleShot(max(600, delay_ms), _grab)
        return app.exec()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
