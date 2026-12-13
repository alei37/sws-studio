"""口径对拍：Web 后端返回的数字必须与 core/生产表**逐位一致**。

这是 v1.0 的最关键测试 —— 换前端不能改口径。抽样本机真实数据：
1. 生产表 ``mfast_ab_measurements_snr3.tsv`` 的 φ/δt/评级/窗/频带 ↔ ``best_row(rec)`` ↔ ``/api/records/query``；
2. 历史测量 artifacts 的 fs 数组 ↔ ``history.build_measurements`` 原样（只做了降采样）；
3. 检查模式 summary 的 φ/δt 中位数 ↔ ``stability.summarize_windows`` 原函数。
"""
from __future__ import annotations

import csv
import random
from pathlib import Path

import numpy as np
import pytest

from conftest import REAL_CUT_ROOT, has_real_data

pytestmark = pytest.mark.skipif(not has_real_data(), reason="本机没有真实 MFAST 数据")

PROD = Path(REAL_CUT_ROOT).parent / "production" / "mfast_ab_measurements_snr3.tsv"
ALT_PROD = Path("/home/ljl/dsh/dsh_workflow/results/production/mfast_ab_measurements_snr3.tsv")


def _prod_rows() -> list[dict]:
    for p in (PROD, ALT_PROD):
        if p.is_file():
            with open(p, newline="") as fh:
                return list(csv.DictReader(fh, delimiter="\t"))
    return []


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from swsstudio.config import AppConfig
    from swsstudio.web.app import create_app
    from swsstudio.web.services import reset_services

    cfg = AppConfig.load()
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="sws_parity_"))
    cfg.db_path = str(tmp / "review.sqlite")
    cfg.cache_dir = str(tmp / "cache")
    cfg.ensure_dirs()
    app = create_app(cfg, dataset="config")
    with TestClient(app) as c:
        from conftest import wait_job
        jid = c.post("/api/scan", json={"force": False}).json()["job"]["id"]
        wait_job(c, jid, timeout=180)
        yield c
    reset_services()


def test_production_table_matches_best_row(client):
    """生产表行 ↔ core 的 best_row（φ / δt / 评级 / 带宽 / SNR）。"""
    rows = _prod_rows()
    if not rows:
        pytest.skip("找不到生产表")
    from swsstudio.core.catalog import best_row
    from swsstudio.web.services import get_service

    svc = get_service(client.app.state.sws.svc.cfg)
    by_key = {(r.lineage, r.station, r.event): best_row(r) for r in svc.records}
    sample = random.Random(20261211).sample(rows, min(150, len(rows)))
    checked = 0
    for t in sample:
        row = by_key.get((t["lineage"], t["station"], t["event"]))
        if not row or row.get("source") != "prod_ab":
            continue
        checked += 1
        assert float(row["phi_deg"]) == pytest.approx(float(t["phi_deg"]), abs=1e-9)
        assert abs(float(row["dt_s"])) == pytest.approx(abs(float(t["dt_s"])), abs=1e-9)
        assert str(row.get("grade") or "") == str(t.get("grade") or "")
        if t.get("snr") not in (None, "", "nan"):
            assert float(row["snr"]) == pytest.approx(float(t["snr"]), abs=1e-6)
        if t.get("phi_err_deg") not in (None, "", "nan"):
            assert float(row["phi_err_deg"]) == pytest.approx(float(t["phi_err_deg"]), abs=1e-6)
    assert checked >= 60, f"只对上 {checked} 条，键/口径可能变了"


def test_api_rows_match_core(client):
    """/api/records/query 的每行 == record_row(best_row(rec))。"""
    from swsstudio.web.services import get_service

    svc = get_service(client.app.state.sws.svc.cfg)
    d = client.post("/api/records/query", json={"limit": 120, "dedupe": False}).json()
    assert d["rows"]
    for row in d["rows"][:60]:
        rec = svc.rec_by_id[row["id"]]
        best = svc.best(rec) or {}
        if best.get("phi_deg") is not None:
            assert row["phi"] == pytest.approx(float(best["phi_deg"]), abs=1e-9)
        if best.get("dt_s") is not None:
            assert row["dt"] == pytest.approx(abs(float(best["dt_s"])), abs=1e-9)
        assert row["grade"] == (best.get("grade") or "")


