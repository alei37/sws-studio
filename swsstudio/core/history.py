"""历史 MFAST 结果回放：直接读盘上 ``*.res``，不重跑 MFAST。

用途（审核场景）：生产跑过 MFAST 的记录，盘上已经存了 MFAST **自己**选的窗
（``wbeg``/``wend``）、滤波带、φ、δt、评级。把这些读出来就能：

* 在波形上画出 MFAST 实际用的窗（橙色虚线带）；
* 用它的 φ/δt 做快慢波分解、质点运动校正（纯线性代数，不需要跑程序）；
* 在「测量」页签里逐带列出（带 / 窗 / φ / δt / SNR / 评级）。

⇒ 审核一条记录是**瞬时**的，不用等 3–10 s 的 MFAST 重算。
重算仍然有价值（换参数、验证可重复性），走 ``Ctrl+M``。

⚠ **口径必须与生产一致**（2026-11-13 修）：
生产测量表 ``mfast_ab_measurements.tsv`` 用的是 **snrmax=3** 口径，其上游是

* ``<root>/<血缘>/<STA>/selroseAB.<STA>.summ``（**重选后**的结果，每条记录一行 = 生产那一行）
* ``<root>/<血缘>/<STA>/*.res``（各候选滤波带的原始结果）

而 ``/mnt/wdblue3t/mfast_in/`` 里的 ``*.res`` 是 **snrmax=3 旧口径**（备份
``mfast_ab_measurements.tsv.bak_snrmax3``）⇒ 若回放旧目录，审核人看到的 φ/δt 会与
生产表对不上（实测 BAS 2023.334.16.24：表里 −7°/45 ms，旧 .res 是 19°/55 ms）。
⇒ 本模块按「重选 summ 优先 → 同口径 .res」的顺序回放，且在结果里标注口径来源。
"""
from __future__ import annotations

import functools
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

from .models import Measurement, Waveform, iso_now
from .preprocess import butter_bandpass, window_indices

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


@functools.lru_cache(maxsize=256)
def _listing(directory: str, mtime_ns: int) -> tuple[str, ...]:
    """按目录 mtime 缓存的 ``*.res`` 列表（同一台站只扫一次盘）。"""
    return tuple(sorted(str(p) for p in Path(directory).glob("*.res")))


def _res_files(d: Path) -> list[Path]:
    try:
        mtime = d.stat().st_mtime_ns
    except OSError:
        return []
    return [Path(p) for p in _listing(str(d), mtime)]


@functools.lru_cache(maxsize=1024)
def _parsed_cached(path: str, event: str, mtime_ns: int, size: int) -> tuple[dict, ...]:
    return tuple(_parse_res_file(Path(path), event, Path(path).parent.parent.name))


def find_rows(mfast_root: str | Path, lineage: str | None, station: str,
              event: str) -> list[dict]:
    """找该记录的 MFAST ``.res`` 并解析（只读盘上结果，不重跑）。

    ``event`` 是记录基名（``2023.334.16.24.BAS``），``.res`` 名是
    ``2023.334.16.24.BAS.<band>.fb1.<月>.res``。生产表那一行由
    ``core.production.ProductionMap`` 按 φ/δt/Dφ/Dδt 精确反查。
    """
    rows: list[dict] = []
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
        files = [p for p in _res_files(d) if p.name.startswith(event)]
        if not files:
            continue
        rows = []
        for path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            rows.extend(dict(r) for r in _parsed_cached(
                str(path), event, st.st_mtime_ns, st.st_size))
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
        if parts[0].startswith("1event"):   # .res 的表头行
            continue
        if base and not parts[0].startswith(base):
            continue
        try:
            rows.append(dict(
                record=parts[0], lineage=lineage, res_file=str(path),
                source="res",
                wbeg=float(parts[15]), wend=float(parts[16]),
                snr=float(parts[19]), tlag=float(parts[20]),
                # Dtlag = δt 的形式误差（生产表的 dt_err_s 就是这一列）
                ddt=float(parts[21]) if parts[21] not in ("", "nan") else None,
                dphi=float(parts[23]) if parts[23] not in ("", "nan") else None,
                # ⚠ φ 保留 MFAST **原生有符号 ±90°** 值（不折到 [0,180)）：
                #   生产表 mfast_ab_measurements.tsv 的 phi_deg 就是这个口径（如 −7.0），
                #   审核时面板数字必须与生产表逐位一致 ⇒ 这里不做 %180。
                phi=float(parts[22]),
                grade=parts[30].strip(),
                band_lo=float(parts[31]), band_hi=float(parts[32]),
                lambdamax=(float(parts[36]) if parts[36] not in ("", "nan") else None),
                ttime=float(parts[39]) if parts[39] not in ("", "nan") else None,
            ))
        except (ValueError, IndexError):
            continue
    return rows


