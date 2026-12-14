"""测量：内核清单 / 启动测量 / 轮询结果 / 历史回放。"""
from __future__ import annotations

import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..measure_service import (engine_listing, history_measurements,
                               history_summary, persisted_measurements,
                               run_engine, save_measurements)
from ..serialize import measurement
from .deps import record_of, svc_of

router = APIRouter(tags=["measure"])


#: 内核测量的全局并发闸（MFAST 会起子进程写临时目录，多标签页连点会拖垮磁盘）
_ENGINE_LOCK = threading.Semaphore(1)


class MeasureReq(BaseModel):
    engine: str = "ev_fast"
    window: tuple[float, float]
    band: tuple[float, float] = (1.0, 8.0)
    tlagMax: float = 0.5
    options: dict = Field(default_factory=dict)
    save: bool = True


@router.get("/engines")
def engines(request: Request):
    return {"engines": engine_listing(svc_of(request))}


def saved_measurements(svc, record_id: str) -> list[dict]:
    return persisted_measurements(svc, record_id)


@router.get("/records/{record_id}/history")
def history(request: Request, record_id: str):
    """历史 MFAST 回放（读盘 .res，不重跑）。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    try:
        wf = svc.waveform(rec)
    except Exception as exc:  # noqa: BLE001 — 截断/损坏的 SAC 不该变成无信息的 500
        raise HTTPException(422, detail=f"波形读取失败：{exc}") from exc
    rows = history_measurements(svc, rec, wf)
    if rows:
        svc.remember_measurements(rec.id, rows)
    return {
        "measurements": [measurement(m) for m in rows],
        "summary": history_summary(svc, rec),
        "saved": saved_measurements(svc, record_id),
    }


@router.post("/records/{record_id}/measure")
def measure(request: Request, record_id: str, body: MeasureReq):
    """同步跑一次 EV（快核 < 1 s）；MFAST 内核用 ``/measure/job``。

    ⚠ 一律过 ``_ENGINE_LOCK``：内核会起子进程/写临时目录，并且要落库，
    多标签页连点会与扫描/检查抢磁盘。
    """
    svc = svc_of(request)
    rec = record_of(request, record_id)
    with _ENGINE_LOCK:
        rows, err = run_engine(svc, rec, body.engine, window=body.window, band=body.band,
                               tlag_max=body.tlagMax, options=body.options)
    if err:
        raise HTTPException(422, detail=err)
    _merge(svc, rec, rows)
    if body.save and rows:
        save_measurements(svc, rec.id, rows)
    return {"measurements": [measurement(m) for m in rows]}


@router.post("/records/{record_id}/measure/job")
def measure_job(request: Request, record_id: str, body: MeasureReq):
    """后台跑测量（MFAST 可能几秒）；返回 job id，进度走 /api/jobs/{id}。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    ev = threading.Event()

    def work(job):
        def report(frac, msg):
            svc._update_job(job, frac, msg)
        with _ENGINE_LOCK:
            rows, err = run_engine(svc, rec, body.engine, window=body.window, band=body.band,
                                   tlag_max=body.tlagMax, options=body.options,
                                   cancel=ev, report=report)
        if err == "cancelled":
            return {"cancelled": True, "measurements": []}
        if err:
            raise RuntimeError(err)
        _merge(svc, rec, rows)
        if body.save and rows:
            save_measurements(svc, rec.id, rows)
        return {"measurements": [measurement(m) for m in rows]}

    job = svc.run_job("measure", work)
    # 让 /api/jobs/{id}/cancel 能真正打断内核（run_engine 的 cancelled 回调读这个 Event）
    from ..services import _RUNNING_CANCELS
    _RUNNING_CANCELS[job.id] = ev
    return {"job": job.to_dict()}


@router.get("/records/{record_id}/saved-measurements")
def saved(request: Request, record_id: str):
    svc = svc_of(request)
    record_of(request, record_id)
    return {"measurements": saved_measurements(svc, record_id)}


def _merge(svc, rec, rows: list) -> None:
    """把新测量并入该记录的内存列表（保留历史行）。"""
    cur = [m for m in svc.measurements_for(rec.id) if m.mode == "history"]
    svc.remember_measurements(rec.id, list(rows) + cur)

class BatchMeasureReq(BaseModel):
    """批量自动测量（没有 MFAST 时也能出 φ / δt）。"""
    engine: str = "ev_fast"
    band: list[float] = Field(default_factory=lambda: [1.0, 8.0])
    windowPre: float = 0.5
    windowPost: float = 0.9
    tlagMax: float = 0.5
    limit: int | None = None
    skipMeasured: bool = True


@router.post("/measure/batch")
def measure_batch(request: Request, body: BatchMeasureReq):
    """全库批量测量（后台 job，可取消，可断点续跑）。

    ``skipMeasured=True`` 会跳过判定库里已有该内核 ok 结果的记录 ⇒ 中断后再点一次就接着跑。
    """
    from ..check_service import JobCancelled
    from ..measure_service import batch_measure

    svc = svc_of(request)
    if body.limit is not None and body.limit <= 0:
        raise HTTPException(status_code=400, detail="limit 必须 > 0")

    def work(job):
        try:
            return batch_measure(
                svc, engine=body.engine, band=(body.band[0], body.band[1]),
                window_pre=body.windowPre, window_post=body.windowPost,
                tlag_max=body.tlagMax, limit=body.limit,
                skip_measured=body.skipMeasured,
                report=lambda f, m: svc._update_job(job, f, m),
                is_cancelled=job.cancel.is_set)
        except JobCancelled:
            return {"cancelled": True}

    return {"job": svc.run_job("measure_batch", work).to_dict()}
