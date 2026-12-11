"""路由共用的取服务 / 取记录工具。"""
from __future__ import annotations

from fastapi import HTTPException, Request

from ...core.models import Record
from ..services import WorkspaceService


def svc_of(request: Request) -> WorkspaceService:
    return request.app.state.sws.svc


def record_of(request: Request, record_id: str) -> Record:
    svc = svc_of(request)
    rec = svc.get(record_id)
    if rec is None:
        raise HTTPException(status_code=410,
                            detail=f"记录不存在或已被筛掉：{record_id}")
    return rec
