"""记录列表的筛选 / 去重 / 统计（**口径照搬桌面版 v0.35.2**，不重新发明）。

对应关系：
- ``_group_key`` / ``_dedupe_ids``      ← ui/mixins/records.py（血缘 real > nlloc > velest）
- ``apply_filter``                     ← ui/mixins/records.py ``_apply_filter``
  （顺序：评级 → 无评级 → 判定 → 去重 → SNR<2 → 无评级隐藏 → 文本）
- ``stats``                            ← ui/mixins/records.py ``_refresh_stats``
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..core.catalog import best_grade, best_row
from ..core.models import (DECISION_CYCLE, DECISION_FAIL, DECISION_FLAG,
                           DECISION_LABELS, DECISION_PASS, DECISION_PENDING)
from ..core.queue import lineage_rank


@dataclass
class FilterSpec:
    text: str = ""
    lineage: str = ""            # "" = 全部
    period: str = ""
    grade: str = "all"           # all | ab | cd | null | nonab
    decision: str = "all"        # all | pending | pass | fail | flag | cycle
    health: str = "all"          # all | susp | ok | warn | bad | no_data | no_prod
    nograde: str = "all"         # all | graded | snr_gate | grader_crash | pre_reject
    station: str = ""
    dedupe: bool = True
    hide_snr2: bool = True
    hide_nograde: bool = True
    queue_only: bool = False
    sort: str = "station"
    ascending: bool = True


def group_key(rec) -> tuple[str, str, str]:
    if rec is None:
        return ("", "", "")
    return (rec.station, rec.period or "", rec.basename)


def _lineage_rank(rec) -> tuple[int, str, str]:
    if rec is None:
        return (99, "", "")
    rank, name = lineage_rank(rec.lineage or "")
    return (rank, name, rec.id)


def dedupe_ids(records: dict, ids: list[str], *,
               prefer: Callable[[str], bool] | None = None) -> tuple[list[str], int]:
    """按 (台站, 期次, basename) 去重，每组留一条。

    ``prefer`` 用来把「会被后面的隐藏规则筛掉的成员」排到后面 —— 否则会出现
    **去重选中的 real 被 SNR/无评级筛掉、同组的 nlloc/velest 本来可见却也一起消失**
    （2026-12-13 实测 42 个事件被这样整组吞掉）。
    同组内排序：先看 prefer（可见优先），再按血缘 real > nlloc > velest。
    """
    groups: dict[tuple, list[str]] = {}
    for rid in ids:
        groups.setdefault(group_key(records.get(rid)), []).append(rid)

    def rank(r: str):
        ok = 0 if (prefer is None or prefer(r)) else 1
        return (ok, *_lineage_rank(records.get(r)))

    keep = {min(members, key=rank) for members in groups.values()}
    return [rid for rid in ids if rid in keep], len(groups)


def _grade_ok(rec, mode: str) -> bool:
    if mode in ("", "all"):
        return True
    g = best_grade(rec)
    if mode == "ab":
        return g in ("A", "B")
    if mode == "cd":
        return g in ("C", "D")
    if mode == "null":
        return g == "N"
    if mode == "nonab":
        return g in ("C", "D", "N")
    if mode in ("graded", "has"):
        return bool(g)
    return True


def _snr_ok(rec, max_snr: float | None) -> bool:
    """SNR<2 才隐藏；**未知 SNR 不隐藏**（与旧版一致，别把没数据当坏数据）。"""
    return max_snr is None or max_snr >= 2.0


def apply_filter(svc, spec: FilterSpec, *, health: dict | None = None,
                 queue_ids: set[str] | None = None) -> dict:
    """返回 {ids, groups, counts, hidden}；不含行数据（行在 routes 里组装）。"""
    reviews = svc.reviews()
    ids: list[str] = []
    for rec in svc.records:
        rid = rec.id
        if spec.queue_only and queue_ids is not None and rid not in queue_ids:
            continue
        if spec.lineage and (rec.lineage or "") != spec.lineage:
            continue
        if spec.period and (rec.period or "") != spec.period:
            continue
        if spec.station and rec.station != spec.station:
            continue
        if not _grade_ok(rec, spec.grade):
            continue
        reason = (svc.nograde_info(rec) or {}).get("reason") or ""
        if spec.nograde not in ("", "all"):
            if spec.nograde == "graded":
                if not best_grade(rec):
                    continue
            elif reason != spec.nograde:
                continue
        if spec.decision not in ("", "all"):
            review = reviews.get(rid)
            decision = review.decision if review else DECISION_PENDING
            if decision != spec.decision:
                continue
        if spec.health not in ("", "all"):
            qc = (health or {}).get(rid) or {}
            # 批量体检只覆盖生产测量行；没有体检结果 == 无生产测量（否则「无生产解」
            # 这个选项永远筛不出东西 —— v1.1 实测筛出 0 条）
            level = str(qc.get("level") or "") or "no_prod"
            if spec.health == "susp":
                if level not in ("bad", "warn", "no_data"):
                    continue
            elif level != spec.health:
                continue
        ids.append(rid)

    # 隐藏规则先算成谓词（不改变 ids），供去重时优先挑「不会被隐藏」的那条血缘
    def _visible(rid: str) -> bool:
        rec = svc.rec_by_id.get(rid)
        if spec.hide_snr2 and not _snr_ok(rec, svc.max_snr(rec)):
            return False
        if spec.hide_nograde and (svc.nograde_info(rec) or {}).get("reason"):
            return False
        return True

    groups = 0
    if spec.dedupe:
        ids, groups = dedupe_ids(svc.rec_by_id, ids, prefer=_visible)
    else:
        groups = len({group_key(svc.rec_by_id.get(r)) for r in ids})

    hidden_snr = 0
    if spec.hide_snr2:
        keep = []
        for rid in ids:
            if _snr_ok(svc.rec_by_id.get(rid), svc.max_snr(svc.rec_by_id.get(rid))):
                keep.append(rid)
            else:
                hidden_snr += 1
        ids = keep

    hidden_nograde = 0
    if spec.hide_nograde:
        keep = []
        for rid in ids:
            rec = svc.rec_by_id.get(rid)
            if (svc.nograde_info(rec) or {}).get("reason"):
                hidden_nograde += 1
            else:
                keep.append(rid)
        ids = keep

    if spec.text:
        needle = spec.text.strip().lower()
        keep = []
        for rid in ids:
            rec = svc.rec_by_id.get(rid)
            if rec is None:
                continue
            review = reviews.get(rid)
            hay = " ".join([
                rec.station, rec.event, rec.period or "", rec.lineage or "",
                DECISION_LABELS.get(review.decision if review else DECISION_PENDING, ""),
            ]).lower()
            if needle in hay:
                keep.append(rid)
        ids = keep

    # 排序
    key = spec.sort or "station"

    def sort_key(rid: str):
        rec = svc.rec_by_id.get(rid)
        if rec is None:
            return ("",)
        best = best_row(rec) or {}
        if key == "event":
            return (rec.event or "", rec.station)
        if key == "grade":
            return (best.get("grade") or "~", rec.station)
        if key == "snr":
            return (svc.max_snr(rec) or -1.0,)
        if key == "phi":
            return (best.get("phi_deg") if best.get("phi_deg") is not None else 999.0,)
        if key == "dt":
            return (best.get("dt_s") if best.get("dt_s") is not None else 999.0,)
        if key == "decision":
            rv = reviews.get(rid)
            return (rv.decision if rv else DECISION_PENDING, rec.station)
        return (rec.station or "", rec.event or "")

    ids = sorted(ids, key=sort_key, reverse=not spec.ascending)

    counts = {d: 0 for d in (DECISION_PASS, DECISION_FAIL, DECISION_FLAG,
                             DECISION_CYCLE, DECISION_PENDING)}
    grades: dict[str, int] = {}
    reasons: dict[str, int] = {}
    for rec in svc.records:
        review = reviews.get(rec.id)
        counts[review.decision if review else DECISION_PENDING] += 1
        g = best_grade(rec)
        if g:
            grades[g] = grades.get(g, 0) + 1
        r = (svc.nograde_info(rec) or {}).get("reason")
        if r:
            reasons[r] = reasons.get(r, 0) + 1

    done_visible = sum(1 for rid in ids if rid in reviews)

    # ---- 全库口径（与旧桌面版 _refresh_stats 一致：这些数字不随筛选变化）
    global_hidden_snr = 0
    global_hidden_nograde = 0
    global_groups = len({group_key(r) for r in svc.records})
    for rec in svc.records:
        if not _snr_ok(rec, svc.max_snr(rec)):
            global_hidden_snr += 1
        if (svc.nograde_info(rec) or {}).get("reason"):
            global_hidden_nograde += 1

    return {
        "ids": ids,
        "groups": groups,
        "doneVisible": done_visible,
        "counts": counts,
        "grades": grades,
        "reasons": reasons,
        # 视图内（当前筛选结果里被隐藏的条数）
        "hidden": {"snr2": hidden_snr, "nograde": hidden_nograde},
        "total": len(svc.records),
        # 全库（与旧桌面版一致，不随筛选变化）
        "global": {
            "total": len(svc.records),
            "groups": global_groups,
            "hidden": {"snr2": global_hidden_snr, "nograde": global_hidden_nograde},
            "counts": counts,
        },
    }