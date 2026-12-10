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
