"""人眼标注（测量窗 / 快慢波起跳点）—— 核心层，不依赖 Qt。

契约（v2，2026-11-12 由训练侧会话定稿）：``docs/ANNOTATION_CONTRACT.md``。

设计要点（v2 相对 v1 的变化）：

1. **时间一律存「相对文件起点的秒」**（与工具栏 ``win_start/win_end`` 同一口径），
   *不*存相对 S 拾取的偏移 —— 避免两套口径混用。
2. 标签只用两种：``fast_slow_onset``（快波起跳 / 慢波起跳）与 ``window_best``
   （只标窗、不标起跳；看不出分裂的记录用它）。窗由规则派生，不靠人眼拟合。
3. 落库表 ``annotations`` 是**追加式**：同一记录改标/重标都保留全部行，
   训练时取 ``updated_at`` 最新的一行（:meth:`AnnotationStore.latest_by_record`）。
4. **不写进 measurements 表** —— 那是「某引擎某次测量」的结果，拖窗重测会写多行，
   语义会混。
"""
from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Optional, Union

# --------------------------------------------------------------------------- 常量

LABEL_ONSET = "onset_fast_slow"
LABEL_ENERGY = "energy_span"
LABEL_WINDOW = "window_best"

LABEL_TYPES: tuple[str, ...] = (LABEL_ONSET, LABEL_ENERGY, LABEL_WINDOW)
LABEL_TYPE_LABELS: dict[str, str] = {
    LABEL_ONSET: "快波/慢波起跳",
    LABEL_ENERGY: "直达 S 能量簇起止",
    LABEL_WINDOW: "只标窗（起-止）",
}
#: 每种标签类型下 A/B 两点的界面名称
LABEL_POINT_LABELS: dict[str, tuple[str, str]] = {
    LABEL_ONSET: ("快波起跳 A", "慢波起跳 B"),
    LABEL_ENERGY: ("能量簇起 A", "能量簇止 B"),
    LABEL_WINDOW: ("窗起 A", "窗止 B"),
}

#: 兼容旧名（v1/v2 早期）→ 现行归一化
_LEGACY_LABEL_TYPES = {
    "window": LABEL_WINDOW,
    "s_energy_extent": LABEL_ENERGY,
    "fast_slow_onset": LABEL_ONSET,
}

#: 置信度：界面给三档，库里存 0–1 的实数
CONFIDENCE_LEVELS: tuple[tuple[str, float], ...] = (
    ("高", 0.9),
    ("中", 0.6),
    ("低", 0.3),
)
DEFAULT_CONFIDENCE = 0.6

#: decision 取值：ok=可用 / null=不可用（无分裂）/ unsure=存疑 / cleared=已清除
DECISION_OK = "ok"
DECISION_NULL = "null"
DECISION_UNSURE = "unsure"
DECISION_NO_S = "no_s"
DECISION_CLEARED = "cleared"
DECISIONS: tuple[tuple[str, str], ...] = (
    (DECISION_OK, "可用"),
    (DECISION_NULL, "不可用/null"),
    (DECISION_UNSURE, "存疑"),
    (DECISION_NO_S, "无有效 S（排除）"),
)
DECISION_LABELS: dict[str, str] = dict(DECISIONS)

#: 兼容别名（v2 早期叫法）
LABEL_FAST_SLOW = LABEL_ONSET

#: 记录级质量标签（第 4 条需求：人眼判别「这条记录到底能不能测出分裂」）
QUALITY_GOOD = "good"
QUALITY_WEAK = "weak"
QUALITY_NULL = "null"
QUALITY_UNUSABLE = "unusable"
QUALITY_LABELS: tuple[tuple[str, str], ...] = (
    (QUALITY_GOOD, "可测 good：水平两道能看到快、慢波两个分离到时"),
    (QUALITY_WEAK, "勉强 weak：能看出但慢波弱/在噪声里"),
    (QUALITY_NULL, "无分裂 null：只有一组到时（指波形，不是 MFAST 的 N 前缀）"),
    (QUALITY_UNUSABLE, "不可用 unusable：削顶/缺分量/S 不在窗内/事件错/噪声淹没"),
)
QUALITY_VALUES: tuple[str, ...] = tuple(v for v, _ in QUALITY_LABELS)
QUALITY_EMPTY = ""      # 未判（可空）

DEFAULT_MARGIN_S = 0.10

