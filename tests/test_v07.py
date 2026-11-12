"""v0.7 新功能的回归测试：双击设窗 / 配置自动保存 / 导出当前视图 / 新审核表匹配。"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from swsstudio.config import AppConfig, DEMO_DATA_DIR  # noqa: E402
from swsstudio.core.queue import load_queue, normalize_record  # noqa: E402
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


def test_double_click_sets_window_start(win, qtbot):
    """双击波形 → 设置窗起点（并保持 end > start）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.current is not None
    start0, end0 = win.wave_panel.get_window()
    t = float(win.current_s_pick) + 1.234
    win._on_double_click_set(t, "start")
    start1, end1 = win.wave_panel.get_window()
    assert start1 == pytest.approx(t, abs=1e-6)
    assert end1 > start1
    # 双击终点同样可用
    t2 = t + 2.0
    win._on_double_click_set(t2, "end")
    start2, end2 = win.wave_panel.get_window()
    assert end2 == pytest.approx(t2, abs=1e-6)
    assert end2 > start2


def test_config_save_roundtrip(win, qtbot, tmp_path: Path):
    """改设置 → 保存 → 重新 load 出来一致。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    # ⚠ PySide6 6.9.2 的 findData 对「模块级常量 tuple」不可靠（返回 -1）⇒ 用下标比较
    idx = next((i for i in range(win.band_combo.count())
                if tuple(win.band_combo.itemData(i)) == (2.0, 10.0)), 0)
    win.band_combo.setCurrentIndex(idx)
    win.tlag_spin.setValue(0.75)
    path = win._save_config(silent=True)
    assert path is not None and Path(path).exists()
    again = AppConfig.load(path)
    assert again.tlag_max == pytest.approx(0.75)
    assert tuple(again.default_band) == (2.0, 10.0)
    assert again.last_dataset in ("demo", "config")


def test_export_view_csv_writes_visible_rows(win, qtbot, tmp_path: Path, monkeypatch):
    """导出当前视图：只导**可见**的行，含判定与测量列。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    out = tmp_path / "view.csv"

    def _fake_dialog(*args, **kwargs):
        return str(out), "CSV (*.csv)"

    monkeypatch.setattr("swsstudio.ui.main_window.QFileDialog.getSaveFileName",
                        staticmethod(_fake_dialog))
    win.export_view_csv()
    assert out.exists()
    with out.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert len(rows) == len(visible)
    assert "record_id" in rows[0] and "decision" in rows[0]
    assert rows[0]["record_id"].count("|") == 3


def test_new_review_index_format_matches(tmp_path: Path):
    """新审核表（record 带 .fb1 与频带、无 _period 列）也要能归一化 + 载入。"""
    assert normalize_record("2023.334.16.24.BAS.2-3.fb1") == "2023.334.16.24.BAS"
    header = ["lineage", "station", "event", "record", "phi_deg", "dt_s", "grade", "review"]
    row = ["real", "BAS", "2023.334.16.24.BAS", "2023.334.16.24.BAS.2-3.fb1",
           "19.0", "0.055", "ACl", ""]
    p = tmp_path / "review_index.tsv"
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerow(row)
    items = load_queue(p)
    assert len(items) == 1
    it = items[0]
    assert it.station == "BAS"
    assert it.record == "2023.334.16.24.BAS"
    assert it.lineage == "real"


def test_temp_config_saves_next_to_its_db(tmp_path: Path):
    """回归：临时库（自检脚本）写配置时**不能**覆盖用户的 ~/.config/swsstudio/config.json。"""
    cfg = AppConfig(db_path=str(tmp_path / "r.sqlite"), cache_dir=str(tmp_path / "cache"))
    assert cfg.config_path.parent == tmp_path
    p = cfg.save()
    assert p == tmp_path / "config.json"
    assert p.exists()
    # 显式 load 也把落盘位置记下来
    again = AppConfig.load(p)
    assert again.config_path == p


def test_current_record_follows_filter(win, qtbot):
    """回归：当前记录被过滤/去重隐藏后，右侧面板要自动跟到第一条可见记录。

    否则标题里的「历史 MFAST」会停在一条看不见的记录上（同事件另一条血缘），
    与表格里可见行的评级对不上。
    """
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    # 找两行不同台站的记录
    r0, r1 = None, None
    for rid in win._row_ids:
        sta = win.rec_by_id[rid].station
        if r0 is None:
            r0 = (rid, sta)
        elif sta != r0[1]:
            r1 = (rid, sta)
            break
    assert r0 and r1, "demo 数据里应有两个不同台站的记录"
    win.table.selectRow(win._row_ids.index(r0[0]))
    win._apply_filter()
    assert win.current is not None and win.current.id == r0[0]

    # 只留另一个台站 ⇒ 当前记录被隐藏
    win.filter_edit.setText(r1[1])
    win._apply_filter()
    assert win.current is not None
    assert win.current.id != r0[0]
    row = win._row_ids.index(win.current.id)
    assert not win.table.isRowHidden(row)

    # 兜底：直接藏掉当前行后调用也能切走
    win.table.setRowHidden(win._row_ids.index(win.current.id), True)
    win._ensure_current_visible()
    row = win._row_ids.index(win.current.id)
    assert not win.table.isRowHidden(row)
