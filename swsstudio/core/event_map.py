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
import logging
import math
import tempfile
import threading
import time
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .models import Record

LOG = logging.getLogger("swsstudio.event_map")

PROJ = "-JM10c"

#: 出图样式版本（改配色/字体/图层后 bump，旧缓存自然失效）
STYLE_VERSION = "3"

#: 打包的断层数据（CN-faults 裁剪到滇西）；可用 SWSSTUDIO_FAULTS 覆盖
_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_FAULTS = _DATA_DIR / "faults_yn.gmt"
DEFAULT_FAULT_LABELS = _DATA_DIR / "fault_labels_yn.txt"

#: 打包的 30″ 地形（覆盖 97.4–99.4E / 23.9–26.1N），仅作兜底
DEFAULT_TERRAIN = _DATA_DIR / "terrain_yn.nc"

#: 主项目已下载的 3″ DEM（97–101E / 23–27N，45 MB）；优先使用，免去重新下载
PROJECT_TERRAIN = Path("/home/ljl/dsh/dsh_workflow/plot/data/gmt/dem/tengchong_pre2022.tif")

#: 研究区窗口（区域图不跑到 100°E 以东的空图幅）
STUDY_BOX = (97.30, 99.70, 23.70, 26.20)

#: 低对比灰度地形 CPT（0–3000 m 从白到浅灰，供 -C 使用）
LIGHT_CPT = """-500 255 255 255 0 255 255 255
0 252 252 252 500 245 245 245
500 245 245 245 1500 233 233 233
1500 233 233 233 2500 217 217 217
2500 217 217 217 5000 197 197 197
"""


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


#: 渲染线程的取消回调（thread-local：并发的旧地图线程互不影响）
_CANCEL = threading.local()


def set_cancel(fn) -> None:
    _CANCEL.fn = fn


def _cancelled() -> bool:
    fn = getattr(_CANCEL, "fn", None)
    try:
        return bool(fn and fn())
    except RuntimeError:
        return True


def _run(gmt: str, args: list[str], cwd: Path, env: dict,
         data: str | None = None) -> None:
    """跑一条 GMT 命令；50 ms 粒度取消，stdout/stderr 落临时文件避免管道死锁。"""
    if _cancelled():
        raise MapError("地图渲染已取消")
    # 不接 PIPE：GMT 输出 >128 KB 时管道写满会卡住子进程，poll() 永远等不到退出
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out, \
            tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err:
        try:
            p = subprocess.Popen([gmt] + args, cwd=str(cwd), env=env,
                                 stdin=subprocess.PIPE if data else subprocess.DEVNULL,
                                 stdout=out, stderr=err, text=True)
        except OSError as exc:
            raise MapError(f"GMT 调用失败：{exc}") from exc
        try:
            if data:
                p.stdin.write(data)
                p.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        deadline = time.monotonic() + 30.0
        while p.poll() is None:
            if _cancelled() or time.monotonic() > deadline:
                p.kill()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                if _cancelled():
                    raise MapError("地图渲染已取消")
                raise MapError("GMT 调用超时（30 s）")
            time.sleep(0.05)
        out.seek(0)
        err.seek(0)
        stdout_text = out.read()
        stderr_text = err.read()
    if p.returncode != 0:
        lines = (stderr_text or stdout_text or "").strip().splitlines()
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


def terrain_path() -> Path | None:
    """灰度地形网格：环境变量 → 主项目 3″ DEM → 仓内 30″ 兜底。

    3″ 那份是主项目 2026-12-06 为预 2022 图下载的（97–101E / 23–27N），
    分辨率是 30″ 的 10 倍；不需要为本软件重新下载。
    """
    v = os.environ.get("SWSSTUDIO_TERRAIN")
    if v and v.strip().lower() in ("off", "none", "0"):
        return None
    if v and Path(v).is_file():
        return Path(v)
    if PROJECT_TERRAIN.is_file():
        return PROJECT_TERRAIN
    return DEFAULT_TERRAIN if DEFAULT_TERRAIN.is_file() else None


