"""审查结果持久化（SQLite）。

只依赖标准库；UI / 脚本 / 测试共用。三张表：
  records       —— 记录索引快照（重扫时 upsert）
  reviews       —— 人工判定（合格 / 不合格 / 待复核）+ 备注
  measurements  —— 每次自动测量的历史（MFAST 多行、EV 单行都收）

设计取向：测量历史保留全部行（便于对比不同窗口/内核），UI 默认只取最新一次。
"""
from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional

from .models import Measurement, Record, Review, iso_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY,
    station TEXT, event TEXT, lineage TEXT, period TEXT,
    basename TEXT, s_pick REAL, n_mfast INTEGER,
    meta_json TEXT, source TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    record_id TEXT PRIMARY KEY,
    decision TEXT NOT NULL,
    comment TEXT DEFAULT '',
    reviewer TEXT DEFAULT '',
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT NOT NULL,
    engine TEXT, variant TEXT, mode TEXT, status TEXT,
    phi_deg REAL, dt_s REAL, grade TEXT,
    window_pre REAL, window_post REAL, band_lo REAL, band_hi REAL,
    quality_json TEXT, note TEXT, runtime_s REAL, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_meas_record ON measurements(record_id, id);
"""


class ReviewStore:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ------------------------------------------------------------ 记录
    def upsert_records(self, records: Iterable[Record]) -> int:
        now = iso_now()
        rows = [
            (r.id, r.station, r.event, r.lineage, r.period, r.basename, r.s_pick,
             len(r.mfast or []), json.dumps(r.meta or {}, ensure_ascii=False), r.source, now)
            for r in records
        ]
        self.conn.executemany(
            "INSERT INTO records(record_id,station,event,lineage,period,basename,s_pick,n_mfast,"
            "meta_json,source,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET station=excluded.station,event=excluded.event,"
            "lineage=excluded.lineage,period=excluded.period,basename=excluded.basename,"
            "s_pick=excluded.s_pick,n_mfast=excluded.n_mfast,meta_json=excluded.meta_json,"
            "source=excluded.source,updated_at=excluded.updated_at",
            rows,
        )
        self.conn.commit()
        return len(rows)

    # ------------------------------------------------------------ 判定
    def get_reviews(self) -> dict[str, Review]:
        out: dict[str, Review] = {}
        for row in self.conn.execute("SELECT * FROM reviews"):
            out[row["record_id"]] = Review(
                record_id=row["record_id"], decision=row["decision"],
                comment=row["comment"] or "", reviewer=row["reviewer"] or "",
                updated_at=row["updated_at"] or "",
            )
        return out

    def get_review(self, record_id: str) -> Optional[Review]:
        row = self.conn.execute("SELECT * FROM reviews WHERE record_id=?", (record_id,)).fetchone()
        if row is None:
            return None
        return Review(record_id=row["record_id"], decision=row["decision"],
                      comment=row["comment"] or "", reviewer=row["reviewer"] or "",
                      updated_at=row["updated_at"] or "")

    def set_review(self, record_id: str, decision: str, comment: str = "", reviewer: str = "ljl") -> Review:
        now = iso_now()
        self.conn.execute(
            "INSERT INTO reviews(record_id,decision,comment,reviewer,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET decision=excluded.decision,"
            "comment=excluded.comment,reviewer=excluded.reviewer,updated_at=excluded.updated_at",
            (record_id, decision, comment, reviewer, now),
        )
        self.conn.commit()
        return Review(record_id=record_id, decision=decision, comment=comment,
                      reviewer=reviewer, updated_at=now)

    def clear_review(self, record_id: str) -> None:
        self.conn.execute("DELETE FROM reviews WHERE record_id=?", (record_id,))
        self.conn.commit()

    # ------------------------------------------------------------ 测量
    def add_measurements(self, record_id: str, meas: Iterable[Measurement]) -> int:
        rows = []
        for m in meas:
            pre, post = (m.window if m.window else (None, None))
            band = m.band or (None, None)
            rows.append((
                record_id, m.engine, m.variant, m.mode, m.status,
                m.phi_deg, m.dt_s, m.grade,
                pre, post, band[0], band[1],
                json.dumps(m.quality or {}, ensure_ascii=False), m.note or "",
                m.runtime_s, m.created_at or iso_now(),
            ))
        self.conn.executemany(
            "INSERT INTO measurements(record_id,engine,variant,mode,status,phi_deg,dt_s,grade,"
            "window_pre,window_post,band_lo,band_hi,quality_json,note,runtime_s,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def latest_measurements(self, record_id: str, engine: Optional[str] = None, limit: int = 12) -> list[dict]:
        sql = "SELECT * FROM measurements WHERE record_id=?"
        args: list = [record_id]
        if engine:
            sql += " AND engine=?"
            args.append(engine)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        out = []
        for row in self.conn.execute(sql, args):
            d = dict(row)
            d["quality"] = json.loads(d.pop("quality_json") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ 统计 / 导出
    def stats(self) -> dict:
        total = self.conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        by: dict[str, int] = {}
        for row in self.conn.execute("SELECT decision, COUNT(*) n FROM reviews GROUP BY decision"):
            by[row["decision"]] = row["n"]
        return {
            "records": total,
            "reviews": sum(by.values()),
            "pass": by.get("pass", 0),
            "fail": by.get("fail", 0),
            "flag": by.get("flag", 0),
            "pending": max(total - sum(by.values()), 0),
        }

    def export_csv(self, path: str | Path) -> int:
        """把 records + reviews + 最新一条测量导出成 CSV。"""
        path = Path(path)
        rows = []
        for row in self.conn.execute(
            "SELECT r.*, v.decision, v.comment, v.reviewer, v.updated_at AS reviewed_at "
            "FROM records r LEFT JOIN reviews v ON v.record_id = r.record_id ORDER BY r.station, r.event"
        ):
            rec = dict(row)
            last = self.latest_measurements(rec["record_id"], limit=1)
            meas = last[0] if last else {}
            rows.append({
                "record_id": rec["record_id"],
                "station": rec["station"],
                "event": rec["event"],
                "lineage": rec["lineage"],
                "period": rec["period"],
                "s_pick": rec["s_pick"],
                "decision": rec.get("decision") or "pending",
                "comment": rec.get("comment") or "",
                "reviewer": rec.get("reviewer") or "",
                "reviewed_at": rec.get("reviewed_at") or "",
                "engine": meas.get("engine", ""),
                "variant": meas.get("variant", ""),
                "status": meas.get("status", ""),
                "phi_deg": meas.get("phi_deg", ""),
                "dt_s": meas.get("dt_s", ""),
                "grade": meas.get("grade", ""),
                "window_pre": meas.get("window_pre", ""),
                "window_post": meas.get("window_post", ""),
                "band_lo": meas.get("band_lo", ""),
                "band_hi": meas.get("band_hi", ""),
                "note": meas.get("note", ""),
                "runtime_s": meas.get("runtime_s", ""),
            })
        if not rows:
            path.write_text("")
            return 0
        with open(path, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        return len(rows)

    def close(self) -> None:
        self.conn.close()


def measurement_from_dict(d: dict) -> Measurement:
    """reverse of asdict —— 供测试 / 导入历史时用。"""
    known = {k: d[k] for k in Measurement.__dataclass_fields__ if k in d}
    return Measurement(**known)


__all__ = ["ReviewStore", "measurement_from_dict", "asdict"]
