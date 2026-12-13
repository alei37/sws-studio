"""历史 MFAST 回放测试：从盘上 ``.res`` 直接读出窗/φ/δt（不重跑 MFAST）。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from swsstudio.core.history import (build_measurements, find_rows, lineage_dir_name,
                                    station_dir, summarize)
from swsstudio.core.models import Waveform, iso_now

NCOL = 40


def _res_line(record: str, *, wbeg: float, wend: float, phi: float, tlag: float,
              band_lo: float, band_hi: float, grade: str = "ACl", snr: float = 6.5) -> str:
    parts = [""] * NCOL
    parts[0] = record
    parts[15] = f"{wbeg:.4f}"
    parts[16] = f"{wend:.4f}"
    parts[19] = f"{snr:.2f}"
    parts[20] = f"{tlag:.4f}"
    parts[21] = "0.0060"
    parts[22] = f"{phi:.2f}"
    parts[23] = "8.00"
    parts[30] = grade
    parts[31] = f"{band_lo:.1f}"
    parts[32] = f"{band_hi:.1f}"
    parts[39] = f"{wbeg:.4f}"
    return ",".join(parts)


def _write_res(root: Path, station: str, name: str, lines: list[str]) -> Path:
    d = root / "real" / station
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def _waveform(fs: float = 100.0, dur: float = 20.0) -> Waveform:
    t = np.arange(int(fs * dur)) / fs
    sig = np.exp(-((t - 9.0) ** 2) / 0.02) * np.sin(2 * np.pi * 4 * (t - 9.0)) * 500
    e = sig * np.cos(np.deg2rad(20.0))
    n = sig * np.sin(np.deg2rad(20.0))
    z = 0.2 * sig
    return Waveform(fs=fs, e=e, n=n, z=z, t0=0.0, sac_meta={})


def test_lineage_and_station_dir(tmp_path: Path):
    assert lineage_dir_name("real_std_m95") == "real"
    assert lineage_dir_name("nlloc_std_m95") == "nlloc"
    assert lineage_dir_name("velest") == "velest"
    assert lineage_dir_name(None) == "real"
    assert station_dir(tmp_path, "real_std_m95", "BAS") == tmp_path / "real" / "BAS"


def test_find_rows_parses_res(tmp_path: Path):
    rec = "2023.334.16.24.BAS"
    _write_res(tmp_path, "BAS", f"{rec}.2-3.fb1.11月.res", [
        _res_line(rec, wbeg=8.00, wend=9.48, phi=19.0, tlag=0.055,
                  band_lo=2.0, band_hi=3.0),
    ])
    rows = find_rows(tmp_path, "real", "BAS", rec)
    assert len(rows) == 1
    r = rows[0]
    assert r["phi"] == pytest.approx(19.0)
    assert r["tlag"] == pytest.approx(0.055)
    assert (r["wbeg"], r["wend"]) == pytest.approx((8.00, 9.48))
    assert (r["band_lo"], r["band_hi"]) == pytest.approx((2.0, 3.0))
    assert r["grade"] == "ACl"
    assert r["lineage"] == "real"
    assert r["ddt"] == pytest.approx(0.006)


def test_find_rows_falls_back_to_other_lineage(tmp_path: Path):
    rec = "2024.100.01.02.LMG"
    _write_res(tmp_path, "LMG", f"{rec}.1-8.fb1.04月.res", [
        _res_line(rec, wbeg=3.0, wend=4.4, phi=77.0, tlag=0.12, band_lo=1.0, band_hi=8.0,
                  grade="BCl"),
    ])
    # 请求 nlloc 血缘，但只有 real 目录有结果 ⇒ 回退到别的血缘
    rows = find_rows(tmp_path, "nlloc_std_m95", "LMG", rec)
    assert [r["grade"] for r in rows] == ["BCl"]
    assert rows[0]["lineage"] == "real"


def test_find_rows_empty_when_absent(tmp_path: Path):
    assert find_rows(tmp_path, "real", "ZZZ", "2025.001.00.00.ZZZ") == []


def test_build_measurements_makes_artifacts(tmp_path: Path):
    rec = "2023.334.16.24.BAS"
    _write_res(tmp_path, "BAS", f"{rec}.2-3.fb1.11月.res", [
        _res_line(rec, wbeg=8.0, wend=9.5, phi=19.0, tlag=0.055, band_lo=2.0, band_hi=3.0),
        _res_line(rec, wbeg=8.1, wend=9.6, phi=21.0, tlag=0.050, band_lo=2.0, band_hi=6.0,
                  grade="CCl", snr=3.2),
    ])
    wf = _waveform()
    ms = build_measurements(wf, find_rows(tmp_path, "real", "BAS", rec))
    assert len(ms) == 2
    assert ms[0].grade == "ACl"          # A 级排前面
    m = ms[0]
    assert m.mode == "history" and m.status == "ok"
    assert m.window == pytest.approx((8.0, 9.5))
    assert m.phi_deg == pytest.approx(19.0) and m.dt_s == pytest.approx(0.055)
    art = m.artifacts
    for key in ("t", "fast", "slow", "slow_aligned", "e_rec", "n_rec", "mfast_windows"):
        assert key in art, key
    assert len(art["fast"]) == len(art["t"]) > 100
    win = art["mfast_windows"][0]
    assert (win["wbeg"], win["wend"]) == pytest.approx((8.0, 9.5))
    assert win["band_lo"] == pytest.approx(2.0)
    assert m.runtime_s == 0.0        # 回放不计耗时（没有真正计算）


def test_build_measurements_skips_rows_without_grade(tmp_path: Path):
    rec = "2023.001.00.00.TST"
    _write_res(tmp_path, "TST", f"{rec}.2-3.fb1.01月.res", [
        _res_line(rec, wbeg=5.0, wend=6.4, phi=10.0, tlag=0.03, band_lo=2.0, band_hi=3.0,
                  grade=""),
    ])
    wf = _waveform()
    assert build_measurements(wf, find_rows(tmp_path, "real", "TST", rec)) == []


def test_summarize_mentions_best_grade(tmp_path: Path):
    rec = "2023.334.16.24.BAS"
    _write_res(tmp_path, "BAS", f"{rec}.2-3.fb1.11月.res", [
        _res_line(rec, wbeg=8.0, wend=9.5, phi=19.0, tlag=0.055, band_lo=2.0, band_hi=3.0),
    ])
    txt = summarize(find_rows(tmp_path, "real", "BAS", rec))
    assert "历史 MFAST" in txt and "ACl" in txt and "19.0" in txt and "55" in txt
    assert summarize([]) == ""


def test_build_measurements_puts_production_row_first(tmp_path: Path):
    """生产表那一行即使评级/SNR 不占优，也必须排最前并打 is_production。"""
    rec = "2023.334.16.24.BAS"
    _write_res(tmp_path, "BAS", f"{rec}.2-3.fb1.11月.res", [
        _res_line(rec, wbeg=8.0, wend=9.5, phi=19.0, tlag=0.055,
                  band_lo=2.0, band_hi=3.0, grade="ACl", snr=8.0),
        _res_line(rec, wbeg=8.1, wend=9.6, phi=21.0, tlag=0.050,
                  band_lo=2.0, band_hi=6.0, grade="CCl", snr=3.2),
    ])
    wf = _waveform()
    rows = find_rows(tmp_path, "real", "BAS", rec)
    ms = build_measurements(wf, rows, prod_row={"phi_deg": 21.0, "dt_s": 0.050})
    assert ms[0].phi_deg == pytest.approx(21.0)
    assert ms[0].quality.get("is_production") is True
    assert ms[0].variant == "历史 MFAST（生产表口径）"
    assert ms[1].quality.get("is_production") is False


def test_history_fast_slow_bandpassed_like_mfast(tmp_path: Path):
    """历史快慢波必须按 .res 的 band 带通后再旋转：否则高频毛刺会显得“太尖锐”。"""
    fs, dur = 100.0, 20.0
    t = np.arange(int(fs * dur)) / fs
    sig = np.exp(-((t - 9.0) ** 2) / 0.02) * np.sin(2 * np.pi * 2.5 * (t - 9.0)) * 500
    sig = sig + 30 * np.sin(2 * np.pi * 25.0 * t)     # 高频毛刺
    e = sig * np.cos(np.deg2rad(20.0))
    n = sig * np.sin(np.deg2rad(20.0))
    wf = Waveform(fs=fs, e=e, n=n, z=0.2 * sig, t0=0.0, sac_meta={})
    rec = "2023.334.16.24.BAS"
    _write_res(tmp_path, "BAS", f"{rec}.2.0-3.0.fb1.res",
               [_res_line(rec, wbeg=9.0, wend=9.6, phi=20.0, tlag=0.05,
                          band_lo=2.0, band_hi=3.0, grade="ACl", snr=6.0)])
    rows = find_rows(tmp_path, "real", "BAS", rec)
    assert rows
    art = build_measurements(wf, rows)[0].artifacts
    raw = art["e_raw"] - np.mean(art["e_raw"])
    filt = art["e"]
    # 带通后 25 Hz 毛刺应明显被压掉：一阶差分的高频能量大幅下降
    rough_raw = float(np.mean(np.abs(np.diff(raw))))
    rough_filt = float(np.mean(np.abs(np.diff(filt))))
    assert rough_filt < 0.35 * rough_raw
    assert np.all(np.isfinite(art["fast"])) and np.all(np.isfinite(art["slow_aligned"]))


def test_align_direction_and_shift_recover_known_fast_wave():
    """φ 从北顺时针、δt>0 表示 slow 晚到：旋转+移位后 slow 必须追平 fast。"""
    from swsstudio.core.engines.ev_fast import _align

    fs = 100.0
    t = np.arange(0, 2.0, 1 / fs)
    fast = np.exp(-((t - 0.8) ** 2) / 0.002) * np.sin(2 * np.pi * 5 * (t - 0.8))
    dt = 0.06
    slow = np.interp(t - dt, t, fast, left=0.0, right=0.0)
    phi = 30.0
    # MFAST 慢轴 = φ−90°：S = N·sinφ − E·cosφ ⇒ E = F·sinφ − S·cosφ, N = F·cosφ + S·sinφ
    ew = fast * np.sin(np.deg2rad(phi)) - slow * np.cos(np.deg2rad(phi))
    nw = fast * np.cos(np.deg2rad(phi)) + slow * np.sin(np.deg2rad(phi))
    f, s, s_adv, _e_rec, _n_rec = _align(ew, nw, phi, dt, fs)
    assert np.corrcoef(f, fast)[0, 1] > 0.999
    assert np.corrcoef(s_adv, fast)[0, 1] > 0.995
    assert np.corrcoef(s, slow)[0, 1] > 0.995


def test_align_flips_slow_sign_to_keep_peak_to_peak():
    """慢轴符号是轴向自由度：即使输入按 φ+90° 构造，校正后也必须峰对峰。"""
    from swsstudio.core.engines.ev_fast import _align

    fs = 100.0
    t = np.arange(0, 2.0, 1 / fs)
    fast = np.exp(-((t - 0.8) ** 2) / 0.002) * np.sin(2 * np.pi * 5 * (t - 0.8))
    dt = 0.06
    slow = np.interp(t - dt, t, fast, left=0.0, right=0.0)
    phi = 30.0
    # 故意用 φ+90° 的慢轴（旧实现）：E = F sin + S cos, N = F cos − S sin
    ew = fast * np.sin(np.deg2rad(phi)) + slow * np.cos(np.deg2rad(phi))
    nw = fast * np.cos(np.deg2rad(phi)) - slow * np.sin(np.deg2rad(phi))
    f, _s, s_adv, _e, _n = _align(ew, nw, phi, dt, fs)
    assert np.corrcoef(f, s_adv)[0, 1] > 0.995


# ---------------------------------------------------------------- 2026-12-13 审查回归
def test_all_grades_fallback_is_not_marked_production():
    """``best_row`` 在没有生产行时会回退全评级表（C/D/N）。

    这种回退行**不能**标成「生产表口径 / is_production=True」——否则审核人会拿
    C/N 级候选当生产锚点（实测 1410 个 (血缘,台站,事件) 只有全评级表）。
    """
    import numpy as np

    from swsstudio.core.history import _is_prod_row, _prod_src_ok
    from swsstudio.core.models import Waveform

    row = {"wbeg": 1.0, "wend": 2.0, "phi": 23.0, "tlag": 0.065, "grade": "CCl",
           "dphi": 24.75, "ddt": 0.0788, "lambdamax": 1.05,
           "band_lo": 2.0, "band_hi": 3.0, "snr": 3.0, "lineage": "nlloc"}
    fallback = {"source": "all_grades", "grade": "CCl", "phi_deg": 23.0,
                "dt_s": 0.065, "phi_err_deg": 24.75, "dt_err_s": 0.0788,
                "lambdamax": 1.05}
    prod_row = dict(fallback, source="prod_ab")

    assert _prod_src_ok(prod_row) is True
    assert _prod_src_ok(fallback) is False, "全评级表回退行不该被当成生产行"
    assert _is_prod_row(row, fallback) is False
    assert _is_prod_row(row, prod_row) is True

    n = 64
    wf = Waveform(fs=100.0, e=np.zeros(n), n=np.zeros(n), z=np.zeros(n), t0=0.0,
                  sac_meta={"kstnm": "BAS", "t5": 1.5})
    ms = build_measurements(wf, [row], prod_row=fallback, rec_lineage="real")
    assert ms, "应当产出至少一条历史测量"
    assert ms[0].quality.get("is_production") is False
    assert "生产表口径" not in ms[0].variant
    assert "来源血缘 nlloc" in ms[0].note, ms[0].note   # 跨血缘回退要标出来
