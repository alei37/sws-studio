"""事件位置图（交互版）的底图与数据准备。

与 GMT 单张出图不同：这里只把**底图**渲染一次（PNG），事件/台站/快波方向
全部由 matplotlib 在客户端画。切事件时只改 scatter/line 的坐标，不再起
子进程、不再重画整张图。
"""
from __future__ import annotations

import hashlib
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np

from .event_map import (_coord, _fit_region, _gmt_env, _grid_info,
                        DEFAULT_TERRAIN, faults_path, find_gmt, terrain_path)

#: 区域图最小跨度（度）
MIN_SPAN = 0.42


def _valid(la, lo):
    return (la is not None and lo is not None
            and -90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0)


def event_points(records) -> list[tuple[float, float, str]]:
    """[(lon, lat, record_id)]，跳过无有效 EVLA/EVLO 的记录。"""
    out: list[tuple[float, float, str]] = []
    for rec in records or []:
        meta = rec.meta or {}
        la, lo = _coord(meta, "evla", lat=True), _coord(meta, "evlo")
        if _valid(la, lo):
            out.append((float(lo), float(la), rec.id))
    return out


def station_points(stations) -> list[tuple[float, float, str]]:
    out = []
    for item in stations or []:
        try:
            name, la, lo = item[0], float(item[1]), float(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        if _valid(la, lo):
            out.append((lo, la, name))
    return out


def map_bounds(records, stations, current=None) -> tuple[float, float, float, float]:
    """区域图范围：事件+台站外包，留 12% 边，最小 0.42°。"""
    xs = [p[0] for p in event_points(records)] + [p[0] for p in station_points(stations)]
    ys = [p[1] for p in event_points(records)] + [p[1] for p in station_points(stations)]
    if not xs:
        if current is not None:
            meta = current.meta or {}
            xs = [_coord(meta, "evlo") or 98.5]
            ys = [_coord(meta, "evla", lat=True) or 25.0]
        else:
            xs, ys = [98.5], [25.0]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    span = max(x1 - x0, y1 - y0, MIN_SPAN)
    mx, my = span * 0.62, span * 0.62
    return (cx - mx, cx + mx, cy - my, cy + my)


def local_bounds(evlo: float, evla: float, stlo=None, stla=None,
                 half: float = 0.11) -> tuple[float, float, float, float]:
    """局部放大：事件 ±half，若台站更远则扩到包含台站。"""
    x0, x1, y0, y1 = evlo - half, evlo + half, evla - half, evla + half
    if stlo is not None and stla is not None:
        x0, x1 = min(x0, stlo - 0.03), max(x1, stlo + 0.03)
        y0, y1 = min(y0, stla - 0.03), max(y1, stla + 0.03)
    # 控制最大范围，避免台站很远时局部图失去意义
    if x1 - x0 > 0.8:
        c = (x0 + x1) / 2
        x0, x1 = c - 0.4, c + 0.4
    if y1 - y0 > 0.8:
        c = (y0 + y1) / 2
        y0, y1 = c - 0.4, c + 0.4
    return (x0, x1, y0, y1)


def terrain_png(cache_dir, box, width_cm: float = 16.0) -> Path | None:
    """GMT 渲染一次灰度地形底图（缓存按 源mtime/范围/宽度 失效）。"""
    # 交互底图用仓内 30″ NetCDF（128 KB，GMT 0.2 s）；3″ GeoTIFF 只给单张出版图
    src = DEFAULT_TERRAIN if DEFAULT_TERRAIN.is_file() else terrain_path()
    gmt = find_gmt()
    if src is None or gmt is None:
        return None
    try:
        info = _grid_info(str(src))
        fit = _fit_region(box, info[:4]) if info else box
        if fit is None:
            return None
    except Exception:  # noqa: BLE001
        fit = box
    try:
        mtime = src.stat().st_mtime_ns
    except OSError:
        return None
    key = hashlib.sha1(
        f"{src}|{mtime}|{fit[0]:.4f},{fit[1]:.4f},{fit[2]:.4f},{fit[3]:.4f}|{width_cm}"
        .encode()).hexdigest()[:16]
    out = Path(cache_dir).expanduser() / "map_live" / f"terrain_{key}.png"
    if out.is_file() and out.stat().st_size > 2000:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    args = [gmt, "grdimage", str(src),
            f"-R{fit[0]:.5f}/{fit[1]:.5f}/{fit[2]:.5f}/{fit[3]:.5f}",
            f"-JX{width_cm}c/{width_cm}c", "-Cgray", "-I+d", "-Vq",
            "-png", str(out.with_suffix(""))]
    try:
        subprocess.run(args, env=_gmt_env(), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out if out.is_file() and out.stat().st_size > 2000 else None


@lru_cache(maxsize=2)
def _faults_cached(path: str) -> tuple[tuple[np.ndarray, np.ndarray], ...]:
    segs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    for line in text.splitlines():
        if line.startswith(">"):
            if len(cur) > 1:
                segs.append(cur)
            cur = []
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            cur.append((float(parts[0]), float(parts[1])))
        except ValueError:
            continue
    if len(cur) > 1:
        segs.append(cur)
    return tuple((np.array([p[0] for p in s]), np.array([p[1] for p in s]))
                 for s in segs)


def fault_segments():
    p = faults_path()
    if p is None:
        return ()
    return _faults_cached(str(p))
