"""SAC 读写与记录加载（无 Qt 依赖）。

优先用 obspy；若不可用则用内置最小 reader（float32 SAC）。真实数据（cut_m95）为
100 Hz、float32、6001 点、头段含 evla/evlo/evdp/stla/stlo/stel 与 S 拾取（t5/t0）。
"""
from __future__ import annotations

import math
import os
import struct
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

import numpy as np

# 在主线程预加载 obspy（若安装）：避免首次 import 发生在 QThread 里导致
# PySide6 shiboken import hook + importlib 锁 的致命冲突（实测 Aborted）。
try:  # pragma: no cover - 环境相关
    import obspy  # noqa: F401
except Exception:  # noqa: BLE001
    pass


from .models import COMPONENTS, Record, Waveform

_SAC_FLOAT_KEYS = (
    "delta", "depmin", "depmax", "scale", "odelta", "b", "e", "o", "a",
    "t0", "t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9", "f",
    "stla", "stlo", "stel", "stdp", "evla", "evlo", "evel", "evdp", "mag",
    "dist", "az", "baz", "gcarc", "sb", "sdelta", "depmen", "cmpaz", "cmpinc",
)
_SAC_INT_KEYS = ("npts", "nzyear", "nzjday", "nzhour", "nzmin", "nzsec")
_SAC_INT_OFFSETS = {
    "nzyear": 0, "nzjday": 4, "nzhour": 8, "nzmin": 12, "nzsec": 16, "npts": 36,
}
# SAC 101.6a float 头段字段顺序（见 /usr/local/sac/utils/sac.h）：
#   delta depmin depmax scale odelta b e o a fmt t0..t9 f resp0..9
#   stla stlo stel stdp evla evlo evel evdp mag user0..9
#   dist az baz gcarc sb sdelta depmen cmpaz cmpinc x..unused12
# 注意 `fmt`（内部用）夹在 a 与 t0 之间；resp0..resp9 夹在 f 与 stla 之间。
_SAC_FLOAT_OFFSETS = {
    "delta": 0, "depmin": 4, "depmax": 8, "scale": 12, "odelta": 16,
    "b": 20, "e": 24, "o": 28, "a": 32, "fmt": 36,
    "t0": 40, "t1": 44, "t2": 48, "t3": 52, "t4": 56,
    "t5": 60, "t6": 64, "t7": 68, "t8": 72, "t9": 76,
    "f": 80, "resp0": 84, "resp1": 88, "resp2": 92, "resp3": 96,
    "resp4": 100, "resp5": 104, "resp6": 108, "resp7": 112, "resp8": 116,
    "resp9": 120,
    "stla": 124, "stlo": 128, "stel": 132, "stdp": 136,
    "evla": 140, "evlo": 144, "evel": 148, "evdp": 152, "mag": 156,
    "user0": 160, "user1": 164, "user2": 168, "user3": 172, "user4": 176,
    "user5": 180, "user6": 184, "user7": 188, "user8": 192, "user9": 196,
    "dist": 200, "az": 204, "baz": 208, "gcarc": 212,
    "sb": 216, "sdelta": 220, "depmen": 224, "cmpaz": 228, "cmpinc": 232,
}
_SAC_STRING_OFFSETS = {
    "kstnm": 440, "kevnm": 448, "kcmpnm": 600, "knetwk": 608, "kdatrd": 616, "kinst": 624,
}
_NULL_FLOAT = -12345.0
_NULL_INT = -12345


# ---------------------------------------------------------------------------
# 原生（无 obspy）读取
# ---------------------------------------------------------------------------
class _NativeUnsupported(Exception):
    """原生解析不适用（非标准 SAC/尺寸不符）⇒ 交给 obspy。"""


