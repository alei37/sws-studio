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

#: 打包的断层数据（CN-faults 裁剪到滇西）；可用 SWSSTUDIO_FAULTS 覆盖
_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_FAULTS = _DATA_DIR / "faults_yn.gmt"
DEFAULT_FAULT_LABELS = _DATA_DIR / "fault_labels_yn.txt"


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
    if evdp is not None and not (-5.0 <= evdp <= 800.0):
        evdp = None
    if mag is not None and not (-2.0 <= mag <= 10.0):
        mag = None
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


def faults_path() -> Path | None:
    """断层迹线文件：环境变量优先，其次仓内打包数据。"""
    v = os.environ.get("SWSSTUDIO_FAULTS")
    if v and Path(v).is_file():
        return Path(v)
    return DEFAULT_FAULTS if DEFAULT_FAULTS.is_file() else None


def _fault_labels() -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    if not DEFAULT_FAULT_LABELS.is_file():
        return out
    try:
        for line in DEFAULT_FAULT_LABELS.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 3:
                out.append((float(parts[0]), float(parts[1]), parts[2]))
    except (OSError, ValueError):
        return []
    return out


def _fast_bar(lon: float, lat: float, phi: float, half_km: float) -> str:
    """事件处快波方位（轴向）双端线段；φ 自正北顺时针，长度 ±half_km。

    ⚠ 端点自己按经纬度换算（GMT 6.7 的 -SV 矢量实测会被画成竖直，项目里
    早已改用「Python 算端点 + psxy 连线」这一套）。
    """
    km_per_deg_lat = 111.32
    km_per_deg_lon = max(1e-6, km_per_deg_lat * math.cos(math.radians(lat)))
    rad = math.radians(phi % 180.0)
    dx = half_km * math.sin(rad) / km_per_deg_lon
    dy = half_km * math.cos(rad) / km_per_deg_lat
    return (f"{lon - dx:.6f} {lat - dy:.6f}\n"
            f"{lon + dx:.6f} {lat + dy:.6f}")


def _draw_faults(gmt: str, cwd: Path, env: dict, r: str, box,
                 labels: bool, width: str = "0.7p,#4a4a4a") -> bool:
    path = faults_path()
    if path is None:
        return False
    _run(gmt, ["plot", str(path), f"-R{r}", PROJ, f"-W{width}"], cwd, env)
    if labels:
        lon0, lon1, lat0, lat1 = box
        mx = (lon1 - lon0) * 0.035
        my = (lat1 - lat0) * 0.02
        rows = [f"{min(max(lo, lon0 + mx), lon1 - mx):.4f} "
                f"{min(max(la, lat0 + my), lat1 - my):.4f} {txt}"
                for lo, la, txt in _fault_labels()
                if lon0 <= lo <= lon1 and lat0 <= la <= lat1]
        if rows:
            _run(gmt, ["text", f"-R{r}", PROJ,
                       "-F+f9.5p,Helvetica-Bold,#333333+jCM", "-Gwhite@25"],
                 cwd, env, data="\n".join(rows))
    return True


def _info_box(gmt: str, cwd: Path, env: dict, r: str, rows: list[str],
              corner: tuple[float, float] = (0.0, 0.0)) -> None:
    """图内信息框（单框，ASCII —— GMT 默认 ISO-8859-1，别放中文/φ）。"""
    if not rows:
        return
    spec = cwd / "legend_info.txt"
    # 行尾补空格：legend 自动宽度按字体度量算，右边缘偶尔会切掉最后一个字符
    lines = ["G 0.08c"] + [f"L 8.5p,Helvetica,black L {row}   " for row in rows]
    spec.write_text("\n".join(lines) + "\n", encoding="ascii", errors="replace")
    _run(gmt, ["legend", f"-R{r}", PROJ, "-DjTL+o0.15c/0.15c",
               "-F+gwhite@88+p0.5p,#8a8a8a", str(spec)], cwd, env)


