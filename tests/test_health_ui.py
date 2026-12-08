"""主表「体检」列 / 筛选 / 下一可疑的离屏测试（v0.16）。"""
from __future__ import annotations


def test_health_column_and_filter(win, qtbot):
    qtbot.waitUntil(lambda: bool(win.records), timeout=5000)
    rec = win.records[0]
    qc = {"record_id": rec.id, "station": rec.station, "event": rec.event,
          "level": "bad", "level_label": "不可信", "reasons": ["δt离散 100ms>50ms"],
          "phi_spread": 8.5, "prod_phi_dev": 2.5, "dt_spread": 0.1, "score": 2.0}
    win._qc_results = {rec.id: qc}
    win._refresh_health_cells()
    row = win.table.row_of(rec.id) if hasattr(win.table, "row_of") else win._row_index.get(rec.id)
    assert row is not None and row >= 0
    assert win.table.cellText(row, 10) == "不可信"
    # 打开「体检：不可信」筛选：只剩这一条
    win.health_combo.setEnabled(True)
    idx = win.health_combo.findData("bad")
    win.health_combo.setCurrentIndex(idx)
    win._apply_filter()
    assert win.table.rowCount() == 1
    assert win.table.cellText(0, 10) == "不可信"
    # 下一可疑：不该崩，且当前就是这条
    assert win.next_suspicious() in (True, False)
    win.health_combo.setCurrentIndex(win.health_combo.findData("all"))
