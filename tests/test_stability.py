"""窗口稳定性 + EV 兜底测试：.clustxy 解析、圆统计、稳定性汇总、EV 合成恢复。

不依赖 GUI、不写用户配置（导入链 models→preprocess→engines 不碰 config）。
真实数据用例（``.clustxy`` 目录没挂载时自动 skip）。
"""
from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
import pytest

from swsstudio.core.models import Waveform
from swsstudio.core.stability import (
    CLUSTXY_COLS,
    circ_max_pairwise_deg,
    circ_median_deg,
    circ_spread_deg,
    ev_solution,
    find_clustxy,
    fold180,
    read_clustxy,
    summarize_windows,
    surface_sharpness,
    sweep_windows,
)
from swsstudio.tools.make_demo import synthetic_record

#: snr2 新跑口径的生产目录（.clustxy 逐窗真值表）
REAL_ROOT = Path("/mnt/wdblue3t/mfast_in_snrmax2")
REAL_CLUSTXY = REAL_ROOT / "real/BAS/2023.334.16.24.BAS.0.8-6.fb2.clustxy"


def _waveform(phi_deg: float, dt_s: float, snr: float = 100.0, seed: int = 0) -> Waveform:
    """合成一条「慢波延迟 δ 的线偏振」记录（同 tests/test_engines.py 的口径）。"""
    rng = np.random.default_rng(seed)
    tr = synthetic_record(phi_deg, dt_s, snr, rng)
    return Waveform(fs=100.0, e=tr["e"], n=tr["n"], z=tr["z"], t0=0.0,
                    sac_meta={"t5": 8.0, "t0": 8.0, "b": 0.0, "e": 59.99})


def _row(i: int, phi: float, dphi: float | None, dt: float | None) -> dict:
    return {"i": i, "wbeg": 0.0, "wend": 1.0, "phi": phi,
            "dphi": dphi, "dt": dt, "ddt": 0.01}


# ------------------------------------------------------------ .clustxy 读取
def test_read_clustxy_real_file():
    """解析生产 .clustxy：75 窗 × 7 列，数值合理。"""
    if not REAL_CLUSTXY.exists():
        pytest.skip("真实 .clustxy 不在（snr2 目录未挂载）")
    rows = read_clustxy(str(REAL_CLUSTXY))
    assert len(rows) == 75
    assert set(rows[0].keys()) == set(CLUSTXY_COLS)
    assert [r["i"] for r in rows] == list(range(1, 76))
    for r in rows:
        assert r["wend"] > r["wbeg"], "窗终点必须晚于窗起点"
        assert -180.0 < r["phi"] < 180.0, "φ 落在 ±180 内"
        assert r["dphi"] >= 0.0, "Dφ 非负"
        assert isinstance(r["dt"], float)


def test_read_clustxy_bad_file_is_tolerant(tmp_path):
    """坏行/坏列跳过；文件不存在返回 []（不抛异常）。"""
    p = tmp_path / "bad.clustxy"
    p.write_text(
        "# 注释行\n"
        "1 0.0 1.0 10.0 5.0 0.10 0.01\n"      # 好行
        "2 0.0 1.0\n"                          # 列数不足 → 跳过
        "x y z\n"                              # 解析失败 → 跳过
        "3 0.0 1.0 20.0 5.0 0.20 0.01\n",      # 好行
        encoding="utf-8")
    rows = read_clustxy(str(p))
    assert len(rows) == 2
    assert rows[0]["phi"] == 10.0 and rows[1]["phi"] == 20.0
    assert read_clustxy(str(tmp_path / "nope.clustxy")) == []


