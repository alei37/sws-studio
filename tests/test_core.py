"""无 GUI 的核心层测试：SAC 读写、catalog、评审库、模型工具函数、demo 数据。"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from swsstudio.core import sacio
from swsstudio.core.catalog import attach_mfast, build_index, load_mfast_tsv, scan_workspace
from swsstudio.core.models import (
    DECISION_PASS,
    Measurement,
    Record,
    Review,
    axial_std,
    fold180,
    fold_pm90,
)
from swsstudio.core.review_store import ReviewStore
from swsstudio.tools.make_demo import build_demo, load_manifest, synthetic_record

DEMO_DIR = Path(__file__).resolve().parents[1] / "demo_data"


def _ensure_demo() -> Path:
    if not list(DEMO_DIR.glob("*.e")):
        build_demo(out_dir=DEMO_DIR)
    return DEMO_DIR


def _record_for(e_path: Path) -> Record:
    recs, _ = scan_workspace([str(e_path.parent)])
    for r in recs:
        if Path(r.paths["e"]).resolve() == e_path.resolve():
            return r
    raise AssertionError(f"demo record not found: {e_path}")


# ---------------------------------------------------------------- SAC 读写
def test_read_header_fast_matches_native_reader():
    demo = _ensure_demo()
    e = sorted(demo.glob("*.e"))[0]
    hdr_fast = sacio.read_header_fast(e)
    data, fs, hdr = sacio.read_sac(e)
    assert hdr_fast["npts"] == len(data)
    assert hdr_fast["delta"] == pytest.approx(1.0 / fs)
    for key in ("stla", "stlo", "evla", "evlo", "evdp", "baz", "dist"):
        if hdr.get(key) is not None:
            assert hdr_fast[key] == pytest.approx(hdr[key], abs=1e-3)


def test_read_header_fast_does_not_need_obspy(monkeypatch):
    demo = _ensure_demo()
    e = sorted(demo.glob("*.e"))[0]
    import swsstudio.core.sacio as s

    def _boom(*args, **kwargs):  # pragma: no cover - 仅在坏路径被调用
        raise AssertionError("read_header_fast 不应调用 obspy")

    monkeypatch.setattr(s, "_header_from_obspy", _boom)
    hdr = sacio.read_header_fast(e)
    assert hdr["npts"] > 0


def test_sac_roundtrip(tmp_path: Path):
    demo = _ensure_demo()
    e = sorted(demo.glob("*.e"))[0]
    rec = _record_for(e)
    wf = sacio.load_record(rec)
    out = tmp_path / "x.e"
    sacio.write_sac(out, wf.e, wf.fs, wf.sac_meta)
    data, fs, hdr = sacio.read_sac(out)
    assert fs == pytest.approx(wf.fs)
    assert len(data) == wf.npts
    assert np.allclose(data, wf.e[: len(data)], atol=1e-6)
    assert hdr.get("stla") == pytest.approx(wf.sac_meta["stla"], abs=1e-3)


def test_load_record_computes_geometry():
    demo = _ensure_demo()
    e = sorted(demo.glob("*.e"))[0]
    rec = _record_for(e)
    wf = sacio.load_record(rec)
    assert wf.npts > 100 and wf.fs > 0
    meta = wf.sac_meta
    assert meta.get("dist_km") and meta["dist_km"] > 0
    assert 0 <= meta.get("baz_deg", -1) < 360
    assert 0 <= meta.get("inc_deg", -1) <= 90


# ---------------------------------------------------------------- catalog
def test_scan_demo_workspace():
    demo = _ensure_demo()
    recs, stats = scan_workspace([str(demo)])
    assert len(recs) == 18
    assert stats.get("errors", 0) == 0
    for r in recs:
        assert set(r.paths) >= {"e", "n", "z"}
        assert r.s_pick is not None and 0 <= r.s_pick < 60
        assert r.id.count("|") == 3


def test_scan_reports_progress():
    demo = _ensure_demo()
    seen: list[int] = []
    scan_workspace([str(demo)], progress=lambda done, total: seen.append(done))
    assert seen == [] or seen[-1] <= 18


def test_mfast_tsv_index_and_attach(tmp_path: Path):
    tsv = tmp_path / "mfast_ab_measurements.tsv"
    tsv.write_text(
        "lineage\tstation\tevent\tdist_km\tdepth_km\tbaz_deg\tsnr\tdt_s\tdt_err_s\t"
        "phi_deg\tphi_err_deg\tanginc_deg\tgrade\tlambdamax\tn_filters\n"
        "real\tBAS\t2023.334.16.24\t17.5\t22.0\t160.4\t3.2\t0.055\t0.079\t19.0\t"
        "24.75\t34.2\tACl\t23.58\t1\n",
        encoding="utf-8",
    )
    index = load_mfast_tsv(tsv)
    key = ("real", "BAS", "2023.334.16.24")
    assert key in index
    row = index[key][0]
    assert row["phi_deg"] == pytest.approx(19.0)
    assert row["dt_s"] == pytest.approx(0.055)

    rec = Record(
        id="real|p5|BAS|2023.334.16.24.BAS",
        station="BAS",
        basename="2023.334.16.24.BAS",
        paths={"e": "a", "n": "b", "z": "c"},
        event="2023.334.16.24",
        lineage="real",
        period="p5",
        s_pick=8.0,
    )
    attach_mfast([rec], index)
    assert rec.mfast and rec.mfast[0]["grade"] == "ACl"


def test_build_index_prefers_tsv(tmp_path: Path):
    tsv = tmp_path / "mfast_ab_measurements.tsv"
    tsv.write_text(
        "lineage\tstation\tevent\tphi_deg\tdt_s\nreal\tBAS\t2023.334.16.24\t19.0\t0.055\n",
        encoding="utf-8",
    )
    index = build_index(str(tmp_path))
    assert ("real", "BAS", "2023.334.16.24") in index


# ---------------------------------------------------------------- review store
def test_review_store_crud(tmp_path: Path):
    store = ReviewStore(tmp_path / "t.sqlite")
    rec = Record(
        id="na|na|BAS|demo", station="BAS", basename="demo",
        paths={"e": "e", "n": "n", "z": "z"}, event="demo", s_pick=8.0,
    )
    store.upsert_records([rec])
    assert store.stats()["records"] == 1

    store.set_review(rec.id, DECISION_PASS, "ok", reviewer="tester")
    rev = store.get_reviews()[rec.id]
    assert rev.decision == DECISION_PASS and rev.comment == "ok"

    m = Measurement(engine="ev_fast", variant="EV", mode="manual",
                    phi_deg=30.0, dt_s=0.2, runtime_s=0.1)
    store.add_measurements(rec.id, [m])
    latest = store.latest_measurements(rec.id)
    assert latest and latest[0]["phi_deg"] == pytest.approx(30.0)

    out = tmp_path / "export.csv"
    assert store.export_csv(out) == 1
    assert "BAS" in out.read_text(encoding="utf-8")

    store.clear_review(rec.id)
    assert store.get_reviews() == {}
    store.close()


def test_review_dataclass_roundtrip():
    rev = Review(record_id="a", decision=DECISION_PASS, comment="c", reviewer="r")
    assert rev.record_id == "a" and rev.updated_at


# ---------------------------------------------------------------- models
def test_fold_helpers():
    assert fold180(0) == 0
    assert fold180(190) == pytest.approx(10)
    assert fold180(-10) == pytest.approx(170)
    assert fold_pm90(100) == pytest.approx(-80)
    assert fold_pm90(-90) == pytest.approx(90)


def test_axial_std_handles_wrap():
    values = [-5, 0, 5, 10, -10]
    assert 0 <= axial_std(values) < 90
    assert axial_std([1, 2, 3]) < axial_std([0, 45, 90])


# ---------------------------------------------------------------- demo 生成
def test_synthetic_record_shape():
    rng = np.random.default_rng(0)
    tr = synthetic_record(30.0, 0.2, 100.0, rng)
    assert tr["e"].shape == tr["n"].shape == tr["z"].shape
    assert np.isfinite(tr["e"]).all()
    assert np.std(tr["e"]) > 1e-3


def test_build_demo_manifest(tmp_path: Path):
    root = build_demo(n=4, seed=7, out_dir=tmp_path)
    man = load_manifest(root)
    assert len(man) == 4
    assert all("phi_true" in item and "dt_true" in item for item in man)
    assert len(list(root.glob("*.e"))) == 4


def test_scan_speed_demo():
    demo = _ensure_demo()
    t0 = time.perf_counter()
    recs, _ = scan_workspace([str(demo)])
    dt = time.perf_counter() - t0
    assert len(recs) >= 18
    assert dt < 5.0, f"demo 扫描过慢: {dt:.2f}s"


def test_component_consistency_rejects_mixed_components():
    """2023.334 XDJ 那类 .e 比 .n/.z 晚 26 s 的记录必须报错，不能拼成一条。"""
    base = dict(nzyear=2023, nzjday=334, nzhour=16, nzmin=24, nzsec=0,
                b=0.0, evla=24.969, evlo=99.2046, evdp=22.0,
                stla=25.118, stlo=99.1466)
    n = dict(base, nzsec=26, evla=25.4761, evlo=98.6403, evdp=16.66)
    rec = Record(id="x", station="XDJ", basename="x", paths={},
                 event="2023.334.01.36.XDJ", lineage="nlloc", period="p1+2")
    with pytest.raises(ValueError, match="三分量不是同一事件"):
        sacio._check_component_consistency({"e": base, "n": n, "z": base}, rec, 100.0)
    sacio._check_component_consistency({"e": base, "n": base, "z": base}, rec, 100.0)


def test_catalog_cache_hit_skips_rescan(tmp_path, monkeypatch):
    from swsstudio.config import DEMO_DATA_DIR
    from swsstudio.core import catalog

    cache = tmp_path / "cache"
    recs1, st1 = catalog.scan_workspace([str(DEMO_DATA_DIR)], cache_dir=cache,
                                        use_cache=True)
    assert recs1 and st1["n_records"] == len(recs1)
    # 第二次应命中缓存：_scan 一次都不该调用
    calls = []
    monkeypatch.setattr(catalog, "_scan",
                        lambda *a, **k: (calls.append(1), [])[1])
    recs2, st2 = catalog.scan_workspace([str(DEMO_DATA_DIR)], cache_dir=cache,
                                        use_cache=True)
    assert calls == []
    assert [r.id for r in recs2] == [r.id for r in recs1]
    assert st2["n_records"] == st1["n_records"]


def test_annotate_max_snr_from_rows_and_nograde(tmp_path):
    from swsstudio.core.catalog import annotate_max_snr
    from swsstudio.core.models import Record

    ng = tmp_path / "nograde.tsv"
    ng.write_text("lineage\tstation\trecord\tmax_snr\n"
                  "real\tAAA\t2023.001.AAA\t1.5\n", encoding="utf-8")
    r1 = Record(id="a", station="AAA", basename="2023.001.AAA", paths={},
                event="2023.001.AAA", lineage="real",
                mfast=[{"snr": 4.5}, {"snr": 2.5}])
    r2 = Record(id="b", station="AAA", basename="2023.001.AAA", paths={},
                event="2023.001.AAA", lineage="real")
    r3 = Record(id="c", station="BBB", basename="2023.002.BBB", paths={},
                event="2023.002.BBB", lineage="real")
    annotate_max_snr([r1, r2, r3], nograde_tsv=str(ng))
    assert r1.meta["max_snr"] == 4.5
    assert r2.meta["max_snr"] == 1.5
    assert r3.meta["max_snr"] is None


def test_annotate_max_snr_missing_column_stays_unknown(tmp_path):
    """nograde 表没有 max_snr 列时不能默认成 0（否则所有记录都会被当成 SNR<2 隐藏）。"""
    from swsstudio.core.catalog import annotate_max_snr
    from swsstudio.core.models import Record

    ng = tmp_path / "bad.tsv"
    ng.write_text("lineage\tstation\trecord\nreal\tAAA\t2023.001.AAA\n", encoding="utf-8")
    r = Record(id="a", station="AAA", basename="2023.001.AAA", paths={},
               event="2023.001.AAA", lineage="real")
    annotate_max_snr([r], nograde_tsv=str(ng))
    assert r.meta["max_snr"] is None


def test_review_stale_resets_when_record_returns(tmp_path: Path):
    store = ReviewStore(tmp_path / "t.sqlite")
    rec = Record(id="real|p1|BAS|2023.001.BAS", station="BAS", basename="2023.001.BAS",
                 paths={}, event="2023.001.BAS", lineage="real")
    store.upsert_records([rec])
    store.set_review(rec.id, DECISION_PASS, reviewer="t")
    assert rec.id not in store.stale_review_ids()

    store.upsert_records([])                      # 本次没扫到 ⇒ stale=1
    assert rec.id in store.stale_review_ids()
    store.upsert_records([rec])                   # 重新扫到 ⇒ 必须清零
    assert rec.id not in store.stale_review_ids()
    store.close()


def test_rekey_moves_review_measurements_and_history(tmp_path: Path):
    store = ReviewStore(tmp_path / "t.sqlite")
    old = Record(id="na|na|BAS|2023.001.BAS", station="BAS", basename="2023.001.BAS",
                 paths={}, event="2023.001.BAS", lineage="")
    store.upsert_records([old])
    store.set_review(old.id, DECISION_PASS, "first", reviewer="t")
    store.set_review(old.id, "fail", "second", reviewer="t")   # 产生一条历史
    m = Measurement(engine="ev_fast", variant="EV", mode="manual",
                    phi_deg=10.0, dt_s=0.1, runtime_s=0.1)
    store.add_measurements(old.id, [m])

    new = Record(id="real|p1+2|BAS|2023.001.BAS", station="BAS",
                 basename="2023.001.BAS", paths={}, event="2023.001.BAS",
                 lineage="real", period="p1+2")
    store.upsert_records([new])
    assert old.id not in store.get_reviews()
    rev = store.get_reviews()[new.id]
    assert rev.decision == "fail" and new.id not in store.stale_review_ids()
    assert store.latest_measurements(new.id)
    assert store.review_history(new.id)
    store.close()


# ---------------------------------------------------------------- 2026-12-13 审查回归
def test_ev_solution_refuses_truncated_tlag():
    """窗太短时 ev_solution 必须报错，不能静默截短 tlag_max 给边界伪解。

    原实现 ``maxlag = min(maxlag_req, ew.size - min_overlap)`` 之后不报错，
    argmin 被顶到截断边界 ⇒ 检查页「目标函数」把伪解当最佳解画十字。
    """
    import numpy as np
    import pytest as _pytest

    from swsstudio.core.models import Waveform
    from swsstudio.core.stability import ev_solution

    fs = 100.0
    n = 200
    rng = np.random.default_rng(0)
    wf = Waveform(fs=fs, e=rng.normal(size=n), n=rng.normal(size=n),
                  z=rng.normal(size=n), t0=0.0)
    # 0.6 s 窗、tlag_max=0.5 s ⇒ 最多只能分辨 ~0.4 s
    with _pytest.raises(ValueError) as ei:
        ev_solution(wf, (0.5, 1.1), (2.0, 3.0), 0.5)
    assert "最多只能分辨" in str(ei.value), ei.value

    # 窗够长时要正常出解
    wf2 = Waveform(fs=fs, e=rng.normal(size=600), n=rng.normal(size=600),
                   z=rng.normal(size=600), t0=0.0)
    out = ev_solution(wf2, (1.0, 5.0), (1.0, 8.0), 0.5)
    assert abs(out["dt"]) <= 0.5 + 1e-6
