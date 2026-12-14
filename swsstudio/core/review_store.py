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
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional

from .models import Measurement, Record, Review, iso_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY,
    station TEXT, event TEXT, lineage TEXT, period TEXT,
    basename TEXT, s_pick REAL, n_mfast INTEGER,
    meta_json TEXT, source TEXT, updated_at TEXT,
    stable_key TEXT, stale INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reviews (
    record_id TEXT PRIMARY KEY,
    decision TEXT NOT NULL,
    comment TEXT DEFAULT '',
    reviewer TEXT DEFAULT '',
    updated_at TEXT,
    stable_key TEXT, stale INTEGER DEFAULT 0
);
-- 判定历史（append-only）：改判定前把旧行搬进来，避免「无痕覆盖、无法撤销」
CREATE TABLE IF NOT EXISTS reviews_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT, decision TEXT, comment TEXT, reviewer TEXT,
    updated_at TEXT, archived_at TEXT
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


# GUI 内部判定 → 回填口径（与主项目 mfast_review_apply.py 的 TOKEN_MAP 对齐）
_REVIEW_VOCAB = {
    "pass": "ok",
    "fail": "bad",
    "flag": "unsure",
    "pending": "",
}


def stable_key(station: str, basename: str) -> str:
    """记录的**稳定键** = `台站|记录基名`（年.儒略日.时.分.台站）。

    为什么不用 record_id：`record_id` 是扫目录时从路径推断拼出来的
    （`catalog.py` 的 `<lineage>|<period>|<station>|<stem>`），换数据根、换期次命名、
    只扫子目录都会让它变 ⇒ 人工判定会「静默消失」（实测库里就有 2 条 `na|na|...` 的孤儿判定）。
    台站+基名与目录结构无关 ⇒ 判定能跟着记录走。
    """
    return f"{station or ''}|{basename or ''}"


