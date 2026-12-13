"""绘图数据（JSON，给前端 Canvas）与图（SVG/PNG，给导出/打印）。

同一份数据出自 ``plotdata`` ⇒ 交互图与导出图口径一致。
"""
from __future__ import annotations

from io import BytesIO

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from .. import plotdata, plotting
from ..measure_service import artifact_json, history_measurements
from ..serialize import measurement
from .deps import record_of, svc_of

router = APIRouter(tags=["plots"])


def _pick_measurement(svc, rec, variant: str | None):
    """挑要画的那条测量：显式 variant → 生产历史行 → 最新一条 live。"""
    rows = svc.measurements_for(rec.id)
    if not rows:
        try:
            wf = svc.waveform(rec)
        except Exception:  # noqa: BLE001 — 读不到波形就当作「没有这一页」，别 500
            return None
        rows = history_measurements(svc, rec, wf) if wf is not None else []
        svc.remember_measurements(rec.id, rows)
    if not rows:
        return None
    if variant:
        for m in rows:
            if m.variant == variant or m.engine == variant:
                return m
    for m in rows:
        if (m.quality or {}).get("is_production"):
            return m
    for m in rows:
        if m.is_ok:
            return m
    return rows[0]


@router.get("/records/{record_id}/plotdata/{which}")
def plot_data(request: Request, record_id: str, which: str,
              variant: str | None = Query(default=None),
              maxpts: int = Query(default=20000, ge=100, le=200000)):
    """``which`` ∈ fs | motion | surface；返回纯 JSON 数组。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    m = _pick_measurement(svc, rec, variant)
    if m is None:
        return {"available": False, "reason": "该记录没有可画的测量（历史 MFAST 或 EV）"}
    data = artifact_json(m, which, maxpts=maxpts)
    if not data:
        return {"available": False, "reason": f"测量 {m.engine}/{m.variant} 没有 {which} 数据",
                "measurement": measurement(m)}
    return {"available": True, "measurement": measurement(m), "data": data,
            "variants": [measurement(x) for x in svc.measurements_for(rec.id)]}


@router.get("/records/{record_id}/plotfig/{which}.svg")
def plot_svg(request: Request, record_id: str, which: str,
             variant: str | None = Query(default=None),
             fmt: str = Query(default="svg", pattern="^(svg|png)$"),
             title: str = ""):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    m = _pick_measurement(svc, rec, variant)
    if m is None:
        raise HTTPException(404, "没有可画的测量")
    data = artifact_json(m, which)
    if not data:
        raise HTTPException(404, f"没有 {which} 数据")
    if which == "fs":
        body = plotting.fs_svg(data, fmt, title)
    elif which == "motion":
        body = plotting.motion_svg(data, fmt, title)
    elif which == "surface":
        body = plotting.surface_svg(data, fmt, title)
    else:
        raise HTTPException(400, f"未知图形类型：{which}")
    media = "image/svg+xml" if fmt == "svg" else "image/png"
    return Response(content=body, media_type=media,
                    headers={"Cache-Control": "no-store"})


@router.get("/records/{record_id}/mfast-panels")
def mfast_panels(request: Request, record_id: str):
    """MFAST 六联图数据（fs/error/wind/clusters/raw/rt）。"""
    svc = svc_of(request)
    rec = record_of(request, record_id)
    from ...core.mfast_panels import load_panels
    # ⚠ 必须用带 file/band 的生产口径上下文（见 check_service.prod_band_ctx 的注释）：
    #   直接传 svc.best(rec) 会让 62% 的记录取到别的滤波带的数据。
    from ..check_service import prod_band_ctx
    prod, _entry = prod_band_ctx(svc, rec)
    try:
        wf = svc.waveform(rec)
    except Exception:  # noqa: BLE001
        wf = None
    panels = load_panels(rec, prod, svc.cfg.mfast_root, wf=wf)
    if panels is None:
        return {"available": False, "reason": "找不到该记录的 MFAST 原始输出（.sf/.ss/...）"}
    out = {}
    for key in ("sf", "ss", "ssc", "pm", "pmc", "sro", "sto", "src", "stc",
                "error", "clusters", "soln", "clustxy"):
        v = panels.get(key)
        out[key] = None if v is None else _tosmall(v)
    # λ² 目标函数面：29141 个点 ≈ 680 KB，但前端只画在一块 ~300×90 px 的格子图上，
    # 逐点数据纯属浪费 ⇒ 按 (lag, φ) 网格形状抽稀到 ~120×60（画出来完全一样）。
    out["error"] = _thin_error_grid(panels.get("error"), max_lag=120, max_phi=60)
    gmt = dict(panels.get("gmt") or {})
    # meta 里的 phi/dt 用生产表（.gmt 里没有）
    meta = dict(panels.get("meta") or {})
    meta["phi"] = _f(prod.get("phi_deg") if prod else None)
    meta["dt"] = _f(abs(float(prod["dt_s"])) if prod and prod.get("dt_s") not in (None, "") else None)
    out["gmt"] = gmt
    out["meta"] = meta
    out["base"] = str(panels.get("base") or "")
    raw = panels.get("raw") or {}
    if raw:
        step = max(1, len(raw.get("t", [])) // 6000)
        out["raw"] = {"t": _tosmall(raw.get("t"))[::step],
                      "e": _tosmall(raw.get("e"))[::step],
                      "n": _tosmall(raw.get("n"))[::step],
                      "z": _tosmall(raw.get("z"))[::step]}
    return {"available": True, "data": out}


def _f(v):
    try:
        return None if v in (None, "") else round(float(v), 4)
    except (TypeError, ValueError):
        return None


def _thin_error_grid(err, max_lag: int = 120, max_phi: int = 60):
    """把 (δt, φ, λ²) 三元组点云按两个坐标轴分别抽稀（不能按行抽，会把网格抽坏）。"""
    import numpy as np
    if err is None:
        return None
    a = np.asarray(err, dtype=float)
    if a.ndim != 2 or a.shape[0] == 0 or a.shape[1] < 3:
        return None
    lag_u = np.unique(a[:, 0])
    phi_u = np.unique(a[:, 1])
    if lag_u.size <= 1 or phi_u.size <= 1:
        return np.round(a, 5).tolist()
    keep_lag = set(lag_u[:: max(1, int(np.ceil(lag_u.size / max_lag)))].tolist())
    keep_phi = set(phi_u[:: max(1, int(np.ceil(phi_u.size / max_phi)))].tolist())
    # 两端各留一个，保证范围不被抽掉
    keep_lag.add(float(lag_u[-1])); keep_phi.add(float(phi_u[-1]))
    m = np.isin(a[:, 0], list(keep_lag)) & np.isin(a[:, 1], list(keep_phi))
    return np.round(a[m], 5).tolist()


def _tosmall(arr, limit: int = 40000):
    import numpy as np
    if arr is None:
        return None
    a = np.asarray(arr, dtype=float)
    if a.ndim == 2 and a.shape[0] > limit:
        step = int(np.ceil(a.shape[0] / limit))
        a = a[::step]
    return np.round(a, 5).tolist()


@router.get("/records/{record_id}/mfast-six.svg")
def mfast_six_svg(request: Request, record_id: str,
                  fmt: str = Query(default="svg", pattern="^(svg|png)$")):
    svc = svc_of(request)
    rec = record_of(request, record_id)
    from ...core.mfast_panels import load_panels
    from ..check_service import prod_band_ctx
    prod, _entry = prod_band_ctx(svc, rec)     # 同上：必须带 file/band
    panels = load_panels(rec, prod, svc.cfg.mfast_root)
    if panels is None:
        raise HTTPException(404, "没有 MFAST 原始输出")
    body = plotting.six_svg(panels, fmt)
    return Response(content=body,
                    media_type="image/svg+xml" if fmt == "svg" else "image/png")