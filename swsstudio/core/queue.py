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
  ``ok`` / ``bad`` / ``unsure``），**绝不覆盖原件**（目标与载入来源同路径时直接抛错；
  目标已存在时先备份成 ``.bak``）。

判定词表与主项目一致：``ok`` = 合格、``bad`` = 不合格、``unsure`` = 待复核。

匹配方式
--------
队列 TSV **不一定**带 ``_period``（例如主项目的 ``review_index.tsv`` 只有
lineage/station/event），所以 GUI 侧不靠 TSV 自带的 id 去匹配，而是拿
``(血缘, 台站, 事件)``（缺血缘时退化到 ``(台站, 事件)``）**反查扫描到的记录**，
因此任意来源的审核表都能直接用。

去重
----
同一个事件在 real / nlloc / velest 三条定位血缘下各切了一份波形 ⇒ 队列里同一个
(台站, 期, 事件) 会出现 1~3 次。:func:`dedupe_items` 按 ``(期, 台站, 事件)`` 分组，
每组只保留一条（血缘优先级 **real > nlloc > velest**），人眼核验时不用同一事件看三遍；
:func:`export_queue` 默认把判定**按组回写**（三份血缘一起写 review）。
"""

from __future__ import annotations

import csv
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

LOG = logging.getLogger(__name__)

# GUI 判定 → 队列 review 列的取值（与主项目 review TSV 口径一致）
REVIEW_OK = "ok"
REVIEW_BAD = "bad"
REVIEW_UNSURE = "unsure"

# 血缘保留优先级（越靠前越优先）；real 是生产血缘（REAL 关联结果只认 gpureal/results_stage2/）
LINEAGE_PRIORITY = ("real", "nlloc", "velest")

_LINEAGE_KEYS = ("_lineage", "lineage")
_PERIOD_KEYS = ("_period", "period")
_STATION_KEYS = ("sta", "station")
_RECORD_KEYS = ("record", "basename")
_EVENT_KEYS = ("event", "evt")
_QUEUE_KEYS = ("_queue", "queue")

#: 本模块的内部键前缀（反查结果）—— **绝不进导出表**。
#: 注意：源表自己带的 ``_lineage`` / ``_period`` / ``_queue`` 是正经列，要原样保留。
_INTERNAL_KEY_PREFIX = "_resolved"


def normalize_record(name: str) -> str:
    """把记录名归一化成「年.儒略日.时.分.台站」形式。

    不同来源的审核表里记录名写法不一：

    * ``priority_queue.tsv``   → ``2023.350.06.26.DSC``（已是事件名）
    * ``review_index.tsv``      → ``2023.334.16.24.BAS.2-3.fb1``（带频带与 .fbN 后缀）
    * ``master_index.tsv``      → 同上

    MFAST 记录名固定是 5 段（年.儒略日.时.分.台站），后面的都是滤波带/滤波器序号
    ⇒ 取前 5 段即可归一。
    """
    name = (name or "").strip()
    if not name:
        return ""
    parts = name.split(".")
    if len(parts) <= 5:
        return name
    return ".".join(parts[:5])


@dataclass
class QueueItem:
    """队列中的一行。"""

    record_id: str
    row: dict[str, str] = field(default_factory=dict)
    #: 载入来源文件（导出时用来拒绝「原地覆盖」）
    source_path: str = ""
    #: 源 TSV 的表头（导出列集以它为准 ⇒ 与源表完全一致）
    source_header: list[str] = field(default_factory=list)
    #: 反查扫描记录后得到的期次/血缘 —— **放属性不放 row**，否则会被写进导出表
    resolved_period: str = ""
    resolved_lineage: str = ""

    @property
    def review_key(self) -> str:
        """用于查表的主键（stem 形式，便于跨血缘 fallback）。"""
        return self.row.get("record") or self.row.get("basename") or ""

    @property
    def lineage(self) -> str:
        return _first(self.row, _LINEAGE_KEYS)

    @property
    def period(self) -> str:
        """期次：TSV 自带优先；否则用匹配时反查到的期次。"""
        return _first(self.row, _PERIOD_KEYS) or self.resolved_period

    @property
    def station(self) -> str:
        return _first(self.row, _STATION_KEYS)

    @property
    def record(self) -> str:
        """归一化后的事件名（``年.儒略日.时.分.台站``）。

        优先用 ``event`` 列（审核表里它就是干净的事件名），否则对 ``record`` 归一化。
        """
        ev = self.row.get("event")
        if ev:
            return normalize_record(ev)
        return normalize_record(_first(self.row, _RECORD_KEYS))

    @property
    def raw_record(self) -> str:
        """原始记录名（可能带 ``.2-3.fb1`` 后缀）。"""
        return _first(self.row, _RECORD_KEYS)

    @property
    def group_key(self) -> tuple[str, str, str]:
        """分组键 (期, 台站, 事件)：同一事件的不同定位血缘算同一组。

        跨期**不合并** —— 同址不同部署批次的仪器定向可能不同，必须分开看。
        """
        return (self.period, self.station, self.record)

    @property
    def is_priority(self) -> bool:
        return _first(self.row, _QUEUE_KEYS).upper() == "QUEUE"


def _first(row: dict[str, str], keys: tuple[str, ...]) -> str:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def lineage_rank(lineage: str) -> tuple[int, str]:
    """血缘优先级（越小越优先）。"""
    try:
        return (LINEAGE_PRIORITY.index(lineage), lineage)
    except ValueError:
        return (len(LINEAGE_PRIORITY), lineage)



def load_queue(path: str | Path) -> list[QueueItem]:
    """读队列 TSV → 队列项列表（保持原文件行序）。

    缺 ``_lineage`` / ``_period`` 列的行也会保留（record_id 退化为 ``na|na|...``），
    这样「只有 stem + 台站」的旧表也能加载。
    """
    p = Path(path)
    items: list[QueueItem] = []
    with p.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        header = list(reader.fieldnames or [])
        for row in reader:
            if not row:
                continue
            rec = normalize_record(_first(row, _EVENT_KEYS) or _first(row, _RECORD_KEYS))
            sta = _first(row, _STATION_KEYS)
            if not rec and not sta:
                continue
            lineage = _first(row, _LINEAGE_KEYS) or "na"
            period = _first(row, _PERIOD_KEYS) or "na"
            rid = f"{lineage}|{period}|{sta}|{rec}"
            items.append(QueueItem(record_id=rid,
                                   row={k: (v or "") for k, v in row.items() if k},
                                   source_path=str(p),
                                   source_header=list(header)))
    LOG.info("载入核验队列 %s: %d 条", p, len(items))
    return items


def dedupe_items(items: list[QueueItem]) -> tuple[list[QueueItem], set[str]]:
    """按 (期, 台站, 事件) 去重：每组只保留优先级最高的那条血缘。

    返回 ``(保留的队列项, 保留项的 record_id 集合)``。
    """
    groups: dict[tuple[str, str, str], list[QueueItem]] = {}
    for it in items:
        groups.setdefault(it.group_key, []).append(it)
    kept: list[QueueItem] = []
    for key, members in groups.items():
        best = min(members, key=lambda it: lineage_rank(it.lineage))
        kept.append(best)
    keep_ids = {it.record_id for it in kept}
    LOG.info("队列去重：%d 条 → %d 组（每组一条血缘）", len(items), len(kept))
    return kept, keep_ids


def export_queue(items: list[QueueItem], out_path: str | Path,
                 decisions: dict[str, str], group_fill: bool = True) -> int:
    """把判定写回一份**新** TSV。

    ``decisions``：``record_id → "ok" / "bad" / "unsure"``。原 `review` 列非空的行
    保持原值（不覆盖人工已有的判定），空值才填。

    ``group_fill=True``（默认）时，**同一 (期, 台站, 事件) 的其它血缘行也一起写入**同一判定 ——
    三条定位血缘切的是同一事件的三个样本，判定应当一致。

    安全约定：

    * **绝不原地覆盖** —— 目标路径与载入来源相同时直接抛错（请另存为新文件）；
    * 目标文件已存在时先备份成 ``<名>.bak``（与主项目 ``mfast_review_apply.py`` 一致）；
    * 导出列集 = 源 TSV 的列（源表自带的 ``_lineage`` 等列原样保留；只有本模块的内部键
      ``_resolved*`` 会被滤掉），源表没有 ``review`` 列时补一个。
    """
    if not items:
        return 0
    out = Path(out_path)
    # 同路径保护：不能把判定写回载入的原件
    sources = {Path(it.source_path).resolve() for it in items if it.source_path}
    if sources and out.resolve() in sources:
        raise ValueError(
            f"拒绝原地覆盖队列原件：{out}；请另存为新文件（如 *.reviewed.tsv）")
    # 导出列集 = 源 TSV 的表头（源表自带的 "_lineage" 等正经列原样保留；
    # 本模块的内部键 "_resolved*" 绝不进导出）
    header = list(items[0].source_header) or list(items[0].row.keys())
    fieldnames = [k for k in header
                  if k and not k.startswith(_INTERNAL_KEY_PREFIX)]
    if "review" not in fieldnames:
        fieldnames.append("review")
    group_dec: dict[tuple[str, str, str], str] = {}
    if group_fill:
        for item in items:
            dec = decisions.get(item.record_id, "")
            if dec:
                group_dec.setdefault(item.group_key, dec)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        shutil.copy2(out, str(out) + ".bak")     # 已存在 → 先备份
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
                if not dec and group_fill:
                    dec = group_dec.get(item.group_key, "")
                if dec:
                    row["review"] = dec
                    filled += 1
            writer.writerow(row)
    LOG.info("导出核验结果 %s: %d 条（填入 review %d 条）", out, len(items), filled)
    return filled


def resolve_to_records(items: list[QueueItem], records) -> list[QueueItem]:
    """把队列行对到**扫描到的记录 id**（而不是相信 TSV 自带的 id）。

    审核表不一定带 ``_period``（例如主项目的 ``review_index.tsv``），
    所以按 ``(血缘, 台站, 事件)`` 反查；缺血缘时退化到 ``(台站, 事件)``。
    对上后把扫描到的期次写回队列项 ⇒ 分组键（期,台,事件）才是真的。
    """
    by_lin: dict[tuple[str, str, str], object] = {}
    by_sta: dict[tuple[str, str], object] = {}
    for rec in records:
        by_lin.setdefault((getattr(rec, "lineage", "") or "",
                           getattr(rec, "station", ""),
                           getattr(rec, "basename", "")), rec)
        by_sta.setdefault((getattr(rec, "station", ""),
                           getattr(rec, "basename", "")), rec)
    for it in items:
        rec = None
        if it.lineage and it.lineage != "na":
            rec = by_lin.get((it.lineage, it.station, it.record))
        if rec is None:
            rec = by_sta.get((it.station, it.record))
        if rec is not None:
            it.record_id = rec.id
            # 期次/血缘写在 QueueItem 属性上（**不塞进 row**）——
            # 否则这些私有键会被 export_queue 写进导出表，列集就和源表对不上了
            it.resolved_period = getattr(rec, "period", "") or ""
            it.resolved_lineage = getattr(rec, "lineage", "") or ""
    return items
