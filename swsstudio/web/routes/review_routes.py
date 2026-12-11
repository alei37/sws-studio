"""人工判定：写入 / 撤销 / 历史 / 标注（A/B 点）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ...core.annotation import Annotation, AnnotationStore, canonical_record_id, infer_lineage_dir, infer_period
from ...core.models import DECISIONS
from ..serialize import annotation as ann_json, review as rev_json
from .deps import record_of, svc_of

router = APIRouter(tags=["review"])


class ReviewReq(BaseModel):
    decision: str
    comment: str = ""
    reviewer: str = ""


class AnnotReq(BaseModel):
    tFast: float | None = None
    tSlow: float | None = None
    winStart: float | None = None
    winEnd: float | None = None
    decision: str = "ok"
    qualityLabel: str = ""
    confidence: float | None = None
    splitConfidence: int | None = None
    note: str = ""


def _anno_key(rec) -> str:
    """标注库键（长血缘 record_id，与桌面版 ``_anno_key`` 一致）。"""
    sac = ""
    for comp in ("e", "n", "z"):
        p = (rec.paths or {}).get(comp)
        if p:
            sac = str(p)
            break
    base = rec.basename or rec.event or ""
    lineage = infer_lineage_dir(sac) if sac else (rec.lineage or "single")
    period = (infer_period(sac) if sac else "") or rec.period or ""
    return canonical_record_id(lineage, period, rec.station or "", base)


def _anno_store(svc) -> AnnotationStore:
    """进程内唯一实例（多线程共用连接 ⇒ 必须带锁，见 AnnotationStore）。"""
    store = svc.__dict__.get("_anno_store")
    if store is None:
        store = AnnotationStore(svc.cfg.db_path, check_same_thread=False)
        svc._anno_store = store
    return store


@router.put("/records/{record_id}/review")
def set_review(request: Request, record_id: str, body: ReviewReq):
    svc = svc_of(request)
    record_of(request, record_id)
    if body.decision not in DECISIONS:
        raise HTTPException(400, f"未知判定：{body.decision}（可选 {DECISIONS}）")
    rev = svc.store.set_review(record_id, body.decision,
                               body.comment or "",
                               reviewer=body.reviewer or svc.cfg.reviewer or "web")
    return {"review": rev_json(rev)}


@router.delete("/records/{record_id}/review")
def clear_review(request: Request, record_id: str):
    svc = svc_of(request)
    record_of(request, record_id)
    svc.store.clear_review(record_id)
    return {"ok": True}


@router.post("/records/{record_id}/review/undo")
def undo(request: Request, record_id: str):
    svc = svc_of(request)
    record_of(request, record_id)
    prev = svc.store.undo_review(record_id)
    return {"review": rev_json(prev) if prev else None}


@router.get("/records/{record_id}/review/history")
def history(request: Request, record_id: str):
    svc = svc_of(request)
    record_of(request, record_id)
    return {"history": svc.store.review_history(record_id)}


@router.get("/records/{record_id}/annotation")
def get_annotation(request: Request, record_id: str):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    ann = _anno_store(svc).latest_for(_anno_key(rec))
    return {"annotation": ann_json(ann)}


@router.post("/records/{record_id}/annotation")
def save_annotation(request: Request, record_id: str, body: AnnotReq):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    key = _anno_key(rec)
    ann = Annotation(
        record_id=key,
        lineage=key.split("|")[0] if "|" in key else "",
        period=rec.period or "",
        station=rec.station or "",
        event=rec.event or "",
        basename=rec.basename or "",
        sac_path=str((rec.paths or {}).get("e") or ""),
        s_pick=rec.s_pick,
        t_fast=body.tFast,
        t_slow=body.tSlow,
        win_start=body.winStart,
        win_end=body.winEnd,
        decision=body.decision,
        quality_label=body.qualityLabel or "",
        confidence=body.confidence,
        split_confidence=body.splitConfidence,
        note=body.note or "",
        annotator=svc.cfg.reviewer or "web",
    )
    ann.normalize()
    store = _anno_store(svc)
    ann.id = store.add(ann)
    return {"annotation": ann_json(store.get(ann.id))}