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
