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


# ---------------------------------------------------------------- 2026-12-13 审查回归
def test_mfast_panels_use_production_band(tmp_path):
    """六联图必须用**生产那一行**的 .res/频带。

    ``svc.best(rec)`` 只有 phi_deg/dt_s，没有 file/band ⇒ 直接传给 ``load_panels``
    会退化成「按文件名排序取最后一个」（实测 2249/3635 = 62% 记录取到别的滤波带，
    而表头仍显示生产 φ/δt）。这里用两个同事件不同频带的假文件固定这个差异。
    """
    from swsstudio.core.mfast_panels import base_for_record

    class _Rec:
        station = "BAS"
        event = "2023.334.16.24.BAS"
        lineage = "real"

    d = tmp_path / "real" / "BAS"
    d.mkdir(parents=True)
    want = d / "2023.334.16.24.BAS.0.2-3.fb1.res"
    other = d / "2023.334.16.24.BAS.0.5-5.fb3.res"
    for f in (want, other):
        f.write_text("0.0 1.0 2.0 19.0 10.0 0.055 0.02\n", encoding="utf-8")

    rec = _Rec()
    # 生产表行（有 file/band）：必须命中 0.2-3
    prod = {"file": str(want), "band": [0.2, 3.0], "phi_deg": 19.0, "dt_s": 0.055}
    assert base_for_record(rec, prod, tmp_path).name == "2023.334.16.24.BAS.0.2-3.fb1"

    # 只有表字段（没有 file/band）⇒ 字典序最后一个 = 0.5-5（错的）
    bare = {"phi_deg": 19.0, "dt_s": 0.055, "grade": "ACl"}
    assert base_for_record(rec, bare, tmp_path).name == "2023.334.16.24.BAS.0.5-5.fb3"

    # 生产表行本身**没有** file/band 键（这是根因）——_prod_info 只能给出 phi/dt
    from swsstudio.web.check_service import _prod_info
    info = _prod_info(bare, None)
    assert info["phi"] == 19.0 and abs(info["dt"] - 0.055) < 1e-9
    assert info["band"] is None, "没有 entry 时解析不出频带 —— 所以必须走 prod_band_ctx"


# ---------------------------------------------------------------- 2026-12-13 快慢波出界回归
def test_fs_payload_reports_align_tail():
    """``slow_aligned`` 末尾被 np.interp 夹平的样点数要传出去，否则画出来是假平坦段。"""
    t = np.arange(200, dtype=float) / 100.0
    art = {"t": t, "fast": np.ones(200), "slow": np.ones(200),
           "slow_aligned": np.ones(200), "align_tail": 43}
    d = plotdata.fs_payload(art)
    assert d["alignTail"] == 43, d


def test_fs_normalised_slow_can_exceed_one():
    """只按 |fast| 归一化 ⇒ slow 可以远超 1（实测 3.6 倍）。

    画图端必须按实际最大值定标 + 裁剪，不能写死 ±1（否则曲线画到面板外）。
    这里固定 payload 的口径，防止有人「顺手」改成分母取三者最大。
    """
    n = 100
    art = {"t": np.arange(n, dtype=float) / 100.0,
           "fast": np.full(n, 1.0), "slow": np.full(n, -3.6),
           "slow_aligned": np.full(n, 2.98)}
    d = plotdata.fs_payload(art)
    assert abs(d["scale"] - 1.0) < 1e-9          # 只由 fast 决定
    assert max(abs(v) for v in d["slow"]) > 3.5  # slow 允许 > 1
    assert max(abs(v) for v in d["slowAligned"]) > 2.9
