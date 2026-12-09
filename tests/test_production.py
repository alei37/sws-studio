"""ProductionMap（生产表行 → .res/.clustxy）与配置迁移测试。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from swsstudio.config import (ALL_GRADES_TSV, CLUSTXY_ROOT, NOGRADE_TSV,
                               AppConfig)
from swsstudio.core.production import ProductionMap


def _rec():
    return SimpleNamespace(id="real|p1+2|BAS|2023.334.16.24.BAS", lineage="real",
                           station="BAS", event="2023.334.16.24.BAS",
                           period="p1+2", mfast=[])


def _res_line(record: str) -> str:
    parts = [""] * 41
    parts[0] = record
    parts[15] = "7.995000"
    parts[16] = "9.478636"
    parts[19] = "3.21494"
    parts[20] = "0.055000"
    parts[21] = "0.078750"
    parts[22] = "19.000"
    parts[23] = "24.750"
    parts[25] = "34.2"
    parts[30] = "ACl"
    parts[31] = "2"
    parts[32] = "3"
    parts[36] = "23.5840244"
    parts[39] = "8.295"
    return ",".join(parts)


def _make_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "mfast"
    sta = root / "real" / "BAS"
    sta.mkdir(parents=True)
    record = "2023.334.16.24.BAS.2-3.fb1"
    (sta / f"{record}.11月.res").write_text(_res_line(record) + "\n", encoding="utf-8")
    (sta / f"{record}.clustxy").write_text(
        "0 7.995000 9.478636 19.0 24.75 0.055 0.07875\n"
        "1 7.395000 9.478636 51.0 45.25 0.045 0.2\n", encoding="utf-8")
    table = tmp_path / "table.tsv"
    table.write_text("lineage\tstation\tevent\tphi_deg\tdt_s\n", encoding="utf-8")
    master = tmp_path / "master.tsv"
    master.write_text(
        "lineage\tstation\tevent\trecord\tphi_deg\tdt_s\n"
        f"real\tBAS\t2023.334.16.24.BAS\t{record}\t19.0\t0.055\n", encoding="utf-8")
    return root, table, master


def _cfg(tmp_path: Path, root: Path, table: Path, master: Path) -> AppConfig:
    return AppConfig(mfast_root=str(root), mfast_clustxy_root=str(root),
                     mfast_table_tsv=str(table), production_index_tsv=str(master),
                     cache_dir=str(tmp_path / "cache"))


def _row():
    return {"source": "prod_ab", "phi_deg": 19.0, "dt_s": 0.055,
            "phi_err_deg": 24.75, "dt_err_s": 0.07875, "snr": 3.21,
            "grade": "ACl", "lambdamax": 23.58}


def test_master_index_resolution_with_window(tmp_path):
    root, table, master = _make_tree(tmp_path)
    pm = ProductionMap(_cfg(tmp_path, root, table, master))
    e = pm.resolve(_rec(), _row(), with_window=True)
    assert e is not None
    assert e.record.endswith(".2-3.fb1")
    assert e.wbeg == pytest.approx(7.995) and e.wend == pytest.approx(9.478636)
    assert e.band == (2.0, 3.0)
    assert e.has_grid
    assert e.phi == 19.0 and e.dt == pytest.approx(0.055)


def test_res_fallback_without_master_index(tmp_path):
    root, table, master = _make_tree(tmp_path)
    cfg = _cfg(tmp_path, root, table, master)
    cfg.production_index_tsv = ""          # 强制 .res 回退
    pm = ProductionMap(cfg)
    e = pm.resolve(_rec(), _row(), with_window=True)
    assert e is not None and e.source == "res"
    assert e.record.endswith(".2-3.fb1")
    assert e.wbeg == pytest.approx(7.995)


def test_stale_master_falls_back_to_res(tmp_path):
    root, table, master = _make_tree(tmp_path)
    master.write_text(
        "lineage\tstation\tevent\trecord\tphi_deg\tdt_s\n"
        "real\tBAS\t2023.334.16.24.BAS\t2023.334.16.24.BAS.2-3.fb1\t11.0\t0.02\n",
        encoding="utf-8")
    pm = ProductionMap(_cfg(tmp_path, root, table, master))
    e = pm.resolve(_rec(), _row(), with_window=True)
    assert e is not None and e.source == "res"


def test_missing_grid_returns_entry_without_grid(tmp_path):
    root, table, master = _make_tree(tmp_path)
    (root / "real" / "BAS" / "2023.334.16.24.BAS.2-3.fb1.clustxy").unlink()
    cfg = _cfg(tmp_path, root, table, master)
    pm = ProductionMap(cfg)
    e = pm.resolve(_rec(), _row(), with_window=True)
    # master 校验不过（grid 不在）⇒ .res 回退仍给出记录，但 has_grid=False
    assert e is not None and not e.has_grid


def test_prepare_all_and_cache(tmp_path):
    root, table, master = _make_tree(tmp_path)
    cfg = _cfg(tmp_path, root, table, master)
    pm = ProductionMap(cfg)
    out = pm.prepare_all([(_rec(), _row())])
    assert _rec().id in out
    assert pm.save_cache() is None
    # 第二次：缓存命中仍能解析
    pm2 = ProductionMap(cfg)
    e = pm2.resolve(_rec(), _row(), with_window=False)
    assert e is not None and e.record.endswith(".2-3.fb1")


def test_config_migration_from_snr2(tmp_path):
    old = {
        "mfast_root": "/mnt/wdblue3t/mfast_in",
        "mfast_resel_root": "/mnt/wdblue3t/mfast_in_snrmax2_resel",
        "mfast_clustxy_root": "/mnt/wdblue3t/mfast_in_snrmax2",
        "caliber": "snr2",
        "mfast_all_tsv": ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                          "mfast_all_grades_snr2.tsv"),
        "mfast_nograde_tsv": ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                              "nograde_diagnosis_snr2.tsv"),
        "mfast_config_shim": "/home/ljl/dsh/dsh_workflow/scripts/mfast_snrmax2",
    }
    p = tmp_path / "config.json"
    p.write_text(json.dumps(old), encoding="utf-8")
    cfg = AppConfig.load(p)
    assert cfg.mfast_clustxy_root.endswith("snrmax2")
    assert cfg.migrate_legacy()
    assert cfg.mfast_clustxy_root == CLUSTXY_ROOT
    assert cfg.mfast_all_tsv == ALL_GRADES_TSV
    assert cfg.mfast_nograde_tsv == NOGRADE_TSV
    assert not hasattr(cfg, "caliber")
    assert list(tmp_path.glob("config.json.bak_snr2_*"))
    cfg.save()
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["config_version"] == 3
    for gone in ("caliber", "mfast_resel_root", "mfast_config_shim"):
        assert gone not in raw


def test_config_migration_keeps_custom_paths(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"mfast_clustxy_root": "/my/custom/clustxy"}), encoding="utf-8")
    cfg = AppConfig.load(p)
    cfg.migrate_legacy()
    assert cfg.mfast_clustxy_root == "/my/custom/clustxy"
    assert cfg.config_version == 3


def test_old_caliber_fields_are_ignored(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"caliber": "snr2", "mfast_resel_root": "/old",
                             "mfast_config_shim": "/old"}), encoding="utf-8")
    cfg = AppConfig.load(p)
    assert not hasattr(cfg, "caliber")
    assert not hasattr(cfg, "mfast_resel_root")


def _res_variant(record: str, **kw) -> str:
    parts = _res_line(record).split(",")
    idx = dict(phi=22, dphi=23, dt=20, ddt=21, lam=36)
    for k, v in kw.items():
        parts[idx[k]] = str(v)
    return ",".join(parts)


def test_master_wrong_band_is_rejected_and_res_fallback_wins(tmp_path):
    """master_index.record 同 φ/δt 但错了滤波带：必须按 λmax 落到正确 .res。"""
    root, table, master = _make_tree(tmp_path)
    sta = root / "real" / "BAS"
    wrong = "2023.334.16.24.BAS.0.5-5.fb1"
    (sta / f"{wrong}.11月.res").write_text(
        _res_variant(wrong, dphi=99.0, ddt=0.2, lam=99.0) + "\n", encoding="utf-8")
    (sta / f"{wrong}.clustxy").write_text(
        "0 7.995 9.478636 19.0 99.0 0.055 0.2\n", encoding="utf-8")
    master.write_text(
        "lineage\tstation\tevent\trecord\tphi_deg\tdt_s\n"
        f"real\tBAS\t2023.334.16.24.BAS\t{wrong}\t19.0\t0.055\n", encoding="utf-8")
    e = ProductionMap(_cfg(tmp_path, root, table, master)).resolve(
        _rec(), _row(), with_window=True)
    assert e is not None
    assert e.record.endswith(".2-3.fb1")
    assert e.source == "res"
    assert e.band == (2.0, 3.0)


def test_master_change_invalidates_mapping_cache(tmp_path):
    root, table, master = _make_tree(tmp_path)
    cfg = _cfg(tmp_path, root, table, master)
    pm = ProductionMap(cfg)
    e1 = pm.resolve(_rec(), _row(), with_window=True)
    pm.save_cache()
    assert e1 is not None
    # 同一个 cache_dir，但 master_index 换成另一条记录（不存在的 grid）
    master.write_text(
        "lineage\tstation\tevent\trecord\tphi_deg\tdt_s\n"
        "real\tBAS\t2023.334.16.24.BAS\t2023.334.16.24.BAS.9-9.fb1\t19.0\t0.055\n",
        encoding="utf-8")
    pm2 = ProductionMap(cfg)
    e2 = pm2.resolve(_rec(), _row(), with_window=True)
    assert e2 is not None and e2.record.endswith(".2-3.fb1")