#: 建表/导出/训练的权威列序（23 列）
EXPORT_COLUMNS: list[str] = [
    "id",
    "record_id",
    "record_id_short",     # 派生列：短血缘 id（与 reviews/measurements 同一口径），不落库
    "lineage",
    "period",
    "station",
    "event",
    "basename",
    "sac_path",
    "s_pick",
    "label_type",
    "t_fast",
    "t_slow",
    "win_start",
    "win_end",
    "decision",
    "confidence",
    "quality_label",
    "split_confidence",
    "annotator",
    "comment",
    "created_at",
    "updated_at",
]

_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS annotations (
    id          INTEGER PRIMARY KEY,
    record_id   TEXT NOT NULL,
    lineage     TEXT,
    period      TEXT,
    station     TEXT,
    event       TEXT,
    basename    TEXT,
    sac_path    TEXT,
    s_pick      REAL,
    label_type  TEXT,
    t_fast      REAL,
    t_slow      REAL,
    win_start   REAL,
    win_end     REAL,
    decision    TEXT,
    confidence  REAL,
    quality_label     TEXT,
    split_confidence  INTEGER,
    annotator   TEXT,
    note        TEXT,
    created_at  TEXT,
    updated_at  TEXT
)
"""

_REAL_COLUMNS = {"id", "s_pick", "t_fast", "t_slow", "win_start", "win_end", "confidence"}

#: 导出列名 → 库列名（``comment`` 是导出别名，库里列名是 ``note``）
_EXPORT_TO_DB = {"comment": "note"}
#: 只在导出里出现的**派生列**（不建 DB 列）：``record_id_short`` 由 record_id 算出来
_DERIVED_COLUMNS = ("record_id_short",)
#: 落库时写入的列（导出列去掉自增 id 与派生列；名字换成库列名）
_DB_EXPORT_NAMES = [c for c in EXPORT_COLUMNS
                    if c != "id" and c not in _DERIVED_COLUMNS]
_DB_COL_NAMES = [_EXPORT_TO_DB.get(c, c) for c in _DB_EXPORT_NAMES]


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _f(value) -> Optional[float]:
    """转 float；空/非法 → None。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------- 数据模型


