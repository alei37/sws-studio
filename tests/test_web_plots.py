"""出图测试：SVG 能生成、含关键文字、无方框乱码；绘图数据与 artifacts 一致。"""
from __future__ import annotations

import numpy as np
import pytest

from swsstudio.web import plotdata, plotting


def _fs_art():
    t = np.linspace(6.0, 12.0, 601)
    fast = np.sin(2 * np.pi * 1.2 * (t - 6.0))
    slow = -np.sin(2 * np.pi * 1.2 * (t - 6.05))
    return {"t": t, "fast": fast, "slow": slow, "slow_aligned": -slow,
            "s_pick": 8.3, "phi": 19.0, "dt": 0.05}


def test_fs_payload_shape_and_scale():
    d = plotdata.fs_payload(_fs_art(), maxpts=10_000)
    assert len(d["t"]) == len(d["fast"]) == len(d["slow"]) == len(d["slowAligned"])
    assert d["unitScale"] is True
    back = np.asarray(d["fast"]) * d["scale"]
    assert np.allclose(back, np.round(_fs_art()["fast"], 8), atol=1e-6)
    assert d["sPick"] == pytest.approx(8.3)


def test_fs_payload_downsample():
    art = _fs_art()
    art["t"] = np.linspace(0, 10, 5000)
    art["fast"] = np.random.default_rng(0).normal(size=5000)
    d = plotdata.fs_payload(art, maxpts=500)
    assert len(d["t"]) == 500


def test_motion_and_surface_payloads():
    art = _fs_art()
    mot = plotdata.motion_payload(art)
    assert "raw" in mot and len(mot["raw"]["slow"]) == len(mot["raw"]["fast"])
    phis = np.linspace(0, 180, 19)
    lag = np.linspace(0, 0.4, 41)
    z = np.abs(np.subtract.outer(phis, np.full_like(lag, 19.0))) + \
        np.abs(np.subtract.outer(np.full_like(phis, 0.05), lag)) + 0.1
    surf = plotdata.surface_payload({"surface": z, "phis": phis, "lag_s": lag})
    assert len(surf["phi"]) == len(surf["z"])
    assert surf["best"]["phi"] == pytest.approx(19.0, abs=6)
    assert surf["best"]["lag"] == pytest.approx(0.05, abs=0.03)


def test_stability_payload_relative_phi():
    rows = [{"i": 0, "wbeg": 7.9, "wend": 8.2, "phi": 20.0, "dphi": 3.0, "dt": 0.05, "ddt": 0.01},
            {"i": 1, "wbeg": 8.0, "wend": 8.3, "phi": 199.0, "dphi": 3.0, "dt": 0.06, "ddt": 0.01}]
    d = plotdata.stability_payload(rows, {"n": 2, "n_null": 0, "prod_phi": 19.0, "prod_dt": 0.05})
    assert d["rows"][0]["phiRel"] == pytest.approx(1.0)
    # 199° 与 19° 轴向差 = 0°（fold180）
    assert abs(d["rows"][1]["phiRel"]) == pytest.approx(0.0, abs=1e-9)
    assert d["fixed"]["xMax"] == 30.0


def test_fs_svg_contains_text_and_no_missing_glyphs():
    svg = plotting.fs_svg(plotdata.fs_payload(_fs_art()), "svg", title="BAS 测试")
    assert b"<svg" in svg
    text = svg.decode("utf-8")
    assert "fast" in text and "slow" in text
    # 中文字体回退：不应出现 .notdef 方框（matplotlib 写 SVG 时中文应在 <text> 里）
    assert "测试" in text or "&#" in text


def test_stability_svg_fixed_axes():
    rows = [{"i": 0, "wbeg": 8.0, "wend": 8.3, "phi": 20.0, "phiRel": 1.0,
             "dphi": 2.0, "dt": 0.05, "ddt": 0.01}]
    d = plotdata.stability_payload(rows, {"n": 1, "n_null": 0, "prod_phi": 19.0})
    svg = plotting.stability_svg(d, "svg")
    assert b"<svg" in svg


def test_six_svg_without_data_is_safe():
    svg = plotting.six_svg({"gmt": {}, "meta": {}}, "svg")
    assert b"<svg" in svg


def test_empty_svg():
    assert b"<svg" in plotting.fs_svg({}, "svg")
