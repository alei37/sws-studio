"""当前事件的位置图（GMT 6.7 离线出图，只读数据）。

两块图：
- regional：台站所在区域（默认 ±1.2°，含国界/海岸/河流），当前事件红星、当前台站蓝三角，
  其余台站灰三角；
- local：事件–台站局部放大（按两点跨度加边距），画连线与标签。

只依赖 GMT 可执行文件（不 import pygmt）；GMT 缺失/数据无坐标时抛 :class:`MapError`。
输出落在 ``cache_dir/maps/``，按坐标+台站缓存；GUI 只显示 PNG，不改任何数据。
"""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .models import Record

PROJ = "-JM10c"


class MapError(RuntimeError):
    """事件位置图生成失败（无可画坐标 / GMT 不可用 / GMT 命令失败）。"""


@dataclass
class MapResult:
    regional: Path
    local: Path
    info: dict


def find_gmt() -> str | None:
    """找 GMT 可执行文件；优先 PATH，其次本机 conda gmt 环境。"""
    for key in ("SWSSTUDIO_GMT", "GMT_BIN"):
        v = os.environ.get(key)
        if v and Path(v).is_file():
            return v
    v = shutil.which("gmt")
    if v:
        return v
    for p in ("/home/ljl/miniforge3/envs/gmt/bin/gmt",
              "/usr/local/bin/gmt", "/usr/bin/gmt"):
        if Path(p).is_file():
            return p
    return None


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _coord(meta: dict, key: str, *, lat: bool = False) -> float | None:
    v = _num(meta.get(key))
    if v is None or abs(v) >= 999.0:       # SAC 缺值填充
        return None
    if lat and not (-90.0 <= v <= 90.0):
        return None
    if (not lat) and not (-180.0 <= v <= 180.0):
        return None
    return v


def event_time(rec: Record) -> datetime | None:
    """从 ``YYYY.DDD.HH.MM.STA`` 解析事件时刻（文件时基，不做 UTC 换算）。"""
    parts = str(rec.event or "").split(".")
    if len(parts) < 4:
        return None
    try:
        return datetime(int(parts[0]), 1, 1) + timedelta(
            days=int(parts[1]) - 1, hours=int(parts[2]), minutes=int(parts[3]))
    except (ValueError, TypeError):
        return None


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _event_info(rec: Record) -> dict:
    meta = dict(rec.meta or {})
    stla = _coord(meta, "stla", lat=True)
    stlo = _coord(meta, "stlo")
    evla = _coord(meta, "evla", lat=True)
    evlo = _coord(meta, "evlo")
    if evla is None or evlo is None:
        raise MapError("这条记录没有事件坐标（EVLA/EVLO）")
    if stla is None or stlo is None:
        raise MapError("这条记录没有台站坐标（STLA/STLO）")
    evdp = _num(meta.get("evdp"))
    mag = _num(meta.get("mag"))
    dist = _num(meta.get("dist"))
    if dist is None:
        dist = _haversine_km(stla, stlo, evla, evlo)
    return {
        "station": rec.station, "event": rec.event, "period": rec.period or "",
        "lineage": rec.lineage or "", "time": event_time(rec),
        "stla": stla, "stlo": stlo, "evla": evla, "evlo": evlo,
        "evdp": evdp, "mag": mag, "dist_km": dist, "baz_deg": _num(meta.get("baz")),
    }


def _bounds(info: dict):
    evla, evlo = info["evla"], info["evlo"]
    stla, stlo = info["stla"], info["stlo"]
    clat, clon = (evla + stla) / 2.0, (evlo + stlo) / 2.0
    rlat = max(1.2, abs(evla - stla) * 3.0 + 0.6)
    rlon = max(1.2, abs(evlo - stlo) * 3.0 + 0.6)
    rlat0, rlat1 = max(-85.0, clat - rlat), min(85.0, clat + rlat)
    rlon0, rlon1 = max(-180.0, clon - rlon), min(180.0, clon + rlon)
    span = max(abs(evla - stla), abs(evlo - stlo))
    half = min(1.0, max(0.045, span * 0.65 + 0.03))
    return (rlon0, rlon1, rlat0, rlat1,
            clon - half, clon + half, clat - half, clat + half)