def _align(ew: np.ndarray, nw: np.ndarray, phi: float, dt: float, fs: float):
    """按 φ/δt 做快慢波分解 + 校正回 E/N（与 EV/MFAST 引擎同一实现）。"""
    from .engines.ev_fast import _align as _impl

    return _impl(ew, nw, phi, dt, fs)


def load_mfast_curves(res_file: str | None) -> dict | None:
    """读 MFAST 自己画快慢波用的 ``.sf`` / ``.ss`` / ``.ssc``。

    为什么不用我们重算的：MFAST 的 ``.sf/.ss/.ssc`` 是它内部滤波 + 变采样（800 Hz）
    + 整数/插值平移后的**原始输出**，与 ``plot_fs`` 逐像素一致；我们自己拿 raw SAC
    重新带通再旋转，滤波器和 MFAST 不同 ⇒ 波形差异很大（实测与 ``.sf`` 相关只有 0.47），
    而且只在测量窗内平移 ⇒ 末端还会被 interp 夹平。
    MFAST 的窗口也比测量窗宽（实测 7.995–10.114 s vs 窗 7.995–9.479 s）。
    """
    if not res_file:
        return None
    try:
        from .mfast_panels import _strip_month
        base = Path(str(res_file))
        if base.suffix == ".res":
            base = base.with_name(_strip_month(base.stem))
        out: dict = {}
        for key, ext in (("fast", ".sf"), ("slow", ".ss"), ("corrected", ".ssc")):
            f = Path(str(base) + ext)
            if not f.is_file():
                return None
            a = np.loadtxt(f, ndmin=2)
            if a.ndim != 2 or a.shape[1] < 2 or a.shape[0] < 8:
                return None
            out[key] = np.asarray(a[:, 1], dtype=float)
            out["t"] = np.asarray(a[:, 0], dtype=float)
        if "t" not in out:
            return None
        return out
    except (OSError, ValueError):
        return None


def _prod_src_ok(prod: dict | None) -> bool:
    """``prod`` 是不是**生产表**那一行。

    ``catalog.best_row`` 在记录没有生产表行时会回退到全评级表（C/D/N，甚至被
    30 km 过滤掉的 A/B）⇒ 不校验 source 就会把 C/N 级候选标成「生产表口径」。
    """
    if not prod:
        return False
    src = str(prod.get("source") or "")
    # 生产表行 source="prod_ab"；全评级表回退行 source="all_grades"。
    # 不带 source 的调用（测试/旧接口）保持宽容，按生产处理。
    return src == "" or src == "prod_ab"


def _is_prod_row(r: dict, prod: dict | None) -> bool:
    """这一条 .res 行是不是生产表里的那一行。

    ⚠ 只比 φ/δt 会把同 φ/δt 的不同滤波带全标成生产（实测 561 行）；
    必须把 Dφ/Dδt/λmax 一起比（表是四舍五入后的值）。
    """
    if not _prod_src_ok(prod):
        return False
    try:
        if (abs(float(r.get("phi")) - float(prod.get("phi_deg"))) >= 0.01
                or abs(abs(float(r.get("tlag"))) - float(prod.get("dt_s"))) >= 1e-4):
            return False
    except (TypeError, ValueError, KeyError):
        return False
    for key, pkey, tol in (("dphi", "phi_err_deg", 0.01),
                           ("ddt", "dt_err_s", 1e-4),
                           ("lambdamax", "lambdamax", 1e-6)):
        try:
            want = prod.get(pkey)
            got = r.get(key)
            if want in (None, "") or got is None:
                continue
            if abs(float(got) - float(want)) > max(tol, abs(float(want)) * 1e-6):
                return False
        except (TypeError, ValueError):
            continue
    return True