def _locked(fn):
    """在 ``self._lock`` 下执行（见 ``__init__`` 里的说明）。"""
    def wrapper(self, *a, **kw):
        with self._lock:
            return fn(self, *a, **kw)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class ReviewStore:
    def __init__(self, db_path: str | Path, *, check_same_thread: bool = True):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False：Web 版（FastAPI 线程池）与后台 job 线程共用同一个
        # 连接；写操作由调用方的锁串行化（桌面版保持默认 True 不受影响）。
        # ⚠ 单连接 + 多线程 ⇒ 必须自带锁：Web 版扫描 job 线程与请求线程会同时写，
        # 不加锁实测能把事务边界搅乱（"cannot commit - no transaction is active"）。
        # 桌面版单线程，锁只是零成本。
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=check_same_thread)
        self.conn.row_factory = sqlite3.Row
        # 扫描入库是写多读少：WAL 降低写锁竞争，NORMAL 在 WAL 下仍能保证一致性
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:      # 只读文件系统/特殊 VFS ⇒ 退回默认
            pass
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """给老库补列（SQLite 的 ADD COLUMN 幂等不了，只能查了再加）。"""
        for table, cols in (("records", {"stable_key": "TEXT", "stale": "INTEGER DEFAULT 0"}),
                            ("reviews", {"stable_key": "TEXT", "stale": "INTEGER DEFAULT 0"})):
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols.items():
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    # ------------------------------------------------------------ 记录
    @_locked
    def upsert_records(self, records: Iterable[Record]) -> int:
        now = iso_now()
        recs = list(records)
        rows = [
            (r.id, r.station, r.event, r.lineage, r.period, r.basename, r.s_pick,
             len(r.mfast or []), json.dumps(r.meta or {}, ensure_ascii=False), r.source, now,
             stable_key(r.station, r.basename))
            for r in recs
        ]
        self.conn.executemany(
            "INSERT INTO records(record_id,station,event,lineage,period,basename,s_pick,n_mfast,"
            "meta_json,source,updated_at,stable_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET station=excluded.station,event=excluded.event,"
            "lineage=excluded.lineage,period=excluded.period,basename=excluded.basename,"
            "s_pick=excluded.s_pick,n_mfast=excluded.n_mfast,meta_json=excluded.meta_json,"
            "source=excluded.source,updated_at=excluded.updated_at,stable_key=excluded.stable_key,"
            "stale=0",
            rows,
        )
        self._rekey_reviews(recs)
        # 本次出现的记录：判定重新「活」过来（旧实现只标 stale、从不清零，
        # 记录重新扫到后判定仍是孤儿）。
        self._backfill_review_stable_keys()
        ids = [r[0] for r in rows]
        if ids:
            q = ",".join("?" * len(ids))
            self.conn.execute(f"UPDATE reviews SET stale=0 WHERE record_id IN ({q})", ids)
        # 本次没出现的记录/判定 → 标 stale（**不删**）：换数据根/只扫子目录时
        # 老判定还在库里，只是「这次没扫到」，统计里能看见，别让它凭空消失。
        if ids:
            q = ",".join("?" * len(ids))
            self.conn.execute(f"UPDATE records SET stale=1 WHERE record_id NOT IN ({q})", ids)
            self.conn.execute(f"UPDATE reviews SET stale=1 WHERE record_id NOT IN ({q})", ids)
        else:
            # 空批 = 本次一条都没扫到 ⇒ 全部判定标成「孤儿」，但**不删**。
            # （调用方 ``WorkspaceService.scan`` 会在「一个根目录都读不到」时直接抛错，
            #   所以真走到这里通常是「路径合法但当天无数据」，标 stale 是正确语义。）
            self.conn.execute("UPDATE records SET stale=1")
            self.conn.execute("UPDATE reviews SET stale=1")
        self.conn.commit()
        return len(rows)

    def _backfill_review_stable_keys(self) -> None:
        """给老判定补 stable_key（早期版本没写），否则永远无法 rekey。"""
        self.conn.execute(
            "UPDATE reviews SET stable_key=(SELECT stable_key FROM records "
            "WHERE records.record_id=reviews.record_id) "
            "WHERE (stable_key IS NULL OR stable_key='') "
            "AND EXISTS(SELECT 1 FROM records WHERE records.record_id=reviews.record_id)")

    def _rekey_reviews(self, records: Iterable[Record]) -> int:
        """把「旧 record_id 下的判定」迁到「同一物理记录的新 record_id」下。

        触发场景：扫描范围/路径层级变了 ⇒ id 从 `na|na|BAS|…` 变成 `real|p1+2|BAS|…`，
        人工判定会跟丢。这里按稳定键（台站|基名）把判定搬到新 id 上（不覆盖已有的新判定）。
        """
        # P1-5：先一次性把「稳定键 → 新 id」和已有 reviews 读进内存，
        # 只对确实要迁移的行做批量 UPDATE（旧实现每条记录 2 次 SELECT，几千条很慢）。
        key_to_id: dict[str, str] = {}
        for r in records:
            key = stable_key(r.station, r.basename)
            if key.strip("|"):
                key_to_id[key] = r.id
        if not key_to_id:
            return 0
        existing = {row["record_id"] for row in
                    self.conn.execute("SELECT record_id FROM reviews")}
        rows = list(self.conn.execute(
            "SELECT record_id, stable_key FROM reviews "
            "WHERE stable_key IS NOT NULL AND stable_key<>''"))
        moves = []
        seen_targets: set[str] = set()
        for row in rows:
            old_id = row["record_id"]
            new_id = key_to_id.get(row["stable_key"] or "")
            if not new_id or new_id == old_id:
                continue
            if new_id in existing or new_id in seen_targets:
                continue
            seen_targets.add(new_id)
            moves.append((new_id, old_id))
        if moves:
            self.conn.executemany(
                "UPDATE reviews SET record_id=?, stale=0 WHERE record_id=?", moves)
            # 测量历史/判定历史也要跟着搬，否则新 id 下 latest_measurements /
            # undo_review 都查不到（旧实现只搬 reviews）。
            self.conn.executemany(
                "UPDATE measurements SET record_id=? WHERE record_id=?", moves)
            self.conn.executemany(
                "UPDATE reviews_history SET record_id=? WHERE record_id=?", moves)
        return len(moves)

    # ------------------------------------------------------------ 判定
    @_locked
    def get_reviews(self) -> dict[str, Review]:
        """所有判定（最新一条/记录）。

        ⚠ 不按 stale 过滤：stale 只表示「这条记录本次扫描没出现」，
        判定本身仍然有效（记录可能只是没被扫到，判定不该凭空消失）。
        """
        out: dict[str, Review] = {}
        for row in self.conn.execute("SELECT * FROM reviews"):
            out[row["record_id"]] = Review(
                record_id=row["record_id"], decision=row["decision"],
                comment=row["comment"] or "", reviewer=row["reviewer"] or "",
                updated_at=row["updated_at"] or "",
            )
        return out

    @_locked
    def stale_review_ids(self) -> set[str]:
        """对应的记录本次扫描没出现的判定（孤儿判定）。"""
        return {r["record_id"] for r in self.conn.execute(
            "SELECT record_id FROM reviews WHERE stale=1")}

    @_locked
    def get_review(self, record_id: str) -> Optional[Review]:
        row = self.conn.execute("SELECT * FROM reviews WHERE record_id=?", (record_id,)).fetchone()
        if row is None:
            return None
        return Review(record_id=row["record_id"], decision=row["decision"],
                      comment=row["comment"] or "", reviewer=row["reviewer"] or "",
                      updated_at=row["updated_at"] or "")

    @_locked
    def set_review(self, record_id: str, decision: str, comment: str = "", reviewer: str = "ljl") -> Review:
        """写判定。⚠ 改判不是无痕覆盖：旧行先归档进 ``reviews_history``（可回滚）。"""
        now = iso_now()
        self._archive_review(record_id)
        sk = None
        row = self.conn.execute("SELECT stable_key FROM records WHERE record_id=?",
                                 (record_id,)).fetchone()
        if row is not None:
            sk = row["stable_key"]
        self.conn.execute(
            "INSERT INTO reviews(record_id,decision,comment,reviewer,updated_at,stable_key,stale) "
            "VALUES(?,?,?,?,?,?,0) "
            "ON CONFLICT(record_id) DO UPDATE SET decision=excluded.decision,"
            "comment=excluded.comment,reviewer=excluded.reviewer,updated_at=excluded.updated_at,"
            "stable_key=COALESCE(excluded.stable_key,reviews.stable_key),stale=0",
            (record_id, decision, comment, reviewer, now, sk),
        )
        self.conn.commit()
        return Review(record_id=record_id, decision=decision, comment=comment,
                      reviewer=reviewer, updated_at=now)

    def _archive_review(self, record_id: str) -> None:
        row = self.conn.execute("SELECT * FROM reviews WHERE record_id=?", (record_id,)).fetchone()
        if row is None:
            return
        self.conn.execute(
            "INSERT INTO reviews_history(record_id,decision,comment,reviewer,updated_at,archived_at) "
            "VALUES(?,?,?,?,?,?)",
            (row["record_id"], row["decision"], row["comment"] or "", row["reviewer"] or "",
             row["updated_at"] or "", iso_now()),
        )

    @_locked
    def review_history(self, record_id: str) -> list[dict]:
        """某条记录的判定历史（旧 → 新）。"""
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM reviews_history WHERE record_id=? ORDER BY id ASC", (record_id,))]

    @_locked
    def undo_review(self, record_id: str) -> Optional[Review]:
        """撤销上一次判定：回到 reviews_history 里最近一条；没有历史则删除当前判定。

        返回撤销后的状态（``decision="pending"`` 表示回到未判定）；无判定可撤销返回 None。
        """
        hist = self.conn.execute(
            "SELECT * FROM reviews_history WHERE record_id=? ORDER BY id DESC LIMIT 1",
            (record_id,)).fetchone()
        cur = self.get_review(record_id)
        if hist is None:
            if cur is None:
                return None
            self.conn.execute("DELETE FROM reviews WHERE record_id=?", (record_id,))
            self.conn.commit()
            return Review(record_id=record_id, decision="pending", comment="",
                          reviewer="", updated_at=iso_now())
        self.conn.execute(
            "UPDATE reviews SET decision=?, comment=?, reviewer=?, updated_at=?, stale=0 "
            "WHERE record_id=?",
            (hist["decision"], hist["comment"] or "", hist["reviewer"] or "",
             hist["updated_at"] or "", record_id))
        self.conn.execute("DELETE FROM reviews_history WHERE id=?", (hist["id"],))
        self.conn.commit()
        return Review(record_id=record_id, decision=hist["decision"],
                      comment=hist["comment"] or "", reviewer=hist["reviewer"] or "",
                      updated_at=hist["updated_at"] or "")

    @_locked
    def clear_review(self, record_id: str) -> None:
        self._archive_review(record_id)
        self.conn.execute("DELETE FROM reviews WHERE record_id=?", (record_id,))
        self.conn.commit()

    # ------------------------------------------------------------ 测量
    @_locked
    def add_measurements(self, record_id: str, meas: Iterable[Measurement],
                         *, skip_history: bool = False,
                         skip_existing: bool = False) -> int:
        """写入测量行。

        ``skip_history``：跳过 ``mode == "history"`` 的行（Web 版每次回放历史都会
        调到这里 ⇒ 不跳过会把判定库撑成 7000+ 行垃圾；桌面版历史上已写入的保留）。
        ``skip_existing``：同一 (engine, variant, mode, window, band, φ, δt) 已存在则跳过
        （EV 自动预览反复跑同一窗时不重复插入）。
        """
        rows = []
        for m in meas:
            if skip_history and m.mode == "history":
                continue
            pre, post = (m.window if m.window else (None, None))
            band = m.band or (None, None)
            rows.append((
                record_id, m.engine, m.variant, m.mode, m.status,
                m.phi_deg, m.dt_s, m.grade,
                pre, post, band[0], band[1],
                json.dumps(m.quality or {}, ensure_ascii=False), m.note or "",
                m.runtime_s, m.created_at or iso_now(),
            ))
        if skip_existing and rows:
            keep = []
            for r in rows:
                hit = self.conn.execute(
                    "SELECT 1 FROM measurements WHERE record_id=? AND engine=? AND variant=? "
                    "AND mode=? AND window_pre IS ? AND window_post IS ? AND band_lo IS ? "
                    "AND band_hi IS ? AND phi_deg IS ? AND dt_s IS ? LIMIT 1",
                    (r[0], r[1], r[2], r[3], r[8], r[9], r[10], r[11], r[5], r[6])).fetchone()
                if hit is None:
                    keep.append(r)
            rows = keep
        self.conn.executemany(
            "INSERT INTO measurements(record_id,engine,variant,mode,status,phi_deg,dt_s,grade,"
            "window_pre,window_post,band_lo,band_hi,quality_json,note,runtime_s,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    @_locked
    def record_ids_with_measurements(self, engine: Optional[str] = None,
                                     mode: Optional[str] = None,
                                     status: Optional[str] = "ok") -> set[str]:
        """一条 SQL 拿到「已有某内核测量」的记录 id 集合（批量测量用来跳过已测）。

        逐条 `latest_measurements()` 会变成 N 次查询；全库 8000+ 条时差别明显。
        """
        sql = "SELECT DISTINCT record_id FROM measurements WHERE 1=1"
        args: list = []
        if engine:
            sql += " AND engine=?"
            args.append(engine)
        if mode:
            sql += " AND mode=?"
            args.append(mode)
        if status:
            sql += " AND status=?"
            args.append(status)
        return {r[0] for r in self.conn.execute(sql, args)}

    @_locked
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
    @_locked
    def stats(self) -> dict:
        total = self.conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        by: dict[str, int] = {}
        for row in self.conn.execute("SELECT decision, COUNT(*) n FROM reviews GROUP BY decision"):
            by[row["decision"]] = row["n"]
        stale = self.conn.execute(
            "SELECT COUNT(*) FROM reviews WHERE stale=1").fetchone()[0]
        hist = self.conn.execute("SELECT COUNT(*) FROM reviews_history").fetchone()[0]
        return {
            "records": total,
            "reviews": sum(by.values()),
            "pass": by.get("pass", 0),
            "fail": by.get("fail", 0),
            "flag": by.get("flag", 0),
            "pending": max(total - sum(by.values()), 0),
            "stale_reviews": stale,
            "review_history": hist,
        }

    @_locked
    def export_csv(self, path: str | Path) -> int:
        """把 records + reviews + 最新一条测量导出成 CSV。

        ⚠ 两套判定词表都给出：`decision` 是 GUI 内部口径（pass/fail/flag/pending），
        `review` 是**回填口径**（ok/bad/unsure/空）——主项目 `scripts/mfast_review_apply.py`
        认的是后者 ⇒ 导出后能直接回填 `results/mfast_review/*.tsv` 的 review 列。
        """
        path = Path(path)
        rows = []
        for row in self.conn.execute(
            "SELECT r.*, v.decision, v.comment, v.reviewer, v.updated_at AS reviewed_at, "
            "v.stale AS review_stale "
            "FROM records r LEFT JOIN reviews v ON v.record_id = r.record_id ORDER BY r.station, r.event"
        ):
            rec = dict(row)
            last = self.latest_measurements(rec["record_id"], limit=1)
            meas = last[0] if last else {}
            decision = rec.get("decision") or "pending"
            rows.append({
                "record_id": rec["record_id"],
                "stable_key": rec.get("stable_key") or "",
                "station": rec["station"],
                "event": rec["event"],
                "lineage": rec["lineage"],
                "period": rec["period"],
                "s_pick": rec["s_pick"],
                "decision": decision,
                "review": _REVIEW_VOCAB.get(decision, ""),
                "stale": int(rec.get("stale") or 0),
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
        # 原子写 + utf-8-sig（Excel 友好；下游用 pandas 读也没问题）
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        tmp.replace(path)
        return len(rows)

    @_locked
    def close(self) -> None:
        self.conn.close()


def measurement_from_dict(d: dict) -> Measurement:
    """reverse of asdict —— 供测试 / 导入历史时用。"""
    known = {k: d[k] for k in Measurement.__dataclass_fields__ if k in d}
    return Measurement(**known)


__all__ = ["ReviewStore", "measurement_from_dict", "asdict"]