def _base(gmt: str, cwd: Path, env: dict, prefix: str, box, title: str) -> str:
    lon0, lon1, lat0, lat1 = box
    r = f"{lon0:.5f}/{lon1:.5f}/{lat0:.5f}/{lat1:.5f}"
    _run(gmt, ["begin", prefix, "png"], cwd, env)
    _run(gmt, ["set", "FONT_ANNOT_PRIMARY", "9p,Helvetica,black",
               "FONT_LABEL", "9p,Helvetica,black",
               "FONT_TITLE", "11p,Helvetica-Bold,black",
               "FORMAT_GEO_MAP", "ddd.x", "MAP_FRAME_TYPE", "plain",
               "MAP_TITLE_OFFSET", "0.22c"], cwd, env)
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
          dy: str = "0.12c", justify: str = "CB", dx: str = "0") -> None:
    _run(gmt, ["text", f"-R{r}", PROJ,
               f"-F+f10p,Helvetica-Bold,{color}+j{justify}",
               f"-D{dx}/{dy}"], cwd, env, data=data)


def _north_arrow(gmt: str, cwd: Path, env: dict, r: str, box,
                 size_deg: float = 0.0) -> None:
    """右上角指北针（不用 -Sv：该版本会把矢量画成一条短线）。"""
    lon0, lon1, lat0, lat1 = box
    span = max(lon1 - lon0, lat1 - lat0)
    size = size_deg or 0.055 * span
    lon = lon1 - 0.055 * (lon1 - lon0)
    lat = lat1 - 0.085 * (lat1 - lat0)
    top = lat + size
    _run(gmt, ["plot", f"-R{r}", PROJ, "-W1.2p,black"],
         cwd, env, data=f"{lon:.6f} {lat:.6f}\n{lon:.6f} {top:.6f}")
    w = size * 0.28
    tri = (f"{lon - w:.6f} {top - size * 0.42:.6f}\n"
           f"{lon:.6f} {top:.6f}\n"
           f"{lon + w:.6f} {top - size * 0.42:.6f}\n"
           f"{lon - w:.6f} {top - size * 0.42:.6f}")
    _run(gmt, ["plot", f"-R{r}", PROJ, "-Gblack", "-W0.2p,black"], cwd, env, data=tri)
    _run(gmt, ["text", f"-R{r}", PROJ, "-F+f8p,Helvetica-Bold,black+jCB",
               f"-D0/0.10c"], cwd, env,
         data=f"{lon:.6f} {top:.6f} N")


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
                     all_stations=None, phi_deg: float | None = None,
                     dt_s: float | None = None) -> MapResult:
    """生成/复用当前事件的区域图 + 局部图；失败抛 :class:`MapError`。

    ``phi_deg``/``dt_s``：当前生产测量的快波方位与延迟时间（可选）。
    给了 phi 就在**事件位置**画双端快波方位线（红色），并在图内标注；
    地图缓存键包含 phi/dt，改测量后不会复用旧图。
    """
    gmt = find_gmt()
    if not gmt:
        raise MapError("找不到 GMT 可执行文件（可设 SWSSTUDIO_GMT）")
    info = _event_info(rec)
    info["time_basis"] = "文件时基（2023+ 各期时基约定见项目文档，勿直接当真 UTC）"
    info["phi_deg"] = None if phi_deg is None else float(phi_deg)
    info["dt_s"] = None if dt_s is None else abs(float(dt_s))
    info["faults"] = faults_path() is not None
    rlon0, rlon1, rlat0, rlat1, llon0, llon1, llat0, llat1 = _bounds(info)
    out_dir = Path(cache_dir).expanduser() / "maps"
    out_dir.mkdir(parents=True, exist_ok=True)
    key = "|".join(f"{v:.6f}" for v in (info["evla"], info["evlo"],
                                        info["stla"], info["stlo"],
                                        rlon0, rlon1, rlat0, rlat1))
    # 背景台站集合也进 key：换数据集/过滤后区域图不能复用旧灰三角
    stations_key = ";".join(
        f"{st}:{float(la):.5f}:{float(lo):.5f}"
        for st, la, lo in sorted(
            (str(s), float(a), float(b)) for s, a, b in (all_stations or [])
            if a is not None and b is not None))
    # φ/δt 也进 key（同一事件重测后不能拿到旧方向）
    meas_key = (f"{info['phi_deg']:.3f}" if info["phi_deg"] is not None else "-") \
        + "|" + (f"{info['dt_s']:.4f}" if info["dt_s"] is not None else "-")
    tag = hashlib.sha1(
        f"{rec.station}|{key}|{stations_key}|{meas_key}".encode()).hexdigest()[:12]
    regional = out_dir / f"{rec.station}_{tag}_regional.png"
    local = out_dir / f"{rec.station}_{tag}_local.png"
    if (regional.is_file() and local.is_file()
            and regional.stat().st_size > 2000 and local.stat().st_size > 2000):
        return MapResult(regional, local, info)

    phi = info["phi_deg"]
    facts: list[str] = []
    if phi is not None:
        facts.append(f"phi = {phi:+.1f} deg")
        facts.append("fast axis (0 = N)")
    if info["dt_s"] is not None:
        facts.append(f"dt = {info['dt_s'] * 1000:.0f} ms")
    if info.get("mag") is not None:
        facts.append(f"M {info['mag']:.1f}")
    if info.get("evdp") is not None:
        facts.append(f"depth {info['evdp']:.0f} km")
    facts.append(f"dist {info['dist_km']:.1f} km")

    tmp = Path(tempfile.mkdtemp(prefix="sws_map_"))
    env = _gmt_env()
    try:
        # ---------------- 区域图
        r = _base(gmt, tmp, env, "regional",
                  (rlon0, rlon1, rlat0, rlat1), "Regional")
        _draw_faults(gmt, tmp, env, r, (rlon0, rlon1, rlat0, rlat1), labels=True)
        pts = _station_points(rec, all_stations)
        if pts:
            _plot(gmt, tmp, env, r, ["-St0.12c", "-G#9aa0a6", "-W0.2p,#555555"],
                  "\n".join(f"{lo:.6f} {la:.6f}" for lo, la, _ in pts))
        _plot(gmt, tmp, env, r, ["-W1.0p,#e74c3c,4_2"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        if phi is not None:
            _plot(gmt, tmp, env, r, ["-W2.6p,#d62728"],
                  _fast_bar(info["evlo"], info["evla"], phi, 15.0))
        _plot(gmt, tmp, env, r, ["-Sa0.40c", "-G#d62728", "-W0.3p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.30c", "-G#2e86de", "-W0.3p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _text(gmt, tmp, env, r, "black",
              f"{info['evlo']:.6f} {info['evla']:.6f} EVENT", "-0.10c",
              justify="ML", dx="0.30c")
        _text(gmt, tmp, env, r, "blue",
              f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}", "0.26c")
        _info_box(gmt, tmp, env, r, facts, (rlon0, rlat1))
        _north_arrow(gmt, tmp, env, r, (rlon0, rlon1, rlat0, rlat1))
        _scale(gmt, tmp, env, (rlon0, rlon1, rlat0, rlat1), 50)
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "regional.png", regional)

        # ---------------- 局部图
        r = _base(gmt, tmp, env, "local",
                  (llon0, llon1, llat0, llat1), "Local")
        _draw_faults(gmt, tmp, env, r, (llon0, llon1, llat0, llat1),
                     labels=False, width="0.8p,#4a4a4a")
        _plot(gmt, tmp, env, r, ["-W1.2p,#e74c3c,4_2"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        if phi is not None:
            _plot(gmt, tmp, env, r, ["-W2.8p,#d62728"],
                  _fast_bar(info["evlo"], info["evla"], phi, 1.6))
        _plot(gmt, tmp, env, r, ["-Sa0.52c", "-G#d62728", "-W0.35p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.38c", "-G#2e86de", "-W0.35p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _text(gmt, tmp, env, r, "black",
              f"{info['evlo']:.6f} {info['evla']:.6f} EVENT", "-0.08c",
              justify="ML", dx="0.34c")
        _text(gmt, tmp, env, r, "blue",
              f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}", "0.34c")
        _text(gmt, tmp, env, r, "#c0392b",
              f"{(info['evlo'] + info['stlo']) / 2:.6f} "
              f"{(info['evla'] + info['stla']) / 2:.6f} "
              f"{info['dist_km']:.1f} km", "0.18c")
        _info_box(gmt, tmp, env, r, facts, (llon0, llat1))
        _north_arrow(gmt, tmp, env, r, (llon0, llon1, llat0, llat1))
        _scale(gmt, tmp, env, (llon0, llon1, llat0, llat1), 5)
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "local.png", local)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return MapResult(regional, local, info)


__all__ = ["MapError", "MapResult", "find_gmt", "event_time", "faults_path",
           "render_event_map"]
