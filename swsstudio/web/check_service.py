"""「检查 MFAST」模式的完整流水线（服务端版）。

与桌面版 ``ui/mixins/check.py::_run_check`` 一一对应，数字口径完全相同：

1. 生产解 ``best_row(rec)``（必须 ``source == "prod_ab"``）；
2. ``HealthService.resolve`` → 映射到 ``.res/.clustxy`` + 生产窗 + 频带；
3. ``stability.read_clustxy`` → ``summarize_windows``（逐窗稳定性）；
4. ``HealthService.analyze`` → ``QcResult``（体检分级）；
5. （可选）``ev_solution`` 算 λ² 面 + ``surface_sharpness``；
6. 六联图数据 ``mfast_panels.load_panels``（fs/error/wind/clusters/raw/rt）。

返回纯 dict（可直接 JSON）；绘图数据另走 ``plotdata``。
"""
from __future__ import annotations

import logging
from typing import Callable

from ..core import stability as st_mod
from ..core.catalog import best_row
from ..core.health import HealthService
from ..core.qc import cross_max

LOG = logging.getLogger("swsstudio.web.check")


def cross_group_cached(svc) -> dict:
    """按扫描版本缓存跨血缘分组（全量 8341 条不必每次检查都重建）。"""
    stamp = (svc.loaded_at, len(svc.records))
    cached = getattr(svc, "_cross_cache", None)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    groups = cross_group(svc.records)
    svc._cross_cache = (stamp, groups)
    return groups


def cross_group(records) -> dict:
    """(台站, 期, 事件) → 该组所有生产表行（跨血缘一致性用）。"""
    groups: dict[tuple, list] = {}
    for r in records or []:
        row = best_row(r)
        if row and row.get("source") == "prod_ab":
            groups.setdefault((r.station, r.period or "", r.event), []).append(row)
    return groups


class JobCancelled(Exception):
    """任务被用户取消（各 job 函数在检查点抛出）。"""


def run_check(svc, rec, *, want_surface: bool = False, tlag_max: float = 0.5,
              health: HealthService | None = None,
              cross_groups: dict | None = None,
              wf=None,
              report: Callable[[float, str], None] | None = None,
              is_cancelled: Callable[[], bool] | None = None) -> dict:
    def _rep(frac: float, msg: str) -> None:
        if is_cancelled is not None and is_cancelled():
            raise JobCancelled()
        if report:
            report(frac, msg)

    _rep(0.05, "定位生产记录/频带…")
    prod = best_row(rec)
    if not prod or prod.get("source") != "prod_ab":
        return {"state": "no_prod", "recordId": rec.id, "summary": {},
                "source": "该记录不在生产表（无 A/B 生产测量）", "prod": _prod_info(prod)}

    service = health or HealthService(svc.cfg, namespace="web")
    entry = service.resolve(rec, prod, with_window=True)
    info = _prod_info(prod, entry)
    if entry is None:
        return {"state": "no_entry", "recordId": rec.id, "source": "找不到对应 .res/.clustxy",
                "summary": {}, "prod": info}
    if not getattr(entry, "has_grid", False):
        return {"state": "no_data", "recordId": rec.id, "summary": {}, "prod": info,
                "source": f"缺少 .clustxy（{getattr(entry, 'clustxy_path', '') or '无路径'}）"}

    _rep(0.3, "读 .clustxy 逐窗表…")
    rows = st_mod.read_clustxy(entry.clustxy_path)
    if not rows:
        return {"state": "no_data", "recordId": rec.id, "summary": {}, "prod": info,
                "source": ".clustxy 为空/格式坏"}

    prod_phi = info["phi"]
    prod_dt = info["dt"]
    win = ((entry.wbeg, entry.wend)
           if entry.wbeg is not None and entry.wend is not None else None)
    from ..core.qc import band_from_record
    summary = st_mod.summarize_windows(rows, prod_phi, prod_dt,
                                       prod_window=win, prod_band=entry.band,
                                       grid_band=band_from_record(entry.record))

    _rep(0.55, "算体检分级…")
    cross = None
    if cross_groups is not None:
        cross = cross_max(cross_groups.get((rec.station, rec.period or "", rec.event), []))
    qcres = service.analyze(rec, prod, entry=entry, grid_rows=rows, cross=cross)
    qcd = qcres.to_dict()

    band = entry.band
    win_ok = win is not None and band is not None
    surface: dict = {}
    sharp: dict = {}
    note = ""
    if not want_surface:
        note = "目标函数面未算（打开「目标函数」页时自动算）"
    elif not win_ok:
        note = "缺生产窗/频带，目标函数面不算（避免拿当前窗冒充）"
    else:
        _rep(0.75, "算目标函数面…")
        if wf is None:
            wf = svc.waveform(rec)
        dts = [float(r["dt"]) for r in rows if r.get("dt") is not None]
        tlag_use = max(float(tlag_max), (prod_dt or 0.0) * 1.1,
                       (max(dts) * 1.05) if dts else 0.0, 0.05)
        tlag_use = min(tlag_use, 1.0)
        try:
            surface = st_mod.ev_solution(wf, win, band, tlag_use)
            sharp = st_mod.surface_sharpness(surface.get("surface"))
        except Exception as exc:  # noqa: BLE001
            note = f"目标函数计算失败：{exc}"
            LOG.warning("ev_solution 失败 %s", rec.id, exc_info=True)

    merged = dict(summary)
    merged.update({
        "qc_level": qcd.get("level"),
        "qc_label": qcd.get("level_label") or qcd.get("level"),
        "qc_reasons": qcd.get("reasons") or [],
        "qc_score": qcd.get("score"),
        "grid_has_prod": qcd.get("grid_has_prod"),
        "window_ok": qcd.get("window_ok"),
        "band_ok": qcd.get("band_ok", merged.get("band_ok")),
        "cross_phi": cross[0] if cross else None,
        "cross_dt": cross[1] if cross else None,
    })
    source = f"MFAST .clustxy（{len(rows)} 窗）"
    if win is not None:
        source += f" · 生产窗 {win[0]:.3f}–{win[1]:.3f} s"
    else:
        source += " · 缺生产窗"
    if band:
        source += f" · {band[0]:g}–{band[1]:g} Hz"
    else:
        source += " · 缺生产频带"

    panels = None
    try:
        from ..core.mfast_panels import load_panels
        panels = load_panels(rec, prod, svc.cfg.mfast_root, wf=wf)
    except Exception:  # noqa: BLE001
        LOG.warning("六联图数据读取失败 %s", rec.id, exc_info=True)

    _rep(0.95, "完成")
    return {
        "state": "ok",
        "recordId": rec.id,
        "source": source,
        "note": note,
        "rows": rows,
        "summary": merged,
        "qc": qcd,
        "prod": info,
        "surface": surface,
        "sharpness": sharp,
        "panels": panels,
    }