def test_find_clustxy_real():
    """按频带找：±10 % 容差；频带对不上宁可返回 None。"""
    if not REAL_ROOT.is_dir():
        pytest.skip("真实 snr2 目录未挂载")
    p = find_clustxy(str(REAL_ROOT), "real", "BAS", "2023.334.16.24.BAS")
    assert p and Path(p).exists()
    p2 = find_clustxy(str(REAL_ROOT), "real", "BAS", "2023.334.16.24.BAS",
                      band=(0.8, 6.0))
    assert p2 and Path(p2).name.endswith("0.8-6.fb2.clustxy")
    assert find_clustxy(str(REAL_ROOT), "real", "BAS", "2023.334.16.24.BAS",
                         band=(20.0, 40.0)) is None
    assert find_clustxy(str(REAL_ROOT), "real", "NOSUCH", "2023.334.16.24.BAS") is None
    assert find_clustxy(str(REAL_ROOT), "nope", "BAS", "2023.334.16.24.BAS") is None


def test_find_clustxy_band_and_latest(tmp_path):
    """band 命中优先；同频带多候选取 mtime 最新。"""
    d = tmp_path / "real" / "BAS"
    d.mkdir(parents=True)
    fb2 = d / "2023.334.16.24.BAS.0.8-6.fb2.clustxy"
    fb3 = d / "2023.334.16.24.BAS.1-5.fb3.clustxy"
    fb2.write_text("1 0 1 10 5 0.1 0.01\n", encoding="utf-8")
    fb3.write_text("1 0 1 10 5 0.1 0.01\n", encoding="utf-8")
    os.utime(fb2, (1000, 1000))
    os.utime(fb3, (2000, 2000))
    p = find_clustxy(str(tmp_path), "real", "BAS", "2023.334.16.24.BAS",
                     band=(0.8, 6.0))
    assert p and p.endswith("0.8-6.fb2.clustxy")
    p = find_clustxy(str(tmp_path), "real", "BAS", "2023.334.16.24.BAS")
    assert p and p.endswith("1-5.fb3.clustxy")          # 不给 band ⇒ mtime 最新
    # 事件名不带台站后缀也要找得到
    p = find_clustxy(str(tmp_path), "real", "BAS", "2023.334.16.24",
                     band=(0.8, 6.0))
    assert p and p.endswith("0.8-6.fb2.clustxy")


# ---------------------------------------------------------------- 圆统计
def test_fold180():
    assert fold180(-10.0) == pytest.approx(170.0)
    assert fold180(190.0) == pytest.approx(10.0)
    assert fold180(90.0) == pytest.approx(90.0)


def test_circ_median_basic():
    """中位型估计（与主项目 mfast_grid_spread.py 逐位一致）：[10,20,30] ⇒ 15。"""
    assert circ_median_deg([10.0, 20.0, 30.0]) == pytest.approx(15.0, abs=0.2)
    assert circ_median_deg([20.0, 30.0]) == pytest.approx(20.0, abs=0.2)


def test_circ_median_across_zero():
    """跨 0/180 的角度：算术平均会给出 80° 这种废值，圆中位必须贴住真值。"""
    m = circ_median_deg([179.0, 1.0, 179.5])
    assert min(abs(m - 180.0), abs(m - 0.0)) < 1.0
    assert abs(float(np.mean([179.0, 1.0])) - m) > 50.0     # 圆中位 ≠ 算术平均


def test_circ_spread_and_max_pairwise():
    assert circ_spread_deg([10.0, 20.0, 30.0]) == pytest.approx(5.0, abs=0.2)
    assert circ_max_pairwise_deg([10.0, 20.0, 30.0]) == pytest.approx(20.0, abs=0.2)
    # 同一根轴的两个表示（179° 与 −1°）⇒ 夹角 0
    assert circ_max_pairwise_deg([179.0, -1.0]) == pytest.approx(0.0, abs=1e-6)
    assert circ_spread_deg([179.0, -1.0]) == pytest.approx(0.0, abs=1e-6)


def test_circ_empty_or_single_returns_nan():
    assert math.isnan(circ_median_deg([]))
    assert math.isnan(circ_spread_deg([10.0]))
    assert math.isnan(circ_max_pairwise_deg([10.0]))
    assert math.isnan(circ_median_deg([None, float("nan")]))


