#!/usr/bin/env python
"""MFAST 生产测量批量体检（无 GUI）。

用法::

    .venv/bin/python scripts/qc_batch.py                 # 全部，打印分级
    .venv/bin/python scripts/qc_batch.py --limit 200 --out /tmp/qc.tsv
    .venv/bin/python scripts/qc_batch.py --json /tmp/qc.json --no-cache

口径：读 ``mfast_ab_measurements.tsv`` + ``.clustxy``（不重跑、不读波形）；
生产记录映射优先 ``production_index_tsv``（master_index），缺失时回退扫 ``.res``。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from swsstudio.config import CONFIG_VERSION, AppConfig  # noqa: E402
from swsstudio.core.production import ProductionMap  # noqa: E402
from swsstudio.core.qc import (  # noqa: E402
    LEVEL_LABELS, QcCache, analyze_target, cross_max, summarize_counts,
)

FIELDS = [
    "level", "level_label", "station", "event", "lineage", "grade", "snr",
    "phi_deg", "dt_s", "phi_err_deg", "dt_err_s", "record", "band_lo", "band_hi",
    "wbeg", "wend", "n_win", "phi_median", "phi_spread", "phi_max_pair",
    "prod_phi_dev", "dt_median", "dt_spread", "prod_dt_dev", "frac_phi_off30",
    "frac_phi_ortho", "grid_has_prod", "window_ok", "cross_phi", "cross_dt",
    "score", "reasons", "clustxy_path",
]


def _load_table(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh, delimiter="\t") if r.get("event")]


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MFAST 生产测量批量体检")
    ap.add_argument("--config", default="", help="config.json（默认 ~/.config/swsstudio）")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（调试）")
    ap.add_argument("--out", default="", help="输出 TSV")
    ap.add_argument("--json", default="", help="输出 JSON（含逐条指标）")
    ap.add_argument("--no-cache", action="store_true", help="不读/不写体检缓存")
    args = ap.parse_args(argv)

    cfg = AppConfig.load(Path(args.config) if args.config else None)
    # 旧 snr2 默认配置：CLI 与 GUI 启动一样先迁移（只改仍是旧默认的字段，不落盘）
    if int(getattr(cfg, "config_version", 0) or 0) < CONFIG_VERSION:
        cfg.migrate_legacy()
    table = Path(cfg.effective_table_tsv())
    if not table.is_file():
        print(f"生产表不存在：{table}", file=sys.stderr)
        return 2
    rows = _load_table(table)
    if args.limit:
        rows = rows[:args.limit]
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r.get("station", ""), r.get("event", ""))].append(r)

    pm = ProductionMap(cfg)
    cache = None if args.no_cache else QcCache(cfg, namespace="cli")
    if cache is not None:
        cache.load()
    t0 = time.time()
    results = []
    for i, row in enumerate(rows, 1):
        key = (row.get("station", ""), row.get("event", ""))
        xp, xd = cross_max(groups.get(key, []))
        ns = SimpleNamespace(
            id=f"{row.get('lineage', '')}|{row.get('station', '')}|{row.get('event', '')}",
            lineage=row.get("lineage", ""), station=row.get("station", ""),
            event=row.get("event", ""), period="", mfast=[{**row, "source": "prod_ab"}],
        )
        entry = pm.resolve(ns, {**row, "source": "prod_ab"}, with_window=True)
        cached = cache.get(ns.id, entry.clustxy_path) if (cache and entry) else None
        if cached is not None:
            res = cached
            res.cross_phi, res.cross_dt = xp, xd
        else:
            res = analyze_target(ns, {**row, "source": "prod_ab"}, entry, cross=(xp, xd))
            if cache is not None and entry is not None:
                cache.put(res, entry.clustxy_path)
        results.append(res)
        if i % 100 == 0 or i == len(rows):
            print(f"\r体检 {i}/{len(rows)} …", end="", flush=True)
    print()
    if cache is not None:
        cache.save()

    counts = summarize_counts(results)
    elapsed = time.time() - t0
    print(json.dumps({"total": counts["total"], "counts": counts,
                      "elapsed_s": round(elapsed, 2), "table": str(table),
                      "caliber": getattr(cfg, "caliber", "")},
                     ensure_ascii=False, indent=2))
    top = sorted(results, key=lambda r: (r.level_rank, -r.score))[:10]
    print("\n最可疑 10 条：")
    for r in top:
        print(f"  {r.level_label:<4} {r.station:<5} {r.event:<22} {r.lineage:<6} "
              f"φ={_fmt(r.phi_deg):>6} δt={_fmt(r.dt_s):>8} "
              f"φ离散={_fmt(r.phi_spread):>5} 生产偏离={_fmt(r.prod_phi_dev):>5} "
              f"δt离散={_fmt(r.dt_spread):>7}  {'; '.join(r.reasons[:2])}")

    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t")
            w.writerow(FIELDS)
            for r in results:
                d = r.to_dict()
                d["level_label"] = r.level_label
                d["reasons"] = "; ".join(r.reasons)
                w.writerow([_fmt(d.get(k)) for k in FIELDS])
        print(f"\n已写 {path}（{len(results)} 行）")
    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"counts": counts, "results": [r.to_dict() for r in results]},
                                   ensure_ascii=False), encoding="utf-8")
        print(f"已写 {path}")
    return 0 if not counts.get("bad") else 0


if __name__ == "__main__":
    raise SystemExit(main())
