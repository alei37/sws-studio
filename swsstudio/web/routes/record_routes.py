"""单条记录：详情 / 波形 / 历史测量 / 测量列表。"""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request

import logging

from ..serialize import measurement, mfast_row, num, record_row, review
from .deps import record_of, svc_of

LOG = logging.getLogger("swsstudio.web.record_routes")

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
             maxpts: int = Query(default=20000, ge=200, le=50000),
             pre: str | None = Query(default=None, description="看图预处理模式，见 core.preprocess.VIEW_MODES（缺省=配置里的默认）")):
    """三分量波形（降采样；共享时间轴）。

    ``pre``：**只影响画图**的预处理（去均值 / 去线性趋势 / 带通）。
    默认取配置 ``view_preprocess``；传 ``raw`` 可看未处理的原始波形。
    测量、检查、MFAST 生产表口径**一律用原始数据**，与这里无关。
    """
    from ...core.preprocess import (DEFAULT_VIEW_MODE, VIEW_MODES,
                                    normalize_view_mode, prepare_for_view)

    svc = svc_of(request)
    rec = record_of(request, record_id)
    try:
        wf = svc.waveform(rec)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, detail=f"波形读取失败：{exc}") from exc
    mode = normalize_view_mode(pre or getattr(svc.cfg, "view_preprocess", DEFAULT_VIEW_MODE))
    if mode == "raw":
        e, n, z = wf.e, wf.n, wf.z
    else:
        try:
            e, n, z = prepare_for_view(wf.e, wf.n, wf.z, wf.fs, mode)
        except Exception:  # noqa: BLE001  兜底：画图不该因为预处理挂掉
            LOG.debug("看波形预处理失败，回落原始", exc_info=True)
            e, n, z = wf.e, wf.n, wf.z
    idx = _decimate(wf.e, maxpts)
    t = (wf.t0 + idx / wf.fs)
    return {
        "recordId": rec.id,
        "fs": num(wf.fs),
        "t0": num(wf.t0),
        "npts": int(wf.npts),
        "maxpts": len(idx),
        "t": np.round(t, 5).tolist(),
        "e": np.round(np.asarray(e)[idx], 4).tolist(),
        "n": np.round(np.asarray(n)[idx], 4).tolist(),
        "z": np.round(np.asarray(z)[idx], 4).tolist(),
        # 画图用的预处理模式（前端显示在标题里，避免"这不是原始数据"的误读）
        "pre": mode,
        "preLabel": VIEW_MODES.get(mode, VIEW_MODES[DEFAULT_VIEW_MODE])["label"],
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