@dataclass
class Annotation:
    """一条人眼标注（= ``annotations`` 表一行）。"""

    record_id: str = ""
    lineage: str = ""
    period: str = ""
    station: str = ""
    event: str = ""
    basename: str = ""
    sac_path: str = ""
    s_pick: Optional[float] = None
    label_type: str = LABEL_ONSET
    t_fast: Optional[float] = None
    t_slow: Optional[float] = None
    win_start: Optional[float] = None
    win_end: Optional[float] = None
    decision: str = DECISION_OK
    confidence: Optional[float] = DEFAULT_CONFIDENCE
    quality_label: str = QUALITY_EMPTY          # good/weak/null/unusable/空
    split_confidence: Optional[int] = None      # 1–5 整数档，可空
    annotator: str = ""
    note: str = ""
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)
    id: Optional[int] = None

    # ---- v1 兼容：A=快波起跳/窗起，B=慢波起跳/窗止
    @property
    def point_a(self) -> Optional[float]:
        return self.t_fast

    @property
    def point_b(self) -> Optional[float]:
        return self.t_slow

    @property
    def null_flag(self) -> bool:
        return self.decision == DECISION_NULL

    def normalize(self) -> "Annotation":
        """label_type 归一化为 v2 取值（旧库里的 window/s_energy_extent 也认）。"""
        self.label_type = _LEGACY_LABEL_TYPES.get(self.label_type, self.label_type)
        if self.label_type not in LABEL_TYPES:
            self.label_type = LABEL_ONSET
        q = (self.quality_label or "").strip()
        self.quality_label = q if q in QUALITY_VALUES else QUALITY_EMPTY
        if self.split_confidence is not None:
            try:
                n = int(round(float(self.split_confidence)))
            except (TypeError, ValueError):
                n = None
            self.split_confidence = n if (n is not None and 1 <= n <= 5) else None
        # 点级 confidence 是 0–1 实数；旧库/外部导入可能留了 v1 的 1–5 口径 ⇒ 越界置空
        if self.confidence is not None:
            try:
                c = float(self.confidence)
            except (TypeError, ValueError):
                c = None
            self.confidence = c if (c is not None and 0.0 <= c <= 1.0) else None
        return self

    def derived_window(self, margin_s: float = DEFAULT_MARGIN_S
                       ) -> tuple[Optional[float], Optional[float]]:
        """按规则派生测量窗；``null`` / ``no_s`` 标注返回 ``(None, None)``。"""
        if self.decision in (DECISION_NULL, DECISION_NO_S):
            return None, None
        if self.label_type == LABEL_ONSET:
            if self.t_fast is None or self.t_slow is None:
                return None, None
            start, end = self.t_fast - float(margin_s), self.t_slow + float(margin_s)
        else:  # window_best
            # 契约允许两种存法：①直接给窗（win_start/win_end）②给两个点（t_fast/t_slow）
            # 显式窗优先，缺一个就回退到点。
            if (self.win_start is not None and self.win_end is not None
                    and self.win_end > self.win_start):
                start, end = self.win_start, self.win_end
            elif self.t_fast is not None and self.t_slow is not None:
                start, end = self.t_fast, self.t_slow
            else:
                return None, None
        if end <= start:
            return None, None
        return max(0.0, float(start)), float(end)

    def fill_window(self, margin_s: float = DEFAULT_MARGIN_S) -> "Annotation":
        """把派生窗写进 win_start/win_end（落库前调用）。"""
        start, end = self.derived_window(margin_s)
        self.win_start = None if start is None else round(start, 3)
        self.win_end = None if end is None else round(end, 3)
        return self

    def to_row(self) -> dict:
        return {
            "id": self.id,
            "record_id": self.record_id,
            # 派生列：短血缘 id（剥掉 _std_m95），与 reviews/measurements 的 id 同一口径
            "record_id_short": normalize_record_id(self.record_id),
            "lineage": self.lineage,
            "period": self.period,
            "station": self.station,
            "event": self.event,
            "basename": self.basename,
            "sac_path": self.sac_path,
            "s_pick": self.s_pick,
            "label_type": self.label_type,
            "t_fast": self.t_fast,
            "t_slow": self.t_slow,
            "win_start": self.win_start,
            "win_end": self.win_end,
            "decision": self.decision,
            "confidence": self.confidence,
            "quality_label": self.quality_label,
            "split_confidence": self.split_confidence,
            "annotator": self.annotator,
            "comment": self.note,          # 导出列名 = 训练侧约定（库里列名是 note）
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def annotation_from_row(row: Mapping) -> Annotation:
    ann = Annotation(
        record_id=row["record_id"] or "",
        lineage=(row["lineage"] or ""),
        period=(row["period"] or ""),
        station=(row["station"] or ""),
        event=(row["event"] or ""),
        basename=(row["basename"] or ""),
        sac_path=(row["sac_path"] or ""),
        s_pick=_f(row["s_pick"]),
        label_type=(row["label_type"] or LABEL_ONSET),
        t_fast=_f(row["t_fast"]),
        t_slow=_f(row["t_slow"]),
        win_start=_f(row["win_start"]),
        win_end=_f(row["win_end"]),
        decision=(row["decision"] or DECISION_OK),
        confidence=_f(row["confidence"]),
        quality_label=(row["quality_label"] or "") if "quality_label" in row.keys() else "",
        split_confidence=(int(row["split_confidence"])
                          if ("split_confidence" in row.keys()
                              and row["split_confidence"] not in (None, "")) else None),
        annotator=(row["annotator"] or ""),
        note=(row["note"] or ""),
        created_at=(row["created_at"] or ""),
        updated_at=(row["updated_at"] or ""),
        id=row["id"],
    )
    return ann.normalize()


# ------------------------------------------------------------------------ 存储


def _anno_locked(fn):
    """在 ``self._lock`` 下执行（多线程/Web 版共用一条连接）。"""
    def wrapper(self, *a, **kw):
        with self._lock:
            return fn(self, *a, **kw)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class AnnotationStore:
    """``annotations`` 表读写（追加式；与 review_store 同一个 db 文件）。"""

    def __init__(self, db_path: Union[str, Path], *, check_same_thread: bool = True):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        # Web 版：FastAPI 线程池共用一条连接 ⇒ 关掉线程检查，由 _lock 串行化
        import threading as _threading
        self._lock = _threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=check_same_thread)
        self.conn.row_factory = sqlite3.Row
        self._migrate()

    # ---- schema
    def _migrate(self) -> None:
        # v2.1：记录级质量标签两列
        existed = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='annotations'"
        ).fetchone() is not None
        if existed:
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(annotations)")}
            if "t_fast" not in cols:  # v1 → v2：整表改名留档，再建新表
                self.conn.execute("ALTER TABLE annotations RENAME TO annotations_v1")
                existed = False
        self.conn.execute(_CREATE_SQL)
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_record ON annotations(record_id)")
        if existed:
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(annotations)")}
            for col in _DB_COL_NAMES:          # 只补真库列（comment→note、record_id_short 不建列）
                if col in cols:
                    continue
                if col == "record_id":
                    sqltype = "TEXT NOT NULL DEFAULT ''"
                elif col == "split_confidence":
                    sqltype = "INTEGER"
                elif col in _REAL_COLUMNS:
                    sqltype = "REAL"
                else:
                    sqltype = "TEXT"
                self.conn.execute(
                    f"ALTER TABLE annotations ADD COLUMN {col} {sqltype}")
            self._tighten_record_id()
        self.conn.commit()

    def _tighten_record_id(self) -> None:
        """老库的 ``record_id`` 可能是 nullable TEXT；契约要求 ``NOT NULL`` ⇒ 重建表。

        SQLite 不能直接改列约束，只能重建 + 拷贝（老表多余的列不带走）。
        """
        info = list(self.conn.execute("PRAGMA table_info(annotations)"))
        rid = next((r for r in info if r["name"] == "record_id"), None)
        if rid is None or rid["notnull"]:
            return
        old_cols = [r["name"] for r in info]
        keep = [c for c in _DB_COL_NAMES if c in old_cols]
        if not keep:
            return
        self.conn.commit()
        self.conn.execute(_CREATE_SQL.replace(
            "CREATE TABLE IF NOT EXISTS annotations",
            "CREATE TABLE annotations_rebuild"))
        cols_sql = ", ".join(keep)
        # record_id 可能是 NULL ⇒ 拷贝时补空串，别撞 NOT NULL 约束
        sel_sql = ", ".join(("COALESCE(record_id, '')" if c == "record_id" else c)
                            for c in keep)
        self.conn.execute(f"INSERT INTO annotations_rebuild ({cols_sql}) "
                          f"SELECT {sel_sql} FROM annotations")
        self.conn.execute("DROP TABLE annotations")
        self.conn.execute("ALTER TABLE annotations_rebuild RENAME TO annotations")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_record ON annotations(record_id)")
        self.conn.commit()

    # ---- 写
    @_anno_locked
    def add(self, ann: Annotation) -> int:
        """追加一行（改标也是追加），返回新行 id。"""
        ann.normalize()
        now = _now_iso()
        if not ann.created_at:
            ann.created_at = now
        ann.updated_at = now
        row = ann.to_row()
        # 导出列名 ↔ 库列名（comment→note）；record_id_short 是派生列，不落库
        cols = list(_DB_COL_NAMES)
        sql = (f"INSERT INTO annotations ({', '.join(cols)}) "
               f"VALUES ({', '.join('?' for _ in cols)})")
        values = [row[c] for c in _DB_EXPORT_NAMES]
        cur = self.conn.execute(sql, values)
        self.conn.commit()
        ann.id = int(cur.lastrowid)
        return ann.id

    @_anno_locked
    def clear(self, record_id: str, annotator: str = "") -> int:
        """清除某记录的标注：追加一条 ``decision=cleared`` 的行（历史保留）。"""
        ann = self.latest_for(record_id)
        if ann is None:
            # 从来没标过 ⇒ 没有可清除的东西，也不该在库里留一条空行
            return 0
        ann.id = None
        ann.decision = DECISION_CLEARED
        ann.annotator = annotator or ann.annotator
        return self.add(ann)

    # ---- 读
    @_anno_locked
    def get(self, ann_id: int) -> Optional[Annotation]:
        row = self.conn.execute("SELECT * FROM annotations WHERE id=?", (ann_id,)).fetchone()
        return annotation_from_row(row) if row else None

    @_anno_locked
    def all(self, record_id: Optional[str] = None) -> list[Annotation]:
        if record_id:
            rows = self.conn.execute(
                "SELECT * FROM annotations WHERE record_id=? ORDER BY updated_at, id",
                (record_id,)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM annotations ORDER BY updated_at, id").fetchall()
        return [annotation_from_row(r) for r in rows]

    @_anno_locked
    def latest_for(self, record_id: str) -> Optional[Annotation]:
        row = self.conn.execute(
            "SELECT * FROM annotations WHERE record_id=? ORDER BY updated_at DESC, id DESC "
            "LIMIT 1", (record_id,)).fetchone()
        if row is None:
            return None
        ann = annotation_from_row(row)
        return None if ann.decision == DECISION_CLEARED else ann

    def latest_by_record(self) -> dict[str, Annotation]:
        """record_id → 最新一条（已清除的不返回）。"""
        out: dict[str, Annotation] = {}
        for row in self.conn.execute("SELECT * FROM annotations ORDER BY updated_at, id"):
            ann = annotation_from_row(row)
            if ann.decision == DECISION_CLEARED:
                out.pop(ann.record_id, None)
            else:
                out[ann.record_id] = ann
        return out

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0])

    # ---- 导出
    @_anno_locked
    def export_rows(self, record_id: Optional[str] = None,
                    latest_only: bool = True) -> list[dict]:
        if latest_only:
            anns = [self.latest_for(record_id)] if record_id \
                else list(self.latest_by_record().values())
            anns = [a for a in anns if a is not None]
        else:
            anns = self.all(record_id)
        return [a.to_row() for a in anns]

    def export_csv(self, path: Union[str, Path], record_id: Optional[str] = None,
                   fmt: Optional[str] = None) -> int:
        """导出 CSV/TSV（表头 = ``EXPORT_COLUMNS``，只导未清除的最新标注）。"""
        return write_table(self.export_rows(record_id), path,
                           fmt or Path(path).suffix.lstrip(".") or "csv")

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass


