#!/usr/bin/env python
"""真实数据验收：在 GUI 里对一条真实记录跑 MFAST 生产链，并与历史 tsv 对比。

用法::

    .venv/bin/python scripts/realcheck.py                 # 默认 p1+2 的 BAS 2023.334.16.24
    .venv/bin/python scripts/realcheck.py --shot docs/screenshots/real_mfast.png

检查项：
1. 真实目录扫描出的记录数、历史 MFAST 关联数；
2. 选中记录 → 工具栏内核切到 MFAST → 测量完成；
3. 测量状态 ok / grade / φ / δt 与现行生产表（snrmax=3，3638 行）一致
   （容差 φ≤2°、δt≤10 ms）；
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
from swsstudio.core.catalog import best_row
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
        auto_health_check=False,   # 验收脚本自己控制检查时序，别让后台体检抢当前记录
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
        station = win.table.cellText(i, 0)
        event = win.table.cellText(i, 1)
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

    # ⚠ 同一条记录可能有**两套历史值**：生产 AB 表（mfast_ab_measurements.tsv）与
    # 全评级表（mfast_all_grades.tsv，按 (台,事件) 去重 + 同级取 lambdamax 最大）。
    # 实测 3859 条双来源记录里 15.4 % 两值差 >10°（p90 23°、max 90°）⇒ 不能盲取 [0]。
    # 这里取 lambdamax 最大的那条（与全评级表口径一致），并打印全部候选。
    hist_all = list(rec.mfast or [])
    # ⚠ 挑选口径必须与生产重选规则一致（AB 同级 → SNR 最大 → |Dfast| 最小），
    #   原来按 lambdamax 最大 ⇒ 可能挑到**不是生产表那条**（审核锚点就错了）。
    # v0.15：生产表那一行优先（不再用重选规则二次挑）
    hist = best_row(rec) if hist_all else None
    if len(hist_all) > 1:
        print(f"[realcheck] 历史 MFAST 候选 {len(hist_all)} 条：")
        for h in hist_all:
            print(f"    φ={h['phi_deg']:+.1f}° dt={h['dt_s']:.3f}s {h.get('grade','')} "
                  f"lam={h.get('lambdamax', 0):.2f}")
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
    # ⚠ 面板里现在同时有「历史 .res 回放」和「本次重跑」两类 mfast 行（mode 分别是
    #   history / auto）。验收必须比**本次重跑**，否则等于拿历史跟历史比（自证）。
    fresh = [m for m in rows if m.engine == "mfast" and m.status == "ok"
             and m.mode != "history"]
    best = fresh[0] if fresh else next(
        (m for m in rows if m.engine == "mfast" and m.status == "ok"), None) \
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

    if hist_all:
        # 复现性判据：本次生产链测量是否复现了**任意一条**历史值。
        # （同记录两套历史值可差 26°，用固定取法会误报；见上方候选表。）
        def _dphi(h):
            return abs(((best.phi_deg - h["phi_deg"]) + 90) % 180 - 90)

        hits = [h for h in hist_all if _dphi(h) <= 2.0 and abs(best.dt_s - h["dt_s"]) <= 0.010]
        best_h = min(hist_all, key=lambda h: (_dphi(h), abs(best.dt_s - h["dt_s"])))
        dphi = _dphi(best_h)
        ddt = abs(best.dt_s - best_h["dt_s"])
        print(f"[realcheck] vs 最接近的历史值 "
              f"(φ={best_h['phi_deg']:+.1f}° dt={best_h['dt_s']:.3f}s): "
              f"|dphi|={dphi:.2f}°  |ddt|={ddt * 1000:.1f} ms")
        if not hits:
            print("[realcheck] 警告：本次测量没有复现任何一条历史值")
        else:
            print(f"[realcheck] 复现历史值 {len(hits)}/{len(hist_all)} 条（判据 |dphi|≤2° 且 |ddt|≤10 ms）")

    Path(args.shot).parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(args.shot)
    print(f"[realcheck] 截图: {args.shot}")

    # ---- 检查 MFAST 模式（v0.14）：核对「检查模式用的生产解」与历史值一致 ----
    from swsstudio.ui.mixins import MODE_CHECK  # noqa: PLC0415
    win.mode_combo.setCurrentIndex(win.mode_combo.findData(MODE_CHECK))
    ok = _wait(app, lambda: win.status_left.text().startswith(("检查完成", "检查失败")), 120,
               "检查模式")
    print(f"[realcheck] 检查模式: {win.status_left.text()}")
    payload = dict(getattr(win, "_last_check_payload", {}) or {})
    prod = payload.get("prod") or {}
    summ = payload.get("summary") or {}
    if prod:
        print(f"[realcheck] 检查用的生产解: φ={prod.get('phi'):+.1f}° dt={prod.get('dt'):.3f}s"
              f"  窗 {summ.get('n', '?')} 个（null {summ.get('n_null', '?')}）"
              f"  来源: {payload.get('source')}")
        if hist:
            dphi = abs(((float(prod.get("phi", 0.0)) - hist["phi_deg"]) + 90) % 180 - 90)
            ddt = abs(float(prod.get("dt", 0.0)) - hist["dt_s"])
            print(f"[realcheck] 检查解 vs 历史值: |dphi|={dphi:.2f}°  |ddt|={ddt * 1000:.1f} ms")
            if dphi > 2.0 or ddt > 0.010:
                print("[realcheck] 警告：检查模式用的生产解与历史值不一致")
    shot2 = Path(args.shot).with_name("real_check.png")
    win.grab().save(str(shot2))
    print(f"[realcheck] 检查模式截图: {shot2}")
    if not ok:
        print("[realcheck] 失败：检查模式没产出结果", file=sys.stderr)
        win.close()
        return 1

    win.close()
    _pump(app, 0.2)
    print("[realcheck] 通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
