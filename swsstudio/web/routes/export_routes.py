"""导出：核验 TSV / 视图 CSV / 标注表 / 图（SVG、PNG）。"""
from __future__ import annotations

import csv
import io
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from ...core.annotation import write_table
from ...core.models import DECISION_LABELS
from ..filters import FilterSpec, apply_filter
from .deps import record_of, svc_of

router = APIRouter(tags=["export"])


def _csv_response(text: str, filename: str, media: str = "text/csv") -> StreamingResponse:
    return StreamingResponse(io.BytesIO(text.encode("utf-8")),
                             media_type=f"{media}; charset=utf-8",
                             headers={"Content-Disposition":
                                      f'attachment; filename="{filename}"'})


@router.get("/export/review.csv")
def export_review(request: Request):
    """判定库全量导出（口径见 ``review_store.export_csv``：decision + review 两套词表）。"""
    svc = svc_of(request)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "review.csv"
        n = svc.store.export_csv(out)
        text = out.read_text(encoding="utf-8")
    if n == 0:
        raise HTTPException(404, "判定库里没有记录")
    return _csv_response(text, "sws_review.csv")


@router.post("/export/view.csv")
def export_view(request: Request, spec: dict):
    """当前筛选视图导出（与桌面版「导出视图」同列）。"""
    svc = svc_of(request)
    f = FilterSpec(
        text=spec.get("text", ""), lineage=spec.get("lineage", ""),
        period=spec.get("period", ""), grade=spec.get("grade", "all"),
        decision=spec.get("decision", "all"), health=spec.get("health", "all"),
        nograde=spec.get("nograde", "all"), station=spec.get("station", ""),
        dedupe=bool(spec.get("dedupe", True)),
        hide_snr2=bool(spec.get("hideSnr2", True)),
        hide_nograde=bool(spec.get("hideNograde", True)),
        sort=spec.get("sort", "station"), ascending=bool(spec.get("ascending", True)),
    )
    # ⚠ 必须把体检结果一起传进去：apply_filter 拿不到 health 时会把所有记录
    #   归为 no_prod ⇒ 前端带「体检=稳/可疑」筛选导出会得到 0 行（实测 total=516 却导 0 行）。
    res = apply_filter(svc, f, health=svc.health)
    reviews = svc.reviews()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["record_id", "station", "event", "lineage", "period", "grade",
                "phi", "dt", "snr", "max_snr", "decision", "decision_label",
                "comment", "reviewed_at"])
    for rid in res["ids"]:
        rec = svc.rec_by_id.get(rid)
        if rec is None:
            continue
        best = svc.best(rec) or {}
        rev = reviews.get(rid)
        dec = rev.decision if rev else "pending"
        w.writerow([rid, rec.station, rec.event, rec.lineage or "", rec.period or "",
                    best.get("grade") or "", best.get("phi_deg"),
                    best.get("dt_s"), best.get("snr"), svc.max_snr(rec), dec,
                    DECISION_LABELS.get(dec, dec), rev.comment if rev else "",
                    rev.updated_at if rev else ""])
    return _csv_response(buf.getvalue(), "sws_view.csv")


@router.get("/export/annotations.csv")
def export_annotations(request: Request):
    svc = svc_of(request)
    from .review_routes import _anno_store
    store = _anno_store(svc)
    rows = store.export_rows()
    if not rows:
        raise HTTPException(404, "还没有标注")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "anno.csv"
        write_table(rows, out, fmt="csv")
        text = out.read_text(encoding="utf-8")
    return _csv_response(text, "sws_annotations.csv")


@router.post("/export/queue.tsv")
def export_queue(request: Request, payload: dict):
    """把判定回写进核验队列 TSV（复用 ``core.queue``，绝不覆盖原件）。

    body：``{"path": "<源队列 TSV>"}``。返回的 TSV 里 ``review`` 列 =
    本判定库里的人工判定（pass→ok / fail→bad / flag→unsure / cycle→bad），
    空值才填、已有的不覆盖（``core.queue.export_queue`` 的约定）。
    """
    svc = svc_of(request)
    src = str(payload.get("path") or "")
    if not src:
        raise HTTPException(400, "缺少队列路径 path")
    from ...core.queue import export_queue as _export
    from ...core.queue import load_queue, resolve_to_records

    try:
        items = load_queue(src)
    except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
        raise HTTPException(400, f"读不到/解析不了队列文件：{exc}") from exc
    if not items:
        raise HTTPException(400, "队列里没有可解析的行")
    items = resolve_to_records(items, svc.records)
    reviews = svc.reviews()
    word = {"pass": "ok", "fail": "bad", "flag": "unsure", "cycle": "bad"}
    decisions = {
        rid: word[rev.decision] for rid, rev in reviews.items()
        if rid in {it.record_id for it in items} and rev.decision in word
    }
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "queue_reviewed.tsv"
        try:
            n = _export(items, out, decisions)
        except ValueError as exc:      # 原地覆盖保护
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(422, f"写回失败：{exc}") from exc
        if n == 0:
            raise HTTPException(404, "没有可回写的行")
        data = out.read_bytes()
    name = Path(src).stem + ".reviewed.tsv"
    return StreamingResponse(io.BytesIO(data), media_type="text/tab-separated-values",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/export/figure.svg")
def export_figure(request: Request, record_id: str = Query(...),
                  which: str = Query(default="fs")):
    """单图导出（与界面同数据）。"""
    from .. import plotting
    from ..measure_service import artifact_json
    from .plot_routes import _pick_measurement

    svc = svc_of(request)
    rec = record_of(request, record_id)
    m = _pick_measurement(svc, rec, None)
    if m is None:
        raise HTTPException(404, "没有可导出的测量")
    data = artifact_json(m, which)
    if not data:
        raise HTTPException(404, f"没有 {which} 数据")
    fn = {"fs": plotting.fs_svg, "motion": plotting.motion_svg,
          "surface": plotting.surface_svg}.get(which)
    if fn is None:
        raise HTTPException(400, f"未知图类型 {which}")
    body = fn(data, "svg")
    return Response(content=body, media_type="image/svg+xml",
                    headers={"Content-Disposition":
                             f'attachment; filename="{rec.station}_{which}.svg"'})