def build_measurements(wf: Waveform, rows: Iterable[dict],
                       max_rows: int = 6, prod_row: dict | None = None,
                       s_pick: float | None = None,
                       rec_lineage: str = "") -> list[Measurement]:
    """把 ``.res`` 行转成可显示的 :class:`Measurement`（含 artifacts 与自选窗）。

    ``rec_lineage``：记录自己的血缘。``find_rows`` 在本血缘缺结果时会回退到别的
    血缘（实测 124 条），不标出来会让人以为看到的是本血缘的测量。
    ``prod_row``：生产表里的那一行（``best_row(rec)`` 的 dict）。给了就把它标成
    ``quality["is_production"]=True`` 并排在最前 —— 面板/快慢波/自选窗必须与生产表
    显示的是同一条测量，不能靠「评级字母 + SNR」二次挑行。
    """
    out: list[Measurement] = []
    clean = [r for r in rows if r.get("grade")]
    # 生产表行永远第一；其余按评级、SNR 排
    order = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}
    clean.sort(key=lambda r: (0 if _is_prod_row(r, prod_row) else 1,
                              order.get(str(r.get("grade", ""))[:1].upper(), 9),
                              -float(r.get("snr") or 0.0)))
    for r in clean[:max_rows]:
        wbeg, wend = float(r["wbeg"]), float(r["wend"])
        phi, tlag = float(r["phi"]), float(r["tlag"])
        if tlag < 0:                       # MFAST 约定 tlag>0；退化解按 90° 模糊翻转
            phi, tlag = (phi + 90.0) % 180.0, -tlag
        dt = tlag
        is_prod = _is_prod_row(r, prod_row)
        i0, i1 = window_indices(wf, wbeg, wend)
        # 绝对时间轴（与 MFAST plot_fs 的 Seconds 一致）：t = wf.t0 + i0/fs + …
        # 原来从 0 开始，导致 S 拾取（如 8.33 s）永远落在图外、S 线不显示。
        t = wf.t0 + (i0 + np.arange(i1 - i0)) / wf.fs
        ew = wf.e[i0:i1] - np.mean(wf.e[i0:i1])
        nw = wf.n[i0:i1] - np.mean(wf.n[i0:i1])
        # 历史 .res 的 wbeg/wend 是 MFAST 在**滤波后**数据上选的窗；直接拿原始波形
        # 旋转出来会带高频毛刺（看起来"太尖锐"）。按该行 band_lo–band_hi 先带通，
        # 与 MFAST 自己画快慢波时的输入一致；失败就退回原始（不让展示挡住）。
        try:
            lo = float(r.get("band_lo") or 0.0)
            hi = float(r.get("band_hi") or 0.0)
            if 0 < lo < hi < 0.5 * wf.fs:
                from scipy.signal import detrend as _detrend
                ew = _detrend(butter_bandpass(ew, wf.fs, lo, hi), type="linear")
                nw = _detrend(butter_bandpass(nw, wf.fs, lo, hi), type="linear")
        except (TypeError, ValueError):
            pass
        art: dict = dict(t=t, e_raw=wf.e[i0:i1].copy(), n_raw=wf.n[i0:i1].copy(),
                         z_raw=wf.z[i0:i1].copy(), s_pick=s_pick)
        try:
            fast, slow, slow_adv, e_rec, n_rec = _align(ew, nw, phi, dt, wf.fs)
            art.update(dict(e=ew, n=nw, fast=fast, slow=slow,
                            slow_aligned=slow_adv,
                            align_tail=int(round(abs(float(dt)) * wf.fs)),
                            e_rec=e_rec, n_rec=n_rec))
        except Exception:  # noqa: BLE001 — 分解失败不该挡住「看历史结果」
            pass
        if str(r.get("source") or "") != "manual":
            curves = load_mfast_curves(r.get("res_file"))
            if curves:
                # 显示 MFAST 自己的数组（与「MFAST 六联」第一行同源），不显示我们的重算
                art["fs_curves"] = dict(curves, source="mfast")
        art["mfast_windows"] = [dict(
            wbeg=wbeg, wend=wend, band_lo=r.get("band_lo"), band_hi=r.get("band_hi"),
            phi=phi, dt_s=dt, grade=str(r.get("grade", "")).strip(),
            snr=r.get("snr"), dfast_deg=r.get("dphi"),
            source=str(r.get("source") or "res"),
        )]
        src_lin = str(r.get("lineage") or "")
        foreign = bool(rec_lineage and src_lin and src_lin != rec_lineage)
        if foreign:
            note_lin = f"来源血缘 {src_lin}（本记录是 {rec_lineage}）"
        if is_prod:
            variant = "历史 MFAST（生产表口径）"
            note = "历史 MFAST 生产表那一行（读盘上 .res，未重跑）"
            if foreign:
                note += "；" + note_lin
        elif _prod_src_ok(prod_row):
            variant = "历史 MFAST（.res 候选）"
            note = f"历史 MFAST 候选（读自 {Path(str(r.get('res_file'))).name}，未重跑）"
            if foreign:
                note += "；" + note_lin
        else:
            # 记录本来就不在生产表 ⇒ 这些只是全评级表里的候选，别当锚点用
            variant = "历史 MFAST（全评级表候选）"
            note = ("该记录不在生产表；这是全评级表最优行"
                    f"（{r.get('grade')} 级，读自 {Path(str(r.get('res_file'))).name}，未重跑）")
            if foreign:
                note += "；" + note_lin
        out.append(Measurement(
            engine="mfast", variant=variant, mode="history", status="ok",
            phi_deg=phi, dt_s=dt, window=(wbeg, wend),
            band=(float(r.get("band_lo") or 0.0), float(r.get("band_hi") or 0.0)),
            grade=str(r.get("grade", "")).strip(),
            # ⚠ dfast_deg 必须带上：main_window 的「挑哪条显示」用 |Dfast| 最小做决胜，
            #   历史行缺这个键 ⇒ 该规则恒失效（只剩 created_at 同秒的并列）。
            quality={"snr": r.get("snr"), "dfast_deg": r.get("dphi"),
                     "ddt": r.get("ddt"), "lambdamax": r.get("lambdamax"),
                     "res_file": r.get("res_file"), "record": r.get("record"),
                     "lineage": r.get("lineage"), "is_production": bool(is_prod)},
            note=note, runtime_s=0.0, created_at=iso_now(), artifacts=art,
        ))
    return out


def summarize(rows: Iterable[dict], prod_row: dict | None = None) -> str:
    """一行摘要：带数 + 生产行（没有生产行时最好评级）的 φ/δt。"""
    rows = list(rows)
    if not rows:
        return ""
    order = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}
    prod_hits = [r for r in rows if _is_prod_row(r, prod_row)]
    if prod_hits:
        best = prod_hits[0]
    else:
        best = sorted(rows, key=lambda r: (order.get(str(r.get("grade", ""))[:1].upper(), 9),
                                           -float(r.get("snr") or 0.0)))[0]
    tag = "生产表口径" if (prod_hits and _prod_src_ok(prod_row)) else "全评级表候选"
    return (f"历史 MFAST〔{tag}〕：{len(rows)} 个滤波带 · 最好 {best.get('grade')} "
            f"φ={float(best.get('phi') or 0):.1f}° δt={abs(float(best.get('tlag') or 0)) * 1000:.0f} ms "
            f"（{best.get('band_lo')}–{best.get('band_hi')} Hz，窗 {float(best.get('wbeg') or 0):.2f}–"
            f"{float(best.get('wend') or 0):.2f} s）")