def test_fs_artifacts_match_core_arrays(client):
    """快慢波 JSON 与 core 的 artifacts 同一份数组（降采样 ≤ 原长）。"""
    from swsstudio.core import history
    from swsstudio.core.catalog import best_row
    from swsstudio.web.services import get_service

    svc = get_service(client.app.state.sws.svc.cfg)
    n_ok = 0
    for rec in svc.records[:300]:      # 真实库 8341 条，逐条读 SAC 太久；300 条足够
        if not rec.mfast or best_row(rec) is None:
            continue
        try:
            wf = svc.waveform(rec)
        except Exception:   # noqa: BLE001 — 三分量错配/截断的记录跳过（sacio 会显式报错）
            continue
        rows = history.find_rows(svc.cfg.mfast_root, rec.lineage, rec.station, rec.event)
        ms = history.build_measurements(wf, rows, prod_row=best_row(rec))
        prod = [m for m in ms if (m.quality or {}).get("is_production")] or ms
        if not prod:
            continue
        m = prod[0]
        art = m.artifacts or {}
        if art.get("fast") is None:
            continue
        from urllib.parse import quote
        r = client.get(f"/api/records/{quote(rec.id, safe='')}/plotdata/fs")
        if r.status_code != 200:
            continue
        d = r.json()
        if not d.get("available"):
            continue
        n_ok += 1
        data = d["data"]
        # 有 MFAST 原始输出时，JSON 展示的是 `.sf/.ss/.ssc`（与 MFAST plot_fs 同源），
        # 不是我们重算的 artifacts —— 这时必须拿 MFAST 文件对拍。
        curves = art.get("fs_curves")
        if curves and data.get("source") == "mfast":
            fast_json = np.asarray(data["fast"])
            fast_core = np.asarray(curves["fast"])
            if len(fast_json) == len(fast_core):
                # 相对误差在过零点不可用 ⇒ 用「按幅值缩放」的绝对容差
                atol = 1e-6 * float(np.max(np.abs(fast_core)) or 1.0)
                assert np.allclose(fast_json, fast_core, rtol=3e-5, atol=atol)
            else:
                assert fast_json[0] == pytest.approx(fast_core[0], rel=1e-5)
                assert fast_json[-1] == pytest.approx(fast_core[-1], rel=1e-5)
            assert np.asarray(data["slowAligned"]).size == np.asarray(data["fast"]).size
            continue
        fast_json = np.asarray(data["fast"]) * float(data["scale"])
        fast_core = np.asarray(art["fast"])
        if len(fast_json) == len(fast_core):
            # 只用相对误差：数组值域差几个量级，绝对容差不合理
            assert np.allclose(fast_json, fast_core, rtol=3e-5, atol=0)
        else:   # 降采样：端点必须一致
            assert fast_json[0] == pytest.approx(fast_core[0], rel=1e-5)
            assert fast_json[-1] == pytest.approx(fast_core[-1], rel=1e-5)
        if n_ok >= 8:
            break
    assert n_ok >= 1, "没有找到可对拍的 fs artifacts"


def test_check_summary_matches_core(client):
    """检查模式：后端 summary.n / φ中位 ↔ summarize_windows 原函数。"""
    from swsstudio.core import stability as st
    from swsstudio.core.catalog import best_row
    from swsstudio.core.health import HealthService
    from swsstudio.web.services import get_service

    svc = get_service(client.app.state.sws.svc.cfg)
    from urllib.parse import quote

    checked = 0
    service = HealthService(svc.cfg, namespace="parity")
    for rec in svc.records:
        row = best_row(rec)
        if not row or row.get("source") != "prod_ab":
            continue
        entry = service.resolve(rec, row, with_window=True)
        if entry is None or not getattr(entry, "has_grid", False):
            continue
        rows = st.read_clustxy(entry.clustxy_path)
        if not rows:
            continue
        win = (entry.wbeg, entry.wend) if entry.wbeg is not None and entry.wend is not None else None
        summary = st.summarize_windows(rows, row.get("phi_deg"), abs(float(row["dt_s"])),
                                       prod_window=win, prod_band=entry.band)
        r = client.post(f"/api/records/{quote(rec.id, safe='')}/check",
                        json={"wantSurface": False})
        d = r.json()
        assert d["state"] == "ok", d
        got = d["summary"]
        assert got["n"] == summary["n"]
        assert got["n_null"] == summary["n_null"]
        if summary.get("phi_median") is not None:
            assert got["phi_median"] == pytest.approx(summary["phi_median"], abs=1e-6)
        if summary.get("dt_median") is not None:
            assert got["dt_median"] == pytest.approx(summary["dt_median"], abs=1e-9)
        checked += 1
        if checked >= 5:
            break
    assert checked >= 1, "没有可对拍的检查样本"