#!/usr/bin/env python
"""扫描性能基准：对真实数据目录计时 `scan_workspace`（不含 GUI）。"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from swsstudio.core.catalog import build_index, scan_workspace  # noqa: E402

DEFAULT_ROOTS = [
    "/mnt/wdblue3t/cut_m95/real_std_m95",
    "/mnt/wdblue3t/cut_m95/velest_std_m95",
    "/mnt/wdblue3t/cut_m95/nlloc_std_m95",
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SWS Studio 扫描性能基准")
    ap.add_argument("roots", nargs="*", default=DEFAULT_ROOTS)
    ap.add_argument("--mfast-root", default="/mnt/wdblue3t/mfast_in")
    ap.add_argument("--json", default=None, help="结果另存为 JSON")
    ap.add_argument("--with-gui-index", action="store_true",
                    help="把 scan_workspace 的 mfast 索引也一起算进去（默认只测纯扫描段）")
    args = ap.parse_args(argv)

    result = {}
    for root in args.roots:
        if not Path(root).exists():
            print(f"[skip] 不存在: {root}")
            continue
        t0 = time.perf_counter()
        if args.with_gui_index:
            recs, stats = scan_workspace([root], progress=None,
                                         mfast_root=args.mfast_root or None)
        else:
            recs, stats = scan_workspace([root], progress=None)
        dt = time.perf_counter() - t0
        per = len(recs) / dt if dt > 0 else 0
        print(f"[{root}] 记录 {len(recs)} / errors {stats.get('errors')} / {dt:.2f}s "
              f"({per:.0f} rec/s)")
        result[root] = {"records": len(recs), "errors": stats.get("errors"),
                        "seconds": round(dt, 3), "rec_per_s": round(per, 1),
                        "n_with_mfast": stats.get("n_with_mfast"),
                        "n_stations": stats.get("n_stations"),
                        "with_gui_index": bool(args.with_gui_index)}

    if args.mfast_root and Path(args.mfast_root).exists():
        t0 = time.perf_counter()
        idx = build_index(Path(args.mfast_root))
        dt = time.perf_counter() - t0
        print(f"[mfast index] {args.mfast_root}: keys={len(idx)} / {dt:.2f}s")
        result["mfast_root"] = {"keys": len(idx), "seconds": round(dt, 3)}

    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1))
        print(f"[saved] {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
