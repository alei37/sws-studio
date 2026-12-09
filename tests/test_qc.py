"""体检指标/分级/缓存/跨血缘的单元测试（不依赖真实数据）。"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from swsstudio.config import AppConfig
from swsstudio.core.qc import (
    LEVEL_LABELS, QcCache, QcResult, QcThresholds, analyze_target, classify,
    cross_max, summarize_counts,
)
from swsstudio.core.stability import read_clustxy, summarize_windows


def _grid(phi=10.0, dt=0.05, n=20, spread=0.0, *, prod_exact=True):
    rows = []
    for i in range(n):
        rows.append({
            "wbeg": 1.0 + 0.1 * (i % 5), "wend": 2.0 + 0.1 * (i // 5),
            "phi": phi + spread * (1 if i % 2 else -1), "dphi": 3.0,
            "dt": dt + 0.001 * (i % 3), "ddt": 0.01,
        })
    if prod_exact:
        rows[0].update(phi=phi, dt=dt)
    return rows


def _entry(rows, tmp_path, *, window=(1.0, 2.0), band=(2.0, 3.0)):
    p = tmp_path / "r.clustxy"
    p.write_text("\n".join(
        " ".join(str(v) for v in (i, r["wbeg"], r["wend"], r["phi"],
                                  r["dphi"], r["dt"], r["ddt"]))
        for i, r in enumerate(rows)), encoding="utf-8")
    return SimpleNamespace(
        record="r.2-3.fb1", clustxy_path=str(p), wbeg=window[0], wend=window[1],
        band_lo=band[0], band_hi=band[1], band=band, source="master_index",
        res_path="", has_grid=True,
    )


def _rec():
    return SimpleNamespace(id="real|p1+2|BAS|E", lineage="real", station="BAS",
                           event="E", period="p1+2", mfast=[])


def test_summary_has_qc_metrics_and_grid_match(tmp_path):
    rows = _grid(spread=2.0)
    s = summarize_windows(rows, 10.0, 0.05, prod_window=(1.0, 2.0), prod_band=(2.0, 3.0))
    assert s["n_win"] == 20
    assert s["prod_phi_dev"] <= 1.0
    assert s["grid_has_prod"] is True
    assert s["prod_wbeg"] == 1.0 and s["prod_wend"] == 2.0
    assert s["frac_phi_off30"] == 0.0


def test_classify_levels_and_reasons():
    th = QcThresholds()
    ok, why, score = classify({"phi_spread": 2.0, "prod_phi_dev": 1.0,
                               "dt_spread": 0.005, "grid_has_prod": True})
    assert (ok, why) == ("ok", [])
    lvl, why, _ = classify({"phi_spread": 16.0, "grid_has_prod": True}, thresholds=th)
    assert lvl == "bad" and any("φ离散" in w for w in why)
    lvl, why, _ = classify({"phi_spread": 3.0, "prod_phi_dev": 12.0,
                            "grid_has_prod": True})
    assert lvl == "warn" and any("生产φ偏离" in w for w in why)
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": False})
    assert lvl == "bad" and any("网格" in w for w in why)
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": True}, window_ok=False)
    assert lvl == "bad" and any("生产窗" in w for w in why)
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": True},
                           cross_phi=23.0, cross_dt=0.2)
    assert lvl == "warn" and len(why) == 2


def test_cross_max():
    a = cross_max([{"phi_deg": 10, "dt_s": 0.05}, {"phi_deg": 25, "dt_s": 0.2}])
    assert a[0] == pytest.approx(15.0)
    assert a[1] == pytest.approx(0.15)
    assert cross_max([{"phi_deg": 10, "dt_s": 0.05}]) == (None, None)


def test_analyze_target_states_and_ok(tmp_path):
    rec = _rec()
    rows = _grid(spread=1.0)
    entry = _entry(rows, tmp_path)
    prod = {"source": "prod_ab", "phi_deg": 10.0, "dt_s": 0.05, "grade": "ACl",
            "snr": 4.0, "phi_err_deg": 3.0, "dt_err_s": 0.01}
    r = analyze_target(rec, prod, entry)
    assert r.level in ("ok", "warn")
    assert r.n_win == 20 and r.grid_has_prod is True and r.window_ok is True
    assert r.level_label in LEVEL_LABELS.values()
    # 无生产表
    r2 = analyze_target(rec, None, entry)
    assert r2.level == "no_prod"
    # 有生产表但无网格
    no_grid = SimpleNamespace(has_grid=False, record="", clustxy_path="", wbeg=None,
                              wend=None, band_lo=None, band_hi=None, band=None,
                              source="", res_path="")
    r3 = analyze_target(rec, prod, no_grid)
    assert r3.level == "no_data"
    assert "无生产测量" in LEVEL_LABELS["no_prod"]


def test_qc_cache_roundtrip_and_invalidation(tmp_path):
    table = tmp_path / "table.tsv"
    table.write_text("phi_deg\tdt_s\n", encoding="utf-8")
    cfg = AppConfig(cache_dir=str(tmp_path / "cache"), mfast_table_tsv=str(table))
    grid = tmp_path / "a.clustxy"
    grid.write_text("0 1 2 10 3 0.05 0.01\n", encoding="utf-8")
    res = QcResult(record_id="x", lineage="real", station="BAS", event="E",
                   level="ok", reasons=[], score=0.0, phi_deg=10.0, dt_s=0.05)
    cache = QcCache(cfg)
    cache.put(res, str(grid))
    cache.save()
    again = QcCache(cfg)
    got = again.get("x", str(grid))
    assert got is not None and got.record_id == "x" and got.level == "ok"
    # 文件变了 ⇒ 缓存失效
    st = grid.stat()
    os.utime(grid, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    assert again.get("x", str(grid)) is None
    # CLI/GUI 命名空间隔开
    cli = QcCache(cfg, namespace="cli")
    assert cli.get("x", str(grid)) is None


def test_qc_result_dict_includes_label():
    r = QcResult(record_id="x", lineage="real", station="BAS", event="E")
    d = r.to_dict()
    assert d["level_label"] == "稳"
    assert QcResult.from_dict(d).record_id == "x"
    assert summarize_counts([r])["ok"] == 1


def test_classify_negative_dt_dev_and_null():
    # 生产 δt 比窗中位“快”25 ms：旧实现只判正方向 ⇒ 假阴性
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": True,
                            "prod_dt_dev": -0.03})
    assert lvl == "warn" and any("生产δt偏离" in w for w in why)
    # 74/75 null：不能判稳
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": True,
                            "n_win": 75, "n_valid": 1, "null_frac": 0.99})
    assert lvl == "bad" and any("null" in w for w in why)
    # 频带不一致
    lvl, why, _ = classify({"phi_spread": 3.0, "grid_has_prod": True,
                            "band_ok": False})
    assert lvl == "bad" and any("频带" in w for w in why)