@lru_cache(maxsize=8)
def _grid_info(path: str) -> tuple[float, float, float, float, float] | None:
    """读网格覆盖与步长（xmin, xmax, ymin, ymax, dx）；失败返回 None。"""
    gmt = find_gmt()
    if not gmt or not Path(path).is_file():
        return None
    try:
        p = subprocess.run([gmt, "grdinfo", "-C", path], capture_output=True,
                           text=True, timeout=20, env=_gmt_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    parts = (p.stdout or "").split()
    if len(parts) < 6:
        return None
    try:
        # GMT 6.7 -C 输出：<file> xmin xmax ymin ymax zmin zmax dx dy nx ny ...
        return (float(parts[1]), float(parts[2]), float(parts[3]),
                float(parts[4]), abs(float(parts[7])))
    except (IndexError, ValueError):
        return None


def _grid_box(path: str) -> tuple[float, float, float, float] | None:
    info = _grid_info(path)
    return None if info is None else info[:4]


def _fit_region(box, limit, *, keep_size: bool = True):
    """把地图范围收进数据覆盖范围；能扩就扩到原宽度，扩不了就平移窗口。"""
    x0, x1, y0, y1 = box
    lx0, lx1, ly0, ly1 = limit
    if x1 <= lx0 or x0 >= lx1 or y1 <= ly0 or y0 >= ly1:
        return None
    nx0, nx1 = max(x0, lx0), min(x1, lx1)
    ny0, ny1 = max(y0, ly0), min(y1, ly1)
    if keep_size:
        w, h = min(x1 - x0, lx1 - lx0), min(y1 - y0, ly1 - ly0)
        if nx1 - nx0 < w - 1e-9:
            if nx1 >= lx1 - 1e-9:
                nx0 = max(lx0, nx1 - w)
            else:
                nx1 = min(lx1, nx0 + w)
        if ny1 - ny0 < h - 1e-9:
            if ny1 >= ly1 - 1e-9:
                ny0 = max(ly0, ny1 - h)
            else:
                ny1 = min(ly1, ny0 + h)
    return (nx0, nx1, ny0, ny1)


def _terrain_grid(cache_root: Path, gmt: str, env: dict) -> Path | None:
    """把主项目的 3″ GeoTIFF 一次性转成研究区 NetCDF（~11 MB），之后直接读。

    GMT 的 ``grdcut`` 对 TIFF 只能写图片格式（会丢成 0–255），所以先
    ``grdconvert`` 成全幅 NC，再 ``grdcut``；产物放缓存目录，按源 mtime 失效。
    """
    src = terrain_path()
    if src is None:
        return None
    if src.suffix.lower() not in (".tif", ".tiff"):
        return src
    out_dir = cache_root / "terrain"
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / "terrain_3s_yn.nc"
    if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime and dst.stat().st_size > 100_000:
        return dst
    full = out_dir / "full.tmp.nc"
    tmp = out_dir / "terrain_3s_yn.tmp.nc"
    try:
        _run(gmt, ["grdconvert", str(src), str(full)], out_dir, env)
        _run(gmt, ["grdcut", str(full),
                   f"-R{STUDY_BOX[0]}/{STUDY_BOX[1]}/{STUDY_BOX[2]}/{STUDY_BOX[3]}",
                   f"-G{tmp}"], out_dir, env)
        os.replace(tmp, dst)
    except MapError:
        # 转换失败（磁盘满/GDAL 异常）⇒ 退回打包的 30″ 兜底，别让地图整体失败
        LOG.warning("3″ 地形转换失败，退回打包 30″ 网格", exc_info=True)
        return DEFAULT_TERRAIN if DEFAULT_TERRAIN.is_file() else None
    finally:
        for p in (full, tmp):
            try:
                p.unlink()
            except OSError:
                pass
    if dst.is_file():
        return dst
    return DEFAULT_TERRAIN if DEFAULT_TERRAIN.is_file() else None


def _draw_terrain(gmt: str, cwd: Path, env: dict, r: str, src: Path,
                  transp: int = 62) -> None:
    """极简灰度晕渲：按源分辨率自适应平滑 → NW 光照 → 浅灰 CPT + 半透明。

    3″（90 m）源只做 0.4 像元轻平滑，保留山脊细节；30″ 兜底源才加密到
    0.002° 再高斯平滑（否则局部图会露方块）。先按图幅 ``grdcut``，不读整幅。
    """
    info = _grid_info(str(src))
    dx = info[4] if info else 0.01
    (cwd / "light.cpt").write_text(LIGHT_CPT, encoding="ascii")
    _run(gmt, ["grdcut", str(src), f"-R{r}", "-Gdem.nc"], cwd, env)
    if dx >= 0.004:            # 30″：双三次加密到 ~200 m 再平滑
        _run(gmt, ["grdsample", "dem.nc", "-I0.002", "-r", "-Gdem_f.nc"], cwd, env)
        _run(gmt, ["grdfilter", "dem_f.nc", "-Fg1.5", "-D2", "-Gdem_s.nc"], cwd, env)
    elif dx >= 0.0015:         # 6″：轻平滑
        _run(gmt, ["grdfilter", "dem.nc", "-Fg1.0", "-D2", "-Gdem_s.nc"], cwd, env)
    else:                      # 3″：0.8 像元轻平滑，保留山脊但不毛糙
        _run(gmt, ["grdfilter", "dem.nc", "-Fg0.8", "-D2", "-Gdem_s.nc"], cwd, env)
    _run(gmt, ["grdgradient", "dem_s.nc", "-A315", "-Ne0.55", "-Gdem_i.nc"], cwd, env)
    _run(gmt, ["grdimage", "dem_s.nc", f"-R{r}", PROJ, "-Clight.cpt",
               "-Idem_i.nc", "-nb", f"-t{transp}"], cwd, env)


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
                 labels: bool, width: str = "0.55p,#3f3f3f") -> bool:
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
            data = "\n".join(rows)
            # 白色描边（比正文大 2p）→ 深灰正文；不用纯白矩形底
            _run(gmt, ["text", f"-R{r}", PROJ,
                       "-F+f11.5p,Helvetica-Bold,white+jCM"], cwd, env, data=data)
            _run(gmt, ["text", f"-R{r}", PROJ,
                       "-F+f9.5p,Helvetica-Bold,#383838+jCM"], cwd, env, data=data)
    return True


