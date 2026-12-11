"""core 对象 → JSON（Web 契约的唯一出口）。

原则：
- **不重算任何数字**：只做类型转换（Path→str、numpy→list、tuple→list）；
- 大数组（波形、artifacts）不在这里序列化，走 ``/waveform`` 与 ``/plotdata``；
- 字段命名用 camelCase 方便前端，但数值/字段与原对象一一对应。
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..core.models import (DECISION_LABELS, DECISION_PENDING, Measurement,
                           Record, Review)


def num(v: Any) -> float | None:
    """numpy 标量 / NaN / None → JSON 安全的 float|None。"""
    if v is None or isinstance(v, bool):
        return float(v) if isinstance(v, bool) else None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def pair(v: Any) -> list[float | None]:
    """``(lo, hi)`` → ``[num(lo), num(hi)]``，None/短元组/非序列都安全。"""
    try:
        lo = v[0]
        hi = v[1] if len(v) > 1 else None
    except (TypeError, IndexError, KeyError):
        return [None, None]
    return [num(lo), num(hi)]


def int_or_none(v: Any) -> int | None:
    f = num(v)
    return None if f is None else int(round(f))


def record_row(rec: Record, *, best: dict | None, max_snr: float | None,
               nograde: dict | None, review: Review | None,
               decision_labels: dict | None = None) -> dict:
    """记录表一行（筛选用；不含波形）。"""
    labels = decision_labels or DECISION_LABELS
    decision = review.decision if review else DECISION_PENDING
    meta = rec.meta or {}
    return {
        "id": rec.id,
        "station": rec.station,
        "event": rec.event,
        "basename": rec.basename,
        "lineage": rec.lineage or "",
        "period": rec.period or "",
        "sPick": num(rec.s_pick),
        "grade": (best or {}).get("grade") or "",
        "phi": num((best or {}).get("phi_deg")),
        "dt": num((best or {}).get("dt_s")),
        "snr": num((best or {}).get("snr")),
        "bandLo": num((best or {}).get("band_lo")),
        "bandHi": num((best or {}).get("band_hi")),
        "wbeg": num((best or {}).get("wbeg")),
        "wend": num((best or {}).get("wend")),
        "source": (best or {}).get("source") or "",
        "nMfast": len(rec.mfast or []),
        "maxSnr": num(max_snr),
        "nogradeReason": (nograde or {}).get("reason") or "",
        "nogradeCode": (nograde or {}).get("code") or "",
        "nogradeText": (nograde or {}).get("text") or "",
        "decision": decision,
        "decisionLabel": labels.get(decision, decision),
        "comment": review.comment if review else "",
        "reviewedAt": review.updated_at if review else "",
        "dist": num(meta.get("dist")),
        "baz": num(meta.get("baz")),
        "evla": num(meta.get("evla")),
        "evlo": num(meta.get("evlo")),
        "evdp": num(meta.get("evdp")),
        "stla": num(meta.get("stla")),
        "stlo": num(meta.get("stlo")),
        "mag": num(meta.get("mag")),
        "time": str(meta.get("time") or meta.get("otime") or ""),
        "sizeOk": meta.get("size_ok"),
        "source_kind": rec.source or "",
    }


def mfast_row(row: dict) -> dict:
    """一条历史 MFAST 测量（.res / 生产表行）。"""
    return {
        "record": row.get("record") or "",
        "grade": row.get("grade") or "",
        "phi": num(row.get("phi_deg")),
        "dt": num(row.get("dt_s")),
        "dfast": num(row.get("phi_err_deg")),
        "ddt": num(row.get("dt_err_s")),
        "snr": num(row.get("snr")),
        "bandLo": num(row.get("band_lo")),
        "bandHi": num(row.get("band_hi")),
        "wbeg": num(row.get("wbeg")),
        "wend": num(row.get("wend")),
        "tlagMax": num(row.get("tlag_max")),
        "spol": num(row.get("spol")),
        "anginc": num(row.get("anginc")),
        "source": row.get("source") or "",
        "resFile": str(row.get("res_file") or ""),
        "isProduction": bool(row.get("source") == "prod_ab"),
    }


def measurement(m: Measurement, *, with_scalars_only: bool = True) -> dict:
    """一次测量 → JSON。artifacts 里的数组走 ``plotdata``，这里只给标量与摘要。"""
    art = m.artifacts or {}
    return {
        "engine": m.engine,
        "variant": m.variant,
        "mode": m.mode,
        "status": m.status,
        "phi": num(m.phi_deg),
        "phiFolded": num(m.phi_folded),
        "dt": num(m.dt_s),
        "dtMs": num(None if m.dt_s is None else float(m.dt_s) * 1000.0),
        "window": pair(m.window),
        "band": pair(m.band),
        "grade": m.grade or "",
        "note": m.note or "",
        "runtime": num(m.runtime_s),
        "createdAt": m.created_at or "",
        "quality": {k: num(v) for k, v in (m.quality or {}).items()},
        "isOk": bool(m.is_ok),
        "hasFs": art.get("fast") is not None and art.get("slow") is not None,
        "hasSurface": art.get("surface") is not None,
        "sPick": num(art.get("s_pick")),
    }


def measurement_row_from_db(d: dict) -> dict:
    """``review_store.latest_measurements()`` 的行 → JSON。"""
    return {
        "id": d.get("id"),
        "recordId": d.get("record_id"),
        "engine": d.get("engine") or "",
        "variant": d.get("variant") or "",
        "mode": d.get("mode") or "",
        "status": d.get("status") or "",
        "phi": num(d.get("phi_deg")),
        "dt": num(d.get("dt_s")),
        "grade": d.get("grade") or "",
        "note": d.get("note") or "",
        "runtime": num(d.get("runtime_s")),
        "createdAt": d.get("created_at") or "",
    }


def review(rev: Review | None) -> dict:
    if rev is None:
        return {"recordId": "", "decision": DECISION_PENDING,
                "label": DECISION_LABELS[DECISION_PENDING], "comment": "",
                "reviewer": "", "updatedAt": ""}
    return {
        "recordId": rev.record_id,
        "decision": rev.decision,
        "label": DECISION_LABELS.get(rev.decision, rev.decision),
        "comment": rev.comment or "",
        "reviewer": rev.reviewer or "",
        "updatedAt": rev.updated_at or "",
    }


def annotation(ann) -> dict | None:
    if ann is None:
        return None
    return {
        "id": ann.id,
        "recordId": ann.record_id,
        "lineage": ann.lineage,
        "period": ann.period,
        "station": ann.station,
        "event": ann.event,
        "basename": ann.basename,
        "sPick": num(ann.s_pick),
        "labelType": ann.label_type,
        "tFast": num(ann.t_fast),
        "tSlow": num(ann.t_slow),
        "winStart": num(ann.win_start),
        "winEnd": num(ann.win_end),
        "decision": ann.decision,
        "confidence": num(ann.confidence),
        "qualityLabel": ann.quality_label,
        "splitConfidence": int_or_none(ann.split_confidence),
        "annotator": ann.annotator,
        "note": ann.note,
        "createdAt": ann.created_at,
        "updatedAt": ann.updated_at,
    }


def ndarray(v: Any, digits: int = 6) -> list:
    """numpy 数组 → 圆整后的 list（减小 JSON 体积）。"""
    if v is None:
        return []
    arr = np.asarray(v, dtype=float)
    if arr.ndim == 0:
        return [round(float(arr), digits)]
    return np.round(arr, digits).tolist()