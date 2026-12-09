"""v0.17 交互分析：测量行切换 / 窗预设 / 判定筛选 / 模式记忆 / 帮助。"""
from __future__ import annotations

from swsstudio.core.models import Measurement
from swsstudio.ui.mixins import MODE_CHECK
from swsstudio.ui.widgets.result_panel import ResultPanel


def _meas(engine: str, phi: float, dt: float) -> Measurement:
    return Measurement(engine=engine, variant="x", mode="manual", phi_deg=phi,
                       dt_s=dt, window=(8.0, 9.0), band=(2.0, 3.0),
                       quality={"snr": 4.0}, runtime_s=0.1, created_at="2026-12-08")


def test_measurement_row_click_switches(qtbot):
    p = ResultPanel()
    qtbot.addWidget(p)
    m1 = _meas("mfast", 10.0, 0.05)
    m2 = _meas("ev_fast", 12.0, 0.06)
    p.set_measurements([m1, m2])
    p.set_active(m1)
    with qtbot.waitSignal(p.measurementActivated, timeout=1000) as blocker:
        p.table.cellClicked.emit(1, 0)
    assert blocker.args[0] is m2
    p.set_active(m2)
    assert p.table.currentRow() == 1


def test_s_window_preset(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None, timeout=5000)
    win.use_s_window()
    start, end = win.wave_panel.get_window()
    s = win.current_s_pick
    assert s is not None
    assert abs(start - max(0.0, s - win.cfg.default_window_pre)) < 0.02
    assert abs(end - (s + win.cfg.default_window_post)) < 0.02


def test_decision_filter_and_next_unjudged(win, qtbot):
    qtbot.waitUntil(lambda: len(win.records) > 0, timeout=5000)
    rec = win.records[0]
    review = win.store.set_review(rec.id, "pass", comment="", reviewer="test")
    win.reviews[rec.id] = review
    win.decision_combo.setCurrentIndex(win.decision_combo.findData("pass"))
    win._apply_filter()
    assert win.table.rowCount() == 1
    assert win.table.cellText(0, 0) == rec.station
    win.decision_combo.setCurrentIndex(win.decision_combo.findData("pending"))
    win._apply_filter()
    assert win.table.rowCount() == len(win.records) - 1


def test_mode_is_remembered(win):
    idx = win.mode_combo.findData(MODE_CHECK)
    win.mode_combo.setCurrentIndex(idx)
    assert win.cfg.last_mode == MODE_CHECK
    idx = win.mode_combo.findData("measure")
    win.mode_combo.setCurrentIndex(idx)
    assert win.cfg.last_mode == "measure"


def test_help_html_documents_workflow():
    from swsstudio.ui.help_dialog import HELP_HTML
    assert "MFAST 窗" in HELP_HTML or "MFAST窗" in HELP_HTML
    assert "下一条未判" in HELP_HTML and "测量" in HELP_HTML


def test_help_dialog_opens(qtbot):
    from PySide6.QtWidgets import QApplication, QDialog
    from swsstudio.ui.help_dialog import show_help_dialog
    show_help_dialog(None)
    qtbot.waitUntil(lambda: any(isinstance(w, QDialog) and w.isVisible()
                                for w in QApplication.topLevelWidgets()), timeout=2000)
    dlg = next(w for w in QApplication.topLevelWidgets()
               if isinstance(w, QDialog) and w.isVisible())
    assert "快捷键" in dlg.windowTitle()
    dlg.close()


def test_hidden_stability_tab_switches_away(qtbot):
    p = ResultPanel()
    qtbot.addWidget(p)
    p.set_stability_visible(True)
    p.tabs.setCurrentIndex(p._stability_tab_index)
    p.set_stability_visible(False)
    assert p.tabs.currentIndex() != p._stability_tab_index


def test_event_map_button_opens(qtbot, win):
    from PySide6.QtWidgets import QApplication, QDialog
    from swsstudio.core.event_map import find_gmt
    if find_gmt() is None:
        import pytest
        pytest.skip("本机没有 GMT")
    qtbot.waitUntil(lambda: win.current is not None, timeout=5000)
    win.show_event_map()
    qtbot.waitUntil(lambda: any(isinstance(w, QDialog) and w.isVisible()
                                and "事件位置" in w.windowTitle()
                                for w in QApplication.topLevelWidgets()), timeout=8000)
    dlg = next(w for w in QApplication.topLevelWidgets()
               if isinstance(w, QDialog) and "事件位置" in w.windowTitle())
    assert dlg.windowTitle().startswith("事件位置")
    dlg.close()


def test_decision_filter_keeps_next_row(win, qtbot):
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=5000)
    win.decision_combo.setCurrentIndex(win.decision_combo.findData("pending"))
    win._apply_filter()
    win.table.selectRow(1)
    qtbot.waitUntil(lambda: win.current is not None, timeout=3000)
    rows = list(win._row_ids)
    nxt = rows[2]
    win.set_decision("pass")
    assert win.current is not None and win.current.id == nxt
    assert win.table.rowCount() == 17
