"""工作区 / 扫描 / 任务 / 统计。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.preprocess import DEFAULT_VIEW_MODE, VIEW_MODES, normalize_view_mode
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


@router.patch("/workspace/preprocess")
def set_view_preprocess(request: Request, body: dict):
    """改「看波形」的预处理模式（写进配置文件，下次启动仍生效）。

    ⚠ 只影响画图；测量/检查/MFAST 口径一律用原始数据。
    """
    svc = svc_of(request)
    mode = normalize_view_mode(body.get("mode"))
    svc.cfg.view_preprocess = mode
    try:
        svc.cfg.save()
    except OSError as exc:
        raise HTTPException(500, f"配置保存失败：{exc}") from exc
    return {"viewPre": mode,
            "label": VIEW_MODES[mode]["label"],
            "modes": [{"id": k, "label": v["label"], "hint": v.get("hint", "")}
                          for k, v in VIEW_MODES.items()]}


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
        "health": {"n": svc.health_n, "counts": svc.health_counts,
                   "ready": bool(svc.health_n)},
        "scan": svc.scan_state,
        "defaults": {
            "band": list(cfg.default_band),
            "windowPre": cfg.default_window_pre,
            "windowPost": cfg.default_window_post,
            "tlagMax": cfg.tlag_max,
        },
        "viewPre": getattr(cfg, "view_preprocess", DEFAULT_VIEW_MODE),
        "viewPreModes": [{"id": k, "label": v["label"], "hint": v.get("hint", "")}
                              for k, v in VIEW_MODES.items()],
        "reviewDecisions": ["pass", "fail", "flag", "cycle"],
    }


@router.get("/health")
def health(request: Request):
    svc = svc_of(request)
    return {"ok": True, "records": len(svc.records), "dataset": svc.dataset_label()}


@router.post("/scan")
def scan(request: Request, body: ScanReq):
    """启动后台扫描；已有扫描在跑/排队时直接复用那一个（不叠加）。"""
    svc = svc_of(request)
    existing = svc.active_job("scan")
    if existing is not None and not body.force:
        return {"job": existing.to_dict(), "reused": True}
    job = svc.scan_async(force=body.force, kind=body.dataset)
    return {"job": job.to_dict(), "reused": False}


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
    svc = svc_of(request)
    if svc.get_job(job_id) is None:
        raise HTTPException(404, "任务不存在")
    svc.cancel_job(job_id)      # 同时置位测量内核自己的 Event
    return {"ok": True}


@router.post("/records/query")
def query_records(request: Request, body: FilterReq):
    """记录表：过滤 + 去重 + 排序 + 分页（口径同桌面版）。"""
    svc = svc_of(request)
    if not svc.records:
        empty = {"total": 0, "shown": 0, "groups": 0,
                 "counts": {"pending": 0, "pass": 0, "fail": 0, "flag": 0, "cycle": 0},
                 "grades": {}, "reasons": {}, "hidden": {"snr2": 0, "nograde": 0},
                 "doneVisible": 0, "dedupe": body.dedupe,
                 "global": {"total": 0, "groups": 0, "counts": {}, "hidden": {}}}
        return {"rows": [], "offset": 0, "limit": body.limit, "total": 0,
                "stats": empty, "message": "尚未扫描，请先扫描"}
    reviews = svc.reviews()
    res = apply_filter(svc, _spec(body), health=svc.health, queue_ids=None)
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
            # 全库口径（不随筛选变化，与旧桌面版 _refresh_stats 一致）
            "global": res.get("global") or {},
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