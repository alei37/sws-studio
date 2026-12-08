"""体检服务层：把「生产表 → 记录映射 → 指标/分级/缓存」收成一个对象。

UI 的检查页和批量线程都只调这里，避免两套逻辑各自解析 `.res`/缓存/跨血缘。
纯计算、只读盘；没有 Qt 依赖。
"""
from __future__ import annotations

import time
from typing import Callable, Iterable

from .production import ProductionMap
from .qc import QcCache, QcResult, analyze_target, cross_max, summarize_counts


class HealthService:
    """一条记录/一批记录的生产测量体检。

    - ``resolve``：生产表行 → ``ProductionEntry``（record/频带/窗/文件）；
    - ``analyze``：算 ``QcResult``（有缓存先读缓存）；
    - ``batch``：批量，返回 ``(results, summary)``，只读 + 写缓存。
    """

    def __init__(self, cfg, *, namespace: str = "gui", use_cache: bool = True):
        self.cfg = cfg
        self.production = ProductionMap(cfg)
        self.cache = QcCache(cfg, namespace=namespace) if use_cache else None
        if self.cache is not None:
            self.cache.load()

    def resolve(self, rec, table_row: dict | None = None, *, with_window: bool = False):
        return self.production.resolve(rec, table_row, with_window=with_window)

    def analyze(self, rec, table_row: dict | None = None, *, entry=None,
                grid_rows: list[dict] | None = None,
                cross: tuple[float | None, float | None] | None = None,
                use_cache: bool = True) -> QcResult:
        row = table_row
        if row is None:
            rows = [r for r in (getattr(rec, "mfast", None) or [])
                    if r.get("source") == "prod_ab"]
            row = rows[0] if rows else None
        ent = entry if entry is not None else self.resolve(rec, row, with_window=False)
        if use_cache and self.cache is not None and ent is not None:
            cached = self.cache.get(rec.id, ent.clustxy_path)
            if cached is not None:
                if cross is not None:
                    cached.cross_phi, cached.cross_dt = cross
                    cached.cross_n = 2 if (cross[0] is not None or cross[1] is not None) else 1
                return cached
        res = analyze_target(rec, row, ent, cross=cross, grid_rows=grid_rows)
        if self.cache is not None and ent is not None:
            self.cache.put(res, ent.clustxy_path)
        return res

    def cross_group(self, rec, groups: dict) -> tuple[float | None, float | None]:
        key = (rec.station, rec.period or "", rec.event)
        return cross_max(groups.get(key, []))

    def batch(self, targets: Iterable[tuple], groups: dict,
              progress: Callable[[int, int, str], None] | None = None,
              cancel: Callable[[], bool] | None = None) -> tuple[dict, dict]:
        """``targets`` = ``[(Record, 生产表行), ...]``。返回 (results, summary)。"""
        t0 = time.time()
        targets = list(targets)
        results: dict[str, dict] = {}
        hits = 0
        total = len(targets)
        for i, (rec, row) in enumerate(targets, 1):
            if cancel is not None and cancel():
                break
            entry = self.resolve(rec, row, with_window=False)
            xp, xd = self.cross_group(rec, groups)
            cached = (self.cache.get(rec.id, entry.clustxy_path)
                      if self.cache is not None and entry is not None else None)
            if cached is not None:
                cached.cross_phi, cached.cross_dt = xp, xd
                cached.cross_n = 2 if (xp is not None or xd is not None) else 1
                res = cached
                hits += 1
            else:
                res = self.analyze(rec, row, entry=entry, cross=(xp, xd),
                                   use_cache=False)
            results[rec.id] = res.to_dict()
            if progress is not None and (i % 25 == 0 or i == total):
                progress(i, total, f"体检 {i}/{total}（缓存命中 {hits}）")
        try:
            self.production.save_cache()
        except Exception:  # noqa: BLE001
            pass
        if self.cache is not None:
            self.cache.save()
        counts = summarize_counts(QcResult.from_dict(d) for d in results.values())
        summary = {
            "total": len(results),
            "targets": total,
            "counts": counts,
            "elapsed_s": round(time.time() - t0, 2),
            "cache_hits": hits,
            "table": getattr(self.cfg, "effective_table_tsv", lambda: "")(),
            "cache": str(self.cache._path) if self.cache is not None else "",
        }
        return results, summary


__all__ = ["HealthService"]
