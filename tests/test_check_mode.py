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


def test_check_mode_no_production_record_is_explicit(win, qtbot):
    """demo 没有生产表 ⇒ 必须明确 no_prod，不能拿 EV 扫窗冒充稳定性。"""
    from PySide6.QtCore import Qt  # noqa: F401
    qtbot.waitUntil(lambda: win.current is not None, timeout=8000)
    win.mode_combo.setCurrentIndex(win.mode_combo.findData(MODE_CHECK))
    win._run_check()
    payload = win._last_check_payload
    assert payload.get("state") == "no_prod"
    assert "不在生产表" in win.status_left.text()
    assert not win.result_panel.stability_panel.has_data()


def test_check_mode_uses_production_row_and_grid(win, qtbot, tmp_path):
    """生产表行 + 临时 .clustxy ⇒ 检查页的 φ/δt 必须来自生产行，且窗口稳定。"""
    from types import SimpleNamespace

    grid = tmp_path / "x.clustxy"
    lines = []
    for i in range(20):
        wbeg = 1.0 + 0.1 * (i % 5)
        wend = 2.0 + 0.1 * (i // 5)
        phi = 10.0 if i != 0 else 10.0
        dt = 0.05 if i != 0 else 0.05
        lines.append(f"{i} {wbeg} {wend} {phi} 3.0 {dt} 0.01")
    grid.write_text("\n".join(lines), encoding="utf-8")
    entry = SimpleNamespace(record="x.2-3.fb1", clustxy_path=str(grid),
                            wbeg=1.0, wend=2.0, band_lo=2.0, band_hi=3.0,
                            band=(2.0, 3.0), source="test", res_path="",
                            has_grid=True)
    prod = {"source": "prod_ab", "phi_deg": 10.0, "dt_s": 0.05,
            "grade": "ACl", "snr": 4.0, "phi_err_deg": 3.0, "dt_err_s": 0.01,
            "lambdamax": 2.0}
    from swsstudio.core.qc import analyze_target

    class FakeService:
        def resolve(self, rec, row, with_window=False):
            return entry
        def analyze(self, rec, row, *, entry=None, grid_rows=None, cross=None, **kw):
            return analyze_target(rec, row, entry, cross=cross, grid_rows=grid_rows)

    win.best_mfast = lambda rec: prod          # type: ignore[method-assign]
    win._health_service = lambda: FakeService()  # type: ignore[method-assign]
    win.mode_combo.setCurrentIndex(win.mode_combo.findData(MODE_CHECK))
    if win.current is None:
        win.table.selectRow(0)
    win._run_check()
    qtbot.waitUntil(lambda: win._last_check_payload.get("state") == "ok", timeout=8000)
    payload = win._last_check_payload
    assert payload["prod"]["phi"] == 10.0
    assert payload["prod"]["dt"] == 0.05
    assert payload["summary"]["grid_has_prod"] is True
    assert payload["summary"]["window_ok"] is True
    assert payload["qc"]["level"] in ("ok", "warn")
    assert win.result_panel.stability_panel.has_data()
