#!/usr/bin/env python
"""自检脚本：离屏启动 GUI、跑一次自动 EV、截主窗与四个页签图。

用法::

    .venv/bin/python scripts/selfcheck.py                # demo 数据，输出 docs/screenshots/
    .venv/bin/python scripts/selfcheck.py --out /tmp/shots

产物用于 README/交付检查；不依赖显示器（QT_QPA_PLATFORM=offscreen）。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from swsstudio.config import AppConfig, DEMO_DATA_DIR  # noqa: E402
from swsstudio.core.models import DECISION_PASS  # noqa: E402
from swsstudio.ui.main_window import MainWindow  # noqa: E402
from swsstudio.ui.theme import apply_theme  # noqa: E402

TABS = ["motion", "waves", "surface", "measurements"]


def _pump(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _wait_for(app: QApplication, cond, timeout: float = 20.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SWS Studio 自检 + 截图")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "screenshots"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_theme(app)

    tmp = Path(tempfile.mkdtemp(prefix="sws_selfcheck_"))
    cfg = AppConfig(
        db_path=str(tmp / "review.sqlite"),
        cache_dir=str(tmp / "cache"),
        data_roots=[str(DEMO_DATA_DIR)],
        mfast_root=str(tmp / "mfast"),
    )
    cfg.ensure_dirs()

    win = MainWindow(config=cfg)
    win.show()
    if not _wait_for(app, lambda: win.current is not None, 15):
        print("[selfcheck] 失败：没有自动选中记录", file=sys.stderr)
        return 1
    print(f"[selfcheck] demo 记录数: {win.table.rowCount()}")

    ok = _wait_for(app, lambda: win.result_panel.table.rowCount() > 0, 20)
    phi = None
    try:
        phi = win.result_panel.table.item(0, 3).text()
    except Exception:  # noqa: BLE001
        phi = None
    print(f"[selfcheck] 自动 EV 测量: {'ok' if ok else '失败'}  phi={phi}")
    if not ok:
        print("[selfcheck] 失败：自动测量没有回填", file=sys.stderr)
        return 1

    win.grab().save(str(out / "main.png"))
    print(f"[selfcheck] 主窗截图: {out / 'main.png'}")

    for i, name in enumerate(TABS):
        win.result_panel.tabs.setCurrentIndex(i)
        _pump(app, 0.15)
        win.result_panel.tabs.currentWidget().grab().save(str(out / f"tab_{name}.png"))
        print(f"[selfcheck] 页签截图: {out / f'tab_{name}.png'}")

    # 人工判定流程截图（第一条判合格、下一条自动跳转）
    win.result_panel.tabs.setCurrentIndex(0)
    win.set_decision(DECISION_PASS)
    _pump(app, 0.5)
    win.grab().save(str(out / "after_decision.png"))
    print(f"[selfcheck] 判定后截图: {out / 'after_decision.png'}")

    # ---- 检查 MFAST 模式（v0.14）：稳定性页签 + 目标函数面 ----
    from swsstudio.ui.mixins import MODE_CHECK  # noqa: PLC0415
    win.mode_combo.setCurrentIndex(win.mode_combo.findData(MODE_CHECK))
    _pump(app, 0.3)
    chk = _wait_for(app, lambda: win.status_left.text().startswith(
        ("检查完成", "检查失败", "该记录不在生产表")), 30)
    stab_idx = win.result_panel._stability_tab_index
    if stab_idx >= 0 and win.result_panel.tabs.isTabVisible(stab_idx):
        win.result_panel.tabs.setCurrentIndex(stab_idx)
    _pump(app, 0.3)
    win.grab().save(str(out / "check_mode.png"))
    print(f"[selfcheck] 检查模式（demo 无生产表 ⇒ 预期空态）: "
          f"{'ok' if chk else '失败'}  {win.status_left.text()}")
    print(f"[selfcheck] 检查模式截图: {out / 'check_mode.png'}")
    if not chk:
        print("[selfcheck] 失败：检查模式没有产出结果", file=sys.stderr)
        win.close()
        return 1
    win.mode_combo.setCurrentIndex(win.mode_combo.findData("measure"))
    _pump(app, 0.2)

    stats = win.store.stats()
    print(f"[selfcheck] 评审库 stats: {stats}")

    win.close()
    _pump(app, 0.2)
    print("[selfcheck] 完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
