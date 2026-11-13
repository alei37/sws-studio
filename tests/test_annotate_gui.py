"""标注模式 UI 的测试（契约 docs/ANNOTATION_CONTRACT.md §3 / §4）。

覆盖：
- 模式切换（测量模式行为必须与 v0.7 完全一样）；
- 波形单击设点（Shift=强制 B、Ctrl=强制 A）、←/→ 微调、Ctrl+←/→ 切记录；
- A/B 数值、相对 S 拾取显示、margin 派生窗、confidence / note / null；
- 保存 / 清除 / 撤销（每条记录一个撤销栈）；
- 切记录自动载入已有标注；
- 导出标注表（CSV/TSV）与打开单条 SAC。
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from swsstudio.config import AppConfig, DEMO_DATA_DIR  # noqa: E402
from swsstudio.core.annotation import (LABEL_FAST_SLOW, LABEL_WINDOW,  # noqa: E402
                                        AnnotationStore)
from swsstudio.ui.main_window import (MODE_ANNOTATE, MODE_MEASURE,  # noqa: E402
                                       MainWindow)


@pytest.fixture()
def win(qtbot, tmp_path: Path):
    cfg = AppConfig(
        db_path=str(tmp_path / "review.sqlite"),
        cache_dir=str(tmp_path / "cache"),
        data_roots=[str(DEMO_DATA_DIR)],
        mfast_root=str(tmp_path / "no_mfast"),
    )
    cfg.set_path(tmp_path / "config.json")   # 别把测试设置写进用户配置
    cfg.ensure_dirs()
    w = MainWindow(config=cfg)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.table.rowCount() == 18, timeout=8000)
    return w


# ---------------------------------------------------------------- 工具
def _key(win, key, mods=Qt.KeyboardModifier.NoModifier) -> None:
    """合成按键事件并交给 app 级事件过滤器（等价于用户按键）。"""
    ev = QKeyEvent(QEvent.Type.KeyPress, key, mods)
    QApplication.sendEvent(win, ev)


def _focus_outside_text(win) -> None:
    """把焦点挪到标注面板（方向键别被输入框吃掉）。"""
    win.annotate_panel.setFocus()
    QApplication.processEvents()


def _enter_annotate(win) -> None:
    win.mode_combo.setCurrentIndex(1)
    assert win._mode == MODE_ANNOTATE


def _combo_index(combo, value: str) -> int:
    for i in range(combo.count()):
        if combo.itemData(i) == value:
            return i
    raise AssertionError(f"下拉里没有 {value!r}")


# ---------------------------------------------------------------- 模式
def test_mode_combo_has_measure_and_annotate(win):
    labels = [win.mode_combo.itemText(i) for i in range(win.mode_combo.count())]
    assert "测量" in labels and "标注" in labels
    assert win.mode_combo.itemData(0) == MODE_MEASURE
    assert win.mode_combo.itemData(1) == MODE_ANNOTATE
    assert win._mode == MODE_MEASURE          # 默认测量模式
    assert win.annotate_panel.isHidden()      # 标注面板默认隐藏


def test_measure_mode_arrow_switches_record(win):
    """测量模式：←/→ 切记录（v0.7 行为不变）。"""
    first = win.current.id
    _key(win, Qt.Key.Key_Right)
    assert win.current is not None and win.current.id != first
    second = win.current.id
    _key(win, Qt.Key.Key_Left)
    assert win.current is not None and win.current.id == first
    assert second != first


def test_space_measure_only_in_measure_mode(win):
    """Space 只在测量模式触发测量。"""
    calls: list[int] = []
    win.run_measure = lambda *a, **k: calls.append(1)   # type: ignore[assignment]
    _enter_annotate(win)
    win._space_measure()
    assert calls == []
    win.mode_combo.setCurrentIndex(0)
    win._space_measure()
    assert calls == [1]


# ---------------------------------------------------------------- 点位
def test_click_sets_current_point(win):
    _enter_annotate(win)
    win.annotate_panel.set_current_point("A")
    win.wave_panel.last_click_modifiers = 0
    win.wave_panel.clickedAt.emit(12.34)
    assert win.annotate_panel.point("A") == pytest.approx(12.34, abs=1e-6)
    assert win.annotate_panel.point("B") is None
    # 图形上画出 A 点
    a, b = win.wave_panel.get_annotation()
    assert a == pytest.approx(12.34, abs=1e-6)
    assert b is None


def test_shift_click_forces_b_ctrl_click_forces_a(win):
    _enter_annotate(win)
    win.annotate_panel.set_current_point("A")
    win.wave_panel.last_click_modifiers = int(Qt.KeyboardModifier.ShiftModifier.value)
    win.wave_panel.clickedAt.emit(5.0)
    assert win.annotate_panel.point("B") == pytest.approx(5.0, abs=1e-6)
    assert win.annotate_panel.point("A") is None

    win.wave_panel.last_click_modifiers = int(Qt.KeyboardModifier.ControlModifier.value)
    win.wave_panel.clickedAt.emit(3.0)
    assert win.annotate_panel.point("A") == pytest.approx(3.0, abs=1e-6)


def test_double_click_still_sets_window_in_annotate_mode(win):
    """双击设窗的老逻辑没坏（标注模式也照样能用）。"""
    _enter_annotate(win)
    t = float(win.current_s_pick) + 1.5
    win._on_double_click_set(t, "start")
    start, end = win.wave_panel.get_window()
    assert start == pytest.approx(t, abs=1e-6)
    assert end > start


# ---------------------------------------------------------------- 键盘
def test_arrows_nudge_current_point_in_annotate_mode(win):
    _enter_annotate(win)
    _focus_outside_text(win)
    assert not win._focus_is_text_editor()
    win.annotate_panel.set_current_point("A")
    win.annotate_panel.set_point("A", 10.0)
    rec = win.current

    _key(win, Qt.Key.Key_Right)
    assert win.annotate_panel.point("A") == pytest.approx(10.01, abs=1e-6)
    _key(win, Qt.Key.Key_Left)
    assert win.annotate_panel.point("A") == pytest.approx(10.00, abs=1e-6)
    _key(win, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert win.annotate_panel.point("A") == pytest.approx(10.10, abs=1e-6)
    # 微调不切记录
    assert win.current is rec


def test_ctrl_arrow_switches_record_in_annotate_mode(win):
    _enter_annotate(win)
    _focus_outside_text(win)
    rec = win.current
    _key(win, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert win.current is not None and win.current.id != rec.id


def test_ctrl_z_undoes_in_annotate_mode(win):
    _enter_annotate(win)
    _focus_outside_text(win)
    win.annotate_panel.set_point("A", 4.0)
    win.annotate_panel.set_point("B", 8.0)
    win.annotate_panel.set_point("B", 9.0)
    assert win.annotate_panel.point("B") == pytest.approx(9.0)
    _key(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert win.annotate_panel.point("B") == pytest.approx(8.0, abs=1e-6)


# ---------------------------------------------------------------- 数值 / 面板
def test_spin_syncs_to_point_and_graphics(win):
    _enter_annotate(win)
    win.annotate_panel.spin_a.setValue(2.5)
    win.annotate_panel.spin_b.setValue(6.5)
    assert win.annotate_panel.point("A") == pytest.approx(2.5)
    assert win.annotate_panel.point("B") == pytest.approx(6.5)
    a, b = win.wave_panel.get_annotation()
    assert a == pytest.approx(2.5) and b == pytest.approx(6.5)


def test_relative_to_s_pick_display(win):
    _enter_annotate(win)
    s = win.current_s_pick
    if s is None:
        pytest.skip("这条记录没有 S 拾取")
    win.annotate_panel.set_point("A", float(s) + 0.23)
    txt = win.annotate_panel.rel_label.text()
    assert "t_pick" in txt and "0.23" in txt


def test_margin_only_for_fast_slow_onset(win):
    _enter_annotate(win)
    panel = win.annotate_panel
    panel.type_combo.setCurrentIndex(_combo_index(panel.type_combo, LABEL_FAST_SLOW))
    assert panel.label_type() == LABEL_FAST_SLOW
    assert panel.margin_spin.isEnabled()
    assert panel.margin_s() == pytest.approx(0.10)     # 默认 0.10 s
    panel.set_point("A", 10.0)
    panel.set_point("B", 12.0)
    d0, d1 = panel.derived_window()
    assert d0 == pytest.approx(9.90, abs=1e-6)
    assert d1 == pytest.approx(12.10, abs=1e-6)

    panel.type_combo.setCurrentIndex(_combo_index(panel.type_combo, LABEL_WINDOW))
    assert not panel.margin_spin.isEnabled()
    d0, d1 = panel.derived_window()
    assert d0 == pytest.approx(10.0, abs=1e-6)
    assert d1 == pytest.approx(12.0, abs=1e-6)


def test_confidence_note_null_controls(win):
    _enter_annotate(win)
    panel = win.annotate_panel
    confs = [panel.conf_combo.itemData(i) for i in range(panel.conf_combo.count())]
    assert confs == [0.9, 0.6, 0.3]                 # v2：0–1 实数
    panel.conf_combo.setCurrentIndex(0)
    panel.note_edit.setText("手动标注：窗口偏晚")
    panel.decision_combo.setCurrentIndex(1)         # 不可用/null
    ann = panel.current_annotation("x|y|STA|base", annotator="tester")
    assert ann.confidence == pytest.approx(0.9)
    assert ann.note == "手动标注：窗口偏晚"
    assert ann.null_flag is True
    panel.decision_combo.setCurrentIndex(0)
    panel.conf_combo.setCurrentIndex(1)


# ---------------------------------------------------------------- 保存 / 撤销
def test_save_annotation_to_store(win):
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()

    store = AnnotationStore(win.cfg.db_path)
    try:
        # v2：record_id 用长血缘目录名重建，按 (站,事件) 找回最新一条
        latest = store.latest_by_record()
        assert len(latest) == 1
        ann = next(iter(latest.values()))
        # v2：record_id 用长血缘目录名重建（real_std_m95|p1+2|BAS|...）
        assert ann.record_id.split("|")[0] == "single" or "|" in ann.record_id
        assert ann.station == rec.station
        assert ann.label_type == LABEL_FAST_SLOW
        assert ann.t_fast == pytest.approx(1.0)
        assert ann.t_slow == pytest.approx(2.0)
        assert ann.annotator == win.cfg.reviewer
    finally:
        store.close()
    # 表格最后一行标上「✓」
    row = win._row_ids.index(rec.id)
    assert win.table.item(row, 9).text() == "✓"


def test_clear_annotation(win):
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    win._clear_annotation()
    store = AnnotationStore(win.cfg.db_path)
    try:
        assert store.latest_by_record() == {}
    finally:
        store.close()
    row = win._row_ids.index(rec.id)
    assert win.table.item(row, 9).text() == "—"


def test_undo_restores_draft(win):
    _enter_annotate(win)
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    win.annotate_panel.set_point("B", 9.0)
    win._undo_annotation()
    assert win.annotate_panel.point("B") == pytest.approx(2.0, abs=1e-6)


def test_undo_removes_saved_annotation(win):
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    win._undo_annotation()
    store = AnnotationStore(win.cfg.db_path)
    try:
        assert store.latest_by_record() == {}
    finally:
        store.close()


def test_existing_annotation_loaded_on_record_switch(win):
    _enter_annotate(win)
    rec0 = win.current
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()

    # 切到另一条
    win.table.selectRow(1)
    assert win.current is not None and win.current.id != rec0.id
    assert win.annotate_panel.point("A") is None
    # 切回来 → 自动载入
    win.table.selectRow(win._row_ids.index(rec0.id))
    assert win.current is not None and win.current.id == rec0.id
    assert win.annotate_panel.point("A") == pytest.approx(1.0)
    assert win.annotate_panel.point("B") == pytest.approx(2.0)


# ---------------------------------------------------------------- 导出
def test_export_annotation_table_csv(win, tmp_path: Path):
    _enter_annotate(win)
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    out = tmp_path / "anno.csv"
    n = win.export_annotation_rows(out, fmt="csv")
    assert n == 1
    text = out.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(text.splitlines()))
    assert len(rows) == 1
    row = rows[0]
    assert row["record_id"].count("|") == 3
    assert row["label_type"] == LABEL_FAST_SLOW
    # 派生窗 = A−margin … B+margin（默认 margin 0.10）
    assert float(row["win_start"]) == pytest.approx(0.90)
    assert float(row["win_end"]) == pytest.approx(2.10)
    assert row["annotator"] == win.cfg.reviewer
    assert row["lineage"] and row["period"]
    assert float(row["s_pick"]) > 0


def test_export_annotation_table_tsv(win, tmp_path: Path):
    _enter_annotate(win)
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    out = tmp_path / "anno.tsv"
    assert win.export_annotation_rows(out, fmt="tsv") == 1
    text = out.read_text(encoding="utf-8")
    header = text.splitlines()[0]
    assert "\t" in header
    assert header.split("\t")[0] == "id"
    assert "record_id" in header.split("\t")


def test_export_only_annotated_records(win, tmp_path: Path):
    _enter_annotate(win)
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    out = tmp_path / "anno.csv"
    assert win.export_annotation_rows(out, fmt="csv") == 1


# ---------------------------------------------------------------- 单条 SAC
def test_open_single_sac(win):
    files = sorted(Path(DEMO_DATA_DIR).glob("*.e"))
    assert files, "demo 数据里没有 SAC"
    rec = win.load_single_sac(files[0])
    assert rec is not None
    assert rec.id.startswith("single|na|")
    assert rec.id.count("|") == 3
    assert rec.id in win.rec_by_id
    assert rec.id in win._row_ids
    # 同级三分量都挂上了
    assert set(rec.paths) <= {"e", "n", "z"}
    assert "e" in rec.paths
    # 已经在库里了 → 再打开同一条不会重复加行
    n_rows = win.table.rowCount()
    win.load_single_sac(files[0])
    assert win.table.rowCount() == n_rows


def test_single_sac_annotation_exports_with_same_id(win, tmp_path):
    """单条 SAC 标注后能导出，且导出的 record_id 与库里一致（不被 core 重算掉）。"""
    files = sorted(Path(DEMO_DATA_DIR).glob("*.e"))
    rec = win.load_single_sac(files[0])
    assert rec is not None
    _enter_annotate(win)
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win.annotate_panel.save_btn.click()
    out = tmp_path / "single.csv"
    n = win.export_annotation_rows(str(out), "csv")
    assert n == 1
    text = out.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(text.splitlines()))
    assert len(rows) == 1
    # v2 的 record_id 按长血缘目录名重建；单条 SAC 无目录 ⇒ single|<period>|STA|base
    assert rows[0]["record_id"].startswith("single|")
    assert rows[0]["station"] == rec.station
    assert rows[0]["basename"]


# ---------------------------------------------------------------- v2.1：三标签 + 无 S
def test_panel_offers_three_label_types(win):
    _enter_annotate(win)
    panel = win.annotate_panel
    types = [panel.type_combo.itemData(i) for i in range(panel.type_combo.count())]
    assert types == ["onset_fast_slow", "energy_span", "window_best"]
    # energy_span：A/B 是能量簇起止，margin 不参与
    panel.type_combo.setCurrentIndex(1)
    assert panel.label_a.text().startswith("能量簇起")
    assert not panel.margin_spin.isEnabled()
    panel.set_point("A", 9.0)
    panel.set_point("B", 9.6)
    assert panel.derived_window() == pytest.approx((9.0, 9.6))
    # 回到 onset：margin 重新生效
    panel.type_combo.setCurrentIndex(0)
    assert panel.margin_spin.isEnabled()


def test_decision_no_s_has_no_window(win):
    _enter_annotate(win)
    panel = win.annotate_panel
    opts = [panel.decision_combo.itemData(i) for i in range(panel.decision_combo.count())]
    assert "no_s" in opts
    panel.set_point("A", 1.0)
    panel.set_point("B", 2.0)
    panel.decision_combo.setCurrentIndex(opts.index("no_s"))
    ann = panel.current_annotation("x|y|STA|base", annotator="tester")
    assert ann.decision == "no_s"
    assert ann.win_start is None and ann.win_end is None


def test_default_window_is_about_1_4s(win):
    """默认窗 = S−0.5 … S+0.9（1.4 s）：窗长是主导误差项，不要用 0.5 s 窗。"""
    _enter_annotate(win)
    win.table.selectRow(0)
    s = win.current.s_pick
    if s is None:
        pytest.skip("demo 首条无 S 拾取")
    a, b = win.wave_panel.get_window()
    assert b - a == pytest.approx(1.4, abs=0.05)


# ---------------------------------------------------------------- 记录级质量（第 4 条需求）
def test_quality_combo_and_split_conf_roundtrip(win, tmp_path: Path):
    _enter_annotate(win)
    panel = win.annotate_panel
    vals = [panel.quality_combo.itemData(i) for i in range(panel.quality_combo.count())]
    assert vals == ["", "good", "weak", "null", "unusable"]
    panel.quality_combo.setCurrentIndex(vals.index("weak"))
    panel.split_conf_spin.setValue(3)
    win._save_annotation()

    out = tmp_path / "q.csv"
    assert win.export_annotation_rows(out, fmt="csv") == 1
    import csv as _csv
    with out.open(encoding="utf-8-sig", newline="") as fh:
        row = next(_csv.DictReader(fh))
    assert row["quality_label"] == "weak"
    assert row["split_confidence"] == "3"
    # 切记录再切回 → 质量档位回填
    win.table.selectRow(1)
    win.table.selectRow(0)
    assert win.annotate_panel.quality_combo.currentData() == "weak"
    assert win.annotate_panel.split_conf_spin.value() == 3


def test_right_panel_can_shrink_to_narrow(win):
    """右栏最小宽度必须足够小，否则左右分隔条往左拖会提前卡住（v0.11 回归）。"""
    from PySide6.QtWidgets import QApplication, QSplitter

    app = QApplication.instance()
    h = [s for s in win.findChildren(QSplitter) if s.orientation().name == "Horizontal"][0]
    right = h.widget(1)
    assert right.minimumSizeHint().width() <= 160, right.minimumSizeHint().width()
    total = sum(h.sizes())
    h.setSizes([total - 220, 220])
    assert h.sizes()[1] <= 260, h.sizes()

    # 标注模式下也不该再被面板顶住
    idx = [win.mode_combo.itemData(i) for i in range(win.mode_combo.count())].index("annotate")
    win.mode_combo.setCurrentIndex(idx)
    win.annotate_panel.setVisible(True)
    app.processEvents()
    total = sum(h.sizes())
    h.setSizes([total - 260, 260])
    assert h.sizes()[1] <= 300, h.sizes()


# ---------------------------------------------------------------- 历史 MFAST 回放（v0.11.4）
def test_history_mfast_shown_without_running_engine(win, tmp_path: Path):
    """有历史 .res 时：选中记录就摆出结果 + 自选窗，且**不**自动跑 EV。"""
    from test_history import _res_line, _write_res

    root = tmp_path / "mfast_in"
    win.cfg.mfast_root = str(root)
    win.cfg.default_window_pre, win.cfg.default_window_post = 0.5, 0.9
    rec = win.records[0]
    _write_res(root, rec.station, f"{rec.event}.1-8.fb1.11月.res", [
        _res_line(rec.event, wbeg=rec.s_pick - 1.4, wend=rec.s_pick - 0.2,
                  phi=42.0, tlag=0.07, band_lo=1.0, band_hi=8.0),
    ])
    win.select_record(rec)
    assert win._history_record_id == rec.id
    rows = win._latest_by_record[rec.id]
    assert rows and rows[0].mode == "history"
    assert win.result_panel.table.rowCount() >= 1
    assert "历史" in win.result_panel.source_label.text()
    assert win.wave_panel._mfast_windows, "历史 MFAST 自选窗应画在波形上"


def test_history_mfast_skips_auto_ev(win, tmp_path: Path):
    """有历史结果时不再自动跑 EV（否则会把 MFAST 结果顶掉）。"""
    from test_history import _res_line, _write_res

    root = tmp_path / "mfast_in"
    win.cfg.mfast_root = str(root)
    rec = win.records[0]
    _write_res(root, rec.station, f"{rec.event}.1-8.fb1.11月.res", [
        _res_line(rec.event, wbeg=rec.s_pick - 1.0, wend=rec.s_pick + 0.4,
                  phi=10.0, tlag=0.05, band_lo=1.0, band_hi=8.0),
    ])
    win.select_record(rec)
    win.auto_ev_check.setChecked(True)
    win._auto_measure()
    assert win._measure_thread is None, "有历史结果时不该启动 EV 线程"


# ==================================================================
# v0.12.0 修复回归（UI 层审查条目）
# ==================================================================
class _FakeSceneEv:
    """够用的 QGraphicsSceneMouseEvent 替身（只给面板用到的几个方法）。"""

    def __init__(self, pos, double: bool = False,
                 mods=Qt.KeyboardModifier.NoModifier):
        self._pos = pos
        self._double = double
        self._mods = mods

    def double(self) -> bool:
        return self._double

    def button(self):
        return Qt.MouseButton.LeftButton

    def scenePos(self):
        return self._pos

    def modifiers(self):
        return self._mods


def test_annotation_column_survives_table_rebuild(win):
    """重建表格后「标注」列仍是 ✓（之前用短 id 查库 ⇒ 恒为「—」）。"""
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 1.0)
    win.annotate_panel.set_point("B", 2.0)
    win._save_annotation()
    win._populate_table()
    row = win._row_ids.index(rec.id)
    assert win.table.item(row, 9).text() == "✓"


def test_annotate_mode_double_click_does_not_auto_measure(win):
    """标注模式双击只改窗，**不**触发自动测量。"""
    calls: list[int] = []
    win._schedule_auto_measure = lambda *a, **k: calls.append(1)  # type: ignore[assignment]
    _enter_annotate(win)
    win._on_double_click_set(3.0, "start")
    assert calls == [], "标注模式双击不该自动测量"
    win.mode_combo.setCurrentIndex(0)
    win._on_double_click_set(3.0, "start")
    assert calls == [1], "测量模式双击仍然要自动测量"


def test_double_click_does_not_emit_extra_single_click(win):
    """双击不能顺手多落一个标注点（单击延迟 200 ms，双击时取消）。"""
    from PySide6.QtCore import QPointF

    hits: list[float] = []
    win.wave_panel.clickedAt.connect(hits.append)
    vb = win.wave_panel.plots["e"].vb
    pos = vb.mapViewToScene(QPointF(12.0, 0.0))
    # 先来一次单击（延迟未到）
    win.wave_panel._on_scene_clicked_single(_FakeSceneEv(pos))
    assert hits == []
    # 紧接着双击 ⇒ 取消那次待发的单击
    win.wave_panel._on_scene_clicked(_FakeSceneEv(pos, double=True))
    assert win.wave_panel._pending_click is None
    win.wave_panel._emit_pending_click()
    assert hits == [], "双击后不该再补一个单击（会多落一个 A/B 点）"


def test_single_click_is_delayed_then_emitted(win):
    """单击延迟到期后才发 clickedAt（延迟判定）。"""
    from PySide6.QtCore import QPointF

    hits: list[float] = []
    win.wave_panel.clickedAt.connect(hits.append)
    vb = win.wave_panel.plots["e"].vb
    pos = vb.mapViewToScene(QPointF(9.0, 0.0))
    win.wave_panel._on_scene_clicked_single(_FakeSceneEv(pos))
    assert hits == [], "单击不能立刻发（要等双击判定）"
    win.wave_panel._emit_pending_click()
    assert len(hits) == 1


def test_same_annotation_compares_all_fields(win):
    """_same_annotation 必须比全字段（否则撤销不回滚「记录级质量」等）。"""
    from swsstudio.core.annotation import Annotation

    a = Annotation(record_id="x", label_type=LABEL_FAST_SLOW, t_fast=1.0, t_slow=2.0,
                   decision="ok", confidence=0.6, quality_label="A", split_confidence=0.5,
                   note="n")
    b = Annotation(record_id="x", label_type=LABEL_FAST_SLOW, t_fast=1.0, t_slow=2.0,
                   decision="ok", confidence=0.6, quality_label="B", split_confidence=0.5,
                   note="n")
    assert MainWindow._same_annotation(a, a) is True
    assert MainWindow._same_annotation(a, b) is False, "quality_label 变了必须判为不同"
    c = Annotation(record_id="x", label_type=LABEL_FAST_SLOW, t_fast=1.0, t_slow=2.0,
                   decision="ok", confidence=0.6, quality_label="A", split_confidence=0.9,
                   note="n")
    assert MainWindow._same_annotation(a, c) is False, "split_confidence 变了必须判为不同"


def test_margin_backfilled_from_stored_annotation(win):
    """core 库里没有 margin 字段 ⇒ 载入已有标注时从已存窗反推回填。"""
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 5.0)
    win.annotate_panel.set_point("B", 6.0)
    win.annotate_panel.margin_spin.setValue(0.25)
    win._save_annotation()
    row = win._row_ids.index(rec.id)
    other = 1 if row == 0 else 0
    win.table.selectRow(other)      # 切走
    win.table.selectRow(row)        # 切回 ⇒ 自动载入已有标注
    assert win.annotate_panel.margin_spin.value() == pytest.approx(0.25, abs=1e-6)
    assert "反推" in win.annotate_panel.margin_hint.text()


def test_undo_stack_keyed_by_canonical_record_id(win):
    """撤销栈用规范长 id（和标注库一致），不能混用 catalog 短 id。"""
    _enter_annotate(win)
    rec = win.current
    win.annotate_panel.set_point("A", 1.0)
    win._save_annotation()
    assert win._anno_key(rec) in win._anno_undo
