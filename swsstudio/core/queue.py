"""核验队列：把外部 TSV 队列（人眼核验优先队列 / 拼版索引）接进 GUI。

用途
----
主项目的「人眼核验」工作流产出一张优先队列 TSV
（`results/mfast_review/priority_queue.tsv`、拼版索引 `figs/review/packet*/packet_index.tsv`），
里面每行是一条待人眼确认的测量，含 `record`（记录 basename）、`sta`、`_lineage`/`_period`
（或 `lineage`/`period`）以及一个待填的 `review` 列。

本模块负责：

* :func:`load_queue` —— 读队列 TSV，把每行映射成 GUI 的 ``record.id``
  （``<lineage>|<period>|<station>|<stem>``，与 :mod:`swsstudio.core.catalog` 一致）；
* :func:`export_queue` —— 把 GUI 里的判定回写成一份**新** TSV（``review`` 列填
  ``ok`` / ``bad`` / ``unsure``），**绝不覆盖原件**。

判定词表与主项目一致：``ok`` = 合格、``bad`` = 不合格、``unsure`` = 待复核。
"""
from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path

LOG = logging.getLogger(__name__)

# GUI 判定 → 队列 review 列的取值（与主项目 review TSV 口径一致）
REVIEW_OK = "ok"
REVIEW_BAD = "bad"
REVIEW_UNSURE = "unsure"

_LINEAGE_KEYS = ("_lineage", "lineage")
_PERIOD_KEYS = ("_period", "period")
_STATION_KEYS = ("sta", "station")
_RECORD_KEYS = ("record", "basename", "event")


@dataclass
class QueueItem:
    """队列中的一行。"""

    record_id: str
    row: dict[str, str] = field(default_factory=dict)

    @property
    def review_key(self) -> str:
        """用于查表的主键（stem 形式，便于跨血缘 fallback）。"""
        return self.row.get("record") or self.row.get("basename") or ""


def _first(row: dict[str, str], keys: tuple[str, ...]) -> str:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def load_queue(path: str | Path) -> list[QueueItem]:
    """读队列 TSV → 队列项列表（保持原文件行序）。

    缺 ``_lineage`` / ``_period`` 列的行也会保留（record_id 退化为 ``na|na|...``），
    这样「只有 stem + 台站」的旧表也能加载。
    """
    p = Path(path)
    items: list[QueueItem] = []
    with p.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            if not row:
                continue
            rec = _first(row, _RECORD_KEYS)
            sta = _first(row, _STATION_KEYS)
            if not rec and not sta:
                continue
            lineage = _first(row, _LINEAGE_KEYS) or "na"
            period = _first(row, _PERIOD_KEYS) or "na"
            rid = f"{lineage}|{period}|{sta}|{rec}"
            items.append(QueueItem(record_id=rid, row={k: (v or "") for k, v in row.items()}))
    LOG.info("载入核验队列 %s: %d 条", p, len(items))
    return items


def export_queue(items: list[QueueItem], out_path: str | Path,
                 decisions: dict[str, str]) -> int:
    """把判定写回一份**新** TSV。

    ``decisions``：``record_id → "ok" / "bad" / "unsure"``。原 `review` 列非空的行
    保持原值（不覆盖人工已有的判定），空值才填。
    """
    if not items:
        return 0
    fieldnames = list(items[0].row.keys())
    if "review" not in fieldnames:
        fieldnames.append("review")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    filled = 0
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter="\t",
                                extrasaction="ignore")
        writer.writeheader()
        for item in items:
            row = dict(item.row)
            current = (row.get("review") or "").strip()
            if not current:
                dec = decisions.get(item.record_id, "")
                if dec:
                    row["review"] = dec
                    filled += 1
            writer.writerow(row)
    LOG.info("导出核验结果 %s: %d 条（填入 review %d 条）", out, len(items), filled)
    return filled
