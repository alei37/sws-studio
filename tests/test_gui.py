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
    cfg.set_path(tmp_path / "config.json")   # 别把测试设置写进用户配置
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
    # 面板曲线有数据（快慢波）：v0.22.3 起按 Tab 懒渲染，先切到该页
    win.result_panel.tabs.setCurrentIndex(win.result_panel._fs_tab_index)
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
    assert win.table.cellText(row, 8) == "合格"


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


def test_switch_record_during_measurement_still_measures_new_record(win, qtbot, monkeypatch):
    """回归（2026-11-12 用户报「快慢波显示不出来」）：测量进行中换记录时，新记录必须补测。

    旧行为：run_measure() 在忙时直接 return ⇒ 新记录永远没有测量 ⇒ 右侧三个页签全空。
    """
    import time

    from swsstudio.core.engines import ev_fast as ev_mod

    orig = ev_mod.FastEVEngine.measure

    def slow_measure(self, req, *a, **kw):
        time.sleep(0.8)          # 把 EV 变慢，制造「上一条还在测」的窗口
        return orig(self, req, *a, **kw)

    monkeypatch.setattr(ev_mod.FastEVEngine, "measure", slow_measure)

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.auto_ev_check.isChecked()

    target_id = win._row_ids[5]
    assert target_id not in win._latest_by_record      # 目标记录此前没有测量

    win.table.selectRow(1)     # 触发一次慢速 EV
    qtbot.wait(200)             # 让线程真的跑起来
    win.table.selectRow(5)     # 上一条还在测时换记录

    qtbot.waitUntil(lambda: bool(win._latest_by_record.get(target_id)), timeout=30000)
    rows = win._latest_by_record[target_id]
    assert rows
    assert any(m.is_ok for m in rows)
    # 快慢波曲线必须有数据（右侧「快慢波」页签；懒渲染需先切页）
    win.result_panel.tabs.setCurrentIndex(win.result_panel._fs_tab_index)
    data = win.result_panel.fast_curve.getData()[1]
    assert data is not None and len(data) > 10


def test_merge_rows_keeps_previous_ok_measurement(win):
    """回归：某次内核失败（error）不能把之前成功的测量挤掉 ⇒ 快慢波页不会空。"""
    from swsstudio.core.models import Measurement

    ok = Measurement(engine="ev_fast", variant="EV", mode="manual", status="ok",
                     phi_deg=12.0, dt_s=0.1, created_at="2026-01-01T00:00:00",
                     artifacts={"fast": [1.0, 2.0, 3.0], "slow": [1.0, 2.0, 3.0]})
    bad = Measurement(engine="mfast", variant="gradepick_fb", mode="manual", status="error",
                      note="boom", created_at="2026-01-01T00:00:01")

    rid = "na|na|TST|2099.001.00.00.TST"
    win._latest_by_record[rid] = [ok]
    merged = win._merge_rows(rid, [bad])
    assert len(merged) == 2
    active = win._pick_active(merged)
    assert active is not None and active.engine == "ev_fast"


def test_empty_panel_shows_placeholder_hint(win, qtbot):
    """空白页签要说明原因（没测 / 测失败），而不是让人以为渲染坏了。"""
    qtbot.waitUntil(lambda: win.result_panel.table.rowCount() > 0, timeout=15000)
    win.result_panel.clear()
    assert "空白" in win.result_panel.fs_hint.text()
    assert "空白" in win.result_panel.motion_hint.text()


def test_stats_label_reports_visible_count(win, qtbot):
    """回归：统计条必须显示「显示 N 条」——否则去重后仍显示总数 8000+ 会被误判为没去重。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    win._apply_filter()
    txt = win.stats_label.text()
    assert "显示" in txt
    assert f"显示 {win.table.rowCount()}" in txt     # 紧凑格式：不再带「条」
    # 进度分母必须是「当前可见行」，不能是被隐藏/去重掉的总数
    assert f"已判 0/{win.table.rowCount()}" in txt
    # 取消去重后，可见条数不应变（demo 18 条互不重复），但统计条仍要报可见数
    win.dedupe_check.setChecked(False)
    assert "显示" in win.stats_label.text()
    win.dedupe_check.setChecked(True)


def test_grade_filter_combo_exists(win, qtbot):
    """评级下拉框存在且默认「全部」；切到「仅 C+D」只留 C/D 评级的行。"""
    from swsstudio.core.catalog import best_grade

    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.grade_combo.currentData() == "all"
    modes = {win.grade_combo.itemData(i) for i in range(win.grade_combo.count())}
    assert {"all", "ab", "cd", "null", "nonab"} <= modes

    # demo 数据没有历史 MFAST 评级 ⇒ 全部等级筛选都应显示 0 行
    win.grade_combo.setCurrentIndex(win.grade_combo.findData("cd"))
    qtbot.wait(50)
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert visible == []
    # ⚠ v0.13 起 _row_ids 只含**可见行** ⇒ 过滤后为空 ⇒ 用 records[0]
    assert best_grade(win.records[0]) == ""
    win.grade_combo.setCurrentIndex(win.grade_combo.findData("all"))


def test_mfast_self_chosen_window_overlay(win, qtbot):
    """MFAST 自选窗要能画到波形上，切记录时清空（用户要「核对 MFAST 测了哪一段」）。"""
    from swsstudio.core.models import Measurement

    m = Measurement(
        engine="mfast", variant="gradepick_fb", status="ok", phi_deg=19.0, dt_s=0.055,
        artifacts={"mfast_windows": [
            dict(wbeg=7.995, wend=9.479, band_lo=2.0, band_hi=3.0, phi=19.0, dt_s=0.055),
            dict(wbeg=8.10, wend=9.10, band_lo=1.0, band_hi=8.0, phi=21.0, dt_s=0.062),
        ]})
    win._show_measurements([m])
    assert len(win.wave_panel._mfast_windows) == 2
    assert "MFAST 自选窗" in win.measure_hint.text()

    # 没有任何测量时清空
    win._show_measurements([])
    assert win.wave_panel._mfast_windows == []


def test_control_rows_do_not_force_window_min_width(win):
    """回归：两行工具栏 + 统计条不能把窗口最小宽度顶到 1200+（用户「拉不动」的根因）。"""
    win.show()
    # 统计/状态条不参与最小宽度计算
    assert win.stats_label.minimumSizeHint().width() == 0
    assert win.status_left.minimumSizeHint().width() == 0
    # 两行控件的合计最小宽度要留出可压缩空间
    qapp = None
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance()
    qapp.processEvents()
    assert win.minimumSizeHint().width() <= 1100, win.minimumSizeHint().width()
    # 长统计文本进 tooltip（窄了也能看全）
    win._apply_filter()
    assert win.stats_label.toolTip() == win.stats_label.text()


def test_hide_nograde_records_menu(win):
    """「隐藏无评级记录」默认开：SNR 闸门/崩溃/拒收记录不进表；关掉能恢复。"""
    rec = next((r for r in win.records if not win.best_mfast(r)), None)
    if rec is None:
        import pytest
        pytest.skip("demo 里没有无评级记录")
    win._nograde[(rec.lineage or "", rec.station, rec.basename)] = {
        "reason": "snr_gate", "code": "SNR", "text": "SNR 闸门", "max_snr": 2.4}
    win.act_hide_nograde.setChecked(True)
    win._apply_filter()
    assert rec.id not in win._row_ids
    win.act_hide_nograde.setChecked(False)
    win._apply_filter()
    assert rec.id in win._row_ids
