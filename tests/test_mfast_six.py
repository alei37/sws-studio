"""MFAST 原生六联图：定位 / 栅格化 / 面板切换。"""
from __future__ import annotations

from pathlib import Path

import pytest

from swsstudio.core.mfast_six import render_six_png, six_ps_path

RES = Path("/mnt/wdblue3t/mfast_in/nlloc/BAS/"
           "2023.334.16.24.BAS.2-3.fb1.11月.res")


def test_six_ps_path():
    ps = six_ps_path(RES)
    if ps is None:
        pytest.skip("本机无 all6 PS")
    assert ps.name.startswith("all6_") and ps.suffix == ".ps"


@pytest.mark.skipif(not RES.exists(), reason="本机无 MFAST 输出")
def test_render_six_png_and_cache(tmp_path):
    png = render_six_png(RES, tmp_path)
    if png is None:
        pytest.skip("没有 Ghostscript")
    assert png.is_file() and png.stat().st_size > 10_000
    assert render_six_png(RES, tmp_path) == png      # 第二次命中缓存


def test_stability_panel_switches_to_native_image(qtbot, tmp_path):
    from swsstudio.ui.widgets.stability_panel import StabilityPanel

    png = render_six_png(RES, tmp_path)
    if png is None:
        pytest.skip("没有可渲染的六联图")
    panel = StabilityPanel()
    qtbot.addWidget(panel)
    panel.set_mfast_six_image(png)
    assert panel.six_scroll.isHidden() is False
    assert panel.glw.isHidden() is True
    panel.set_mfast_six_image(None)
    assert panel.six_scroll.isHidden() is True
    assert panel.glw.isHidden() is False


RES2 = Path("/mnt/wdblue3t/mfast_in/nlloc/BAS/"
            "2023.334.16.24.BAS.2-3.fb1.11月.res")


@pytest.mark.skipif(not RES2.exists(), reason="本机无 MFAST 输出")
def test_load_panels_and_native_widget(qtbot):
    from swsstudio.core.catalog import scan_workspace
    from swsstudio.core.mfast_panels import load_panels
    from swsstudio.ui.widgets.mfast_six_panel import MfastSixPanel

    recs, _ = scan_workspace(["/mnt/wdblue3t/cut_m95"],
                             mfast_root="/mnt/wdblue3t/mfast_in")
    rec = next((r for r in recs
                if r.event == "2023.334.16.24.BAS" and r.lineage == "real"), None)
    if rec is None:
        pytest.skip("本机无该记录")
    data = load_panels(rec, {"band": [2, 3], "phi": 19.0, "dt": 0.055,
                             "grade": "ACl"}, "/mnt/wdblue3t/mfast_in")
    assert data and data.get("sf") is not None and data.get("clustxy") is not None
    panel = MfastSixPanel()
    qtbot.addWidget(panel)
    panel.set_data(data)
    assert len(panel.fig.axes) >= 8        # fs 4 + error + wind 2 + clusters + raw + rt
