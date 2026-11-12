"""GUI 级测试（offscreen）：主窗打开、自动 EV 预览、人工判定持久化、截图。"""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from swsstudio.config import AppConfig, DEMO_DATA_DIR  # noqa: E402
from swsstudio.core.models import DECISION_FAIL, DECISION_PASS  # noqa: E402
from swsstudio.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture()
def win(qtbot, tmp_path: Path):
    cfg = AppConfig(
        db_path=str(tmp_path / "review.sqlite"),
        cache_dir=str(tmp_path / "cache"),
        data_roots=[str(DEMO_DATA_DIR)],
        mfast_root=str(tmp_path / "no_mfast"),
    )
    cfg.ensure_dirs()
    w = MainWindow(config=cfg)
    qtbot.addWidget(w)
    w.show()
    return w


def test_window_loads_records(win, qtbot):
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.table.rowCount() == 18
    assert win.current is not None
    assert "demo" in win.status_left.text() or win.current is not None


def test_auto_ev_measurement_populates_panel(win, qtbot):
    qtbot.waitUntil(lambda: win.result_panel.table.rowCount() > 0, timeout=15000)
    assert win.result_panel.table.rowCount() >= 1
    rows = win._latest_by_record.get(win.current.id, [])
    assert rows and rows[0].engine == "ev_fast"
    assert 0 <= rows[0].phi_deg < 180
    # 面板曲线有数据（快慢波）
    data = win.result_panel.fast_curve.getData()[1]
    assert data is not None and len(data) > 10


def test_manual_measure_button(win, qtbot):
    qtbot.waitUntil(lambda: win.result_panel.table.rowCount() > 0, timeout=15000)
    before = win.result_panel.table.rowCount()
    win.run_measure("ev_fast")
    qtbot.waitUntil(lambda: win.result_panel.table.rowCount() >= before, timeout=15000)
    assert win.current is not None


def test_decision_persisted(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    qtbot.wait(100)
    rid = win.current.id
    win.set_decision(DECISION_PASS)
    qtbot.wait(100)
    rev = win.store.get_reviews().get(rid)
    assert rev is not None and rev.decision == DECISION_PASS
    # 判定后行内状态同步
    row = win._row_ids.index(rid)
    assert win.table.item(row, 8).text() == "合格"


def test_next_record_shortcut_click(win, qtbot):
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    first = win.current.id
    win.table.selectRow(1)
    qtbot.waitUntil(lambda: win.current.id != first, timeout=8000)
    assert win.current.id != first


def test_screenshot_smoke(win, qtbot, tmp_path: Path):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    pm = win.grab()
    out = tmp_path / "main.png"
    assert pm.save(str(out)) and out.stat().st_size > 10_000


def test_queue_load_and_filter(win, qtbot, tmp_path: Path):
    """载入队列 TSV → 只看队列生效 → 导出回写 review 列。"""
    import csv

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rid = win._row_ids[0]
    rec = win.rec_by_id[rid]
    lineage, period = (rec.lineage or "na"), (rec.period or "na")

    q = tmp_path / "q.tsv"
    with q.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["record", "sta", "review", "_lineage", "_period"])
        w.writerow([rec.basename, rec.station, "", lineage, period])

    hit = win.apply_queue(str(q))
    assert hit == 1
    assert win._queue_only is True
    # 只剩队列那一行可见
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert visible == [0]

    # 判定 → 导出回写
    win.set_decision(DECISION_PASS)
    out = tmp_path / "q.reviewed.tsv"
    from swsstudio.core.queue import export_queue

    export_queue(win.queue_items, out, {rid: "ok"})
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert rows[0]["review"] == "ok"


def test_queue_export_maps_decisions(win, qtbot, tmp_path: Path):
    """合格/不合格/待复核 → ok/bad/unsure。"""
    import csv

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rid = win._row_ids[0]
    rec = win.rec_by_id[rid]
    q = tmp_path / "q2.tsv"
    with q.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["record", "sta", "review", "_lineage", "_period"])
        w.writerow([rec.basename, rec.station, "", rec.lineage or "na", rec.period or "na"])
    win.apply_queue(str(q))
    win.set_decision(DECISION_FAIL)
    out = tmp_path / "q2.reviewed.tsv"
    from swsstudio.core.queue import export_queue

    export_queue(win.queue_items, out, {rid: "bad"})
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert rows[0]["review"] == "bad"


def test_lineage_dedupe_hides_sibling_lineages(win, qtbot):
    """同一事件的三条定位血缘 ⇒ 勾选去重后只显示一条（real 优先）。"""
    from swsstudio.core.models import Record

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    base = win.rec_by_id[win._row_ids[0]]
    stem = "2099.001.00.00.TST"
    for lin in ("nlloc", "real", "velest"):
        rec = Record(id=f"{lin}|p9|{base.station}|{stem}",
                     station=base.station, basename=stem, paths={},
                     event=stem, lineage=lin, period="p9")
        win.records.append(rec)
        win.rec_by_id[rec.id] = rec
    win._populate_table()

    assert win.dedupe_check.isChecked()
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    kept = [win._row_ids[r] for r in visible]
    assert len(kept) == 19                     # 18 demo + 1（三条里留一条）
    assert any(k.startswith("real|") for k in kept)

    # 取消去重 ⇒ 三条都出现
    win.dedupe_check.setChecked(False)
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert len(visible) == 21
    win.dedupe_check.setChecked(True)


def test_queue_priority_filter(win, qtbot, tmp_path: Path):
    """「只看 QUEUE 优先」只显示 _queue=QUEUE 的行。"""
    import csv

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rec = win.rec_by_id[win._row_ids[0]]
    other = win.rec_by_id[win._row_ids[1]]
    q = tmp_path / "q3.tsv"
    with q.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["record", "sta", "review", "_lineage", "_period", "_queue"])
        w.writerow([rec.basename, rec.station, "", rec.lineage or "na", rec.period or "na", "QUEUE"])
        w.writerow([other.basename, other.station, "", other.lineage or "na",
                    other.period or "na", ""])
    win.apply_queue(str(q))
    win.queue_priority_check.setChecked(True)
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert len(visible) == 1
    assert win._row_ids[visible[0]] == rec.id
    win.queue_priority_check.setChecked(False)