def _parse_native(raw: bytes, path: Path) -> tuple[np.ndarray, dict]:
    """在已读入的字节缓冲上解析标准 float32 SAC（不重复开文件）。"""
    if len(raw) < 632:
        raise ValueError(f"SAC 文件过短: {path}")
    best = None
    for endian in ("<", ">"):
        try:
            floats = np.frombuffer(raw, dtype=endian + "f4", count=70, offset=0)
            ints = np.frombuffer(raw, dtype=endian + "i4", count=40, offset=280)
        except ValueError:
            continue
        npts = int(ints[_SAC_INT_OFFSETS["npts"] // 4])
        delta = float(floats[0])
        if 0 < npts < 100_000_000 and 1e-5 < delta < 10:
            best = (endian, floats, ints, npts, delta)
            break
    if best is None:
        raise _NativeUnsupported(f"无法识别 SAC 字节序: {path}")
    endian, floats, ints, npts, delta = best
    hdr: dict = {}
    for key, off in _SAC_FLOAT_OFFSETS.items():
        v = float(floats[off // 4])
        hdr[key] = None if abs(v - _NULL_FLOAT) < 1e-3 else v
    for key, off in _SAC_INT_OFFSETS.items():
        v = int(ints[off // 4])
        hdr[key] = None if v == _NULL_INT else v
    for key, off in _SAC_STRING_OFFSETS.items():
        hdr[key] = raw[off:off + 8].decode("ascii", "replace").strip() if off + 8 <= len(raw) else ""
    data = np.frombuffer(raw, dtype=endian + "f4", count=npts, offset=632).astype(np.float64)
    return data, hdr


def _read_native(path: Path) -> tuple[np.ndarray, dict]:
    """原生读取（不做尺寸校验，供 read_sac 兜底）。"""
    return _parse_native(Path(path).read_bytes(), Path(path))


def _read_native_full(path: Path) -> tuple[np.ndarray, float, dict]:
    """一次 ``read_bytes()`` 完成：尺寸自洽校验 + 头段 + 波形（P0-1）。

    标准 float32 SAC（``632 + 4×npts`` 字节）走这里；截断文件仍显式报错，
    尺寸不符（更长/非标准）抛 :class:`_NativeUnsupported` 交给 obspy。
    """
    path = Path(path)
    raw = path.read_bytes()
    if len(raw) < 632:
        raise ValueError(f"SAC 文件过短: {path}")
    # 先只解析头段拿 npts，再决定是否走原生（不解析数据，避免越界）
    floats = np.frombuffer(raw, dtype="<f4", count=70, offset=0)
    ints = np.frombuffer(raw, dtype="<i4", count=40, offset=280)
    npts = int(ints[_SAC_INT_OFFSETS["npts"] // 4])
    delta = float(floats[0])
    if not (0 < npts < 100_000_000 and 1e-5 < delta < 10):
        floats = np.frombuffer(raw, dtype=">f4", count=70, offset=0)
        ints = np.frombuffer(raw, dtype=">i4", count=40, offset=280)
        npts = int(ints[_SAC_INT_OFFSETS["npts"] // 4])
        delta = float(floats[0])
        if not (0 < npts < 100_000_000 and 1e-5 < delta < 10):
            raise _NativeUnsupported(f"无法识别 SAC 头段: {path}")
    expect = 632 + 4 * npts
    if len(raw) < expect:
        raise ValueError(
            f"SAC 文件被截断 .{path.suffix.lstrip('.')}: {path}"
            f"（实际 {len(raw)} B < 期望 {expect} B）")
    if len(raw) != expect:
        raise _NativeUnsupported(f"SAC 尺寸非标准（{len(raw)}B ≠ {expect}B）: {path}")
    data, hdr = _parse_native(raw, path)
    return data, 1.0 / float(hdr["delta"]), hdr




def check_file_size(path: Path, npts: int) -> tuple[bool, int, int]:
    """校验 SAC 文件大小是否与头段 npts 一致。

    SAC 二进制布局固定：``632 字节头段 + npts × 4 字节 float32``。
    ⚠ 上游 prework 截断过的文件会**头段说 npts、文件却更短** ⇒ 按头段读会越界，
    轻则读到垃圾、重则静默少数据（库里 5 期就有一个 11.8 h 的截断文件）。
    返回 (ok, 文件实际字节, 期望字节)。
    """
    try:
        actual = path.stat().st_size
    except OSError:
        return False, 0, 632 + 4 * int(npts)
    expect = 632 + 4 * int(npts)
    return actual == expect, actual, expect


def read_header_fast(path: Path) -> dict:
    """只读 632 字节头段（批量扫描用，比 obspy 快一个量级）。

    头段里额外带一个 ``file_size``（从已打开的句柄 fstat 得到，**零额外 I/O**），
    供调用方核对 ``632 + 4×npts`` 与真实字节数是否一致（截断文件会静默少数据）。
    """
    path = Path(path)
    with open(path, "rb") as fh:
        raw = fh.read(632)
        size = os.fstat(fh.fileno()).st_size
    if len(raw) < 632:
        raise ValueError(f"SAC 文件过短: {path}")
    for endian in ("<", ">"):
        try:
            floats = np.frombuffer(raw, dtype=endian + "f4", count=70, offset=0)
            ints = np.frombuffer(raw, dtype=endian + "i4", count=40, offset=280)
        except ValueError:
            continue
        npts = int(ints[_SAC_INT_OFFSETS["npts"] // 4])
        delta = float(floats[0])
        if 0 < npts < 100_000_000 and 1e-5 < delta < 10:
            hdr: dict = {}
            for key, off in _SAC_FLOAT_OFFSETS.items():
                v = float(floats[off // 4])
                hdr[key] = None if abs(v - _NULL_FLOAT) < 1e-3 else v
            for key, off in _SAC_INT_OFFSETS.items():
                v = int(ints[off // 4])
                hdr[key] = None if v == _NULL_INT else v
            for key, off in _SAC_STRING_OFFSETS.items():
                hdr[key] = raw[off:off + 8].decode("ascii", "replace").strip()
            hdr["delta"] = delta
            hdr["file_size"] = size
            return hdr
    raise ValueError(f"无法识别 SAC 头段: {path}")


# ---------------------------------------------------------------------------
# obspy 读取（主路径）
# ---------------------------------------------------------------------------
def _header_from_obspy(tr) -> dict:
    hdr: dict = {}
    sac = getattr(tr.stats, "sac", None)
    if sac is None:
        return hdr
    for key in _SAC_FLOAT_KEYS:
        try:
            v = sac.__dict__.get(key)
        except Exception:                       # noqa: BLE001
            v = None
        if v is None or abs(float(v) + 12345.0) < 1e-3:
            continue
        hdr[key] = float(v)
    for key in _SAC_INT_KEYS:
        v = sac.__dict__.get(key)
        if v is not None:
            hdr[key] = int(v)
    for key in _SAC_STRING_OFFSETS:
        v = sac.__dict__.get(key)
        if v:
            hdr[key] = str(v).strip()
    hdr["delta"] = float(tr.stats.delta)
    hdr["npts"] = int(tr.stats.npts)
    return hdr


def read_sac(path: Path, *, prefer_native: bool = True) -> tuple[np.ndarray, float, dict]:
    """读取单分量 SAC → (data float64, fs, header dict)。

    P0-1：标准 float32 SAC 先走原生一次读入（快，且不在 GUI 线程里碰 obspy 的
    import/IO）；非标准格式才回退 obspy。
    """
    path = Path(path)
    if prefer_native:
        try:
            return _read_native_full(path)
        except _NativeUnsupported:
            pass
    try:
        import obspy  # noqa: WPS433

        st = obspy.read(str(path), format="SAC")
        if len(st) == 0:
            raise ValueError("obspy 读出 0 条记录")
        tr = st[0]
        data = np.asarray(tr.data, dtype=np.float64)
        hdr = _header_from_obspy(tr)
        fs = 1.0 / float(tr.stats.delta)
        return data, fs, hdr
    except Exception:                            # noqa: BLE001
        data, hdr = _read_native(path)
        fs = 1.0 / float(hdr["delta"])
        return data, fs, hdr


def _compute_geometry(hdr: dict) -> dict:
    """由坐标/震源深度重算 dist/gcarc/baz/inc（头段 baz 可能不可靠）。"""
    try:
        slat, slon = float(hdr["stla"]), float(hdr["stlo"])
        elat, elon = float(hdr["evla"]), float(hdr["evlo"])
    except (KeyError, TypeError, ValueError):
        return {}
    r_earth = 6371.0
    p1, p2 = math.radians(slat), math.radians(elat)
    dp, dl = p2 - p1, math.radians(elon - slon)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    gcarc = 2 * math.degrees(math.asin(min(1.0, math.sqrt(a))))
    dist = gcarc * math.pi / 180.0 * r_earth
    # 反方位角（station → event），自正北顺时针
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    baz = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    out = dict(dist_km=dist, gcarc_deg=gcarc, baz_deg=baz)
    depth = hdr.get("evdp")
    if depth is not None and depth >= 0:
        out["inc_deg"] = math.degrees(math.atan2(dist, float(depth)))
    return out


def guess_s_pick(hdr: dict) -> Optional[float]:
    """优先 t5，其次 t0/t6；无有效拾取返回 None。"""
    for key in ("t5", "t0", "t6"):
        v = hdr.get(key)
        if v is not None and 0.0 <= float(v) < 600.0:
            return float(v)
    return None


def _component_start(hdr: dict) -> datetime | None:
    """SAC 头段 nz* → 绝对起点；缺字段/占位值返回 None。"""
    try:
        y, d, hh, mm, ss = (int(hdr[k]) for k in
                            ("nzyear", "nzjday", "nzhour", "nzmin", "nzsec"))
    except (KeyError, TypeError, ValueError):
        return None
    if y < 1900 or not (1 <= d <= 366):
        return None
    try:
        return datetime(y, 1, 1) + timedelta(days=d - 1, hours=hh, minutes=mm, seconds=ss)
    except ValueError:
        return None


def _check_component_consistency(hdrs: dict[str, dict], record: Record, fs: float) -> None:
    """三分量必须是同一事件、同一时间起点（v0.18 修）。

    2023+ cut 目录实测有记录 `.e` 比 `.n/.z` 晚 26 s、事件坐标也不同（同名文件覆盖坑）；
    旧实现按数组头部截断，会静默把两个事件拼成一条。这里显式报错，不给半个波形。
    """
    ref = hdrs.get("e") or {}
    ref_t = _component_start(ref)
    ref_b = ref.get("b")
    ref_ev = (ref.get("evla"), ref.get("evlo"), ref.get("evdp"))
    ref_st = (ref.get("stla"), ref.get("stlo"))
    bad = []
    for comp in ("n", "z"):
        h = hdrs.get(comp) or {}
        t = _component_start(h)
        if ref_t is not None and t is not None:
            dt = abs((t - ref_t).total_seconds())
            if dt > max(1.0, 2.0 / max(fs, 1e-9)):
                bad.append(f"{comp} 起点晚/早 {dt:.3f} s")
        try:
            if (ref_b is not None and h.get("b") is not None
                    and abs(float(h["b"]) - float(ref_b)) > max(0.02, 2.0 / max(fs, 1e-9))):
                bad.append(f"{comp} b={h['b']} ≠ e b={ref_b}")
        except (TypeError, ValueError):
            pass
        for label, a, b, tol in (
            ("EVLA", ref_ev[0], h.get("evla"), 1e-3),
            ("EVLO", ref_ev[1], h.get("evlo"), 1e-3),
            ("EVDP", ref_ev[2], h.get("evdp"), 0.1),
            ("STLA", ref_st[0], h.get("stla"), 1e-3),
            ("STLO", ref_st[1], h.get("stlo"), 1e-3),
        ):
            try:
                if a is None or b is None or abs(float(a)) >= 999 or abs(float(b)) >= 999:
                    continue
                if abs(float(a) - float(b)) > tol:
                    bad.append(f"{comp} {label}={float(b):.6g} ≠ e {float(a):.6g}")
            except (TypeError, ValueError):
                continue
    if bad:
        raise ValueError(
            f"三分量不是同一事件/同一时间起点：{record.station} {record.event}；"
            + "；".join(bad[:4]) + "（疑似 cut 同名覆盖，先隔离/重切，不能直接测）")


def load_record(record: Record) -> Waveform:
    """加载一条记录的三分量；缺分量/采样率不一致时报错。

    ⚠ 同时核对「文件大小 == 632 + 4×npts」：上游截断过的 SAC **头段说 npts、
    文件却更短** ⇒ 按头段读会越界，轻则读到垃圾、重则静默少数据
    （库里 5 期就有一个 11.8 h 的截断文件）。截断 ⇒ 直接报错，不给半个波形。
    """
    arrays: dict[str, np.ndarray] = {}
    hdrs: dict[str, dict] = {}
    fs_list = []
    size_detail: dict[str, str] = {}
    for comp in COMPONENTS:
        path = record.paths.get(comp)
        if not path or not Path(path).exists():
            raise FileNotFoundError(f"缺少分量 .{comp}: {record.paths}")
        # P0-1：标准 float32 SAC 一次 read_bytes() 完成尺寸校验+头段+波形；
        # 非标准/更长文件回退「头段校验 + obspy」，行为与旧实现一致。
        try:
            data, fs, hdr = _read_native_full(Path(path))
        except _NativeUnsupported:
            # 先核字节数（头段 npts 与文件长度必须自洽），再读数据 ——
            # 截断文件读起来会越界/报 obspy 的错，症状离根因很远。
            # ⚠ 头段快速解析失败时不阻塞加载（交给 obspy 读），只跳过尺寸核对。
            try:
                hdr_head = read_header_fast(Path(path))
            except Exception:  # noqa: BLE001
                hdr_head = {}
            if hdr_head:
                ok, actual, expect = check_file_size(Path(path), int(hdr_head.get("npts") or 0))
                if not ok:
                    size_detail[comp] = f"{actual}B≠{expect}B"
                    if actual < expect:
                        raise ValueError(
                            f"SAC 文件被截断 .{comp}: {path}（实际 {actual} B < 期望 {expect} B）")
            data, fs, hdr = read_sac(Path(path), prefer_native=False)
        arrays[comp] = data
        hdrs[comp] = hdr
        fs_list.append(fs)
    if max(fs_list) / min(fs_list) > 1.001:
        raise ValueError(f"三分量采样率不一致: {fs_list}")
    fs = float(np.median(fs_list))
    _check_component_consistency(hdrs, record, fs)
    npts = min(len(v) for v in arrays.values())
    meta = dict(hdrs["e"])
    meta.update(_compute_geometry(hdrs["e"]))
    if size_detail:
        meta["size_detail"] = "; ".join(f"{k}:{v}" for k, v in size_detail.items())
    s_pick = guess_s_pick(hdrs["e"])
    if record.s_pick is None and s_pick is not None:
        record.s_pick = s_pick
    wf = Waveform(
        fs=fs,
        e=arrays["e"][:npts], n=arrays["n"][:npts], z=arrays["z"][:npts],
        t0=float(hdrs["e"].get("b") or 0.0),
        sac_meta=meta,
    )
    return wf


# ---------------------------------------------------------------------------
# 写 SAC（演示数据 / 测试；真实数据只读，不写）
# ---------------------------------------------------------------------------
def write_sac(path: Path, data: np.ndarray, fs: float, header: Optional[dict] = None) -> None:
    """用 obspy 写 SAC（float32）。header 里只允许合法 SAC 字段。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from obspy import Trace

    # 计算出来的几何量不是 SAC 头段字段，写盘前剔除，避免 obspy 警告/污染
    sac_hdr = {
        k: v for k, v in (header or {}).items()
        if v is not None and not k.endswith(("_km", "_deg")) and k not in {"s_pick", "source", "paths"}
    }
    sac_hdr.setdefault("b", 0.0)
    sac_hdr["delta"] = 1.0 / fs
    sac_hdr["npts"] = int(len(data))
    sac_hdr.setdefault("e", float(len(data) - 1) / fs)
    tr = Trace(data=np.asarray(data, dtype=np.float32))
    tr.stats.delta = 1.0 / fs
    tr.stats.sac = sac_hdr
    tr.write(str(path), format="SAC")


def record_from_dir(path: Path, *, station: str = "", event: str = "",
                    lineage: str = "", period: str = "", source: str = "") -> Record:
    path = Path(path)
    comps = {}
    for comp in COMPONENTS:
        cand = path / f"{path.name}.{comp}" if path.is_dir() else None
        if cand is not None and cand.exists():
            comps[comp] = cand
            continue
        hits = list(path.glob(f"*.{comp}"))
        if hits:
            comps[comp] = hits[0]
    if len(comps) != 3:
        raise FileNotFoundError(f"{path} 下找不到完整三分量: {list(comps)}")
    stem = path.name
    if stem.endswith(tuple(f".{c}" for c in COMPONENTS)):
        stem = stem[:-2]
    parts = stem.split(".")
    sta = station or (parts[-1] if parts else "UNK")
    ev = event or (".".join(parts[:4]) if len(parts) >= 4 else stem)
    return Record(
        id=f"{lineage or ''}|{period or ''}|{sta}|{stem}",
        station=sta, basename=stem, paths=comps, event=ev,
        lineage=lineage, period=period, source=source or str(path),
    )
