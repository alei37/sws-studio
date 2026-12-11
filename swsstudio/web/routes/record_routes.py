"""单条记录：详情 / 波形 / 历史测量 / 测量列表。"""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request

from ..serialize import measurement, mfast_row, num, record_row, review
from .deps import record_of, svc_of

router = APIRouter(tags=["records"])


def _decimate(x: np.ndarray, maxpts: int) -> np.ndarray:
    """等间隔抽稀到 ``maxpts`` 点（返回索引）。

    ⚠ 这是**等间隔**采样，不是分桶极值：抽稀后可能错过个别尖峰（用于看一眼
    形状足够；要精确读数请用测量窗或提高 maxpts）。
    """
    n = x.size
    if maxpts <= 0 or n <= maxpts:
        idx = np.arange(n)
    else:
        idx = np.linspace(0, n - 1, maxpts).round().astype(np.int64)
    return idx


@router.get("/records/{record_id}")
def record_detail(request: Request, record_id: str):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    reviews = svc.reviews()
    best = svc.best(rec)
    rows = [mfast_row(r) for r in (rec.mfast or [])]
    rows.sort(key=lambda r: (not r["isProduction"], r["grade"] or "~"))
    return {
        "record": record_row(rec, best=best, max_snr=svc.max_snr(rec),
                             nograde=svc.nograde_info(rec),
                             review=reviews.get(rec.id)),
        "review": review(reviews.get(rec.id)),
        "mfastRows": rows,
        "bestRow": mfast_row(best) if best else None,
        "paths": {k: str(v) for k, v in (rec.paths or {}).items()},
        "sPick": num(rec.s_pick),
        "measurements": [measurement(m) for m in svc.measurements_for(rec.id)],
        "saved": _saved(svc, rec.id),
    }


@router.get("/records/{record_id}/waveform")
def waveform(request: Request, record_id: str,
             maxpts: int = Query(default=20000, ge=200, le=50000)):
    """三分量波形（降采样；共享时间轴）。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    try:
        wf = svc.waveform(rec)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, detail=f"波形读取失败：{exc}") from exc
    idx = _decimate(wf.e, maxpts)
    t = (wf.t0 + idx / wf.fs)
    return {
        "recordId": rec.id,
        "fs": num(wf.fs),
        "t0": num(wf.t0),
        "npts": int(wf.npts),
        "maxpts": len(idx),
        "t": np.round(t, 5).tolist(),
        "e": np.round(wf.e[idx], 4).tolist(),
        "n": np.round(wf.n[idx], 4).tolist(),
        "z": np.round(wf.z[idx], 4).tolist(),
        "fullT": [num(wf.t0), num(wf.t[-1])],
        "sPick": num(rec.s_pick),
        "meta": {k: (num(v) if isinstance(v, (int, float, np.floating)) else v)
                 for k, v in (wf.sac_meta or {}).items()
                 if k in ("t0", "t5", "t6", "evla", "evlo", "evdp", "stla", "stlo",
                          "dist", "baz", "gcarc", "kstnm", "size_detail")},
    }


@router.get("/records/{record_id}/measurements")
def measurements(request: Request, record_id: str):
    svc = svc_of(request)
    record_of(request, record_id)
    live = svc.measurements_for(record_id)
    return {
        "live": [measurement(m) for m in live],
        "saved": _saved(svc, record_id),
    }


def _saved(svc, record_id: str) -> list[dict]:
    from .measure_routes import saved_measurements
    return saved_measurements(svc, record_id)