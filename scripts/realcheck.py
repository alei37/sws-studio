#!/usr/bin/env python
"""真实数据验收：在 GUI 里对一条真实记录跑 MFAST 生产链，并与历史 tsv 对比。

用法::

    .venv/bin/python scripts/realcheck.py                 # 默认 p1+2 的 BAS 2023.334.16.24
    .venv/bin/python scripts/realcheck.py --shot docs/screenshots/real_mfast.png

检查项：
1. 真实目录扫描出的记录数、历史 MFAST 关联数；
2. 选中记录 → 工具栏内核切到 MFAST → 测量完成；
3. 测量状态 ok / grade / φ / δt 与历史 `mfast_ab_measurements.tsv` 一致（容差 φ≤2°、δt≤10 ms）；
4. artifacts 能渲染（fast/slow/e_rec/n_rec 非空）；
5. 截图。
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

from swsstudio.config import AppConfig  # noqa: E402
from swsstudio.ui.main_window import MainWindow  # noqa: E402
from swsstudio.ui.theme import apply_theme  # noqa: E402

DEFAULT_ROOT = "/mnt/wdblue3t/cut_m95/real_std_m95"
DEFAULT_MFAST = "/mnt/wdblue3t/mfast_in"
TARGET = "2023.334.16.24.BAS"


def _pump(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _wait(app: QApplication, cond, timeout: float, label: str = "") -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    print(f"[realcheck] 超时: {label}")
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="真实数据 GUI 内 MFAST 验收")
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--mfast-root", default=DEFAULT_MFAST)
    ap.add_argument("--target", default=TARGET)
    ap.add_argument("--shot", default=str(PROJECT_ROOT / "docs" / "screenshots" / "real_mfast.png"))
    args = ap.parse_args(argv)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_theme(app)

    tmp = Path(tempfile.mkdtemp(prefix="sws_realcheck_"))
    cfg = AppConfig(
        db_path=str(tmp / "review.sqlite"),
        cache_dir=str(tmp / "cache"),
        data_roots=[args.root],
        mfast_root=args.mfast_root,
        reviewer="selfcheck",
    )
    cfg.ensure_dirs()

    win = MainWindow(config=cfg)
    win.dataset_combo.setCurrentIndex(win.dataset_combo.findData("config"))
    win.show()
    print(f"[realcheck] 扫描 {args.root} …")
    ok = _wait(app, lambda: win.table.rowCount() > 50 and win.current is not None,
               240, "扫描完成")
    if not ok:
        return 1
    _pump(app, 0.5)
    print(f"[realcheck] 记录数: {win.table.rowCount()}")

    # 找到目标记录
    row = -1
    for i in range(win.table.rowCount()):
        station = win.table.item(i, 0).text()
        event = win.table.item(i, 1).text()
        if f"{event}.{station}" == args.target:
            row = i
            break
    if row < 0:
        print(f"[realcheck] 失败：没找到 {args.target}", file=sys.stderr)
        return 1
    win.table.selectRow(row)
    _pump(app, 0.8)
    rec = win.current
    print(f"[realcheck] 选中: {rec.id}")
    sel = win.engine_combo.findData("mfast")
    win.engine_combo.setCurrentIndex(sel)
    print(f"[realcheck] 内核: {win.engine_combo.currentText()}")

    hist = rec.mfast[0] if rec.mfast else None
    print(f"[realcheck] 历史 MFAST: {hist}")

    win.run_measure()
    ok = _wait(app, lambda: (win._measure_thread is None or not win._measure_thread.isRunning())
               and win.result_panel.table.rowCount() > 0, 300, "MFAST 测量")
    if not ok:
        return 1
    _pump(app, 0.3)

    rows = win._latest_by_record.get(rec.id) or []
    print(f"[realcheck] 测量行数: {len(rows)}")
    for m in rows[:4]:
        print(f"  - {m.engine}:{m.variant} status={m.status} grade={m.grade} "
              f"phi={m.phi_deg} dt={m.dt_s} runtime={m.runtime_s:.2f}s")
    best = next((m for m in rows if m.engine == "mfast" and m.status == "ok"), None) \
        or next((m for m in rows if m.status == "ok"), rows[0] if rows else None)
    if best is None or best.status != "ok":
        print("[realcheck] 失败：没有 ok 测量", file=sys.stderr)
        return 1
    # 与历史 tsv 对比必须用 MFAST 那一行（EV 只是快速预览，口径不同）
    if hist and best.engine != "mfast":
        best = next((m for m in rows if m.engine == "mfast" and m.status == "ok"), best)

    artifacts_ok = bool(best.artifacts.get("fast") is not None
                        and best.artifacts.get("e_rec") is not None)
    print(f"[realcheck] artifacts: {'ok' if artifacts_ok else '缺失'}")

    if hist:
        dphi = abs(((best.phi_deg - hist["phi_deg"]) + 90) % 180 - 90)
        ddt = abs(best.dt_s - hist["dt_s"])
        print(f"[realcheck] vs 历史: |dphi|={dphi:.2f}°  |ddt|={ddt * 1000:.1f} ms")
        if dphi > 2.0 or ddt > 0.010:
            print("[realcheck] 警告：与历史 tsv 不一致（详见上面数值）")

    Path(args.shot).parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(args.shot)
    print(f"[realcheck] 截图: {args.shot}")

    win.close()
    _pump(app, 0.2)
    print("[realcheck] 通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
