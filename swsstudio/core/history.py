"""历史 MFAST 结果回放：直接读盘上 ``*.res``，不重跑 MFAST。

用途（审核场景）：生产跑过 MFAST 的记录，``/mnt/wdblue3t/mfast_in/<血缘>/<STA>/*.res`` 里
已经存了 MFAST **自己**选的窗（``wbeg``/``wend``）、滤波带、φ、δt、评级。把这些读出来就能：

* 在波形上画出 MFAST 实际用的窗（橙色虚线带）；
* 用它的 φ/δt 做快慢波分解、质点运动校正（纯线性代数，不需要跑程序）；
* 在「测量」页签里逐带列出（带 / 窗 / φ / δt / SNR / 评级）。

⇒ 审核一条记录是**瞬时**的，不用等 3–10 s 的 MFAST 重算。
重算仍然有价值（换参数、验证可重复性），走 ``Ctrl+M``。
"""
from __future__ import annotations

import glob
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

from .models import Measurement, Waveform, iso_now
from .preprocess import window_indices

#: 生产目录里的血缘名（``real_std_m95`` → ``real``）
LINEAGE_DIRS = ("real", "nlloc", "velest")


def lineage_dir_name(lineage: str | None) -> str:
    """``real_std_m95`` / ``real`` / ``REAL`` → ``real``；认不出就原样返回。"""
    if not lineage:
        return "real"
    name = lineage.strip().lower()
    for cand in LINEAGE_DIRS:
        if name.startswith(cand):
            return cand
    return name


def station_dir(mfast_root: str | Path, lineage: str | None, station: str) -> Path:
    return Path(mfast_root).expanduser() / lineage_dir_name(lineage) / station


def find_rows(mfast_root: str | Path, lineage: str | None, station: str,
              event: str) -> list[dict]:
    """找 ``<event>.<STA>*.res`` 并解析（跨血缘：先找本血缘，找不到再扫其它血缘）。

    ``event`` 是记录基名（``2023.334.16.24.BAS``），``.res`` 名是
    ``2023.334.16.24.BAS.<band>.fb1.<月>.res``。
    """
    roots: list[Path] = []
    primary = station_dir(mfast_root, lineage, station)
    roots.append(primary)
    for cand in LINEAGE_DIRS:
        d = Path(mfast_root).expanduser() / cand / station
        if d not in roots:
            roots.append(d)
    for d in roots:
        if not d.is_dir():
            continue
        files = sorted(glob.glob(str(d / f"{event}*.res")))
        if not files:
            continue
        rows: list[dict] = []
        for path in files:
            rows.extend(_parse_res_file(Path(path), event, d.parent.name))
        if rows:
            return rows
    return []


def _parse_res_file(path: Path, base: str, lineage: str) -> list[dict]:
    rows: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for line in text.splitlines():
        parts = [x.strip() for x in line.rstrip().split(",")]
        if len(parts) < 40 or not parts[0]:
            continue
        if base and not parts[0].startswith(base):
            continue
        try:
            rows.append(dict(
                record=parts[0], lineage=lineage, res_file=str(path),
                wbeg=float(parts[15]), wend=float(parts[16]),
                snr=float(parts[19]), tlag=float(parts[20]),
                dphi=float(parts[23]) if parts[23] not in ("", "nan") else None,
                phi=float(parts[22]) % 180.0,
                grade=parts[30].strip(),
                band_lo=float(parts[31]), band_hi=float(parts[32]),
                ttime=float(parts[39]) if parts[39] not in ("", "nan") else None,
            ))
        except (ValueError, IndexError):
            continue
    return rows


def _align(ew: np.ndarray, nw: np.ndarray, phi: float, dt: float, fs: float):
    """按 φ/δt 做快慢波分解 + 校正回 E/N（与 EV/MFAST 引擎同一实现）。"""
    from .engines.ev_fast import _align as _impl

    return _impl(ew, nw, phi, dt, fs)


def build_measurements(wf: Waveform, rows: Iterable[dict],
                       max_rows: int = 6) -> list[Measurement]:
    """把 ``.res`` 行转成可显示的 :class:`Measurement`（含 artifacts 与自选窗）。"""
    out: list[Measurement] = []
    clean = [r for r in rows if r.get("grade")]
    # 优先显示好评级、其次 SNR 高的
    order = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}
    clean.sort(key=lambda r: (order.get(str(r.get("grade", ""))[:1].upper(), 9),
                              -float(r.get("snr") or 0.0)))
    for r in clean[:max_rows]:
        wbeg, wend = float(r["wbeg"]), float(r["wend"])
        phi, dt = float(r["phi"]), abs(float(r["tlag"]))
        i0, i1 = window_indices(wf, wbeg, wend)
        t = wf.t0 + np.arange(i1 - i0) / wf.fs
        ew = wf.e[i0:i1] - np.mean(wf.e[i0:i1])
        nw = wf.n[i0:i1] - np.mean(wf.n[i0:i1])
        art: dict = dict(t=t, e_raw=wf.e[i0:i1].copy(), n_raw=wf.n[i0:i1].copy(),
                         z_raw=wf.z[i0:i1].copy())
        try:
            fast, slow, slow_adv, e_rec, n_rec = _align(ew, nw, phi, dt, wf.fs)
            art.update(dict(e=ew, n=nw, fast=fast, slow=slow,
                            slow_aligned=slow_adv, e_rec=e_rec, n_rec=n_rec))
        except Exception:  # noqa: BLE001 — 分解失败不该挡住「看历史结果」
            pass
        art["mfast_windows"] = [dict(
            wbeg=wbeg, wend=wend, band_lo=r.get("band_lo"), band_hi=r.get("band_hi"),
            phi=phi, dt_s=dt, grade=str(r.get("grade", "")).strip(),
            snr=r.get("snr"), source="res",
        )]
        out.append(Measurement(
            engine="mfast", variant="历史 .res", mode="history", status="ok",
            phi_deg=phi, dt_s=dt, window=(wbeg, wend),
            band=(float(r.get("band_lo") or 0.0), float(r.get("band_hi") or 0.0)),
            grade=str(r.get("grade", "")).strip(),
            quality={"snr": r.get("snr"), "res_file": r.get("res_file"),
                     "lineage": r.get("lineage")},
            note=f"历史 MFAST 结果（读自 {Path(str(r.get('res_file'))).name}，未重跑）",
            runtime_s=0.0, created_at=iso_now(), artifacts=art,
        ))
    return out


def summarize(rows: Iterable[dict]) -> str:
    """一行摘要：带数 + 最好评级的 φ/δt。"""
    rows = list(rows)
    if not rows:
        return ""
    order = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}
    best = sorted(rows, key=lambda r: (order.get(str(r.get("grade", ""))[:1].upper(), 9),
                                       -float(r.get("snr") or 0.0)))[0]
    return (f"历史 MFAST：{len(rows)} 个滤波带 · 最好 {best.get('grade')} "
            f"φ={float(best.get('phi') or 0):.1f}° δt={abs(float(best.get('tlag') or 0)) * 1000:.0f} ms "
            f"（{best.get('band_lo')}–{best.get('band_hi')} Hz，窗 {float(best.get('wbeg') or 0):.2f}–"
            f"{float(best.get('wend') or 0):.2f} s）")