# -------------------------------------------------------------- 稳定性汇总
def test_summarize_windows_keys_null_count_and_prod_dev():
    rows = [
        _row(1, 20.0, 10.0, 0.10),
        _row(2, 30.0, 12.0, 0.20),
        _row(3, 45.0, 95.0, 0.10),      # Dφ ≥ 90 ⇒ null
        _row(4, 50.0, 10.0, 0.0),       # δt ≤ 0 ⇒ null
    ]
    s = summarize_windows(rows, prod_phi=40.0, prod_dt=0.30)
    for k in ("n", "n_null", "null_frac", "phi_median", "phi_spread", "phi_max_pair",
              "dt_median", "dt_spread", "dt_max_pair", "prod_phi", "prod_dt",
              "prod_phi_dev", "prod_dt_dev"):
        assert k in s, f"缺键 {k}"
    assert s["n"] == 4 and s["n_null"] == 2
    assert s["null_frac"] == pytest.approx(0.5)
    # φ/δt 统计只在非 null 窗上做（20°/30° 两窗；圆中位取首个最小点 ⇒ 20°）
    assert s["phi_median"] == pytest.approx(20.0, abs=0.5)
    assert s["phi_spread"] == pytest.approx(5.0, abs=0.5)
    assert s["phi_max_pair"] == pytest.approx(10.0, abs=0.5)
    assert s["dt_median"] == pytest.approx(0.15, abs=1e-6)
    assert s["dt_spread"] == pytest.approx(0.05, abs=1e-6)
    assert s["dt_max_pair"] == pytest.approx(0.10, abs=1e-6)
    # 生产解偏离
    assert s["prod_phi"] == pytest.approx(40.0)
    assert s["prod_dt"] == pytest.approx(0.30)
    assert s["prod_phi_dev"] == pytest.approx(20.0, abs=0.5)
    assert s["prod_dt_dev"] == pytest.approx(0.15, abs=1e-6)


def test_summarize_windows_null_without_dphi():
    """没有 Dφ 时只按 δt ≤ 0 判 null。"""
    rows = [_row(1, 20.0, None, 0.10), _row(2, 30.0, None, -0.01)]
    s = summarize_windows(rows)
    assert s["n"] == 2 and s["n_null"] == 1
    assert s["phi_median"] == pytest.approx(20.0, abs=0.5)


def test_summarize_windows_failed_window_counts_as_null():
    """EV 兜底扫窗里失败的窗（φ/δt 都没有）⇒ 按 null 计，不进统计。"""
    rows = [_row(1, 20.0, None, 0.10),
            {"i": 2, "wbeg": 0.0, "wend": 1.0, "phi": None,
             "dphi": None, "dt": None, "ddt": None}]
    s = summarize_windows(rows)
    assert s["n"] == 2 and s["n_null"] == 1
    assert s["phi_median"] == pytest.approx(20.0, abs=0.5)
    assert s["dt_median"] == pytest.approx(0.10, abs=1e-6)


def test_summarize_windows_empty_and_missing_prod():
    s = summarize_windows([])
    assert s["n"] == 0 and s["n_null"] == 0 and s["null_frac"] == 0.0
    assert s["phi_median"] is None and s["dt_median"] is None
    assert s["prod_phi"] is None and s["prod_dt"] is None
    assert s["prod_phi_dev"] is None and s["prod_dt_dev"] is None


def test_summarize_windows_on_real_file():
    """真实网格：统计量必须自洽（生产解落在网格的 φ/δt 分布里）。"""
    if not REAL_CLUSTXY.exists():
        pytest.skip("真实 .clustxy 不在（snr2 目录未挂载）")
    rows = read_clustxy(str(REAL_CLUSTXY))
    s = summarize_windows(rows)
    assert s["n"] == 75
    assert s["n_null"] + s["n_valid"] == 75
    if s["n_valid"]:
        assert s["phi_median"] is not None and 0.0 <= s["phi_median"] < 180.0
        assert s["phi_max_pair"] is not None and s["phi_max_pair"] <= 90.0
        assert s["dt_median"] is not None and s["dt_median"] >= 0.0


