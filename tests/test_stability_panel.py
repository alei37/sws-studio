"""窗口稳定性部件（StabilityPanel）的单元测试。"""
from __future__ import annotations

import pytest

from swsstudio.ui.widgets.stability_panel import StabilityPanel


@pytest.fixture()
def panel(qtbot):
    p = StabilityPanel()
    qtbot.addWidget(p)
    p.resize(480, 520)
    p.show()
    return p


def _rows(n: int = 6) -> list[dict]:
    """造 n 个候选窗（φ 随窗起点线性漂、δt 随窗终点线性漂）。"""
    rows = []
    for i in range(n):
        wbeg = 1.0 + 0.2 * i
        wend = wbeg + 1.4
        rows.append({
            "i": i,
            "wbeg": wbeg,
            "wend": wend,
            "phi": 88.0 + 1.5 * i,
            "dphi": 2.0 + 0.5 * i,
            "dt": 0.30 + 0.02 * i,
            "ddt": 0.01 * i,
        })
    return rows


SUMMARY = {
    "n": 6,
    "n_null": 1,
    "null_frac": 1 / 6,
    "phi_median": 91.5,
    "phi_spread": 3.2,
    "phi_max_pair": 12.4,
    "dt_median": 0.35,
    "dt_spread": 0.02,
    "dt_max_pair": 0.09,
    "prod_phi": 90.0,
    "prod_dt": 0.34,
    "prod_phi_dev": 1.5,
    "prod_dt_dev": 0.01,
    "prod_wbeg": 1.2,
    "prod_wend": 2.6,
    "frac_phi_off30": 0.2,
    "frac_phi_ortho": 0.0,
    "grid_has_prod": True,
    "qc_level": "warn",
    "qc_reasons": ["φ离散 3.2°>3°"],
}


# ---------------------------------------------------------------- ① 有数据
def test_set_data_draws_points_on_both_plots(panel):
    panel.set_data(_rows(), SUMMARY, "MFAST .clustxy（自带 75 窗网格）")

    x_phi, y_phi = panel.scatter_phi.getData()
    x_dt, y_dt = panel.scatter_dt.getData()
    assert len(x_phi) == 6 and len(y_phi) == 6
    assert len(x_dt) == 6 and len(y_dt) == 6
    assert x_phi[0] == pytest.approx(1.0)
    assert y_phi[-1] == pytest.approx(5.5)   # 相对生产 φ=90° 的偏离
    assert x_dt[0] == pytest.approx(2.4)
    assert y_dt[0] == pytest.approx(0.30)
    assert panel.has_data()


def test_summary_text_contains_key_numbers(panel):
    panel.set_data(_rows(), SUMMARY, "MFAST .clustxy（自带 75 窗网格）")
    text = panel.summary_label.text()

    assert "91.5" in text            # φ 圆中位（1 位小数）
    assert "3.2" in text             # φ 离散
    assert "12.4" in text            # φ 两两最大差
    assert "350 ms" in text          # δt 中位（秒 → ms，0 位小数）
    assert "20 ms" in text           # δt 离散
    assert "1.5" in text             # φ 偏离（度）
    assert "10 ms" in text           # δt 偏离（毫秒）
    assert "null 1" in text
    assert "MFAST .clustxy" in text  # 来源


def test_summary_tolerates_missing_keys(panel):
    """summary 缺键 ⇒ 显示「—」，不抛异常。"""
    panel.set_data(_rows(), {}, "")
    text = panel.summary_label.text()
    assert "—" in text
    assert panel.has_data()


# ---------------------------------------------------------------- ② 空态
def test_clear_resets_to_empty_state(panel):
    panel.set_data(_rows(), SUMMARY, "MFAST .clustxy")
    assert panel.has_data()

    panel.clear()

    assert not panel.has_data()
    assert len(panel.scatter_phi.getData()[0]) == 0
    assert len(panel.scatter_dt.getData()[0]) == 0
    assert panel.empty_phi_text.isVisible()
    assert panel.empty_dt_text.isVisible()
    assert panel.summary_label.text() == ""
    assert not panel.prod_phi_line.isVisible()
    assert not panel.prod_dt_line.isVisible()
    assert len(panel.prod_window_phi.getData()[0]) == 0
    assert len(panel.prod_window_dt.getData()[0]) == 0
    assert not panel.verdict_label.isVisible()


def test_set_data_hides_placeholders(panel):
    panel.set_data(_rows(), SUMMARY, "x")
    assert not panel.empty_phi_text.isVisible()
    assert not panel.empty_dt_text.isVisible()


