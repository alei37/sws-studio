"""v0.21.2 流畅度/顺手度优化的回归测试。

覆盖：原生 SAC 单次读取、判定撤销、批量 rekey、表头排序、goto_record 单次刷新、
备注框 Ctrl+1/2/3 与 Esc、标注 0 ms 单击、工作现场持久化、绘图防闪烁开关。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from swsstudio.config import AppConfig, DEMO_DATA_DIR  # noqa: E402
from swsstudio.core.models import Record  # noqa: E402
from swsstudio.core.review_store import ReviewStore, stable_key  # noqa: E402
from swsstudio.core.sacio import load_record, read_sac, write_sac  # noqa: E402
from swsstudio.ui.record_table import (RecordTableModel, RecordTableView,  # noqa: E402
                                       TableRow)
from swsstudio.ui.widgets.waveform_panel import WaveformPanel  # noqa: E402

STEM = "2023.334.16.24.TST"


def _make_trip(root: Path, npts: int = 200) -> dict[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    t = np.arange(npts) / 100.0
    paths = {}
    for comp, phase in (("e", 0.0), ("n", 1.0), ("z", 2.0)):
        p = root / f"{STEM}.{comp}"
        write_sac(p, np.sin(2 * np.pi * 3 * t) + phase, 100.0,
                  header={"stla": 25.0, "stlo": 98.0, "evla": 25.1, "evlo": 98.1})
        paths[comp] = str(p)
    return paths


# ------------------------------------------------------------------ 原生 SAC
def test_read_sac_native_does_not_need_obspy(tmp_path, monkeypatch):
    paths = _make_trip(tmp_path)
    import obspy

    def _boom(*a, **k):
        raise AssertionError("标准 SAC 不应调用 obspy.read")

    monkeypatch.setattr(obspy, "read", _boom)
    data, fs, hdr = read_sac(Path(paths["e"]))
    assert fs == pytest.approx(100.0)
    assert hdr["npts"] == len(data) == 200
    assert data[0] == pytest.approx(0.0, abs=1e-6)


def test_read_sac_truncated_raises(tmp_path):
    paths = _make_trip(tmp_path)
    p = Path(paths["e"])
    p.write_bytes(p.read_bytes()[:-40])
    with pytest.raises(ValueError, match="截断"):
        read_sac(p)


def test_load_record_native_matches_obspy(tmp_path):
    paths = _make_trip(tmp_path)
    rec = Record(id=f"na|na|TST|{STEM}", station="TST", basename=STEM,
                 paths=paths, event=STEM)
    wf = load_record(rec)
    data, _, _ = read_sac(Path(paths["e"]))
    assert np.allclose(wf.e, data, atol=1e-9)
    assert wf.sac_meta["npts"] == len(wf.e)


# ------------------------------------------------------------------ 撤销
def test_undo_review_restores_previous(tmp_path):
    store = ReviewStore(tmp_path / "r.sqlite")
    store.set_review("rid", "pass", comment="first")
    store.set_review("rid", "fail", comment="second")
    prev = store.undo_review("rid")
    assert prev.decision == "pass" and prev.comment == "first"
    prev = store.undo_review("rid")
    assert prev.decision == "pending"
    assert store.get_review("rid") is None
    assert store.undo_review("rid") is None


# ------------------------------------------------------------------ 批量 rekey
def _rec(rid: str, station: str = "TST", basename: str = STEM) -> Record:
    return Record(id=rid, station=station, basename=basename,
                  paths={}, event=basename)


def test_rekey_reviews_bulk(tmp_path):
    store = ReviewStore(tmp_path / "r.sqlite")
    old = [_rec(f"na|na|TST|{STEM}"), _rec("na|na|TST|2024.001.00.00.TST",
                                           basename="2024.001.00.00.TST")]
    store.upsert_records(old)
    store.set_review(old[0].id, "pass")
    store.set_review(old[1].id, "fail")
    new = [_rec(f"real|p1+2|TST|{STEM}"), _rec("real|p1+2|TST|2024.001.00.00.TST",
                                              basename="2024.001.00.00.TST")]
    moved = store._rekey_reviews(new)
    assert moved == 2
    assert store.get_review(new[0].id).decision == "pass"
    assert store.get_review(new[1].id).decision == "fail"
    assert store.get_review(old[0].id) is None


def test_rekey_skips_existing_target(tmp_path):
    store = ReviewStore(tmp_path / "r.sqlite")
    old = _rec(f"na|na|TST|{STEM}")
    new = _rec(f"real|p1+2|TST|{STEM}")
    store.upsert_records([old, new])
    store.set_review(old.id, "pass")
    store.set_review(new.id, "fail")
    assert store._rekey_reviews([new]) == 0
    assert store.get_review(new.id).decision == "fail"


# ------------------------------------------------------------------ 排序
def _row(rid: str, phi: str, dt: str, decision: str = "pending",
         health: str = "") -> TableRow:
    cells = ["BAS", "evt", "p1+2", "real", "10.0", "A", phi, dt, decision, "—", "稳"]
    return TableRow(record_id=rid, cells=cells, decision=decision,
                    health_level=health)


def test_sort_numeric_and_semantic(qtbot):
    model = RecordTableModel()
    model.set_rows([_row("a", "10.2", "120", "pending"),
                    _row("b", "9.5", "55", "pass")])
    model.sort(RecordTableModel.COL_PHI, Qt.AscendingOrder)
    assert [r.record_id for r in model.rows()] == ["b", "a"]
    model.sort(RecordTableModel.COL_DT, Qt.DescendingOrder)
    assert [r.record_id for r in model.rows()] == ["a", "b"]
    model.sort(RecordTableModel.COL_DECISION, Qt.AscendingOrder)
    assert [r.record_id for r in model.rows()] == ["b", "a"]


def test_view_header_sort_emits_order_changed(qtbot):
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("a", "10.2", "120"), _row("b", "9.5", "55")])
    with qtbot.waitSignal(view.orderChanged, timeout=1000):
        view.sortByColumn(RecordTableModel.COL_PHI, Qt.AscendingOrder)
    assert [r.record_id for r in view.rows()] == ["b", "a"]


# ------------------------------------------------------------------ GUI
@pytest.fixture()
def win(qtbot, tmp_path):
    from swsstudio.ui.main_window import MainWindow

    cfg = AppConfig(
        db_path=str(tmp_path / "review.sqlite"),
        cache_dir=str(tmp_path / "cache"),
        data_roots=[str(DEMO_DATA_DIR)],
        mfast_root=str(tmp_path / "no_mfast"),
    )
    cfg.set_path(tmp_path / "config.json")
    cfg.ensure_dirs()
    w = MainWindow(config=cfg)
    qtbot.addWidget(w)
    w.show()
    return w


def _key(win, widget, key, mods=Qt.KeyboardModifier.NoModifier):
    ev = QKeyEvent(QEvent.Type.KeyPress, key, mods)
    return win._handle_key_event(widget, ev)


def test_comment_ctrl_digit_submits_with_note(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None,
                    timeout=8000)
    rid = win.current.id
    win.comment_edit.setText("带备注提交")
    win.comment_edit.setFocus()
    assert _key(win, win.comment_edit, Qt.Key.Key_1,
                Qt.KeyboardModifier.ControlModifier) is True
    review = win.reviews.get(rid)
    assert review is not None and review.decision == "pass"
    assert review.comment == "带备注提交"


def test_comment_escape_returns_focus(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    win.comment_edit.setFocus()
    assert _key(win, win.comment_edit, Qt.Key.Key_Escape) is True
    assert QApplication.focusWidget() is win.table


def test_goto_record_applies_filter_once(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: len(win.records) > 2, timeout=8000)
    target = win.records[0]
    win.filter_edit.setText("zzz-no-match")
    win._apply_filter()
    calls = {"n": 0}
    orig = win._apply_filter

    def _count():
        calls["n"] += 1
        return orig()

    monkeypatch.setattr(win, "_apply_filter", _count)
    assert win.goto_record(target.id) is True
    assert calls["n"] == 1


def test_health_cells_no_per_row_update(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: len(win.records) > 0, timeout=8000)
    calls = {"n": 0}
    orig = win.table.update_by_id

    def _count(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)

    monkeypatch.setattr(win.table, "update_by_id", _count)
    win._refresh_health_cells()
    assert calls["n"] == 0


def test_instant_click_emits_without_delay(qtbot):
    panel = WaveformPanel()
    qtbot.addWidget(panel)
    panel.set_instant_click(True)
    panel._wf = type("W", (), {"t": np.array([0.0, 2.0])})()
    panel._scene_time = lambda ev: 1.25
    got = []
    panel.clickedAt.connect(got.append)

    class _Ev:
        def double(self):
            return False

        def button(self):
            return Qt.MouseButton.LeftButton

        def modifiers(self):
            return Qt.KeyboardModifier.NoModifier

    panel._on_scene_clicked_single(_Ev())
    assert got == [1.25]
    assert not panel._click_timer.isActive()


def test_waveform_curves_clip_and_downsample(qtbot):
    panel = WaveformPanel()
    qtbot.addWidget(panel)
    for c in panel.curves.values():
        assert c.opts.get("clipToView") is True
        assert c.opts.get("autoDownsample") is True


def test_result_panel_set_active_does_not_clear(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    calls = {"n": 0}
    from swsstudio.core.models import Measurement
    monkeypatch.setattr(win.result_panel, "clear_plots",
                        lambda: calls.__setitem__("n", calls["n"] + 1))
    win.result_panel.set_active(Measurement(engine="ev_fast", variant="x", mode="manual",
                                            phi_deg=10.0, dt_s=0.05, window=(1, 2),
                                            band=(1, 8), quality={}, runtime_s=0.1,
                                            created_at="2026-12-09"))
    assert calls["n"] == 0


def test_config_workplace_roundtrip(tmp_path):
    cfg = AppConfig(splitter_sizes=[500, 900], last_record_id="real|p1+2|BAS|x")
    cfg.set_path(tmp_path / "config.json")
    cfg.save()
    loaded = AppConfig.load(tmp_path / "config.json")
    assert loaded.splitter_sizes == [500, 900]
    assert loaded.last_record_id == "real|p1+2|BAS|x"


def test_ctrl_z_undo_decision_gui(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None,
                    timeout=8000)
    rid = win.current.id
    win.set_decision("pass")
    assert win.reviews.get(rid) is not None
    win.table.setFocus()
    ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z,
                   Qt.KeyboardModifier.ControlModifier)
    assert win._handle_key_event(win, ev) is True
    assert win.reviews.get(rid) is None
    assert "撤销" in win.status_left.text()


# ------------------------------------------------- v0.22.1 精准修复回归
def test_stop_qc_thread_running_moves_to_orphans(win, qtbot):
    """运行中的体检线程被停下时不抛 ModuleNotFoundError，且进孤儿表。"""
    from PySide6.QtCore import QThread

    class _Slow(QThread):
        def run(self):
            self.msleep(300)

    th = _Slow()
    th.start()
    qtbot.waitUntil(th.isRunning, timeout=1000)
    win._qc_thread = th
    win._stop_qc_thread()          # 不应抛异常
    assert th in win._orphan_threads
    th.requestInterruption()
    th.wait(2000)
    qtbot.waitUntil(lambda: th not in win._orphan_threads, timeout=3000)


def test_select_record_redraws_once(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: len(win.records) > 2, timeout=8000)
    calls = {"n": 0}
    orig = win._redraw_waveforms

    def _count(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)

    monkeypatch.setattr(win, "_redraw_waveforms", _count)
    win.select_record(win.records[1])
    assert calls["n"] == 1


def test_deferred_post_select_with_history_skips_auto_ev(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: len(win.records) > 2, timeout=8000)
    rec = win.records[1]
    win.select_record(rec)
    auto = {"n": 0}
    monkeypatch.setattr(win, "_show_history_mfast", lambda r, w: 1)
    monkeypatch.setattr(win, "_schedule_auto_measure",
                        lambda *a, **k: auto.__setitem__("n", auto["n"] + 1))
    win._post_select(rec, win.current_wf, defer=True,
                     s_pick=win.current_s_pick, win=win._current_win)
    win._apply_pending_selection()
    assert auto["n"] == 0


def test_result_panel_failed_measurement_clears_curves(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    from swsstudio.core.models import Measurement

    panel = win.result_panel
    panel.fast_curve.setData([0, 1], [1, 2])
    panel.slow_curve.setData([0, 1], [1, 2])
    panel.slow_aligned_curve.setData([0, 1], [1, 2])
    panel.set_active(Measurement(engine="mfast", variant="x", mode="manual",
                                 phi_deg=None, dt_s=None, window=(1, 2),
                                 band=(1, 8), quality={}, runtime_s=0.1,
                                 status="failed", note="boom",
                                 created_at="2026-12-09"))
    for c in (panel.fast_curve, panel.slow_curve, panel.slow_aligned_curve):
        xs, _ = c.getData()
        assert xs is None or len(xs) == 0


def test_undo_stack_multi_step_and_no_draft_pollution(win, qtbot):
    qtbot.waitUntil(lambda: len(win.records) > 3, timeout=8000)
    a, b = win.records[0], win.records[1]
    win.select_record(a)
    win.set_decision("pass")            # 自动跳下一条
    win.select_record(b)
    win.set_decision("fail")            # 自动跳下一条
    next_rec = win.current
    win.comment_edit.setText("这是下一条的草稿")
    assert win._handle_key_event(win, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Z,
        Qt.KeyboardModifier.ControlModifier)) is True
    # 第一次撤销 b（而不是下一条），且不把下一条的备注存成草稿
    assert win.reviews.get(b.id) is None
    assert win.reviews.get(a.id) is not None
    assert win._comment_drafts.get(next_rec.id) is None
    assert win._handle_key_event(win, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Z,
        Qt.KeyboardModifier.ControlModifier)) is True
    assert win.reviews.get(a.id) is None


def test_sort_dt_desc_empty_bottom_and_station_event_order(qtbot):
    rows = [
        TableRow(record_id="x3", cells=["BAS", "evt-3", "p1+2", "real", "1", "A", "1", "", "pending", "—", ""]),
        TableRow(record_id="x1", cells=["BAS", "evt-1", "p1+2", "real", "1", "A", "1", "50", "pending", "—", ""]),
        TableRow(record_id="x2", cells=["BAS", "evt-2", "p1+2", "real", "1", "A", "1", "20", "pending", "—", ""]),
    ]
    m = RecordTableModel()
    m.set_rows(rows)
    m.sort(RecordTableModel.COL_DT, Qt.DescendingOrder)
    assert [r.record_id for r in m.rows()] == ["x1", "x2", "x3"]
    m.sort(RecordTableModel.COL_STATION, Qt.AscendingOrder)
    assert [r.cells[1] for r in m.rows()] == ["evt-1", "evt-2", "evt-3"]


def test_ev_scan_cancellation_callback():
    import numpy as np

    from swsstudio.core.engines.ev_fast import _scan_phi_lag

    fast = np.ones((2, 50))
    slow = np.ones((2, 50))
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2

    surf = _scan_phi_lag(fast, slow, 40, is_cancelled=cancel)
    assert calls["n"] >= 2
    # 取消后剩余列填 1.0
    assert np.all(surf[:, 10:] == 1.0)


def test_ev_thread_interrupt_orphans_old(win, qtbot, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    class _Old(QObject):
        ok = Signal(str, list)
        failed = Signal(str, str)
        finished = Signal()

        class _E:
            id = "ev_fast"

        engine = _E()

        def isRunning(self):
            return True

        def requestInterruption(self):
            pass

    old = _Old()
    win._measure_thread = old
    import swsstudio.ui.mixins.measure as mmod
    monkeypatch.setattr(mmod, "get_engine", lambda *a, **k: (_ for _ in ()).throw(ValueError("stop")))
    win.run_measure("ev_fast")
    assert old in win._orphan_threads
    assert win._measure_thread is None


def test_reset_filters_button_clears_all(win, qtbot):
    qtbot.waitUntil(lambda: len(win.records) > 2, timeout=8000)
    win.filter_edit.setText("BAS")
    win.decision_combo.setCurrentIndex(
        win.decision_combo.findData("pass"))
    win.health_combo.setCurrentIndex(win.health_combo.findData("susp"))
    win._reset_filters()
    assert win.filter_edit.text() == ""
    assert win.decision_combo.currentData() in (None, "all")
    assert win.health_combo.currentData() in (None, "all")
