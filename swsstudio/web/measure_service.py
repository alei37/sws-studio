"""测量相关服务：历史 MFAST 回放、内核测量（EV/MFAST/插件）。

与桌面版 ``ui/mixins/measure.py`` 行为一致：
- 切记录时**先摆历史 MFAST**（读盘上 .res，不重跑）；
- 测量内核走 ``core.engines.registry``，可取消（``threading.Event``）；
- 测量结果写 ``review_store.measurements``（与桌面版同一个库）。
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from ..core import history
from ..core.catalog import best_row
from ..core.engines.base import MeasureRequest
from ..core.engines.registry import all_engines, get_engine

LOG = logging.getLogger("swsstudio.web.measure")


def history_measurements(svc, rec, wf) -> list:
    """读盘上历史 MFAST（.res）→ Measurement 列表（含 artifacts）。"""
    prod = best_row(rec)
    rows = history.find_rows(svc.cfg.mfast_root, rec.lineage, rec.station, rec.event)
    if not rows:
        return []
    return history.build_measurements(wf, rows, prod_row=prod, s_pick=rec.s_pick,
                                      rec_lineage=rec.lineage or "")


def history_summary(svc, rec) -> str:
    rows = history.find_rows(svc.cfg.mfast_root, rec.lineage, rec.station, rec.event)
    return history.summarize(rows, prod_row=best_row(rec)) if rows else ""


def engine_listing(svc) -> list[dict]:
    """内核清单（含可用性）。与桌面版下拉框同源。"""
    out = []
    for info in all_engines():
        item = dict(info)
        item["capabilities"] = list(info.get("capabilities") or ())
        out.append(item)
    return out


def run_engine(svc, rec, engine_id: str, *, window, band, tlag_max: float,
               options: dict | None = None, cancel: threading.Event | None = None,
               report=None):
    """跑一次内核测量，返回 (measurements, error_str)。

    ``options`` 给内核的额外参数（如 s_pick / station / event）。
    """
    eng = get_engine(engine_id)
    if eng is None:
        return [], f"未知内核: {engine_id}"
    wf = svc.waveform(rec)
    opts = dict(options or {})
    opts.setdefault("s_pick", rec.s_pick)
    opts.setdefault("station", rec.station)
    opts.setdefault("event", rec.event)
    req = MeasureRequest(
        waveform=wf,
        window=(float(window[0]), float(window[1])),
        band=(float(band[0]), float(band[1])),
        tlag_max=float(tlag_max),
        options=opts,
        progress=(lambda frac, msg: report(frac, msg)) if report else None,
        cancelled=(lambda: bool(cancel and cancel.is_set())),
    )
    try:
        rows = eng.measure(req)
    except Exception as exc:  # noqa: BLE001 - 内核约定不抛异常，这里再兜一层
        LOG.exception("内核 %s 抛异常", engine_id)
        return [], f"{type(exc).__name__}: {exc}"
    if cancel is not None and cancel.is_set():
        return [], "cancelled"
    return list(rows or []), ""


def persisted_measurements(svc, record_id: str, limit: int = 8) -> list[dict]:
    rows = svc.store.latest_measurements(record_id, limit=limit)
    from .serialize import measurement_row_from_db
    return [measurement_row_from_db(r) for r in rows]


def save_measurements(svc, record_id: str, rows: list) -> int:
    """只写「新测量」：历史回放不落库、同参数不重复写。"""
    try:
        return svc.store.add_measurements(record_id, rows, skip_history=True,
                                          skip_existing=True)
    except Exception:  # noqa: BLE001
        LOG.warning("测量写库失败 %s", record_id, exc_info=True)
        return 0


def artifact_json(m, which: str, maxpts: int = 20000) -> dict[str, Any]:
    """把一条测量的 artifacts 转成绘图数据（前端与导出共用）。"""
    from . import plotdata

    art = getattr(m, "artifacts", None) or {}
    if which == "fs":
        return plotdata.fs_payload(art, maxpts=maxpts) or {}
    if which == "motion":
        return plotdata.motion_payload(art) or {}
    if which == "surface":
        return plotdata.surface_payload(art) or {}
    return {}