# ------------------------------------------------------------------ EV 兜底
def test_ev_solution_recovers_synthetic():
    wf = _waveform(30.0, 0.2)
    sol = ev_solution(wf, (7.5, 10.0), (1.0, 8.0), 0.5)
    for k in ("phi", "dt", "surface", "phis", "lag_s", "rel_min",
              "rect_before", "rect_after"):
        assert k in sol, f"缺键 {k}"
    dphi = abs(((sol["phi"] - 30.0 + 90.0) % 180.0) - 90.0)
    assert dphi < 4.0, f"φ 误差 {dphi:.2f}°"
    assert abs(sol["dt"] - 0.2) < 0.03, f"δt 误差 {sol['dt'] - 0.2:+.3f}s"
    arr = np.asarray(sol["surface"])
    assert arr.ndim == 2 and arr.size > 0
    assert sol["rect_after"] >= sol["rect_before"]


def test_ev_solution_short_window_raises():
    """窗太短 ⇒ 中文 ValueError（不返回假解）。"""
    wf = _waveform(30.0, 0.2)
    with pytest.raises(ValueError) as ei:
        ev_solution(wf, (7.5, 7.55), (1.0, 8.0), 0.5)
    assert "窗" in str(ei.value)
    with pytest.raises(ValueError) as ei2:
        ev_solution(wf, (7.5, 7.7), (1.0, 8.0), 0.5)
    assert "窗" in str(ei2.value)


# ---------------------------------------------------------------- 面锐度
def test_surface_sharpness_sharp_vs_flat():
    ii, jj = np.meshgrid(np.arange(7), np.arange(7), indexing="ij")
    sharp = 0.1 + 0.1 * ((ii - 3) ** 2 + (jj - 3) ** 2)      # 唯一尖谷
    flat = np.full((9, 9), 1.0)
    flat[2:7, 2:7] = 0.99                                    # 大平台 + 一个浅谷
    flat[4, 4] = 0.98
    s_sh = surface_sharpness(sharp)
    s_fl = surface_sharpness(flat)
    # 尖：除全局极小外没有别的谷；平：一堆等值谷
    assert s_sh["n_local_min"] <= 1
    assert s_fl["n_local_min"] >= 2
    assert s_sh["curvature"] > s_fl["curvature"]
    assert s_sh["area_ratio"] < s_fl["area_ratio"]
    assert s_fl["valley_ratio"] > 1.0


def test_surface_sharpness_empty_or_all_nan():
    z = surface_sharpness([])
    assert z == {"n_local_min": 0, "valley_ratio": 0.0, "curvature": 0.0, "area_ratio": 0.0}
    z2 = surface_sharpness(np.full((3, 3), np.nan))
    assert z2["n_local_min"] == 0 and z2["area_ratio"] == 0.0


# ---------------------------------------------------------------- 扰动扫窗
def test_sweep_windows_shape_and_flags():
    wf = _waveform(45.0, 0.15)
    rows = sweep_windows(wf, (7.5, 10.0), (1.0, 8.0), 0.5,
                         starts=(-0.2, 0.0), ends=(0.0,))
    assert len(rows) == 2
    for r in rows:
        assert r["ok"] is True
        assert r["dphi"] is None and r["ddt"] is None
        assert r["note"] == ""
        assert r["phi"] is not None and r["dt"] is not None
        assert r["wend"] - r["wbeg"] >= 0.3


def test_sweep_windows_skips_too_short_and_reports_failure():
    wf = _waveform(45.0, 0.15)
    # 偏移后窗长 < 0.3 s ⇒ 直接跳过（不产出条目）
    assert sweep_windows(wf, (7.5, 7.6), (1.0, 8.0), 0.5,
                          starts=(-0.2,), ends=(0.0,)) == []
    # 单窗失败不抛：ok=False + note 有消息（倒挂频带 ⇒ 预处理直接报错）
    rows = sweep_windows(wf, (7.5, 10.0), (60.0, 10.0), 0.5,
                          starts=(0.0,), ends=(0.0,))
    assert len(rows) == 1
    assert rows[0]["ok"] is False
    assert rows[0]["note"]
    assert rows[0]["phi"] is None and rows[0]["dt"] is None
