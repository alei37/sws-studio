"""标注模式核心层（无 Qt 依赖）。

用途
----
给「自动选窗 CNN」训练数据做**人工标注**的数据层，三件套：

* :class:`Annotation` —— 一条标注（标签类型 + 两个标注点 + 可选显式窗）；
* :func:`build_rows` / :func:`write_table` —— 导出训练用表（CSV/TSV）；
* :class:`AnnotationStore` —— 标注持久化（SQLite，**与 review_store 同一个 db 文件**，
  新表 ``annotations``，表名与既有 ``records`` / ``reviews`` / ``measurements`` 不冲突）。

字段口径
--------
唯一权威定义在本模块的 :data:`EXPORT_COLUMNS`（文档：``docs/ANNOTATION_CONTRACT.md`` §2）：

* 时间基准：所有秒数**相对记录起点**（SAC 文件 0 点），``t_pick_abs`` = PhaseNet S 拾取；
* ``win_*_rel`` = ``win_* − t_pick_abs`` ⇒ 训练脚本直接用这两列归一化；
* ``record_id`` = ``<lineage>|<period>|<station>|<basename>``（与 GUI 完全一致，可直接 join）；
* ``null_flag=1`` 的记录**照样导出**（训练要单独的 null 头）；
* 只导**有标注**的记录，一行一条。

设计取向
--------
- 纯标准库 + :mod:`swsstudio.core.models`，**不 import 任何 Qt 模块**
  ⇒ UI / 脚本 / 训练侧都能直接用；
- 派生窗规则集中在 :meth:`Annotation.derived_window` 一处，UI 与导出共用；
- ``lineage`` / ``period`` 缺失时从**文件路径回退推断**（扫子目录时 catalog 推不出来），
  并据此**重算**导出的 ``record_id``，避免训练侧 join 到残缺键。
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional, Union

from .models import Record

# ---------------------------------------------------------------- 标签类型
LABEL_WINDOW = "window"
LABEL_FAST_SLOW = "fast_slow_onset"
LABEL_S_ENERGY = "s_energy_extent"
LABEL_TYPES = (LABEL_WINDOW, LABEL_FAST_SLOW, LABEL_S_ENERGY)
LABEL_TYPE_LABELS = {
    "window": "窗起/窗止",
    "fast_slow_onset": "快波起跳/慢波起跳",
    "s_energy_extent": "S 能量簇起止",
}

# 标注可信度
CONFIDENCE_LEVELS = ("high", "medium", "low")

# 派生窗边距（契约 §1）：默认 0.10 s；导出时写进 margin_s 列，训练脚本可复算
DEFAULT_MARGIN_S = 0.10

# 回退常量
DEFAULT_NETWORK = "YN"      # 腾冲台网；SAC 头段 knetwk 读不到时用
DEFAULT_PERIOD = "na"        # 期次读不到时用
DEFAULT_LINEAGE = "na"
DEFAULT_STATION = "na"

# 路径推断（catalog 只在扫描根目录是「血缘目录」时才能推出 lineage/period）
_LINEAGE_RE = re.compile(r"(real|velest|nlloc)(_std_m95)?")
_PERIOD_RE = re.compile(r"^p\d(\+\d)?$")

# 导出列顺序（唯一权威口径）
EXPORT_COLUMNS = [
    "record_id", "station", "network", "period", "event_id",
    "sac_path", "comp_paths", "fs", "t_pick_abs",
    "win_start", "win_end", "window_len_s", "label_type",
    "fast_onset_s", "slow_onset_s", "margin_s", "null_flag",
    "win_start_rel", "win_end_rel",
    "annotator", "confidence", "note", "waveform_dir",
]


# ---------------------------------------------------------------- 标注对象
@dataclass
class Annotation:
    """一条人工标注。

    时间语义：``point_a`` / ``point_b`` / ``win_start`` / ``win_end`` 都是
    **相对记录起点**的秒数（与 ``Record.s_pick`` 同一时间基准）。
    """

    record_id: str
    label_type: str = LABEL_WINDOW
    point_a: Optional[float] = None      # 第一个标注点（秒，相对记录起点）
    point_b: Optional[float] = None      # 第二个标注点
    win_start: Optional[float] = None    # 直接给的窗起（可空：留空则由 derived_window 派生）
    win_end: Optional[float] = None
    null_flag: bool = False              # 这条不可用 / null（φ 与入射偏振夹角不在 20–70°）
    confidence: str = "medium"
    note: str = ""
    annotator: str = "ljl"
    created_at: str = ""                 # ISO
    updated_at: str = ""

    def derived_window(self, margin_s: float = DEFAULT_MARGIN_S) -> tuple[Optional[float], Optional[float]]:
        """按 label_type 求窗（秒，相对记录起点）。

        - ``window`` / ``s_energy_extent``：显式 ``win_start``/``win_end`` 优先，
          否则退回 ``[point_a, point_b]``（逐字段：给了哪个用哪个，margin 不参与）；
        - ``fast_slow_onset``：``[point_a − margin, point_b + margin]``
          （显式 win_* 在此类型下不参与）。

        取不到的点返回 ``None``（导出时留空）。
        """
        if self.label_type == LABEL_FAST_SLOW:
            a = None if self.point_a is None else float(self.point_a) - float(margin_s)
            b = None if self.point_b is None else float(self.point_b) + float(margin_s)
            return a, b
        start = self.win_start if self.win_start is not None else self.point_a
        end = self.win_end if self.win_end is not None else self.point_b
        return (None if start is None else float(start),
                None if end is None else float(end))


# ---------------------------------------------------------------- 存储
SCHEMA = """
CREATE TABLE IF NOT EXISTS annotations (
  record_id   TEXT PRIMARY KEY,
  label_type  TEXT NOT NULL DEFAULT 'window',
  point_a     REAL, point_b REAL,
  win_start   REAL, win_end REAL,
  null_flag   INTEGER NOT NULL DEFAULT 0,
  confidence  TEXT NOT NULL DEFAULT 'medium',
  note        TEXT NOT NULL DEFAULT '',
  annotator   TEXT NOT NULL DEFAULT '',
  created_at  TEXT NOT NULL DEFAULT '',
  updated_at  TEXT NOT NULL DEFAULT ''
);
"""


def _now_iso() -> str:
    """当前时间（ISO 8601，秒精度；字典序可直接当时间戳排序）。"""
    return datetime.now().isoformat(timespec="seconds")


class AnnotationStore:
    """标注持久化（SQLite）。

    **与 review_store 用同一个 db 文件**（新表 ``annotations``）⇒ 标注和判定
    在同一个库里，谁先打开都行（``CREATE TABLE IF NOT EXISTS`` 幂等）。
    """

    def __init__(self, db_path: Union[str, Path]):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ------------------------------------------------------------ 写
    def upsert(self, ann: Annotation) -> Annotation:
        """有则更新、无则插入；``updated_at`` 自动刷新，``created_at`` 首次写入后保留。"""
        now = _now_iso()
        row = self.conn.execute(
            "SELECT created_at FROM annotations WHERE record_id=?", (ann.record_id,)
        ).fetchone()
        created = ((row["created_at"] if row else "") or ann.created_at or now)
        self.conn.execute(
            "INSERT INTO annotations(record_id,label_type,point_a,point_b,win_start,win_end,"
            "null_flag,confidence,note,annotator,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET label_type=excluded.label_type,"
            "point_a=excluded.point_a,point_b=excluded.point_b,win_start=excluded.win_start,"
            "win_end=excluded.win_end,null_flag=excluded.null_flag,"
            "confidence=excluded.confidence,note=excluded.note,annotator=excluded.annotator,"
            "updated_at=excluded.updated_at",
            (ann.record_id, ann.label_type, ann.point_a, ann.point_b,
             ann.win_start, ann.win_end, 1 if ann.null_flag else 0,
             ann.confidence or "medium", ann.note or "", ann.annotator or "",
             created, now),
        )
        self.conn.commit()
        return Annotation(
            record_id=ann.record_id, label_type=ann.label_type,
            point_a=ann.point_a, point_b=ann.point_b,
            win_start=ann.win_start, win_end=ann.win_end,
            null_flag=bool(ann.null_flag), confidence=ann.confidence or "medium",
            note=ann.note or "", annotator=ann.annotator or "",
            created_at=created, updated_at=now,
        )

    def delete(self, record_id: str) -> bool:
        """删一条；返回是否真的删掉了。"""
        cur = self.conn.execute("DELETE FROM annotations WHERE record_id=?", (record_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------ 读
    def get(self, record_id: str) -> Optional[Annotation]:
        row = self.conn.execute(
            "SELECT * FROM annotations WHERE record_id=?", (record_id,)
        ).fetchone()
        return None if row is None else _row_to_annotation(row)

    def all(self) -> list[Annotation]:
        """全部标注（按 created_at 排序，同一时间按插入顺序）。"""
        rows = self.conn.execute(
            "SELECT * FROM annotations ORDER BY created_at, rowid"
        ).fetchall()
        return [_row_to_annotation(r) for r in rows]

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0])

    def close(self) -> None:
        self.conn.close()


def _row_to_annotation(row) -> Annotation:
    """SQLite 行 → :class:`Annotation`。"""
    return Annotation(
        record_id=row["record_id"],
        label_type=row["label_type"] or LABEL_WINDOW,
        point_a=row["point_a"],
        point_b=row["point_b"],
        win_start=row["win_start"],
        win_end=row["win_end"],
        null_flag=bool(row["null_flag"]),
        confidence=row["confidence"] or "medium",
        note=row["note"] or "",
        annotator=row["annotator"] or "",
        created_at=row["created_at"] or "",
        updated_at=row["updated_at"] or "",
    )


# ---------------------------------------------------------------- 导出
def _abspath(path: Union[str, Path]) -> str:
    """绝对路径（不解析符号链接：数据盘上的挂载路径要保持原样）。"""
    return os.path.abspath(str(path))


def _infer_lineage(text: str) -> str:
    """从路径里推血缘目录（``real_std_m95`` → ``real``）；推不出返回空串。"""
    m = _LINEAGE_RE.search(text)
    return m.group(1) if m else ""


def _infer_period(text: str) -> str:
    """从路径里推期次目录（``p1+2`` / ``p3+4`` / ``p5``）；推不出返回空串。"""
    for part in reversed(Path(text).parts):
        if _PERIOD_RE.match(part):
            return part
    return ""


def _record_fs(rec: Record) -> Union[float, str]:
    """采样率：``meta['fs']`` 优先，其次 ``meta['delta']`` 取倒数；都没有留空。"""
    meta = rec.meta or {}
    val = meta.get("fs")
    if val is not None:
        try:
            return float(val)
        except (TypeError, ValueError):
            pass
    delta = meta.get("delta")
    if delta is not None:
        try:
            delta = float(delta)
        except (TypeError, ValueError):
            return ""
        return 1.0 / delta if delta > 0 else ""
    return ""


def _event_id(rec: Record) -> str:
    """事件号 = basename 去掉结尾 ``.<station>``；去不掉就退回 basename。"""
    base = rec.basename or rec.event or ""
    sta = rec.station or ""
    if base and sta and base.endswith("." + sta):
        return base[: -(len(sta) + 1)]
    return base


def _normalize_records(records) -> dict:
    """``records`` 允许传 dict（record_id → Record）或 Record 序列。"""
    if records is None:
        return {}
    if hasattr(records, "items"):
        return dict(records)
    out = {}
    for rec in records:
        out[rec.id] = rec
    return out


def _row_for(ann: Annotation, rec: Optional[Record], margin_s: float) -> dict:
    """一条标注 → 一行导出记录（字段口径见契约 §2）。"""
    row = {col: "" for col in EXPORT_COLUMNS}
    row["margin_s"] = float(margin_s)
    row["label_type"] = ann.label_type
    row["null_flag"] = 1 if ann.null_flag else 0
    row["annotator"] = ann.annotator or ""
    row["confidence"] = ann.confidence or ""
    row["note"] = ann.note or ""

    # ---- 记录侧字段（记录已不在索引里时留空，但标注行照导，不丢标注成果）
    station = ""
    basename = ""
    lineage = ""
    period = ""
    sac_path = ""
    comp_paths = ""
    fs: Union[float, str] = ""
    t_pick: Union[float, str] = ""

    if rec is not None:
        station = rec.station or ""
        basename = rec.basename or rec.event or ""
        comps = {}
        for comp in ("e", "n", "z"):
            raw = (rec.paths or {}).get(comp) or (rec.paths or {}).get(comp.upper())
            if raw:
                comps[comp] = _abspath(raw)
        sac_path = comps.get("e", "")
        comp_paths = ";".join(comps[c] for c in ("e", "n", "z") if c in comps)

        # lineage / period：记录里有就用记录里的，否则从路径回退推断
        lineage = (rec.lineage or "").strip()
        period = (rec.period or "").strip()
        probe = sac_path or comp_paths or (rec.source or "")
        if probe:
            if not lineage:
                lineage = _infer_lineage(probe)
            if not period:
                period = _infer_period(probe)

        fs = _record_fs(rec)
        if rec.s_pick is not None:
            t_pick = float(rec.s_pick)

    # ---- record_id：用**补全后**的 lineage/period 重算，保证 join 键完整
    if rec is not None:
        row["record_id"] = "|".join([
            lineage or DEFAULT_LINEAGE,
            period or DEFAULT_PERIOD,
            station or DEFAULT_STATION,
            basename,
        ])
    else:
        row["record_id"] = ann.record_id

    row["station"] = station
    row["network"] = _network_of(rec)
    row["period"] = period or DEFAULT_PERIOD
    row["event_id"] = _event_id(rec) if rec is not None else ""
    row["sac_path"] = sac_path
    row["comp_paths"] = comp_paths
    row["fs"] = fs
    row["t_pick_abs"] = t_pick

    # ---- 派生窗
    win_start, win_end = ann.derived_window(margin_s)
    row["win_start"] = "" if win_start is None else float(win_start)
    row["win_end"] = "" if win_end is None else float(win_end)
    row["window_len_s"] = ("" if win_start is None or win_end is None
                           else float(win_end) - float(win_start))

    # 快/慢波起跳：仅 fast_slow_onset 有值
    if ann.label_type == LABEL_FAST_SLOW:
        row["fast_onset_s"] = "" if ann.point_a is None else float(ann.point_a)
        row["slow_onset_s"] = "" if ann.point_b is None else float(ann.point_b)

    # 相对 S 拾取的窗位置（训练脚本直接用这两列归一化）
    if t_pick != "" and win_start is not None:
        row["win_start_rel"] = float(win_start) - float(t_pick)
    if t_pick != "" and win_end is not None:
        row["win_end_rel"] = float(win_end) - float(t_pick)

    row["waveform_dir"] = str(Path(sac_path).parent) if sac_path else ""
    return row


def _network_of(rec: Optional[Record]) -> str:
    """台网码：SAC 头段 ``knetwk``；读不到（cut_m95 产物里是空的）填 ``YN``。"""
    if rec is None:
        return DEFAULT_NETWORK
    net = (rec.meta or {}).get("knetwk")
    if net is None:
        return DEFAULT_NETWORK
    net = str(net).strip()
    return net or DEFAULT_NETWORK


def build_rows(records: Mapping[str, Record], annotations: list[Annotation],
               *, margin_s: float = DEFAULT_MARGIN_S) -> list[dict]:
    """标注 → 导出行（字典列表，列名与顺序见 :data:`EXPORT_COLUMNS`）。

    * ``records``：``record_id → Record`` 的索引（也接受 Record 序列）；
    * ``annotations``：全部标注；
    * ``margin_s``：本次导出用的派生窗边距（写进 ``margin_s`` 列）。

    **只导有标注的记录**（``null_flag=1`` 的照样导出）。
    标注对应的记录已不在索引里时，仍导出该行（记录侧字段留空）——
    标注成果比记录索引更不该丢。
    """
    index = _normalize_records(records)
    rows = []
    for ann in annotations:
        rec = index.get(ann.record_id)
        rows.append(_row_for(ann, rec, margin_s))
    return rows


def write_table(rows: list[dict], path: Union[str, Path], fmt: str = "csv") -> int:
    """把导出行写成 CSV / TSV，返回写入行数。

    * CSV：``utf-8-sig``（Excel 友好）+ 逗号；
    * TSV：``\\t`` 分隔；
    * 列顺序固定为 :data:`EXPORT_COLUMNS`，缺值写空串。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    kind = (fmt or "csv").strip().lower()
    if kind in ("csv",):
        delimiter, encoding = ",", "utf-8-sig"
    elif kind in ("tsv", "tab"):
        delimiter, encoding = "\t", "utf-8"
    else:
        raise ValueError(f"未知的导出格式: {fmt!r}（支持 csv / tsv）")

    with open(path, "w", newline="", encoding=encoding) as fh:
        writer = csv.DictWriter(
            fh, fieldnames=list(EXPORT_COLUMNS),
            delimiter=delimiter, restval="", extrasaction="ignore",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in EXPORT_COLUMNS})
    return len(rows)


__all__ = [
    "LABEL_WINDOW", "LABEL_FAST_SLOW", "LABEL_S_ENERGY", "LABEL_TYPES",
    "LABEL_TYPE_LABELS", "CONFIDENCE_LEVELS", "DEFAULT_MARGIN_S",
    "EXPORT_COLUMNS", "Annotation", "AnnotationStore",
    "build_rows", "write_table",
]