def prod_band_ctx(svc, rec, health=None) -> tuple[dict, object]:
    """给六联图/λ² 面用的「生产口径」上下文：**必须带 file + band**。

    ⚠ 生产表行只有 phi_deg/dt_s/grade/...，**没有 file/band**。直接把 ``svc.best(rec)``
    丢给 ``mfast_panels.base_for_record`` 会走进「按文件名排序取最后一个」的兜底，
    实测 2249/3635（62%）记录因此取到**别的滤波带**的 λ² 面/clusters，
    而表头仍显示生产 φ/δt —— 图与注释互相矛盾。
    这里用 ``HealthService.resolve`` 把该记录真正的生产 .res 与频带解出来。
    """
    prod = svc.best(rec)
    if not prod:
        return {}, None
    service = health or HealthService(svc.cfg, namespace="web")
    try:
        entry = service.resolve(rec, prod, with_window=True)
    except Exception:  # noqa: BLE001 — 解析失败就让上层退回兜底，不挡图
        LOG.debug("解析生产条目失败 %s", rec.id, exc_info=True)
        entry = None
    ctx = dict(prod)                    # 原始生产表键（phi_deg/dt_s/grade/snr…）
    ctx.update(_prod_info(prod, entry))  # 归一化键（phi/dt/band/window…）
    if entry is not None and getattr(entry, "res_path", None):
        ctx["file"] = entry.res_path
    return ctx, entry


def _prod_info(prod: dict | None, entry=None) -> dict:
    prod = prod or {}
    def _f(v):
        try:
            return None if v in (None, "") else float(v)
        except (TypeError, ValueError):
            return None
    return {
        "phi": _f(prod.get("phi_deg")),
        "dt": (abs(_f(prod.get("dt_s"))) if _f(prod.get("dt_s")) is not None else None),
        "grade": prod.get("grade"),
        "snr": _f(prod.get("snr")),
        "dfast": _f(prod.get("phi_err_deg")),
        "ddt": _f(prod.get("dt_err_s")),
        "lambdamax": _f(prod.get("lambdamax")),
        "source": prod.get("source"),
        "file": prod.get("res_file"),
        "record": getattr(entry, "record", None) if entry is not None else prod.get("record"),
        "window": ([entry.wbeg, entry.wend]
                   if entry is not None and entry.wbeg is not None
                   and entry.wend is not None else None),
        "band": (list(entry.band) if entry is not None and entry.band else None),
    }


def batch_health(svc, *, limit: int | None = None,
                 report: Callable[[float, str], None] | None = None,
                 is_cancelled: Callable[[], bool] | None = None) -> dict:
    """批量体检（``core.health.HealthService.batch``）；返回逐条结果 + 汇总。"""
    service = HealthService(svc.cfg, namespace="web")
    groups = cross_group(svc.records)
    recs = svc.records if limit is None else svc.records[:limit]
    out: dict[str, dict] = {}
    total = max(1, len(recs))
    for i, rec in enumerate(recs):
        if is_cancelled is not None and is_cancelled():
            raise JobCancelled()
        if report and i % 40 == 0:
            report(i / total, f"体检 {i}/{total}")
        try:
            row = best_row(rec)
            if not row or row.get("source") != "prod_ab":
                continue
            cross = cross_max(groups.get((rec.station, rec.period or "", rec.event), []))
            res = service.analyze(rec, row, cross=cross)
            out[rec.id] = res.to_dict()
        except Exception as exc:  # noqa: BLE001
            # ⚠ 不能只 debug：缺失记录会被前端当成 no_prod（「无生产测量」），
            #   把「体检失败」伪装成「没有数据」，用户发现不了批量体检有洞。
            LOG.warning("体检失败 %s", rec.id, exc_info=True)
            out[rec.id] = {"record_id": rec.id, "level": "error",
                           "level_label": "体检异常", "reasons":
                           [f"体检异常：{type(exc).__name__}: {exc}"], "score": None}
    counts: dict[str, int] = {}
    for d in out.values():
        lv = str(d.get("level") or "")
        counts[lv] = counts.get(lv, 0) + 1
    return {"results": out, "counts": counts, "n": len(out)}