# ---------------------------------------------------------------- ③ 参考线
def test_production_reference_lines_are_drawn(panel):
    panel.set_data(_rows(), SUMMARY, "MFAST .clustxy")

    assert panel.prod_phi_line.isVisible()
    assert panel.prod_dt_line.isVisible()
    # φ 图改成「相对生产解」轴 ⇒ 生产参考线固定在 0
    assert panel.prod_phi_line.value() == pytest.approx(0.0)
    assert panel.prod_dt_line.value() == pytest.approx(0.34)
    # 生产窗星标落在 (prod_wbeg, 0) / (prod_wend, prod_dt)
    assert panel.prod_window_phi.getData()[0][0] == pytest.approx(1.2)
    assert panel.prod_window_phi.getData()[1][0] == pytest.approx(0.0)
    assert panel.prod_window_dt.getData()[0][0] == pytest.approx(2.6)
    assert panel.prod_window_dt.getData()[1][0] == pytest.approx(0.34)
    # 参考线确实挂在各自的 plot 上
    assert panel.prod_phi_line in panel.p_phi.items
    assert panel.prod_dt_line in panel.p_dt.items


def test_reference_lines_hidden_without_prod_values(panel):
    panel.set_data(_rows(), {"n": 6}, "")
    assert not panel.prod_phi_line.isVisible()
    assert not panel.prod_dt_line.isVisible()
    assert len(panel.prod_window_phi.getData()[0]) == 0
    assert len(panel.prod_window_dt.getData()[0]) == 0
    assert not panel.verdict_label.isVisible()


# ---------------------------------------------------------------- ④ 边界
def test_empty_rows_and_summary_do_not_raise(panel):
    panel.set_data([], {}, "")
    assert not panel.has_data()
    assert panel.empty_phi_text.isVisible()

    panel.set_data(None, None, None)
    assert not panel.has_data()


def test_rows_with_missing_values_are_skipped(panel):
    rows = _rows(3)
    rows[1]["phi"] = None      # φ 缺失 ⇒ φ 图不画这个点
    rows[2]["dt"] = None       # δt 缺失 ⇒ δt 图不画这个点
    panel.set_data(rows, SUMMARY, "x")

    x_phi, _ = panel.scatter_phi.getData()
    x_dt, _ = panel.scatter_dt.getData()
    assert len(x_phi) == 2
    assert len(x_dt) == 2


def test_tooltip_mentions_window_end_and_dt(panel):
    """散点 tooltip 要给出窗止 / δt / Dφ。"""
    from swsstudio.ui.widgets.stability_panel import _tip_phi

    text = _tip_phi(1.0, 2.0, {"wend": 2.4, "dt": 0.35, "dphi": 2.5, "phi": 92.0})
    assert "窗止" in text and "2.40 s" in text
    assert "350 ms" in text
    assert "2.5°" in text
    assert "φ = 92.0°" in text


def test_verdict_and_axial_relative_plot(panel):
    """轴向角 −7° 与 170° 相差 3°：相对轴必须把它们画在一起，不出现 ±177°。"""
    rows = [{"wbeg": 1.0, "wend": 2.4, "phi": 170.0, "dphi": 2.0, "dt": 0.05, "ddt": 0.01},
            {"wbeg": 1.2, "wend": 2.6, "phi": -7.0, "dphi": 2.0, "dt": 0.05, "ddt": 0.01}]
    summary = dict(SUMMARY, prod_phi=-7.0)
    panel.set_data(rows, summary, "x")
    _, y = panel.scatter_phi.getData()
    assert min(y) == pytest.approx(-3.0)
    assert max(y) == pytest.approx(0.0)
    assert "可疑" in panel.verdict_label.text()


def test_stability_axes_are_fixed(qtbot):
    """检查 MFAST 的稳定性图：鼠标不可缩放/平移，换数据坐标范围不变。"""
    from swsstudio.ui.widgets.stability_panel import StabilityPanel

    panel = StabilityPanel()
    qtbot.addWidget(panel)
    assert panel.p_phi.vb.state["mouseEnabled"] == [False, False]
    assert panel.p_dt.vb.state["mouseEnabled"] == [False, False]
    rows = [{"i": i, "wbeg": 8.0 + 0.1 * i, "wend": 9.4 + 0.1 * i,
             "phi": 20.0, "dphi": 2.0, "dt": 0.1, "ddt": 0.01}
            for i in range(20)]
    panel.set_data(rows, {"prod_phi": 20.0, "prod_dt": 0.1}, "x")
    r1 = panel.p_phi.viewRange()
    panel.set_data([{"i": 1, "wbeg": 2.0, "wend": 3.0, "phi": -80.0,
                     "dphi": 1.0, "dt": 0.9, "ddt": 0.01}],
                   {"prod_phi": -80.0, "prod_dt": 0.9}, "y")
    r2 = panel.p_phi.viewRange()
    assert r1 == r2
    assert r2[0][0] <= 0.0 and r2[0][1] >= 30.0