def _gmt_env() -> dict:
    env = dict(os.environ)
    env.pop("GMT6HOME", None)
    env["GMT_END_SHOW"] = "off"
    env["GMT_GRAPHICS_DPU"] = "300"
    return env


def _run(gmt: str, args: list[str], cwd: Path, env: dict,
         data: str | None = None) -> None:
    try:
        p = subprocess.run([gmt] + args, cwd=str(cwd), env=env, input=data,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MapError(f"GMT 调用失败：{exc}") from exc
    if p.returncode != 0:
        lines = (p.stderr or p.stdout or "").strip().splitlines()
        raise MapError("GMT 出图失败：" + (lines[-1] if lines else f"退出码 {p.returncode}"))


def _base(gmt: str, cwd: Path, env: dict, prefix: str, box, title: str) -> str:
    lon0, lon1, lat0, lat1 = box
    r = f"{lon0:.5f}/{lon1:.5f}/{lat0:.5f}/{lat1:.5f}"
    _run(gmt, ["begin", prefix, "png"], cwd, env)
    _run(gmt, ["set", "FONT_ANNOT_PRIMARY", "8p,Helvetica,black",
               "FORMAT_GEO_MAP", "ddd.x", "MAP_FRAME_TYPE", "plain",
               "MAP_TITLE_OFFSET", "0.25c"], cwd, env)
    _run(gmt, ["basemap", f"-R{r}", PROJ, "-Bafg", f"-BWSne+t{title}"], cwd, env)
    _run(gmt, ["coast", f"-R{r}", PROJ, "-G#f2f0e6", "-S#d6ebf5",
               "-W0.35p", "-N1/0.55p", "-I1/0.35p,blue"], cwd, env)
    return r


def _plot(gmt: str, cwd: Path, env: dict, r: str, spec: list[str], data: str) -> None:
    _run(gmt, ["plot", f"-R{r}", PROJ] + spec, cwd, env, data=data)


def _scale(gmt: str, cwd: Path, env: dict, box, km: int) -> None:
    lon0, lon1, lat0, lat1 = box
    lon, lat = (lon0 + lon1) / 2.0, lat0 + (lat1 - lat0) * 0.10
    _run(gmt, ["basemap", f"-R{lon0:.5f}/{lon1:.5f}/{lat0:.5f}/{lat1:.5f}",
               PROJ, f"-Lg{lon:.5f}/{lat:.5f}+c{(lon0 + lon1) / 2:.5f}/"
               f"{(lat0 + lat1) / 2:.5f}+w{km}k+f+l{km}km"], cwd, env)


def _text(gmt: str, cwd: Path, env: dict, r: str, color: str, data: str,
          dy: str = "0.12c") -> None:
    _run(gmt, ["text", f"-R{r}", PROJ, f"-F+f9p,Helvetica-Bold,{color}+jCB",
               f"-D0/{dy}"], cwd, env, data=data)


def _station_points(rec: Record, all_stations) -> list[tuple[float, float, str]]:
    pts: list[tuple[float, float, str]] = []
    for item in all_stations or []:
        try:
            st, la, lo = item
        except (TypeError, ValueError):
            continue
        la2, lo2 = _num(la), _num(lo)
        if la2 is None or lo2 is None or abs(la2) >= 999 or abs(lo2) >= 999:
            continue
        if not (-90 <= la2 <= 90 and -180 <= lo2 <= 180):
            continue
        pts.append((lo2, la2, str(st)))
    if not any(p[2] == rec.station for p in pts):
        info = _event_info(rec)
        pts.append((info["stlo"], info["stla"], rec.station))
    return pts


def render_event_map(rec: Record, cache_dir: str | Path,
                     all_stations=None) -> MapResult:
    """生成/复用当前事件的区域图 + 局部图；失败抛 :class:`MapError`。"""
    gmt = find_gmt()
    if not gmt:
        raise MapError("找不到 GMT 可执行文件（可设 SWSSTUDIO_GMT）")
    info = _event_info(rec)
    info["time_basis"] = "文件时基（2023+ 各期时基约定见项目文档，勿直接当真 UTC）"
    rlon0, rlon1, rlat0, rlat1, llon0, llon1, llat0, llat1 = _bounds(info)
    out_dir = Path(cache_dir).expanduser() / "maps"
    out_dir.mkdir(parents=True, exist_ok=True)
    key = "|".join(f"{v:.6f}" for v in (info["evla"], info["evlo"],
                                        info["stla"], info["stlo"],
                                        rlon0, rlon1, rlat0, rlat1))
    # 背景台站集合也进 key：换数据集/过滤后区域图不能复用旧灰三角（v0.18）
    stations_key = ";".join(
        f"{st}:{float(la):.5f}:{float(lo):.5f}"
        for st, la, lo in sorted(
            (str(s), float(a), float(b)) for s, a, b in (all_stations or [])
            if a is not None and b is not None))
    tag = hashlib.sha1(f"{rec.station}|{key}|{stations_key}".encode()).hexdigest()[:12]
    regional = out_dir / f"{rec.station}_{tag}_regional.png"
    local = out_dir / f"{rec.station}_{tag}_local.png"
    if (regional.is_file() and local.is_file()
            and regional.stat().st_size > 2000 and local.stat().st_size > 2000):
        return MapResult(regional, local, info)

    tmp = Path(tempfile.mkdtemp(prefix="sws_map_"))
    env = _gmt_env()
    try:
        # ---------- 区域图
        r = _base(gmt, tmp, env, "regional",
                  (rlon0, rlon1, rlat0, rlat1), "Regional")
        pts = _station_points(rec, all_stations)
        if pts:
            _plot(gmt, tmp, env, r, ["-St0.13c", "-G#7f8c8d", "-W0.2p"],
                  "\n".join(f"{lo:.6f} {la:.6f}" for lo, la, _ in pts))
        _plot(gmt, tmp, env, r, ["-W0.8p,#e74c3c,-"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-Sa0.42c", "-G#e74c3c", "-W0.25p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.28c", "-G#2e86de", "-W0.25p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _text(gmt, tmp, env, r, "black",
              f"{info['evlo']:.6f} {info['evla']:.6f} EVENT", "0.18c")
        _text(gmt, tmp, env, r, "blue",
              f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}", "-0.25c")
        _scale(gmt, tmp, env, (rlon0, rlon1, rlat0, rlat1), 50)
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "regional.png", regional)

        # ---------- 局部图
        r = _base(gmt, tmp, env, "local",
                  (llon0, llon1, llat0, llat1), "Local")
        _plot(gmt, tmp, env, r, ["-W1.4p,#e74c3c,-"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-Sa0.5c", "-G#e74c3c", "-W0.3p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.36c", "-G#2e86de", "-W0.3p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _text(gmt, tmp, env, r, "black",
              f"{info['evlo']:.6f} {info['evla']:.6f} EVENT", "0.20c")
        _text(gmt, tmp, env, r, "blue",
              f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}", "-0.26c")
        _text(gmt, tmp, env, r, "#e74c3c",
              f"{(info['evlo'] + info['stlo']) / 2:.6f} "
              f"{(info['evla'] + info['stla']) / 2:.6f} "
              f"{info['dist_km']:.1f} km", "0.15c")
        _scale(gmt, tmp, env, (llon0, llon1, llat0, llat1), 5)
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "local.png", local)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return MapResult(regional, local, info)


__all__ = ["MapError", "MapResult", "find_gmt", "event_time", "render_event_map"]
