"""读取 MFAST 原生诊断文件，供自绘「六联图」使用（不显示 MFAST 的 EPS）。

MFAST ``ass_plot6`` 的六张图对应这些数值文件（同一 base）：

- ``_fs``      : ``.sf/.ss``（原始 fast/slow）、``.sf/.ssc``（校正后）、``.pm/.pmc``
- ``_error``   : ``.error``（三列 lag / phi / λ²）
- ``_wind``    : ``.clustxy``（逐窗 φ/δt）、``.soln``（最佳解）
- ``_clusters``: ``.clustxy`` + ``.clusters``（聚类中心）+ ``.soln``
- ``_raw``     : 原始 E/N/Z（来自 SAC，由调用方传入 Waveform）
- ``_rt``      : ``.sro/.sto/.src/.stc``（径向/横向/校正 P/T）
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

import numpy as np

from .sacio import read_sac

LOG = logging.getLogger("swsstudio.core.mfast_panels")


def _strip_month(stem: str) -> str:
    return re.sub(r"\.\d+月$", "", stem)


def base_for_record(record, prod: dict | None, mfast_root) -> Path | None:
    """找某条记录的 MFAST base（不含 ``.res`` / ``_fs.eps`` 后缀）。"""
    prod = prod or {}
    rf = prod.get("file")
    if rf:
        p = Path(str(rf))
        if p.suffix == ".res":
            return p.with_name(_strip_month(p.stem))
    if record is None or not mfast_root:
        return None
    station = getattr(record, "station", "") or ""
    event = getattr(record, "event", "") or ""
    lineage = getattr(record, "lineage", "") or ""
    if not station or not event:
        return None
    root = Path(mfast_root).expanduser()
    for lin in ([lineage] if lineage else []) + ["nlloc", "real", "velest_std", "real_std"]:
        d = root / lin / station
        if not d.is_dir():
            continue
        cands = sorted(d.glob(f"{event}.*.res"))
        if not cands:
            continue
        band = prod.get("band") or []
        if len(band) == 2:
            try:
                tag = f".{float(band[0]):g}-{float(band[1]):g}."
            except (TypeError, ValueError):
                tag = ""
            if tag:
                hit = [p for p in cands if tag in p.name]
                if hit:
                    cands = hit
        return cands[-1].with_name(_strip_month(cands[-1].stem))
    return None


def _loadtxt(path: Path, min_cols: int = 2) -> np.ndarray | None:
    try:
        a = np.loadtxt(path, ndmin=2)
    except (OSError, ValueError):
        return None
    if a.size == 0 or a.shape[1] < min_cols:
        return None
    return a


def _read_gmt(path: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                try:
                    out[parts[0]] = float(parts[1])
                except ValueError:
                    continue
    except OSError:
        pass
    return out


@lru_cache(maxsize=8)
def _load_static(base_str: str) -> dict:
    base = Path(base_str)
    data: dict = {"gmt": _read_gmt(Path(str(base) + ".gmt"))}
    pairs = {
        "sf": ".sf", "ss": ".ss", "ssc": ".ssc", "sfc": ".sfc",
        "pm": ".pm", "pmc": ".pmc",
        "sro": ".sro", "sto": ".sto", "src": ".src", "stc": ".stc",
        "error": ".error", "clusters": ".clusters", "soln": ".soln",
        "clustxy": ".clustxy",
    }
    for key, ext in pairs.items():
        data[key] = _loadtxt(Path(str(base) + ext), 2)
    # MFAST 的 raw 图用的是 mfast_filt 后的 .e/.n/.z（不是 cut 原始 SAC），
    # 否则 100 Hz 原始波形会被长周期漂移压得看不出 P/S。
    raw = {}
    for comp in ("e", "n", "z"):
        try:
            v, fs, _h = read_sac(Path(str(base) + "." + comp))
        except Exception:  # noqa: BLE001
            raw = {}
            break
        raw[comp] = np.asarray(v, dtype=float)
        raw["fs"] = float(fs)
    if raw:
        raw["t"] = np.arange(len(raw["e"])) / raw["fs"]
        raw["s_pick"] = None
        data["raw_mfast"] = raw
    return data


def load_panels(record, prod: dict | None, mfast_root, wf=None) -> dict | None:
    """读齐六联图需要的数组；缺文件时对应项为 None（绘图端会写“无数据”）。

    文件内容按 base 缓存（同一记录反复检查不重复读 1 s 的文本）。
    """
    base = base_for_record(record, prod, mfast_root)
    if base is None:
        return None
    data = dict(_load_static(str(base)))
    data["base"] = base
    data["meta"] = {
        "station": getattr(record, "station", "") or "",
        "event": getattr(record, "event", "") or "",
        "phi": (prod or {}).get("phi"),
        "dt": (prod or {}).get("dt"),
        "grade": (prod or {}).get("grade"),
        "band": (prod or {}).get("band"),
    }
    if data.get("raw_mfast"):
        data["raw"] = data["raw_mfast"]
    elif wf is not None:
        data["raw"] = {"t": np.asarray(wf.t), "e": np.asarray(wf.e),
                       "n": np.asarray(wf.n), "z": np.asarray(wf.z),
                       "s_pick": getattr(wf, "s_pick", None)}
    return data