# ------------------------------------------------------------------- 导出/工具


def write_table(rows: Iterable[Mapping], path: Union[str, Path], fmt: str = "csv") -> int:
    """写 CSV/TSV；列顺序固定 ``EXPORT_COLUMNS``，缺值写空串。返回行数。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    fmt = (fmt or "csv").lower()
    delimiter = "\t" if fmt in ("tsv", "tab", "txt") else ","
    encoding = "utf-8-sig" if delimiter == "," else "utf-8"
    with path.open("w", newline="", encoding=encoding) as fh:
        writer = csv.DictWriter(fh, fieldnames=EXPORT_COLUMNS, delimiter=delimiter,
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: ("" if row.get(col) is None else row.get(col))
                             for col in EXPORT_COLUMNS})
    return len(rows)


def infer_lineage_dir(text: Union[str, Path]) -> str:
    """从 SAC 路径推断血缘目录名（``real_std_m95`` 这种长名）。"""
    parts = Path(str(text)).parts
    for part in parts:
        if part.endswith("_std_m95") or part.endswith("_std"):
            return part
    for part in parts:
        if part in ("real", "nlloc", "velest"):
            return f"{part}_std_m95"
    return "single"


def infer_period(text: Union[str, Path]) -> str:
    """从 SAC 路径推断期次（``p1+2`` / ``p3+4`` / ``p5``）。"""
    for part in Path(str(text)).parts:
        s = str(part)
        if 2 <= len(s) <= 4 and s[0] == "p" and (s[1:].isdigit() or "+" in s[1:]):
            return s
    return ""


def canonical_record_id(lineage: str, period: str, station: str, basename: str) -> str:
    """``<lineage_dir>|<period>|<station>|<basename>``（与 v2 契约示例一致）。"""
    return "|".join([lineage or "single", period or "na",
                     station or "na", basename or "na"])


def normalize_record_id(record_id: str) -> str:
    """把规范 record_id 的血缘段剥成**短血缘**（与 reviews/measurements 同一口径）。

    ``real_std_m95|p1+2|BAS|2023.334.16.24.BAS`` → ``real|p1+2|BAS|2023.334.16.24.BAS``。
    只动第一段（血缘），其余原样保留；没有 ``|`` 或本来就没有 ``_std_m95`` 时原样返回
    （``single`` / ``na`` 也不动）。
    """
    rid = (record_id or "").strip()
    if not rid:
        return ""
    parts = rid.split("|")
    if len(parts) < 2:
        return rid
    lineage = parts[0]
    for suffix in ("_std_m95", "_std"):
        if lineage.endswith(suffix):
            lineage = lineage[: -len(suffix)]
            break
    parts[0] = lineage
    return "|".join(parts)


__all__ = [
    "LABEL_FAST_SLOW", "LABEL_WINDOW", "LABEL_TYPES", "LABEL_TYPE_LABELS",
    "CONFIDENCE_LEVELS", "DEFAULT_CONFIDENCE", "DEFAULT_MARGIN_S",
    "DECISION_OK", "DECISION_NULL", "DECISION_UNSURE", "DECISION_CLEARED",
    "DECISIONS", "DECISION_LABELS", "EXPORT_COLUMNS",
    "Annotation", "annotation_from_row", "AnnotationStore",
    "infer_lineage_dir", "infer_period", "canonical_record_id",
    "normalize_record_id", "write_table",
]
