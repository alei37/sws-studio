"""生产测量 → `.res`/`.clustxy` 映射（纯计算 + 只读盘）。

为什么需要这一层
----------------
MFAST 生产表 ``mfast_ab_measurements.tsv`` 只有 ``lineage/station/event``，**没有**
频带、也没有生产窗；而「这条记录到底是哪个频带的哪一条 .res / .clustxy」必须精确
对上，否则检查页又会拿错行。

现行（snr3）盘上已经有现成的 ``master_index.tsv``（生产表逐条 → 带频带的 record），
官方路径优先用它；没有/失效时回退扫 ``.res``，用 φ/δt/Dφ/Dδt 四元组反查。
两者都只读，绝不改 MFAST 产物。

关键约束（已实测）
------------------
* snr3 生产表 3638 行 → ``master_index`` 3638 行 → ``<record>.clustxy`` 3638/3638；
* 不用 ``master_index`` 时，按 ``.res`` 文件名建一次索引 + 逐行匹配，也能 3638/3638；
* 锚点 ``real|p1+2|BAS|2023.334.16.24.BAS``：生产窗 7.995–9.478636 s / 2–3 Hz，
  `.clustxy` 同窗 φ=19.0、δt=0.055，与生产表逐位一致。
"""
from __future__ import annotations

import csv
import json
import os
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .history import LINEAGE_DIRS, _parse_res_file, lineage_dir_name

#: φ 的匹配容差（度）；生产表/`.res` 都是 3 位小数
_PHI_TOL = 0.01
#: δt 的匹配容差（秒）；两边都是 6 位小数
_DT_TOL = 1e-4

#: 缓存版本（映射逻辑变了就 +1）
MAP_VERSION = 1


@dataclass
class ProductionEntry:
    """一条生产测量对应的盘上记录（频率 + 窗 + 文件）。"""

    lineage: str
    station: str
    event: str
    record: str
    phi: float
    dt: float
    grade: str = ""
    snr: float = 0.0
    phi_err: float | None = None
    dt_err: float | None = None
    lambdamax: float | None = None
    band_lo: float | None = None
    band_hi: float | None = None
    wbeg: float | None = None
    wend: float | None = None
    clustxy_path: str = ""
    res_path: str = ""
    #: master_index / res / cache
    source: str = ""
    status: str = "ok"

    @property
    def has_grid(self) -> bool:
        return bool(self.clustxy_path) and Path(self.clustxy_path).is_file()

    @property
    def band(self) -> tuple[float, float] | None:
        if self.band_lo is None or self.band_hi is None:
            return None
        return (float(self.band_lo), float(self.band_hi))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ProductionEntry":
        keys = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in (data or {}).items() if k in keys})


def _row_matches(row: dict, table_row: dict) -> bool:
    """`.res` 行是否就是生产表那一行（φ/δt 必配，Dφ/Dδt 有就一起配）。"""
    try:
        if abs(float(row.get("phi")) - float(table_row.get("phi_deg"))) > _PHI_TOL:
            return False
        if abs(abs(float(row.get("tlag"))) - float(table_row.get("dt_s"))) > _DT_TOL:
            return False
    except (TypeError, ValueError):
        return False
    try:
        err = table_row.get("phi_err_deg")
        if err not in (None, "") and row.get("dphi") is not None:
            if abs(float(row["dphi"]) - float(err)) > _PHI_TOL:
                return False
    except (TypeError, ValueError):
        pass
    try:
        err = table_row.get("dt_err_s")
        if err not in (None, "") and row.get("ddt") is not None:
            if abs(float(row["ddt"]) - float(err)) > _DT_TOL:
                return False
    except (TypeError, ValueError):
        pass
    return True


def _master_matches(master: dict, table_row: dict) -> bool:
    """master_index 行与生产表的值是否一致（防止表换了、索引没重生成）。"""
    try:
        if abs(float(master.get("phi_deg")) - float(table_row.get("phi_deg"))) > _PHI_TOL:
            return False
        if abs(float(master.get("dt_s")) - float(table_row.get("dt_s"))) > _DT_TOL:
            return False
    except (TypeError, ValueError):
        return False
    return True


