"""批量自动测量（无 MFAST 时用内置 EV 内核）。"""
from __future__ import annotations

import pytest


@pytest.fixture()
def svc(tmp_path):
    from swsstudio.config import AppConfig
    from swsstudio.web.services import get_service, reset_services

    cfg = AppConfig.load()
    cfg.db_path = str(tmp_path / "review.sqlite")
    cfg.cache_dir = str(tmp_path / "cache")
    cfg.ensure_dirs()
    s = get_service(cfg)
    s.scan()
    yield s
    reset_services()


def test_batch_measure_small_limit(svc):
    from swsstudio.web.measure_service import batch_measure

    r = batch_measure(svc, limit=12, skip_measured=True)
    assert r["n_total"] == 12
    assert r["n_done"] + r["n_skip"] + r["n_null"] + r["n_err"] == 12
    assert r["n_err"] == 0, r["errors"]
    assert r["n_saved"] >= r["n_done"] >= 8      # 大部分记录有 S 拾取，应该能测出东西


def test_batch_measure_is_resumable(svc):
    """第二次跑必须把第一次测过的全部跳过（断点续跑）。"""
    from swsstudio.web.measure_service import batch_measure

    r1 = batch_measure(svc, limit=10, skip_measured=True)
    r2 = batch_measure(svc, limit=10, skip_measured=True)
    assert r2["n_skip"] >= r1["n_done"], (r1, r2)
    assert r2["n_saved"] == 0
    assert r2["elapsed_s"] <= max(1.0, r1["elapsed_s"])


def test_batch_measure_marks_mode_auto(svc):
    """批量测出来的行要标 mode=auto（不是人工手动测的）。"""
    from swsstudio.web.measure_service import batch_measure

    batch_measure(svc, limit=6, skip_measured=True)
    rows = [m for m in svc.measurements_for(svc.records[0].id) if m.engine == "ev_fast"]
    if not rows:
        pytest.skip("第一条记录没测出结果")
    assert all(m.mode == "auto" for m in rows), [m.mode for m in rows]


def test_batch_measure_cancellable(svc):
    """取消要在下一条记录处生效，不能跑完整批。"""
    from swsstudio.web.check_service import JobCancelled
    from swsstudio.web.measure_service import batch_measure

    n = {"i": 0}

    def cancelled():
        n["i"] += 1
        return n["i"] > 3

    with pytest.raises(JobCancelled):
        batch_measure(svc, limit=200, skip_measured=True, is_cancelled=cancelled)