def _info_box(gmt: str, cwd: Path, env: dict, r: str, rows: list[str],
              corner: tuple[float, float] = (0.0, 0.0)) -> None:
    """局部图左上信息框：半透明浅白底、窄边距（ASCII，GMT 默认 ISO-8859-1）。"""
    if not rows:
        return
    spec = cwd / "legend_info.txt"
    lines = ["G 0.05c"] + [f"L 8p,Helvetica,black L {row}   " for row in rows]
    spec.write_text("\n".join(lines) + "\n", encoding="ascii", errors="replace")
    _run(gmt, ["legend", f"-R{r}", PROJ, "-DjTL+o0.12c/0.12c",
               "-F+gwhite@35+p0.4p,#b8b8b8+c0.05c", str(spec)], cwd, env)


def _halo_text(gmt: str, cwd: Path, env: dict, r: str, data: str, *,
               color: str = "black", size: str = "9p",
               justify: str = "CB", dx: str = "0", dy: str = "0.12c") -> None:
    """带白色描边的文字（前景标注在灰度地形上更容易读）。"""
    _run(gmt, ["text", f"-R{r}", PROJ,
               f"-F+f{float(size[:-1]) + 1.6:.1f}p,Helvetica-Bold,white+j{justify}",
               f"-D{dx}/{dy}"], cwd, env, data=data)
    _run(gmt, ["text", f"-R{r}", PROJ,
               f"-F+f{size},Helvetica-Bold,{color}+j{justify}",
               f"-D{dx}/{dy}"], cwd, env, data=data)


def _coast_lines(gmt: str, cwd: Path, env: dict, r: str) -> None:
    """海岸线/国界/河流（弱化：细灰虚线 + 淡蓝细河）。"""
    _run(gmt, ["coast", f"-R{r}", PROJ,
               "-W0.22p,gray45",              # 海岸线
               "-N1/0.30p,gray55,4_2",        # 国界：浅灰虚线
               "-I1/0.14p,#7fa8c4@55"],       # 河流：细、淡、半透明
         cwd, env)


def _coast_fill(gmt: str, cwd: Path, env: dict, r: str) -> None:
    _run(gmt, ["coast", f"-R{r}", PROJ, "-G#f6f4ee", "-S#dbe9f3",
               "-W0.22p,gray45", "-N1/0.30p,gray55,4_2",
               "-I1/0.14p,#7fa8c4@55"], cwd, env)


