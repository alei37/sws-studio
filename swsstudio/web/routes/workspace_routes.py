"""工作区 / 扫描 / 任务 / 统计。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..filters import FilterSpec, apply_filter
from ..serialize import record_row
from .deps import svc_of

router = APIRouter(tags=["workspace"])


class ScanReq(BaseModel):
    force: bool = False
    dataset: str | None = None


class FilterReq(BaseModel):
    text: str = ""
    lineage: str = ""
    period: str = ""
    grade: str = "all"
    decision: str = "all"
    health: str = "all"
    nograde: str = "all"
    station: str = ""
    dedupe: bool = True
    hideSnr2: bool = True
    hideNograde: bool = True
    queueOnly: bool = False
    sort: str = "station"
    ascending: bool = True
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=200, ge=1, le=5000)


def _spec(req: FilterReq) -> FilterSpec:
    return FilterSpec(
        text=req.text, lineage=req.lineage, period=req.period, grade=req.grade,
        decision=req.decision, health=req.health, nograde=req.nograde,
        station=req.station, dedupe=req.dedupe, hide_snr2=req.hideSnr2,
        hide_nograde=req.hideNograde, queue_only=req.queueOnly,
        sort=req.sort, ascending=req.ascending,
    )


def _row(svc, rec, reviews) -> dict:
    return record_row(rec, best=svc.best(rec), max_snr=svc.max_snr(rec),
                      nograde=svc.nograde_info(rec), review=reviews.get(rec.id))


@router.get("/workspace")
def workspace(request: Request):
    svc = svc_of(request)
    cfg = svc.cfg
    return {
        "dataset": svc.dataset_label(),
        "roots": svc.roots(),
        "mfastRoot": cfg.mfast_root,
        "dbPath": cfg.db_path,
        "reviewer": cfg.reviewer,
        "theme": getattr(cfg, "theme", "light"),
        "records": len(svc.records),
        "stats": svc.stats,
        "scan": svc.scan_state,
        "defaults": {
            "band": list(cfg.default_band),
            "windowPre": cfg.default_window_pre,
            "windowPost": cfg.default_window_post,
            "tlagMax": cfg.tlag_max,
        },
        "reviewDecisions": ["pass", "fail", "flag", "cycle"],
    }


@router.get("/health")
def health(request: Request):
    svc = svc_of(request)
    return {"ok": True, "records": len(svc.records), "dataset": svc.dataset_label()}


@router.post("/scan")
def scan(request: Request, body: ScanReq):
    """启动后台扫描（单写者：同一时刻只有一个）。"""
    svc = svc_of(request)
    job = svc.scan_async(force=body.force, kind=body.dataset)
    return {"job": job.to_dict()}


@router.get("/jobs")
def jobs(request: Request):
    return {"jobs": svc_of(request).recent_jobs()}


@router.get("/jobs/{job_id}")
def job(request: Request, job_id: str):
    j = svc_of(request).get_job(job_id)
    if j is None:
        raise HTTPException(404, "任务不存在")
    return {"job": j.to_dict(), "result": j.result}


@router.post("/jobs/{job_id}/cancel")
def cancel(request: Request, job_id: str):
    j = svc_of(request).get_job(job_id)
    if j is None:
        raise HTTPException(404, "任务不存在")
    j.cancel.set()
    return {"ok": True}


@router.post("/records/query")
def query_records(request: Request, body: FilterReq):
    """记录表：过滤 + 去重 + 排序 + 分页（口径同桌面版）。"""
    svc = svc_of(request)
    if not svc.records:
        return {"ids": [], "rows": [], "stats": {"total": 0}, "offset": 0,
                "limit": body.limit, "message": "尚未扫描，请先 POST /api/scan"}
    reviews = svc.reviews()
    res = apply_filter(svc, _spec(body), queue_ids=None)
    ids = res["ids"]
    page = ids[body.offset: body.offset + body.limit]
    rows = []
    for rid in page:
        rec = svc.rec_by_id.get(rid)
        if rec is not None:
            rows.append(_row(svc, rec, reviews))
    return {
        "rows": rows,
        "offset": body.offset,
        "limit": body.limit,
        "total": len(ids),
        "stats": {
            "total": res["total"],
            "shown": len(ids),
            "groups": res["groups"],
            "counts": res["counts"],
            "grades": res["grades"],
            "reasons": res["reasons"],
            "hidden": res["hidden"],
            "doneVisible": res["doneVisible"],
            "dedupe": body.dedupe,
        },
    }


@router.get("/facets")
def facets(request: Request):
    """筛选下拉框的可选值（血缘 / 期次 / 台站）。"""
    svc = svc_of(request)
    lineages, periods, stations = set(), set(), set()
    for rec in svc.records:
        if rec.lineage:
            lineages.add(rec.lineage)
        if rec.period:
            periods.add(rec.period)
        stations.add(rec.station)
    return {"lineages": sorted(lineages), "periods": sorted(periods),
            "stations": sorted(stations)}