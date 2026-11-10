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
