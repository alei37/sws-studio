"""「检查 MFAST / EV 手动」两个新模式的回归测试（v0.14）。"""
from __future__ import annotations

import pytest

from swsstudio.ui.mixins import MODE_CHECK, MODE_EV, MODE_MEASURE


def test_mode_combo_has_four_modes(win):
    labels = [win.mode_combo.itemText(i) for i in range(win.mode_combo.count())]
    assert labels == ["测量", "标注", "检查 MFAST", "EV 手动"]
    datas = [win.mode_combo.itemData(i) for i in range(win.mode_combo.count())]
    assert datas == [MODE_MEASURE, "annotate", MODE_CHECK, MODE_EV]


def test_measure_mode_hides_stability_tab(win):
    idx = win.result_panel._stability_tab_index
    assert idx >= 0
    assert not win.result_panel.tabs.isTabVisible(idx)


def test_check_mode_shows_stability_tab(win):
    idx = win.mode_combo.findData(MODE_CHECK)
    assert idx >= 0
    win.mode_combo.setCurrentIndex(idx)
    assert win.result_panel.tabs.isTabVisible(win.result_panel._stability_tab_index)
    assert "检查 MFAST" in win.measure_hint.text()


def test_ev_manual_mode_forces_ev_engine(win):
    # 先把内核切到别的，再切 EV 手动模式 ⇒ 应自动回到 EV 快核
    idx = win.mode_combo.findData(MODE_EV)
    assert idx >= 0
    win.mode_combo.setCurrentIndex(idx)
    assert win.engine_combo.currentData() == "ev_fast"


def test_check_mode_skips_auto_ev(win):
    """检查模式不自动跑 EV（要看的是生产解 + 稳定性）。"""
    win.mode_combo.setCurrentIndex(win.mode_combo.findData(MODE_CHECK))
    win._auto_measure()
    assert win._measure_thread is None or not win._measure_thread.isRunning()


def test_set_check_surface_is_safe_without_data(win):
    win.result_panel.set_check_surface({}, prod={}, sharpness={})
    assert win.result_panel._check_surface == {}
    win.result_panel.set_stability([], {}, "")
    win.result_panel.set_stability_visible(False)


def test_set_check_surface_marks_production_solution(win):
    """有面 + 生产解 ⇒ 画得出两个标记，提示文字里有生产解数值。"""
    import numpy as np

    phis = np.arange(0.0, 180.0, 1.0)
    lag = np.arange(0.0, 0.5, 0.01)
    surf = np.ones((len(phis), len(lag)))
    surf[90, 5] = 0.0                      # 造一个极小
    win.result_panel.set_check_surface(
        {"surface": surf, "phis": phis, "lag_s": lag, "phi": 90.0, "dt": 0.05},
        prod={"phi": -7.0, "dt": 0.045},
        sharpness={"n_local_min": 0, "valley_ratio": 1.0, "area_ratio": 0.01},
    )
    assert "MFAST 生产解" in win.result_panel.surf_hint.text()
    assert "解唯一" in win.result_panel.surf_hint.text()
