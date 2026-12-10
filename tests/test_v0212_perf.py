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


def _fake_old(engine_id="ev_fast"):
    from PySide6.QtCore import QObject, Signal

    class _Old(QObject):
        ok = Signal(str, list)
        failed = Signal(str, str)
        finished = Signal()

        class _E:
            id = engine_id

        engine = _E()

        def isRunning(self):
            return True

        def requestInterruption(self):
            pass

    return _Old()


def test_ev_request_does_not_interrupt_mfast_thread(win, qtbot, monkeypatch):
    """MFAST 正在跑时点 EV：排队（_auto_pending），绝不打断 MFAST。"""
    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None,
                    timeout=8000)
    old = _fake_old("mfast")
    win._measure_thread = old
    win.measure_btn.setEnabled(True)
    import swsstudio.ui.mixins.measure as mmod
    monkeypatch.setattr(mmod, "get_engine",
                        lambda *a, **k: type("E", (), {
                            "id": "ev_fast", "name": "EV",
                            "available": lambda self: (True, "")})())
    win.run_measure("ev_fast")
    assert old not in getattr(win, "_orphan_threads", [])
    assert win._measure_thread is old
    assert win._auto_pending is True or "还在运行" in win.status_left.text()
    assert win.measure_btn.isEnabled() is True


