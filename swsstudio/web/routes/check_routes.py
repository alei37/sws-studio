"""检查 MFAST 模式：稳定性 / λ² 面 / 六联图 / 批量体检。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import plotdata, plotting
from ..check_service import JobCancelled, batch_health, cross_group_cached, run_check
from .deps import record_of, svc_of

router = APIRouter(tags=["check"])


class CheckReq(BaseModel):
    wantSurface: bool = False
    tlagMax: float = 0.5


def _jsonable(obj):
    """core 结果里可能混有 numpy 标量 → 递归转原生类型（走 services 的同一份实现）。"""
    from ..services import _jsonable as _conv
    return _conv(obj)


@router.post("/records/{record_id}/check")
def check(request: Request, record_id: str, body: CheckReq):
    """同步检查（~0.2–1 s；λ² 面打开时更久）。返回稳定性行 + 摘要 + 六联图数据。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    groups = cross_group_cached(svc)
    try:
        wf = svc.waveform(rec)
    except Exception:  # noqa: BLE001
        wf = None
    res = run_check(svc, rec, want_surface=body.wantSurface, tlag_max=body.tlagMax,
                    cross_groups=groups, wf=wf,
                    report=lambda frac, msg: None)
    if res.get("state") != "ok":
        return _jsonable(res)
    stab = plotdata.stability_payload(res.get("rows") or [], res.get("summary") or {})
    surf = plotdata.surface_payload(res.get("surface") or {}) if res.get("surface") else None
    return _jsonable({
        "state": "ok",
        "recordId": rec.id,
        "source": res.get("source"),
        "note": res.get("note"),
        "prod": res.get("prod"),
        "summary": res.get("summary"),
        "qc": res.get("qc"),
        "sharpness": res.get("sharpness"),
        "stability": stab,
        "surface": surf,
        "hasPanels": bool(res.get("panels")),
        "panelMeta": (res.get("panels") or {}).get("meta") if res.get("panels") else None,
    })


@router.post("/records/{record_id}/check/job")
def check_job(request: Request, record_id: str, body: CheckReq):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    groups = cross_group_cached(svc)

    def work(job):
        try:
            res = run_check(svc, rec, want_surface=body.wantSurface,
                            tlag_max=body.tlagMax, cross_groups=groups,
                            report=lambda frac, msg: svc._update_job(job, frac, msg),
                            is_cancelled=job.cancel.is_set)
        except JobCancelled:
            return {"cancelled": True}
        if res.get("state") != "ok":
            return _jsonable(res)
        return _jsonable({
            "state": "ok", "recordId": rec.id, "source": res.get("source"),
            "note": res.get("note"), "prod": res.get("prod"),
            "summary": res.get("summary"), "qc": res.get("qc"),
            "stability": plotdata.stability_payload(res.get("rows") or [],
                                                    res.get("summary") or {}),
            "surface": plotdata.surface_payload(res.get("surface") or {})
            if res.get("surface") else None,
            "hasPanels": bool(res.get("panels")),
        })

    job = svc.run_job("check", work)
    return {"job": job.to_dict()}


@router.get("/records/{record_id}/check/stability.svg")
def stability_svg(request: Request, record_id: str,
                  fmt: str = Query(default="svg", pattern="^(svg|png)$")):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    res = run_check(svc, rec, cross_groups=cross_group_cached(svc))
    if res.get("state") != "ok":
        raise HTTPException(404, res.get("source") or "无稳定性数据")
    data = plotdata.stability_payload(res.get("rows") or [], res.get("summary") or {})
    return Response(content=plotting.stability_svg(data, fmt),
                    media_type="image/svg+xml" if fmt == "svg" else "image/png")


@router.get("/health/results")
def health_results(request: Request, full: bool = Query(default=False)):
    """最近一次批量体检的结果（按记录 id），供前端筛选与健康列使用。

    默认只回**精简版**（level / 标签 / 窗数 / 偏离 / 原因）：3635 条全量字段
    约 1 MB+，前端只用到这几项；需要完整 QcResult 时加 ``?full=1``。
    """
    svc = svc_of(request)
    if full:
        return {"results": _jsonable(svc.health), "counts": svc.health_counts,
                "n": svc.health_n}
    keep = ("level", "level_label", "n_win", "prod_phi_dev", "prod_dt_dev", "reasons")
    compact = {rid: {k: d.get(k) for k in keep if k in d}
               for rid, d in (svc.health or {}).items()}
    return {"results": compact, "counts": svc.health_counts, "n": svc.health_n}


@router.post("/health/batch")
def health_batch(request: Request, limit: int | None = Query(default=None)):
    """批量体检（后台 job）；已有体检在跑/排队时直接复用（不叠加）。"""
    svc = svc_of(request)
    existing = svc.active_job("health")
    if existing is not None:
        return {"job": existing.to_dict(), "reused": True}

    def work(job):
        try:
            res = batch_health(svc, limit=limit,
                               report=lambda frac, msg: svc._update_job(job, frac, msg),
                               is_cancelled=job.cancel.is_set)
        except JobCancelled:
            return {"cancelled": True, "results": {}, "counts": {}, "n": 0}
        with svc._lock:
            svc.health = res.get("results") or {}
            svc.health_counts = res.get("counts") or {}
            svc.health_n = int(res.get("n") or 0)
        return _jsonable(res)

    job = svc.run_job("health", work)
    return {"job": job.to_dict(), "reused": False}