def _base(gmt: str, cwd: Path, env: dict, prefix: str, box, title: str,
          terrain: Path | None, terrain_transp: int = 62) -> str:
    lon0, lon1, lat0, lat1 = box
    r = f"{lon0:.5f}/{lon1:.5f}/{lat0:.5f}/{lat1:.5f}"
    _run(gmt, ["begin", prefix, "png"], cwd, env)
    _run(gmt, ["set", "FONT_ANNOT_PRIMARY", "8.5p,Helvetica,black",
               "FONT_LABEL", "8.5p,Helvetica,black",
               "FONT_TITLE", "10.5p,Helvetica-Bold,black",
               "FORMAT_GEO_MAP", "ddd.x", "MAP_FRAME_TYPE", "plain",
               "MAP_FRAME_PEN", "0.6p,black", "MAP_GRID_PEN_PRIMARY", "0.1p,gray85",
               "MAP_TITLE_OFFSET", "0.18c"], cwd, env)
    if terrain is not None:
        _draw_terrain(gmt, cwd, env, r, terrain, terrain_transp)
    else:
        _coast_fill(gmt, cwd, env, r)
    _coast_lines(gmt, cwd, env, r)
    # 图框/刻度/网格/标题放在底图之后、前景符号之前
    _run(gmt, ["basemap", f"-R{r}", PROJ, "-Bafg", f"-BWSne+t{title}"], cwd, env)
    return r


def _plot(gmt: str, cwd: Path, env: dict, r: str, spec: list[str], data: str) -> None:
    _run(gmt, ["plot", f"-R{r}", PROJ] + spec, cwd, env, data=data)


def _rect(x0: float, y0: float, x1: float, y1: float) -> str:
    return (f"{x0:.6f} {y0:.6f}\n{x1:.6f} {y0:.6f}\n"
            f"{x1:.6f} {y1:.6f}\n{x0:.6f} {y1:.6f}\n{x0:.6f} {y0:.6f}")


def _zoom_box(gmt: str, cwd: Path, env: dict, r: str, box) -> None:
    """区域图上标出局部图范围：白描边 + 深红虚线。"""
    lon0, lon1, lat0, lat1 = box
    poly = _rect(lon0, lat0, lon1, lat1)
    _plot(gmt, cwd, env, r, ["-W2.2p,white"], poly)
    _plot(gmt, cwd, env, r, ["-W0.9p,#8c2f2f,3_2"], poly)


def _scale(gmt: str, cwd: Path, env: dict, r: str, box, km: int,
           where: str = "BC") -> None:
    """自绘比例尺：半透明白底 + 黑白双段 + 0/km 标签（比 basemap -L 可控）。

    ``where``：``BC`` 底部居中（局部图），``TL`` 左上角（区域图，那里没有参数框）。
    """
    lon0, lon1, lat0, lat1 = box
    span_lat = lat1 - lat0
    span_lon = lon1 - lon0
    if where == "TL":
        lat = lat1 - 0.16 * span_lat
        lon = lon0 + 0.22 * span_lon
    else:
        lat = lat0 + 0.085 * span_lat
        lon = (lon0 + lon1) / 2.0
    dx = km / (111.32 * max(1e-6, math.cos(math.radians(lat))))
    h = 0.028 * span_lat
    x0, x1 = lon - dx / 2.0, lon + dx / 2.0
    y0, y1 = lat - h / 2.0, lat + h / 2.0
    # 底衬（比条略大，盖住底下断层/边界）
    _plot(gmt, cwd, env, r, ["-Gwhite@45", "-W0.1p,#dcdcdc"],
          _rect(x0 - 0.16 * dx, y0 - 1.15 * h, x1 + 0.16 * dx, y1 + 0.5 * h))
    _plot(gmt, cwd, env, r, ["-Gblack", "-W0.2p,black"],
          _rect(x0, y0, (x0 + x1) / 2.0, y1))
    _plot(gmt, cwd, env, r, ["-Gwhite", "-W0.2p,black"],
          _rect((x0 + x1) / 2.0, y0, x1, y1))
    for x, txt, just in ((x0, "0", "TC"), (x1, f"{km} km", "TC")):
        _run(gmt, ["text", f"-R{r}", PROJ,
                   f"-F+f7p,Helvetica,#3c3c3c+j{just}",
                   f"-D0/-0.05c"], cwd, env, data=f"{x:.6f} {y0:.6f} {txt}")