def test_run_measure_early_exit_keeps_button_enabled(win, qtbot, monkeypatch):
    """内核校验失败时早退：不打断旧线程，按钮不会卡在「测量中…」。"""
    old = _fake_old("ev_fast")
    win._measure_thread = old
    win.measure_btn.setEnabled(True)
    import swsstudio.ui.mixins.measure as mmod
    monkeypatch.setattr(mmod, "get_engine",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    win.run_measure("ev_fast")
    assert old not in getattr(win, "_orphan_threads", [])
    assert win._measure_thread is old
    assert win.measure_btn.isEnabled() is True


def test_ev_thread_interrupt_orphans_old(win, qtbot, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    old = _fake_old("ev_fast")
    win._measure_thread = old
    started = {}

    class _New(QObject):
        progress = Signal(str, float)
        ok = Signal(str, list)
        failed = Signal(str, str)
        finished = Signal()

        def __init__(self, engine, req, rid, parent=None):
            super().__init__(parent)
            started["rid"] = rid

        def start(self):
            started["started"] = True

        def isRunning(self):
            return True

        def deleteLater(self):
            pass

    import swsstudio.ui.mixins.measure as mmod
    monkeypatch.setattr(mmod, "get_engine",
                        lambda *a, **k: type("E", (), {
                            "id": "ev_fast", "name": "EV",
                            "available": lambda self: (True, "")})())
    monkeypatch.setattr(mmod, "MeasureThread", _New)
    win.run_measure("ev_fast")
    assert old in win._orphan_threads
    assert isinstance(win._measure_thread, _New)
    assert started.get("started") is True


def test_event_map_run_large_output_no_deadlock(tmp_path):
    """stdout/stderr 远超 128 KB 时不能因管道满而死锁。"""
    import time

    from swsstudio.core import event_map

    t0 = time.monotonic()
    event_map._run("/bin/sh",
                   ["-c", "head -c 200000 /dev/zero | tr '\\0' x; "
                          "head -c 200000 /dev/zero | tr '\\0' y >&2"],
                   tmp_path, {})
    assert time.monotonic() - t0 < 10


def test_event_map_run_cancel_kills_child(tmp_path):
    import time

    from swsstudio.core import event_map

    event_map.set_cancel(lambda: time.monotonic() - t0 > 0.2)
    t0 = time.monotonic()
    with pytest.raises(Exception, match="取消"):
        event_map._run("/bin/sh", ["-c", "sleep 5"], tmp_path, {})
    assert time.monotonic() - t0 < 3
    event_map.set_cancel(None)


def test_config_sort_roundtrip_and_gui_restore(qtbot, tmp_path):
    cfg = AppConfig(sort_column=7, sort_ascending=False)
    cfg.set_path(tmp_path / "config.json")
    cfg.save()
    loaded = AppConfig.load(tmp_path / "config.json")
    assert loaded.sort_column == 7
    assert loaded.sort_ascending is False

    from swsstudio.ui.main_window import MainWindow
    cfg2 = AppConfig(db_path=str(tmp_path / "r.sqlite"),
                     cache_dir=str(tmp_path / "cache"),
                     data_roots=[str(DEMO_DATA_DIR)],
                     mfast_root=str(tmp_path / "nomfast"),
                     sort_column=99, sort_ascending=False)
    cfg2.set_path(tmp_path / "c2.json")
    cfg2.ensure_dirs()
    w = MainWindow(config=cfg2)
    qtbot.addWidget(w)
    hdr = w.table.horizontalHeader()
    assert hdr.sortIndicatorSection() == 0          # 非法列号回退 0
    assert hdr.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder


def test_restore_measurements_from_store(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    from swsstudio.core.models import Measurement

    rec = win.current
    win.store.add_measurements(rec.id, [Measurement(
        engine="ev_fast", variant="x", mode="manual", status="ok",
        phi_deg=12.5, dt_s=0.06, window=(1.0, 2.0), band=(1.0, 8.0),
        quality={"snr": 4.0}, runtime_s=0.1, created_at="2026-12-09")])
    win._latest_by_record.pop(rec.id, None)
    rows = win._restore_measurements(rec.id)
    assert rows and rows[0].phi_deg == pytest.approx(12.5)
    assert rows[0].artifacts == {}


def test_collect_settings_saves_sort(win, qtbot):
    qtbot.waitUntil(lambda: len(win.records) > 2, timeout=8000)
    win.table.sortByColumn(RecordTableModel.COL_PHI, Qt.DescendingOrder)
    win._collect_settings()
    assert win.cfg.sort_column == RecordTableModel.COL_PHI
    assert win.cfg.sort_ascending is False


# ------------------------------------------------- v0.22.3 极限提速回归
def test_butter_sos_cache_reused_and_output_identical():
    import numpy as np

    from swsstudio.core.preprocess import _butter_sos, butter_bandpass

    _butter_sos.cache_clear()
    x = np.random.default_rng(0).normal(size=600)
    y1 = butter_bandpass(x, 100.0, 1.0, 8.0)
    y2 = butter_bandpass(x, 100.0, 1.0, 8.0)
    assert np.array_equal(y1, y2)
    info = _butter_sos.cache_info()
    assert info.misses == 1 and info.hits >= 1


def test_prefetch_band_fills_filtered_cache(qtbot):
    from swsstudio.core.models import Record
    from swsstudio.core.sacio import load_record
    from swsstudio.ui.prefetch import PrefetchThread
    from swsstudio.ui.record_cache import RecordCache

    recs, _ = __import__("swsstudio.core.catalog", fromlist=["scan_workspace"]).scan_workspace(
        [str(DEMO_DATA_DIR)])
    rec = recs[0]
    cache = RecordCache(8)
    th = PrefetchThread(cache, [rec], None, band=(1.0, 8.0))
    th.run()
    key = (rec.id, (1.0, 8.0), True)
    assert cache.get_wf(rec.id) is not None
    assert cache.get_filtered(key) is not None


def test_existing_waveform_measurement_skips_auto_ev(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None,
                    timeout=8000)
    rec = win.current
    from swsstudio.core.models import Measurement
    win._latest_by_record[rec.id] = [Measurement(
        engine="ev_fast", variant="x", mode="manual", phi_deg=10.0, dt_s=0.05,
        window=(1, 2), band=(1, 8), quality={}, runtime_s=0.1,
        created_at="2026-12-09", artifacts={"fast": np.ones(10)})]
    auto = {"n": 0}
    monkeypatch.setattr(win, "_schedule_auto_measure",
                        lambda *a, **k: auto.__setitem__("n", auto["n"] + 1))
    win._run_post_select(rec, win.current_wf, win.current_s_pick, win._current_win)
    assert auto["n"] == 0


def test_missing_coordinates_reported_without_gmt(monkeypatch):
    from swsstudio.core import event_map
    from swsstudio.core.event_map import MapError, render_event_map

    monkeypatch.setattr(event_map, "find_gmt", lambda: None)
    with pytest.raises(MapError, match="事件坐标"):
        render_event_map(Record(id="x", station="X", basename="x", paths={},
                                event="2023.334.16.24.X", meta={
                                    "evla": -12345, "evlo": -12345,
                                    "stla": 25.0, "stlo": 98.0}),
                         "/tmp/sws_map_test")


def test_restyle_after_mfast_windows_does_not_raise(qtbot):
    from swsstudio.ui.widgets.waveform_panel import WaveformPanel

    p = WaveformPanel()
    qtbot.addWidget(p)
    p.set_mfast_windows([{"wbeg": 1.0, "wend": 2.0, "band_lo": 1.0, "band_hi": 8.0}])
    p.restyle()          # 回归：LinearRegionItem 没有 setPen
    assert p._mfast_pool


def test_cache_clear_empties_history_built(win, qtbot):
    from swsstudio.ui.record_cache import _Lru

    built = _Lru(4)
    built.put("x", ["m"])
    win._history_built = built
    win._cache_clear()
    assert len(built) == 0


def test_live_map_follows_filter_and_selection(win, qtbot):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    win.show_event_map()
    qtbot.waitUntil(lambda: getattr(win, "_event_map_dialog", None) is not None,
                    timeout=8000)
    dlg = win._event_map_dialog
    assert dlg._event_count() == len(win.records)
    dlg.only_filtered.setChecked(True)
    win.filter_edit.setText("BAS")
    win._apply_filter()
    qtbot.wait(50)
    assert dlg._event_count() == len(win._row_ids)
    if len(win._row_ids) > 1:
        win.table.selectRow(1)
        qtbot.wait(50)
        off = dlg._sel_reg.get_offsets()
        assert len(off) == 1
    dlg.close()


def test_cycle_decision_persists_and_filters(win, qtbot):
    from swsstudio.core.models import DECISION_CYCLE

    qtbot.waitUntil(lambda: win.current is not None and win.current_wf is not None,
                    timeout=8000)
    rid = win.current.id
    win.set_decision(DECISION_CYCLE)
    assert win.reviews[rid].decision == "cycle"
    assert "半周期" in win.status_left.text()
    opts = [win.decision_combo.itemData(i) for i in range(win.decision_combo.count())]
    assert "cycle" in opts
    # 键盘 4 也能落下同一档
    ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_4,
                   Qt.KeyboardModifier.NoModifier)
    before = sum(1 for r in win.reviews.values() if r.decision == "cycle")
    assert win._handle_key_event(win, ev) is True
    after = sum(1 for r in win.reviews.values() if r.decision == "cycle")
    assert after >= before


def test_fs_and_motion_follow_mfast_style(win, qtbot):
    """快慢波归一化到 ±1；质点运动用 fast–slow 平面（与 MFAST plot_fs 一致）。"""
    from swsstudio.core.models import Measurement

    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    art = {"t": np.linspace(0, 1, 50),
           "fast": np.linspace(-3, 3, 50),
           "slow": np.linspace(-1, 1, 50),
           "slow_aligned": np.linspace(-3, 3, 50)}
    m = Measurement(engine="mfast", variant="x", mode="manual", phi_deg=10.0,
                    dt_s=0.05, window=(0, 1), band=(1, 8), quality={},
                    runtime_s=0.1, created_at="2026-12-10", artifacts=art)
    p = win.result_panel
    p.tabs.setCurrentIndex(p._fs_tab_index)
    p.set_active(m)
    data = p.fast_curve.getData()[1]
    assert float(np.max(np.abs(data))) == pytest.approx(1.0)
    p.tabs.setCurrentIndex(p._motion_tab_index)
    x, y = p.motion_raw.curve.getData()
    assert float(np.max(np.abs(x))) <= 1.0 and float(np.max(np.abs(y))) <= 1.0


def test_hide_snr_below2_filter_only_affects_display(win, qtbot):
    """「隐藏 SNR<2」只过滤显示；取消勾选立即恢复，不碰任何文件。"""
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    rid = win.records[0].id
    win.records[0].meta["max_snr"] = 1.2
    win.hide_snr2_check.setChecked(True)
    win._apply_filter()
    assert rid not in getattr(win, "_row_ids", [])
    win.hide_snr2_check.setChecked(False)
    win._apply_filter()
    assert rid in getattr(win, "_row_ids", [])
    win.records[0].meta.pop("max_snr", None)


def test_cycle_button_disabled_on_read_failure(win, qtbot, monkeypatch):
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    win._cache.clear()          # 确保走真正读盘路径，而不是命中波形缓存
    rec = win.records[1] if len(win.records) > 1 else win.records[0]
    import swsstudio.ui.mixins.records as rmod
    monkeypatch.setattr(rmod, "load_record", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    win.select_record(rec)
    assert win.cycle_btn.isEnabled() is False
    monkeypatch.undo()
    win.select_record(win.records[0])
    assert win.cycle_btn.isEnabled() is True


def test_latest_measurements_cache_is_bounded(win):
    win._latest_cap = 3
    for i in range(6):
        win._remember_measurements(f"rid-{i}", [])
    assert len(win._latest_by_record) <= 3
    assert "rid-5" in win._latest_by_record
    win._cache_clear()
    assert win._latest_by_record == {}


def test_fs_clear_hides_s_line_and_restyles_raw_panel(qtbot):
    from swsstudio.core.models import Measurement
    from swsstudio.ui.widgets.result_panel import ResultPanel
    from swsstudio.ui import theme as T

    panel = ResultPanel()
    qtbot.addWidget(panel)
    art = {"t": np.linspace(0, 1, 30), "fast": np.linspace(-1, 1, 30),
           "slow": np.linspace(-1, 1, 30), "slow_aligned": np.linspace(-1, 1, 30),
           "s_pick": 0.5}
    m = Measurement(engine="mfast", variant="x", mode="history", phi_deg=10.0,
                    dt_s=0.05, window=(0, 1), band=(1, 8), quality={},
                    runtime_s=0.1, created_at="2026-12-10", artifacts=art)
    panel.tabs.setCurrentIndex(panel._fs_tab_index)
    panel.set_active(m)
    assert panel.s_line.isVisible() is True
    assert panel.s_line_raw.isVisible() is True
    panel.clear()
    assert panel.s_line.isVisible() is False
    assert panel.s_line_raw.isVisible() is False
    # 主题切换时上幅（p_fs_raw）也要跟着换色
    T.apply_theme(QApplication.instance(), "light")
    panel.restyle()
    raw = panel.p_fs_raw.getAxis("left").textPen().color().name()
    corr = panel.p_fs.getAxis("left").textPen().color().name()
    assert raw == corr
    T.apply_theme(QApplication.instance(), "dark")


def test_describe_labels_runtime_and_boundary_dt(qtbot):
    from swsstudio.core.models import Measurement
    from swsstudio.ui.widgets.result_panel import ResultPanel

    panel = ResultPanel()
    qtbot.addWidget(panel)
    m = Measurement(engine="ev_fast", variant="EV", mode="manual", phi_deg=144.1,
                    dt_s=0.5, runtime_s=0.01, quality={"dt_at_maxlag": 1.0})
    txt = panel._describe(m)
    assert "耗时 0.01 s" in txt
    assert "tlag_max" in txt


def test_window_drag_finish_only_triggers_measure(qtbot):
    """拖窗过程中只同步数字，松手才发 windowChangeFinished（避免测量线程风暴）。"""
    from swsstudio.ui.widgets.waveform_panel import WaveformPanel

    panel = WaveformPanel()
    qtbot.addWidget(panel)
    got = []
    panel.windowChangeFinished.connect(lambda a, b: got.append((a, b)))
    panel._on_region_finished()
    assert len(got) == 1


def test_plot_mouse_interaction_constraints(qtbot):
    """交互约束：波形/FS 只横向缩放，质点运动完全锁定，避免滚轮把图压扁/缩放乱跳。"""
    from swsstudio.ui.widgets.result_panel import ResultPanel
    from swsstudio.ui.widgets.waveform_panel import WaveformPanel

    panel = ResultPanel()
    qtbot.addWidget(panel)
    assert panel.motion_raw.vb.state["mouseEnabled"] == [False, False]
    assert panel.p_fs_raw.vb.state["mouseEnabled"] == [True, False]
    assert panel.p_fs.vb.state["mouseEnabled"] == [True, False]

    wave = WaveformPanel()
    qtbot.addWidget(wave)
    for p in wave.plots.values():
        assert p.vb.state["mouseEnabled"] == [True, False]


def test_fs_view_kept_within_record_reset_on_new_record(qtbot):
    from swsstudio.core.models import Measurement
    from swsstudio.ui.widgets.result_panel import ResultPanel

    panel = ResultPanel()
    qtbot.addWidget(panel)
    t = np.linspace(8.0, 9.5, 300)
    art = {"t": t, "fast": np.sin(t * 20), "slow": np.sin(t * 20 - 0.1),
           "slow_aligned": np.sin(t * 20)}
    m1 = Measurement(engine="mfast", variant="x", mode="history", phi_deg=10.0,
                     dt_s=0.05, runtime_s=0.1, artifacts=art)
    m2 = Measurement(engine="ev_fast", variant="EV", mode="manual", phi_deg=10.0,
                     dt_s=0.05, runtime_s=0.1, artifacts=art)
    panel.tabs.setCurrentIndex(panel._fs_tab_index)
    panel.set_active(m1, record_id="A")
    panel.p_fs_raw.setXRange(8.2, 8.6, padding=0)
    panel.set_active(m2, record_id="A")          # 同记录换测量：保留缩放
    assert abs(panel.p_fs_raw.viewRange()[0][0] - 8.2) < 1e-6
    panel.set_active(m1, record_id="B")          # 换记录：回到全窗
    assert panel.p_fs_raw.viewRange()[0][0] < 8.2
