"""HealthService：批量/缓存/跨血缘的统一入口（v0.16）。"""
from __future__ import annotations

from types import SimpleNamespace

from swsstudio.config import AppConfig
from swsstudio.core.health import HealthService


def _target(tmp_path, idx: int):
    table = tmp_path / "mfast_ab_measurements.tsv"
    if not table.exists():
        table.write_text("phi_deg\tdt_s\n", encoding="utf-8")
    cfg = AppConfig(cache_dir=str(tmp_path / "cache"),
                    mfast_root=str(tmp_path / "no_mfast"),
                    mfast_table_tsv=str(table))
    rec = SimpleNamespace(id=f"real|p1+2|BAS|E{idx}", lineage="real", station="BAS",
                          event=f"E{idx}", period="p1+2", mfast=[])
    row = {"station": "BAS", "event": f"E{idx}", "lineage": "real",
           "phi_deg": 10.0, "dt_s": 0.05, "grade": "ACl", "snr": 4.0,
           "source": "prod_ab"}
    return cfg, rec, row


def test_batch_without_grids_is_explicit_no_data(tmp_path):
    cfg, rec1, row1 = _target(tmp_path, 1)
    _, rec2, row2 = _target(tmp_path, 2)
    service = HealthService(cfg, use_cache=False)
    results, summary = service.batch([(rec1, row1), (rec2, row2)], groups={})
    assert set(results) == {rec1.id, rec2.id}
    assert summary["total"] == 2 and summary["targets"] == 2
    assert summary["counts"]["no_data"] == 2
    assert all(r["level"] == "no_data" for r in results.values())


def test_cross_group_max_pairwise(tmp_path):
    cfg, rec, _ = _target(tmp_path, 3)
    service = HealthService(cfg, use_cache=False)
    groups = {(rec.station, rec.period, rec.event): [
        {"phi_deg": 10.0, "dt_s": 0.05},
        {"phi_deg": 178.0, "dt_s": 0.20},
    ]}
    xp, xd = service.cross_group(rec, groups)
    assert xp == 12.0          # 模 180 的夹角，不是 168
    assert abs(xd - 0.15) < 1e-9
