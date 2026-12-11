"""事件图：静态要素 + 快波方向短棒（前端 Canvas 绘制，离线无瓦片）。"""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, Request
from pydantic import BaseModel

from ...core.catalog import best_row
from ...core.event_map_live import (event_points, fault_segments, map_bounds,
                                    station_points)
from ..serialize import num
from .deps import record_of, svc_of

router = APIRouter(tags=["map"])


class MapReq(BaseModel):
    onlyFiltered: bool = False
    visibleIds: list[str] | None = None
    currentId: str | None = None


def _directions(records) -> dict[str, tuple[float, float | None]]:
    """每条记录的快波 φ（生产解优先）+ δt。"""
    out: dict[str, tuple[float, float | None]] = {}
    for rec in records:
        row = best_row(rec)
        if not row or row.get("phi_deg") in (None, ""):
            continue
        try:
            phi = float(row["phi_deg"])
            dt = abs(float(row.get("dt_s") or 0.0))
        except (TypeError, ValueError):
            continue
        out[rec.id] = (phi, dt)
    return out


def _stations(records) -> list:
    pts: dict[str, tuple] = {}
    for rec in records or []:
        meta = rec.meta or {}
        try:
            la = float(meta.get("stla"))
            lo = float(meta.get("stlo"))
        except (TypeError, ValueError):
            continue
        if abs(la) >= 999 or abs(lo) >= 999:
            continue
        if not (-90 <= la <= 90 and -180 <= lo <= 180):
            continue
        # station_points() 的约定是 (name, lat, lon)，出口再转成 {lon, lat}
        pts[rec.station] = (rec.station, la, lo)
    return list(pts.values())


def _payload(events, stations, faults, current, bounds):
    """map_payload 期望 station 为 (name, lon, lat, elev)；本文件收集的是 (name, lat, lon)。"""
    from ..plotdata import map_payload
    st = [(n, lo, la) for (n, la, lo) in stations]
    return map_payload(events, st, faults, current, bounds)


@router.post("/map")
def map_data(request: Request, body: MapReq):
    svc = svc_of(request)
    recs = svc.records
    if body.onlyFiltered and body.visibleIds is not None:
        keep = set(body.visibleIds)
        recs = [r for r in recs if r.id in keep]
    dirs = _directions(svc.records)
    events = []
    for lon, lat, rid in event_points(recs):
        d = dirs.get(rid)
        item = {"id": rid, "lon": num(lon), "lat": num(lat)}
        if d:
            item["phi"] = num(d[0])
            item["dt"] = num(d[1])
        events.append(item)
    stations = _stations(svc.records)
    faults = [[(float(x), float(y)) for x, y in zip(lon, lat)]
              for lon, lat in fault_segments()]
    bounds = map_bounds(recs if recs else svc.records, stations)
    current = None
    if body.currentId:
        rec = svc.get(body.currentId)
        if rec is not None:
            meta = rec.meta or {}
            phi, dt = dirs.get(rec.id, (None, None))
            current = {
                "id": rec.id, "station": rec.station, "event": rec.event,
                "evlo": num(meta.get("evlo")), "evla": num(meta.get("evla")),
                "stlo": num(meta.get("stlo")), "stla": num(meta.get("stla")),
                "phi": num(phi), "dt": num(dt),
                "dist": num(meta.get("dist")), "evdp": num(meta.get("evdp")),
                "mag": num(meta.get("mag")),
            }
    return _payload(events, stations, faults, current, bounds)


@router.get("/map/local/{record_id}")
def map_local(request: Request, record_id: str):
    """局部放大范围：事件–台站外包（与桌面版 local_bounds 一致）。"""
    from ...core.event_map_live import local_bounds
    rec = record_of(request, record_id)
    meta = rec.meta or {}
    lon = 0.0
    for lon, lat, rid in event_points([rec]):
        b = local_bounds(lon, lat, float(meta.get("stlo") or lon),
                         float(meta.get("stla") or lat))
        return {"bounds": [num(v) for v in b]}
    return {"bounds": None}