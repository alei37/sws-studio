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


@router.get("/records/{record_id}/bundle")
def record_bundle(request: Request, record_id: str,
                  pre: str | None = Query(default=None),
                  span: float = Query(default=20.0, ge=1.0, le=600.0),
                  tab: str = Query(default="", description="顺带取哪张图：fs/motion/surface，空=不取"),
                  maxpts: int = Query(default=20000, ge=200, le=50000)):
    """**切记录用的合并请求**：详情 + 波形 + 历史（+ 指定 tab 的绘图数据）。

    原来切一条记录要发 5 个请求（record / waveform / history / plotdata×2），
    其中 fs、motion 两张图在当前 tab 不是它们时根本用不上。合并后 1 个请求，
    并按 tab 只取真正要显示的那张图。响应里 ``partial: true`` 表示某项因为
    没有测量而缺失（不算错误）。
    """
    from ..measure_service import artifact_json
    from .measure_routes import history as history_route
    from .plot_routes import _pick_measurement   # 复用同一套"挑哪条测量"逻辑

    svc = svc_of(request)
    rec = record_of(request, record_id)

    out = dict(record_detail(request, record_id))
    out["waveform"] = waveform(request, record_id, maxpts=maxpts, pre=pre, span=span)
    out["history"] = history_route(request, record_id)

    plot = None
    if tab in ("fs", "motion", "surface"):
        m = _pick_measurement(svc, rec, None)
        if m is None:
            plot = {"available": False, "reason": "该记录没有可画的测量（历史 MFAST 或 EV）"}
        else:
            data = artifact_json(m, tab, maxpts=maxpts)
            plot = ({"available": True, "measurement": measurement(m), "data": data,
                     "variants": [measurement(x) for x in svc.measurements_for(rec.id)]}
                    if data else
                    {"available": False,
                     "reason": f"测量 {m.engine}/{m.variant} 没有 {tab} 数据",
                     "measurement": measurement(m)})
    out["plot"] = plot
    out["plotTab"] = tab if plot is not None else ""
    return out


@router.get("/records/{record_id}/waveform")
def waveform(request: Request, record_id: str,
             maxpts: int = Query(default=20000, ge=200, le=50000),
             pre: str | None = Query(default=None, description="看图预处理模式，见 core.preprocess.VIEW_MODES"),
             span: float = Query(default=20.0, ge=1.0, le=600.0,
                                 description="以 S 拾取为中心取多少秒（整条记录不够长时自动截短）")):
    """三分量波形（以 S 拾取为中心的 ``span`` 秒窗口；共享时间轴）。

    ``pre``：**只影响画图**的预处理（去均值 / 去线性趋势 / 带通）。
    默认取配置 ``view_preprocess``；传 ``raw`` 可看未处理的原始波形。
    测量、检查、MFAST 生产表口径**一律用原始数据**，与这里无关。

    ⚠ 为什么只给 S 附近一段（v1.4 用户定）：生产数据常是 100 s 长的 3 分量记录，
    S 窗只占其中 2 s；整条一起画时，长周期分量（实测这条主能量在 **60 s 周期**，
    幅值 234）会主导纵轴，把 S 附近的波形压成一条线，带通 0.02 Hz 也救不回来。
    S 拾取取 ``sac.t0/t5/t6`` 或记录自带的 s_pick；都没有就退回整条记录。
    """
    from ...core.preprocess import (DEFAULT_VIEW_MODE, mode_label,
                                    normalize_view_mode, prepare_for_view)

    svc = svc_of(request)
    rec = record_of(request, record_id)
    try:
        wf = svc.waveform(rec)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, detail=f"波形读取失败：{exc}") from exc

    # ---- 以 S 拾取为中心截窗
    s_pick = _pick_s(wf, rec)
    full = (float(wf.t0), float(wf.t[-1]))
    if s_pick is None:
        view = full
        center = None
    else:
        half = max(0.5, float(span)) / 2.0
        a = max(full[0], s_pick - half)
        b = min(full[1], s_pick + half)
        if b - a < 1.0:                       # 记录太短兜底：整条
            a, b = full
        view = (a, b)
        center = s_pick
    i0 = int(round((view[0] - wf.t0) * wf.fs))
    i1 = int(round((view[1] - wf.t0) * wf.fs))
    i0 = max(0, min(i0, wf.npts - 1))
    i1 = max(i0 + 1, min(i1, wf.npts))

    # ---- 预处理（只在截出的这一段上做：分块去趋势/带通都在窗内闭合，不会把窗外的
    #      长周期能量"漏"进来；窗外的 S 前噪声也不再决定纵轴）
    e_s = wf.e[i0:i1]
    n_s = wf.n[i0:i1]
    z_s = wf.z[i0:i1]
    mode = normalize_view_mode(pre or getattr(svc.cfg, "view_preprocess", DEFAULT_VIEW_MODE))
    if mode == "raw":
        e, n, z = e_s, n_s, z_s
    else:
        try:
            e, n, z = prepare_for_view(e_s, n_s, z_s, wf.fs, mode,
                                       span=view[1] - view[0])
        except Exception:  # noqa: BLE001  兜底：画图不该因为预处理挂掉
            LOG.debug("看波形预处理失败，回落原始", exc_info=True)
            e, n, z = e_s, n_s, z_s

    idx = _decimate(e, maxpts)
    t = (view[0] + idx / wf.fs)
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
        # 整条记录的绝对时间范围（拖动窗时不能越界）
        "fullT": [num(full[0]), num(full[1])],
        # 实际绘制的范围（= S 附近 span 秒，或整条记录）
        "viewT": [num(view[0]), num(view[1])],
        "span": num(view[1] - view[0]),
        "sPick": num(center),
        "pre": mode,
        "preLabel": mode_label(mode, view[1] - view[0], wf.fs),
        "meta": {k: (num(v) if isinstance(v, (int, float, np.floating)) else v)
                 for k, v in (wf.sac_meta or {}).items()
                 if k in ("t0", "t5", "t6", "evla", "evlo", "evdp", "stla", "stlo",
                          "dist", "baz", "gcarc", "kstnm", "size_detail")},
    }


def _pick_s(wf, rec) -> float | None:
    """S 到时的优先级：记录自带 s_pick → SAC 头段 t6/t5/t0（checkpick 不同版本）。"""
    for v in (rec.s_pick, (wf.sac_meta or {}).get("t6"),
              (wf.sac_meta or {}).get("t5"), (wf.sac_meta or {}).get("t0")):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if np.isfinite(f) and wf.t0 <= f <= wf.t[-1]:
            return f
    return None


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