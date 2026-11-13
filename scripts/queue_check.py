#!/usr/bin/env python3
"""核验队列对接自检：验证外部队列 TSV 能全部对到扫描出的记录。

用法：
    .venv/bin/python scripts/queue_check.py [队列.tsv ...]

默认检查主项目的两张核验表：
`results/mfast_review/priority_queue.tsv`（逐条，4837）与
`results/mfast_review/review_index.tsv`（去重，2522 —— **没有 _period 列**，
靠按 (血缘,台,事件) 反查对上）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from swsstudio.config import AppConfig  # noqa: E402
from swsstudio.core.catalog import scan_workspace  # noqa: E402
from swsstudio.core.queue import (dedupe_items, load_queue,  # noqa: E402
                                resolve_to_records)

DEFAULT_QUEUES = [
    Path("/home/ljl/dsh/dsh_workflow/results/mfast_review/priority_queue.tsv"),
    Path("/home/ljl/dsh/dsh_workflow/results/mfast_review/review_index.tsv"),
]


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    shot = None
    for a in argv[1:]:
        if a.startswith("--shot="):
            shot = a.split("=", 1)[1]
    cfg = AppConfig.load()
    # ⚠ 隔离配置文件与数据库：本脚本会把 cfg 交给 MainWindow，关闭时 GUI 会自动
    # 保存设置。若不隔离，就会把脚本用的临时设置写进用户自己的 config.json
    # （踩过一次：用户配置的 default_window_pre 被改成 0.0，导致 realcheck 比对失败）。
    tmp = Path(tempfile.mkdtemp(prefix="sws_queuecheck_"))
    cfg.set_path(tmp / "config.json")
    # ⚠ 数据库也要隔离！只隔离配置不够：GUI 会往 cfg.db_path 写判定，
    #   默认那正是用户的生产库 ~/.config/swsstudio/review.sqlite ⇒ 会写脏。
    cfg.db_path = str(tmp / "review.sqlite")
    roots = [r for r in cfg.data_roots if r]
    print(f"扫描数据根：{roots}")
    records, stats = scan_workspace(roots, mfast_root=cfg.mfast_root or None)
    ids = {r.id for r in records}
    print(f"扫描到 {len(records)} 条记录（{stats.get('n_stations', 0)} 台，"
          f"历史 MFAST 关联 {stats.get('n_with_mfast', 0)} 条）")

    queues = [Path(a) for a in args] or [p for p in DEFAULT_QUEUES if p.exists()]
    if not queues:
        print("没有可检查的队列文件")
        return 1

    ok = True
    for qpath in queues:
        items = resolve_to_records(load_queue(qpath), records)
        hit = sum(1 for it in items if it.record_id in ids)
        # ⚠ 用 is_priority（队列文件的 _queue 列可能叫别的名字，或不存在）
        prio = [it for it in items if it.is_priority]
        prio_hit = sum(1 for it in prio if it.record_id in ids)
        print(f"\n队列 {qpath.name}：{len(items)} 条，对上 {hit} 条"
              f"（{100.0 * hit / max(len(items), 1):.1f}%）")
        if prio:
            print(f"  其中 QUEUE 优先 {len(prio)} 条，对上 {prio_hit} 条")
        # 血缘去重：同一事件的三条定位血缘只算一个
        kept, _ = dedupe_items(items)
        groups = {it.group_key for it in items}
        print(f"  去重后 {len(groups)} 个事件（每事件留一条血缘）")
        prio_groups = {it.group_key for it in items if it.is_priority}
        print(f"  其中 QUEUE 优先事件 {len(prio_groups)} 个")
        if hit != len(items):
            ok = False
            miss = [it.record_id for it in items if it.record_id not in ids][:5]
            print(f"  ⚠ 未对上示例：{miss}")
    print("\n结论：" + ("全部对上 ✅" if ok else "存在未对上条目 ⚠"))

    if shot:
        _screenshot(queues[0], shot, cfg)
    return 0 if ok else 1


def _screenshot(queue_path: Path, out: str, cfg: AppConfig) -> None:
    """离屏打开真实数据 + 载入队列，存一张界面截图。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from swsstudio.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    win = MainWindow(config=cfg, dataset="config")
    win.show()
    t0 = time.time()
    while time.time() - t0 < 600:
        app.processEvents()
        if win.current is not None:
            break
        time.sleep(0.2)
    hit = win.apply_queue(str(queue_path))
    for _ in range(10):
        app.processEvents()
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(out)
    visible = sum(1 for r in range(win.table.rowCount()) if not win.table.isRowHidden(r))
    print(f"\n截图 → {out}（队列对上 {hit} 条，可见行 {visible}）")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