class ProductionMap:
    """生产表行 → :class:`ProductionEntry` 的解析器（带两层缓存）。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self._master: dict[tuple[str, str, str], dict] | None = None
        self._res_index: dict[tuple[str, str, str], list[Path]] | None = None
        self._entries: dict[tuple[str, str, str], ProductionEntry] = {}
        self._cache: dict[str, dict] = {}
        self._cache_loaded = False
        self._cache_path = self._make_cache_path()

    # ------------------------------------------------------------------ 路径
    def _table_path(self) -> Path:
        try:
            return Path(self.cfg.effective_table_tsv())
        except Exception:  # noqa: BLE001
            return Path(str(getattr(self.cfg, "mfast_root", ""))) / "mfast_ab_measurements.tsv"

    def _make_cache_path(self) -> Path:
        table = self._table_path()
        try:
            st = table.stat()
            fingerprint = f"{st.st_size:x}-{st.st_mtime_ns:x}"
        except OSError:
            fingerprint = "missing"
        caliber = getattr(self.cfg, "caliber", "custom") or "custom"
        cache_dir = Path(getattr(self.cfg, "cache_dir", "") or ".")
        return cache_dir / f"production_map_v{MAP_VERSION}_{caliber}_{fingerprint}.json"

    def _lineage_dir(self, lineage: str) -> str:
        return lineage_dir_name(lineage)

    def _station_dir(self, lineage: str, station: str) -> Path:
        return Path(self.cfg.mfast_root).expanduser() / self._lineage_dir(lineage) / str(station)

    def _clustxy_path(self, lineage: str, station: str, record: str) -> Path:
        root = Path(getattr(self.cfg, "mfast_clustxy_root", "") or self.cfg.mfast_root)
        return root.expanduser() / self._lineage_dir(lineage) / str(station) / (record + ".clustxy")

    # ------------------------------------------------------------------ master
    def _load_master(self) -> None:
        if self._master is not None:
            return
        self._master = {}
        path = Path(str(getattr(self.cfg, "production_index_tsv", "") or ""))
        if not path.is_file():
            return
        try:
            with path.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    key = (row.get("lineage", ""), row.get("station", ""),
                           row.get("event", ""))
                    rec = (row.get("record") or "").strip()
                    if not rec:
                        continue
                    self._master[key] = row
        except OSError:
            self._master = {}

    # ------------------------------------------------------------------ .res 索引
    def _load_res_index(self) -> None:
        if self._res_index is not None:
            return
        idx: dict[tuple[str, str, str], list[Path]] = defaultdict(list)
        root = Path(self.cfg.mfast_root).expanduser()
        for lin in LINEAGE_DIRS:
            lin_dir = root / lin
            if not lin_dir.is_dir():
                continue
            for sta_dir in lin_dir.iterdir():
                if not sta_dir.is_dir():
                    continue
                try:
                    with os.scandir(sta_dir) as it:
                        for entry in it:
                            name = entry.name
                            if not name.endswith(".res"):
                                continue
                            event = ".".join(name.split(".")[:5])
                            if event:
                                idx[(lin, sta_dir.name, event)].append(Path(entry.path))
                except OSError:
                    continue
        self._res_index = idx

    def _res_paths(self, key: tuple[str, str, str], record: str | None = None) -> list[Path]:
        self._load_res_index()
        paths = list((self._res_index or {}).get(key, []))
        if record:
            paths = [p for p in paths if p.name.startswith(record + ".")]
        return sorted(paths)

    # ------------------------------------------------------------------ 解析
    def _entry_from_master(self, key, table_row, with_window: bool) -> ProductionEntry | None:
        assert self._master is not None
        master = self._master.get(key)
        if not master or not _master_matches(master, table_row):
            return None
        record = str(master.get("record") or "").strip()
        if not record:
            return None
        grid = self._clustxy_path(key[0], key[1], record)
        if not grid.is_file():
            return None
        entry = ProductionEntry(
            lineage=key[0], station=key[1], event=key[2], record=record,
            phi=float(table_row.get("phi_deg") or master.get("phi_deg") or 0.0),
            dt=abs(float(table_row.get("dt_s") or master.get("dt_s") or 0.0)),
            grade=str(table_row.get("grade", "") or ""),
            snr=float(table_row.get("snr") or 0.0),
            phi_err=(float(table_row["phi_err_deg"])
                     if table_row.get("phi_err_deg") not in (None, "") else None),
            dt_err=(float(table_row["dt_err_s"])
                    if table_row.get("dt_err_s") not in (None, "") else None),
            lambdamax=(float(table_row["lambdamax"])
                       if table_row.get("lambdamax") not in (None, "") else None),
            clustxy_path=str(grid),
            source="master_index",
        )
        if with_window:
            self._fill_window(entry, table_row)
        return entry

    def _fill_window(self, entry: ProductionEntry, table_row: dict) -> None:
        """从该 record 的 `.res` 里取生产窗/频带（只读一个文件）。"""
        key = (entry.lineage, entry.station, entry.event)
        for path in self._res_paths(key, entry.record):
            for row in _parse_res_file(path, entry.event, entry.lineage):
                if not _row_matches(row, table_row):
                    continue
                entry.record = row.get("record") or entry.record
                entry.wbeg = float(row["wbeg"])
                entry.wend = float(row["wend"])
                entry.band_lo = float(row["band_lo"])
                entry.band_hi = float(row["band_hi"])
                entry.res_path = str(path)
                entry.source = entry.source or "res"
                return

    def _entry_from_res(self, key, table_row) -> ProductionEntry | None:
        self._load_res_index()
        best = None
        for path in self._res_paths(key):
            for row in _parse_res_file(path, key[2], key[0]):
                if not _row_matches(row, table_row):
                    continue
                record = str(row.get("record") or "")
                if not record:
                    continue
                entry = ProductionEntry(
                    lineage=key[0], station=key[1], event=key[2], record=record,
                    phi=float(row["phi"]), dt=abs(float(row["tlag"])),
                    grade=str(row.get("grade", "") or ""),
                    snr=float(row.get("snr") or 0.0),
                    phi_err=row.get("dphi"), dt_err=row.get("ddt"),
                    lambdamax=row.get("lambdamax"),
                    band_lo=row.get("band_lo"), band_hi=row.get("band_hi"),
                    wbeg=float(row["wbeg"]), wend=float(row["wend"]),
                    clustxy_path=str(self._clustxy_path(key[0], key[1], record)),
                    res_path=str(path), source="res",
                )
                if best is None or entry.snr > best.snr:
                    best = entry
        return best

    # ------------------------------------------------------------------ 缓存
    def _load_cache(self) -> None:
        if self._cache_loaded:
            return
        self._cache_loaded = True
        path = self._cache_path
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("version") != MAP_VERSION:
                return
            entries = raw.get("entries") or {}
            if isinstance(entries, dict):
                self._cache = entries
        except (OSError, ValueError):
            self._cache = {}

    def save_cache(self) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            data = {"version": MAP_VERSION, "entries": self._cache}
            tmp = self._cache_path.with_suffix(self._cache_path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._cache_path)
        except OSError:
            return

    def _from_cache(self, key, with_window: bool) -> ProductionEntry | None:
        raw = self._cache.get("|".join(key))
        if not raw:
            return None
        entry = ProductionEntry.from_dict(raw)
        if not entry.clustxy_path or not Path(entry.clustxy_path).is_file():
            return None
        if with_window and entry.wbeg is None:
            return None
        return entry

    # ------------------------------------------------------------------ 对外
    def resolve(self, rec, table_row: dict | None = None, *,
                with_window: bool = False) -> ProductionEntry | None:
        """解析单条记录；失败返回 None（调用方按 no_prod/no_data 处理）。

        ``table_row`` 默认取 ``rec.mfast`` 里的生产表行（``source == "prod_ab"``）。
        """
        if table_row is None:
            rows = [r for r in (getattr(rec, "mfast", None) or [])
                    if r.get("source") == "prod_ab"]
            table_row = rows[0] if rows else None
        if not table_row:
            return None
        key = (rec.lineage or "", rec.station, rec.event)
        cached = self._entries.get(key)
        if cached is not None and (not with_window or cached.wbeg is not None):
            return cached
        self._load_cache()
        self._load_master()
        entry = self._from_cache(key, with_window)
        if entry is None:
            entry = self._entry_from_master(key, table_row, with_window)
        if entry is None:
            entry = self._entry_from_res(key, table_row)
            if entry is not None and with_window is False:
                # .res 回退本身就带窗；保留
                pass
        if entry is None:
            return None
        self._entries[key] = entry
        self._cache["|".join(key)] = entry.to_dict()
        return entry

    def prepare_all(self, targets: Iterable[tuple[object, dict]],
                    progress: Callable[[int, int, str], None] | None = None,
                    cancel: Callable[[], bool] | None = None) -> dict[str, ProductionEntry]:
        """批量建映射（只解析，不算指标）。返回 ``{record_id: entry}``。

        ``targets`` = ``[(Record, 生产表行 dict), ...]``（调用方已过滤 prod_ab）。
        有 master_index 时很快；回退扫 .res 时按条报进度。
        """
        self._load_cache()
        self._load_master()
        targets = list(targets)
        out: dict[str, ProductionEntry] = {}
        total = len(targets)
        for i, (rec, table_row) in enumerate(targets, 1):
            if cancel is not None and cancel():
                break
            entry = self.resolve(rec, table_row, with_window=False)
            if entry is not None:
                out[getattr(rec, "id", str(i))] = entry
            if progress is not None and (i % 25 == 0 or i == total):
                progress(i, total, f"生产映射 {i}/{total}")
        self.save_cache()
        return out


__all__ = ["ProductionEntry", "ProductionMap", "MAP_VERSION"]
