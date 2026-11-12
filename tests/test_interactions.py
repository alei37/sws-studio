"""交互/bug 回归：空数据集、方向键焦点、load_dataset 参数、队列优先筛选、默认窗不被污染。"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest



def _visible(win) -> int:
    return sum(1 for r in range(win.table.rowCount()) if not win.table.isRowHidden(r))


def test_empty_dataset_clears_current(win, qtbot, tmp_path: Path):
    """扫到空目录后 current 必须是 None —— 否则判定/测量会作用在旧数据集的记录上。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.current is not None
    win._scan_roots([str(tmp_path / "empty")], None, "empty")
    qtbot.waitUntil(lambda: win.table.rowCount() == 0, timeout=8000)
    assert win.current is None
    assert win.current_wf is None
    # 判定按钮此时不应写库
    before = len(win.reviews)
    win.set_decision("pass")
    assert len(win.reviews) == before
    assert "先选择一条记录" in win.status_left.text()


def test_arrow_key_in_spinbox_does_not_switch_record(win, qtbot):
    """窗起止 spin 里按 ←/→ 应该步进数值，不能切记录。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rec = win.current
    win.win_start.setFocus()
    qtbot.wait(50)
    QTest.keyClick(win.win_start, Qt.Key.Key_Right)
    qtbot.wait(200)
    assert win.current.id == rec.id, "焦点在 spin 里时方向键不该切记录"


def test_arrow_key_switches_record_when_focus_elsewhere(win, qtbot):
    """焦点不在输入框时 ←/→ 仍然切记录（原行为）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rec = win.current
    win.table.setFocus()
    qtbot.wait(50)
    QTest.keyClick(win.table, Qt.Key.Key_Down)
    QTest.keyClick(win.table, Qt.Key.Key_Right)
    qtbot.wait(300)
    assert win.current.id != rec.id


def test_load_dataset_respects_argument(win, qtbot, monkeypatch, tmp_path: Path):
    """load_dataset("config") 不能因为下拉框还在 demo 就重复扫 demo。"""
    from swsstudio.config import DEMO_DATA_DIR

    calls: list[list[str]] = []

    def fake(roots, mfast_root, label):
        calls.append(list(roots))

    fake_root = str(tmp_path / "some_root")
    win.cfg.data_roots = [fake_root]
    monkeypatch.setattr(win, "_scan_roots", fake)
    win.dataset_combo.blockSignals(True)
    win.dataset_combo.setCurrentIndex(0)      # 下拉框停在 demo
    win.dataset_combo.blockSignals(False)
    calls.clear()          # 构造时已经扫过一次 demo，不能算进这次
    win.load_dataset("config")
    assert calls, "没有触发扫描"
    assert calls[0] == [fake_root], "传 config 必须扫 cfg.data_roots"


def test_queue_priority_disabled_without_flags(win, qtbot, tmp_path: Path):
    """队列 TSV 没有 _queue 列时，「只看 QUEUE 优先」必须禁用（否则筛出 0 条）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rec = win.records[0]
    q = tmp_path / "q.tsv"
    q.write_text(
        "lineage\tstation\tevent\trecord\treview\n"
        f"{rec.lineage or ''}\t{rec.station}\t{rec.event}\t{rec.event}\t\n",
        encoding="utf-8")
    win.apply_queue(str(q))
    qtbot.wait(100)
    assert not win.queue_priority_check.isEnabled()
    assert not win.queue_priority_check.isChecked()
    assert _visible(win) > 0


def test_collect_settings_does_not_overwrite_window_defaults(win, qtbot):
    """拖窗/标窗后保存设置，不能把 default_window_pre/post 改掉（曾把用户配置写成 0.0）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    pre0, post0 = win.cfg.default_window_pre, win.cfg.default_window_post
    s_pick = win.current_s_pick
    win.wave_panel.set_window(s_pick - 0.6, s_pick + 0.8)   # 随便拖一下
    win._collect_settings()
    assert win.cfg.default_window_pre == pre0
    assert win.cfg.default_window_post == post0
    # 显式动作才改默认窗
    win._remember_current_window()
    assert win.cfg.default_window_pre == pytest.approx(0.6, abs=0.03)
    assert win.cfg.default_window_post == pytest.approx(0.8, abs=0.03)
