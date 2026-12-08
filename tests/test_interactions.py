"""交互/bug 回归：空数据集、方向键焦点、load_dataset 参数、队列优先筛选、默认窗不被污染。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication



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

    def fake(roots, mfast_root, label, table_tsv=None):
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


# ==================================================================
# v0.12.0 修复回归（UI 层审查条目）
# ==================================================================
def _key_event(key, mods=Qt.KeyboardModifier.NoModifier) -> QKeyEvent:
    return QKeyEvent(QEvent.Type.KeyPress, key, mods)


def test_key_event_in_text_editor_is_not_consumed(win, qtbot):
    """焦点在备注框时按 "1" 必须**放行**给输入框（不能顺手判合格 + 跳下一条）。

    原来用 QShortcut 时：在备注框里按 "1" 直接判合格并跳下一条。
    """
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    before = len(win.reviews)
    win.comment_edit.setFocus()
    QApplication.processEvents()
    assert QApplication.focusWidget() is win.comment_edit
    assert win._handle_key_event(win, _key_event(Qt.Key.Key_1)) is False
    assert len(win.reviews) == before, "文本框里打字不能触发判定"


def test_key_event_in_spinbox_is_not_consumed(win, qtbot):
    """焦点在数字框（QAbstractSpinBox）时方向键必须放行。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    rec = win.current
    win.win_start.setFocus()
    QApplication.processEvents()
    assert win._focus_is_text_editor() is True
    assert win._handle_key_event(win, _key_event(Qt.Key.Key_Right)) is False
    assert win.current is not None and win.current.id == rec.id


def test_key_event_outside_text_editor_is_handled(win, qtbot):
    """焦点不在输入框时快捷键照常生效（"1" = 合格）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    win.annotate_panel.setFocus()
    QApplication.processEvents()
    assert win._focus_is_text_editor() is False
    assert win._handle_key_event(win, _key_event(Qt.Key.Key_1)) is True
    assert len(win.reviews) >= 1


def test_arrow_key_skips_hidden_rows(win, qtbot):
    """过滤后按 → 必须落在**可见**行上（原来会切到表格里看不见的记录）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    win.filter_edit.setText("2025.048.13.00")     # 只留一条
    win._apply_filter()
    visible = [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]
    assert len(visible) == 1
    win.table.selectRow(visible[0])
    qtbot.wait(50)
    win.move_record(1)
    row = win.table.currentRow()
    assert not win.table.isRowHidden(row), "←/→ 不能停在被过滤隐藏的行"
    assert win.current is not None


def test_filter_hiding_everything_clears_current(win, qtbot):
    """一条可见行都没有时必须清掉 current（否则判定作用在看不见的行上）。"""
    qtbot.waitUntil(lambda: win.table.rowCount() == 18, timeout=8000)
    assert win.current is not None
    win.filter_edit.setText("zzz-not-a-station")
    win._apply_filter()
    assert win.current is None
    assert win.current_wf is None
    win.filter_edit.setText("")
    win._apply_filter()


_CLOSE_SCRIPT = r'''
"""关窗时扫描线程还在跑 —— 绝不能 abort（exit 134）。"""
import os, sys, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from swsstudio.ui import workers


def slow_scan(roots, mfast_root, progress=None, all_grades_tsv=None):
    """假装很慢的扫描：每 20 ms 报一次进度（progress 里检查中断）。"""
    for i in range(400):
        time.sleep(0.02)
        if progress is not None:
            progress(i + 1, 400)
    return [], {}


workers.scan_workspace = slow_scan

from swsstudio.config import AppConfig
from swsstudio.ui.main_window import MainWindow

app = QApplication([])
cfg = AppConfig(db_path=sys.argv[1], cache_dir=sys.argv[2],
                data_roots=["/tmp/no-such-root"], mfast_root="/tmp/no-mfast")
cfg.set_path(sys.argv[3])
cfg.ensure_dirs()
w = MainWindow(config=cfg)
w._scan_roots(["/tmp/no-such-root"], None, "test")
w.close()                      # ← 扫描线程还在跑就关窗
del w
app.processEvents()
print("CLOSED-OK")
'''


def test_measure_thread_cancels_request(qtbot):
    """requestInterruption() 必须让内核通过 req.is_cancelled() 看到取消。

    只靠 QThread 的 interruption 标志，MFAST（最长 900 s）根本停不下来；
    这里要求 MeasureThread 额外挂一个 threading.Event。
    """
    from swsstudio.core.engines.base import MeasureRequest
    from swsstudio.ui.workers import MeasureThread

    class _Engine:
        name = "dummy"

        def measure(self, req):  # pragma: no cover - 不会真跑
            return []

    req = MeasureRequest(waveform=None, window=(0.0, 1.0))
    th = MeasureThread(_Engine(), req, "rec-1")
    assert req.cancelled is not None, "MeasureThread 必须给 req 挂取消回调"
    assert req.is_cancelled() is False
    th.requestInterruption()
    assert req.is_cancelled() is True
    assert th.is_cancelled() is True


def test_measure_thread_stops_engine_on_cancel(qtbot):
    """取消后内核循环必须真的退出，且线程不发 ok 信号（窗口可能已经关了）。"""
    import time

    from swsstudio.core.engines.base import MeasureRequest
    from swsstudio.ui.workers import MeasureThread

    class _SlowEngine:
        name = "slow"

        def measure(self, req):
            t0 = time.time()
            while time.time() - t0 < 20.0:
                if req.is_cancelled():
                    return []
                time.sleep(0.01)
            return []

    req = MeasureRequest(waveform=None, window=(0.0, 1.0))
    th = MeasureThread(_SlowEngine(), req, "rec-2")
    seen: list = []
    th.ok.connect(lambda rid, rows: seen.append(rid))
    th.start()
    qtbot.wait(80)
    th.requestInterruption()
    assert th.wait(5000), "取消后线程应很快退出"
    assert seen == [], "取消后不应再发 ok（窗口可能已销毁）"


def test_close_while_scan_thread_running_does_not_abort(tmp_path: Path):
    """扫描线程在跑时关窗：进程不能 abort（exit 134 / QThread: Destroyed...）。"""
    script = tmp_path / "close_during_scan.py"
    script.write_text(_CLOSE_SCRIPT, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script),
         str(tmp_path / "review.sqlite"), str(tmp_path / "cache"),
         str(tmp_path / "config.json")],
        capture_output=True, text=True, timeout=180)
    assert proc.returncode != 134, f"进程 abort 了：\n{proc.stderr[-3000:]}"
    assert "QThread: Destroyed while thread is still running" not in proc.stderr
    assert "CLOSED-OK" in proc.stdout, proc.stdout[-2000:]