def _north_arrow(gmt: str, cwd: Path, env: dict, r: str, box,
                 size_deg: float = 0.0) -> None:
    """右上角指北针（不用 -Sv：该版本会把矢量画成一条短线）。"""
    lon0, lon1, lat0, lat1 = box
    span = max(lon1 - lon0, lat1 - lat0)
    size = size_deg or 0.050 * span
    lon = lon1 - 0.052 * (lon1 - lon0)
    lat = lat1 - 0.080 * (lat1 - lat0)
    top = lat + size
    _run(gmt, ["plot", f"-R{r}", PROJ, "-W0.8p,#333333"],
         cwd, env, data=f"{lon:.6f} {lat:.6f}\n{lon:.6f} {top:.6f}")
    w = size * 0.22
    tri = (f"{lon - w:.6f} {top - size * 0.36:.6f}\n"
           f"{lon:.6f} {top:.6f}\n"
           f"{lon + w:.6f} {top - size * 0.36:.6f}\n"
           f"{lon - w:.6f} {top - size * 0.36:.6f}")
    _run(gmt, ["plot", f"-R{r}", PROJ, "-G#333333", "-W0.1p,#333333"], cwd, env, data=tri)
    _run(gmt, ["text", f"-R{r}", PROJ, "-F+f7.5p,Helvetica-Bold,#333333+jCB",
               f"-D0/0.09c"], cwd, env,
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
        # 用**最新**一条事件的坐标（TNC1/TNC2 按日有坐标变化，不能取最早一条）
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
    给了 phi 就在**事件位置**画双端快波方位线（红色），并在局部图内标注；
    地图缓存键包含 phi/dt 与地形开关，改测量/换底图后不会复用旧图。
    """
    # 先校验记录坐标：无 GMT 的机器上也应优先报「缺坐标」而不是「找不到 GMT」
    info = _event_info(rec)
    gmt = find_gmt()
    if not gmt:
        raise MapError("找不到 GMT 可执行文件（可设 SWSSTUDIO_GMT）")
    info["time_basis"] = "文件时基（2023+ 各期时基约定见项目文档，勿直接当真 UTC）"
    info["phi_deg"] = None if phi_deg is None else float(phi_deg)
    info["dt_s"] = None if dt_s is None else abs(float(dt_s))
    info["faults"] = faults_path() is not None
    rlon0, rlon1, rlat0, rlat1, llon0, llon1, llat0, llat1 = _bounds(info)

    env = _gmt_env()
    cache_root = Path(cache_dir).expanduser()
    terrain = _terrain_grid(cache_root, gmt, env)
    tbox = _grid_box(str(terrain)) if terrain is not None else None
    info["terrain"] = False
    if tbox is not None:
        # 先收进研究区窗口（保持 2.4° 视窗），再收进地形覆盖
        reg = _fit_region((rlon0, rlon1, rlat0, rlat1), STUDY_BOX)
        if reg is not None:
            reg = _fit_region(reg, tbox)
        loc = _fit_region((llon0, llon1, llat0, llat1), tbox, keep_size=False)
        if reg is not None and loc is not None:
            rlon0, rlon1, rlat0, rlat1 = reg
            llon0, llon1, llat0, llat1 = loc
            info["terrain"] = True
        else:
            terrain = None
    else:
        terrain = None

    out_dir = cache_root / "maps"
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
        f"{rec.station}|{key}|{stations_key}|{meas_key}|t{int(info['terrain'])}|s{STYLE_VERSION}"
        .encode()).hexdigest()[:12]
    regional = out_dir / f"{rec.station}_{tag}_regional.png"
    local = out_dir / f"{rec.station}_{tag}_local.png"
    if (regional.is_file() and local.is_file()
            and regional.stat().st_size > 2000 and local.stat().st_size > 2000):
        return MapResult(regional, local, info)

    phi = info["phi_deg"]
    local_facts: list[str] = []
    if phi is not None:
        local_facts.append(f"phi = {phi:+.1f} deg (axis)")
    if info["dt_s"] is not None:
        local_facts.append(f"dt = {info['dt_s'] * 1000:.0f} ms")

    tmp = Path(tempfile.mkdtemp(prefix="sws_map_"))
    try:
        # ---------------- 区域图
        rbox = (rlon0, rlon1, rlat0, rlat1)
        r = _base(gmt, tmp, env, "regional", rbox, "Regional", terrain, 65)
        _draw_faults(gmt, tmp, env, r, rbox, labels=True, width="0.55p,#3f3f3f")
        _zoom_box(gmt, tmp, env, r, (llon0, llon1, llat0, llat1))
        pts = _station_points(rec, all_stations)
        if pts:
            _plot(gmt, tmp, env, r, ["-St0.13c", "-G#a8adb2", "-W0.3p,#3a3a3a"],
                  "\n".join(f"{lo:.6f} {la:.6f}" for lo, la, _ in pts))
        _plot(gmt, tmp, env, r, ["-W0.9p,#c0392b,3_2"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        if phi is not None:
            bar = _fast_bar(info["evlo"], info["evla"], phi, 15.0)
            _plot(gmt, tmp, env, r, ["-W4.4p,white"], bar)
            _plot(gmt, tmp, env, r, ["-W2.6p,#d62728"], bar)
        _plot(gmt, tmp, env, r, ["-Sa0.42c", "-G#d62728", "-W0.35p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.32c", "-G#2e86de", "-W0.4p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _halo_text(gmt, tmp, env, r,
                   f"{info['evlo']:.6f} {info['evla']:.6f} EVENT",
                   color="black", size="9p", justify="MR",
                   dx="-0.42c", dy="-0.12c")
        _halo_text(gmt, tmp, env, r,
                   f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}",
                   color="#1b5fa8", size="9p", justify="CB", dy="0.30c")
        _north_arrow(gmt, tmp, env, r, rbox)
        _scale(gmt, tmp, env, r, rbox, 50, where="TL")
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "regional.png", regional)

        # ---------------- 局部图
        lbox = (llon0, llon1, llat0, llat1)
        r = _base(gmt, tmp, env, "local", lbox, "Local", terrain, 74)
        _draw_faults(gmt, tmp, env, r, lbox, labels=False, width="0.7p,#3f3f3f")
        _plot(gmt, tmp, env, r, ["-W1.0p,#c0392b,3_2"],
              f"{info['stlo']:.6f} {info['stla']:.6f}\n"
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        if phi is not None:
            bar = _fast_bar(info["evlo"], info["evla"], phi, 1.6)
            _plot(gmt, tmp, env, r, ["-W4.6p,white"], bar)
            _plot(gmt, tmp, env, r, ["-W2.8p,#d62728"], bar)
        _plot(gmt, tmp, env, r, ["-Sa0.54c", "-G#d62728", "-W0.4p,black"],
              f"{info['evlo']:.6f} {info['evla']:.6f}")
        _plot(gmt, tmp, env, r, ["-St0.40c", "-G#2e86de", "-W0.4p,black"],
              f"{info['stlo']:.6f} {info['stla']:.6f}")
        _halo_text(gmt, tmp, env, r, f"{info['evlo']:.6f} {info['evla']:.6f} EVENT",
                   color="black", size="9p", justify="ML", dx="0.36c", dy="-0.06c")
        _halo_text(gmt, tmp, env, r,
                   f"{info['stlo']:.6f} {info['stla']:.6f} {info['station']}",
                   color="#1b5fa8", size="9p", justify="CB", dy="0.32c")
        # 距离标签：沿垂直于测线的方向偏一点，避免压住红色虚线
        mx = info["evlo"] + 0.45 * (info["stlo"] - info["evlo"])
        my = info["evla"] + 0.45 * (info["stla"] - info["evla"])
        ddx = info["stlo"] - info["evlo"]
        ddy = info["stla"] - info["evla"]
        norm = max(1e-9, math.hypot(ddx, ddy))
        off = 0.10
        mx += (-ddy / norm) * off * (llon1 - llon0)
        my += (ddx / norm) * off * (llat1 - llat0)
        _run(gmt, ["text", f"-R{r}", PROJ, "-F+f7.5p,Helvetica,#a93226+jCM",
                   "-Gwhite@55"],
             cwd=tmp, env=env,
             data=f"{mx:.6f} {my:.6f} {info['dist_km']:.1f} km")
        _info_box(gmt, tmp, env, r, local_facts, (llon0, llat1))
        _north_arrow(gmt, tmp, env, r, lbox)
        _scale(gmt, tmp, env, r, lbox, 5)
        _run(gmt, ["end"], tmp, env)
        shutil.copy2(tmp / "local.png", local)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return MapResult(regional, local, info)


__all__ = ["MapError", "MapResult", "find_gmt", "event_time", "faults_path",
           "terrain_path", "render_event_map"]
