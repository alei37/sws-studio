"""测量内核测试：EV 合成恢复、注册表、MFAST 真实记录（慢）。"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from swsstudio.config import AppConfig, MFAST_BIN
from swsstudio.core.engines.base import MeasureRequest
from swsstudio.core.engines.ev_fast import FastEVEngine
from swsstudio.core.engines.registry import all_ids, get_engine
from swsstudio.core.models import Waveform, fold180, fold_pm90
from swsstudio.tools.make_demo import synthetic_record

DEMO_DIR = Path(__file__).resolve().parents[1] / "demo_data"


def _waveform(phi_deg: float, dt_s: float, snr: float = 100.0, seed: int = 0) -> Waveform:
    rng = np.random.default_rng(seed)
    tr = synthetic_record(phi_deg, dt_s, snr, rng)
    return Waveform(fs=100.0, e=tr["e"], n=tr["n"], z=tr["z"], t0=0.0,
                    sac_meta={"t5": 8.0, "t0": 8.0, "b": 0.0, "e": 59.99})


def _measure(wf: Waveform, band=(1.0, 8.0), window=(7.5, 10.0)):
    eng = FastEVEngine(AppConfig())
    req = MeasureRequest(waveform=wf, window=window, band=band, tlag_max=0.5)
    rows = eng.measure(req)
    assert len(rows) == 1
    return rows[0]


# ---------------------------------------------------------------- EV 内核
@pytest.mark.parametrize("phi_true,dt_true", [(30.0, 0.2), (90.0, 0.1), (135.0, 0.3), (0.0, 0.05)])
def test_ev_recovers_synthetic(phi_true, dt_true):
    m = _measure(_waveform(phi_true, dt_true))
    assert m.status == "ok"
    dphi = abs(fold_pm90(m.phi_deg - phi_true))
    assert dphi < 4.0, f"phi error {dphi:.2f}°"
    assert abs(m.dt_s - dt_true) < 0.03, f"dt error {m.dt_s - dt_true:+.3f}s"
    assert m.phi_deg is not None and 0 <= m.phi_deg < 180
    assert m.artifacts and "surface" in m.artifacts
    assert m.quality.get("rect_after", 0) >= m.quality.get("rect_before", 0)


def test_ev_returns_error_instead_of_raising():
    wf = Waveform(fs=100.0, e=np.zeros(10), n=np.zeros(10), z=np.zeros(10), sac_meta={})
    eng = FastEVEngine(AppConfig())
    rows = eng.measure(MeasureRequest(waveform=wf, window=(5.0, 5.02)))
    assert rows and rows[0].status == "error"
    assert "过短" in rows[0].note or rows[0].note


def test_ev_progress_and_cancel():
    wf = _waveform(45.0, 0.15)
    seen: list[float] = []
    eng = FastEVEngine(AppConfig())
    req = MeasureRequest(waveform=wf, window=(7.5, 10.0), progress=lambda f, m: seen.append(f))
    eng.measure(req)
    assert seen and seen[-1] >= 0.9 and all(0 <= f <= 1 for f in seen)

    eng2 = FastEVEngine(AppConfig())
    req2 = MeasureRequest(waveform=wf, window=(7.5, 10.0), cancelled=lambda: True)
    rows = eng2.measure(req2)
    assert rows and rows[0].status in ("error", "no_measure")


def test_ev_artifact_self_consistency():
    m = _measure(_waveform(60.0, 0.25))
    art = m.artifacts
    for key in ("t", "e", "n", "fast", "slow", "slow_aligned", "e_rec", "n_rec"):
        assert art.get(key) is not None and len(art[key]) == len(art["t"])
    assert np.allclose(art["e_rec"], art["fast"] * np.sin(np.deg2rad(m.phi_deg))
                       + art["slow_aligned"] * np.cos(np.deg2rad(m.phi_deg)), atol=1e-8)


# ---------------------------------------------------------------- 注册表
def test_registry_has_engines():
    ids = all_ids()
    assert "ev_fast" in ids and "mfast" in ids
    ev = get_engine("ev_fast", AppConfig())
    assert ev is not None and ev.id == "ev_fast"
    assert ev.available()[0] is True


def test_registry_unknown_engine():
    assert get_engine("nope", AppConfig()) is None


def test_registry_plugin_discovery(tmp_path: Path):
    from swsstudio.core.engines import registry

    plugin = tmp_path / "myplug.py"
    plugin.write_text(
        "from swsstudio.core.engines.base import Engine\n"
        "class Dummy(Engine):\n"
        "    id='dummy'\n    name='dummy'\n    kind='test'\n"
        "    def measure(self, req):\n        return []\n"
        "ENGINES=[Dummy]\n",
        encoding="utf-8",
    )
    found = registry.discover_external([str(tmp_path)])
    assert any("dummy" == x for x in found), found


# ---------------------------------------------------------------- MFAST（慢）
def _mfast_available() -> bool:
    base = Path(MFAST_BIN)
    return base.is_dir() and (base / "mfast_mfm").exists()


# p1+2 期 BAS：2023.334.16.24.BAS 是口径统一的**锚点记录**（生产表 mfast_ab_measurements.tsv:
# real BAS 2023.334.16.24.BAS … snr 2.39916 dt 0.045 φ −7.0 ACl lambdamax 26.51 n_filters 1）
REAL_SAC_DIR = Path("/mnt/wdblue3t/cut_m95/real_std_m95/p1+2/BAS")


@pytest.mark.slow
@pytest.mark.skipif(not _mfast_available(), reason="MFAST 未安装")
def test_mfast_measures_real_record(tmp_path: Path):
    if not REAL_SAC_DIR.exists():
        pytest.skip("真实数据目录不可用")
    files = sorted(REAL_SAC_DIR.glob("*.e"))
    if not files:
        pytest.skip("真实数据为空")
    e = next((f for f in files if "2023.334.16.24" in f.name), files[0])

    from swsstudio.core.catalog import scan_workspace

    recs, _ = scan_workspace([str(e.parent)])
    rec = next((r for r in recs if Path(r.paths["e"]).name == e.name), None)
    assert rec is not None
    from swsstudio.core.sacio import load_record

    wf = load_record(rec)
    cfg = AppConfig(cache_dir=str(tmp_path / "cache"))
    from swsstudio.core.engines.mfast import MFASTEngine

    eng = MFASTEngine(cfg)
    req = MeasureRequest(waveform=wf, window=(max(0.1, rec.s_pick - 0.5), rec.s_pick + 2.0),
                         band=(1.0, 8.0), tlag_max=0.5)
    rows = eng.measure(req)
    assert rows
    ok = [m for m in rows if m.status == "ok"]
    if "2023.334.16.24" in e.name:
        # 口径锚点：v0.15 起默认 snrmax=3，必须复现生产表的 19.0° / 55 ms / ACl
        # （旧 snr2 重选口径是 −7.0° / 45 ms）。φ 保留 MFAST 原生有符号值。
        assert ok, f"预期有测量，实际: {[(m.status, m.note) for m in rows]}"
        best = ok[0]
        assert best.phi_deg == pytest.approx(19.0, abs=1.5), best.phi_deg
        assert best.dt_s == pytest.approx(0.055, abs=0.01), best.dt_s
        assert best.grade and best.grade.startswith(("A", "B"))
    else:
        for m in ok:
            assert 0 <= fold180(m.phi_deg) < 180
    assert any(m.artifacts for m in rows)


def test_parse_res_extracts_self_chosen_window(tmp_path):
    """`_parse_res` 必须取 MFAST 自己选的窗（wbeg/wend）与逐带 φ/δt。"""
    from swsstudio.core.engines.mfast import _parse_res

    header = ("event,stat,slat,slon,5cuspid,year,doy_det,evla,evlo,10dist(ev-stat),depthkm,"
              "mag,baz,spol,15Dspol,wbeg,wend,dist_ruap_km,dist_ruap_deg,20SNR,tlag,Dtlag,"
              "fast,Dfast,25anginc,anginc_corr,type_ini,timestamp,comment,30nyquist,"
              "gradeABCNR,filt_lo,filt_HI,spol-fast,35bandang,pickgrade,lambdamax,ndf,"
              "lambda2_min,40ttime,maxfreq")
    data = ("2023.334.16.24.BAS.2-3.fb1,BAS,25.1,99.1,2023,2023,334.68,24.9,99.2,17.5,22,1.6,"
            "160.4,144.7,1.09,7.995,9.4786,,,3.21,0.055,0.0788,19.0,24.75,34.2,anginc_corr,"
            "ass_5_15,11月,comment,50,ACl,2,3,54.3,-20.4,UNDEFINE,23.58,16,0.1554,8.295,2.15")
    (tmp_path / "x.2-3.fb1.res").write_text(header + "\n" + data + "\n", encoding="utf-8")
    rows = _parse_res(tmp_path, "2023.334.16.24.BAS")
    assert len(rows) == 1
    r = rows[0]
    assert r["wbeg"] == pytest.approx(7.995)
    assert r["wend"] == pytest.approx(9.4786, abs=1e-4)
    assert r["phi"] == pytest.approx(19.0)
    assert r["tlag"] == pytest.approx(0.055)
    assert r["grade"] == "ACl"
    assert (r["band_lo"], r["band_hi"]) == (2.0, 3.0)
    assert r["ttime"] == pytest.approx(8.295)
