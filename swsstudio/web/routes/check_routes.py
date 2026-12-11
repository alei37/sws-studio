"""检查 MFAST 模式：稳定性 / λ² 面 / 六联图 / 批量体检。"""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import plotdata, plotting
from ..check_service import batch_health, cross_group, run_check
from .deps import record_of, svc_of

router = APIRouter(tags=["check"])


class CheckReq(BaseModel):
    wantSurface: bool = False
    tlagMax: float = 0.5


def _jsonable(obj):
    """core 结果里可能混有 numpy 标量 → 递归转原生类型。"""
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return np.round(obj, 6).tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    return obj


@router.post("/records/{record_id}/check")
def check(request: Request, record_id: str, body: CheckReq):
    """同步检查（~0.2–1 s；λ² 面打开时更久）。返回稳定性行 + 摘要 + 六联图数据。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    groups = cross_group(svc.records)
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
    groups = cross_group(svc.records)

    def work(job):
        res = run_check(svc, rec, want_surface=body.wantSurface,
                        tlag_max=body.tlagMax, cross_groups=groups,
                        report=lambda frac, msg: svc._update_job(job, frac, msg))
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
    res = run_check(svc, rec, cross_groups=cross_group(svc.records))
    if res.get("state") != "ok":
        raise HTTPException(404, res.get("source") or "无稳定性数据")
    data = plotdata.stability_payload(res.get("rows") or [], res.get("summary") or {})
    return Response(content=plotting.stability_svg(data, fmt),
                    media_type="image/svg+xml" if fmt == "svg" else "image/png")


@router.post("/health/batch")
def health_batch(request: Request, limit: int | None = Query(default=None)):
    """批量体检（后台 job）。"""
    svc = svc_of(request)

    def work(job):
        res = batch_health(svc, limit=limit,
                           report=lambda frac, msg: svc._update_job(job, frac, msg))
        # ⚠ QcResult.to_dict() 可能带 numpy 标量/自定义对象 ⇒ 必须在返回前清洗，
        # 否则 FastAPI 序列化 500（v1.0-alpha 踩过）
        return _jsonable(res)

    job = svc.run_job("health", work)
    return {"job": job.to_dict()}