"""窗口稳定性 + 目标函数分析（检查 MFAST 模式用）。纯计算，无 Qt。

背景
----
MFAST 2.2 在每条记录上会扫 **5 个窗起点 × 15 个窗终点 = 75 个候选窗**
（起点 = S−0.3/−0.5/−0.7/−0.9/−1.1 s，终点自适应步长 ≈0.05 s），
再按 cluster 挑「最小方差簇」的那一窗当生产测量。
每个候选窗的 (起点, 终点, φ, Dφ, δt, Dδt) 都写在生产目录的 ``.clustxy`` 里
⇒ 这是现成的「**逐窗真值表**」，不用重算（零成本回答「换个窗差多少」）。

``.clustxy`` 的 7 列（已用生产 ``.res`` 逐条对照验证）::

    1 窗口序号 | 2 窗起点 s | 3 窗终点 s | 4 φ(°) | 5 Dφ(°) | 6 δt(s) | 7 Dδt(s)

文件位置（现行 snr3，mfast_in，13863 个）::

    /mnt/wdblue3t/mfast_in_snrmax2/<real|nlloc|velest>/<STA>/<event>.<STA>.<lo>-<hi>.fb<N>.clustxy

本模块提供两件东西：

1. **读现成网格**：:func:`read_clustxy` / :func:`find_clustxy` +
   :func:`summarize_windows`（圆统计的 φ/δt 稳定性 + 生产解偏离）；
2. **网格缺失时的兜底**：:func:`ev_solution`（用 EV 内核在给定窗上重算）+
   :func:`sweep_windows`（扰动扫窗）+ :func:`surface_sharpness`（λ² 面锐度）。

约定
----
* φ 一律是**轴向量（模 180）**：统计必须用圆统计（不能算术平均）——
  170° 与 −10° 是同一个轴，算术平均会给出 80° 这种毫无意义的值。
* δt 一律非负（慢波滞后快波）。
* 本模块**不 import 任何 Qt**，可在无 GUI 环境跑（也方便做批量体检脚本）。
"""
from __future__ import annotations

import math
import re
import statistics
from pathlib import Path

import numpy as np

from .engines.ev_fast import _align, _measure_core
from .preprocess import preprocess_components, rectilinearity, window_indices

#: ``.clustxy`` 的列名与顺序（键名 ⇒ 含义）
CLUSTXY_COLS = ("i", "wbeg", "wend", "phi", "dphi", "dt", "ddt")

#: 文件名里的频带段：``<event>.<STA>.<lo>-<hi>.fb<N>.clustxy``
_BAND_RE = re.compile(r"\.(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\.fb\d+\.clustxy$", re.IGNORECASE)

#: 频带匹配的相对容差（±10 %）
_BAND_TOL = 0.10

#: 扫窗时允许的最短窗长（秒）—— 再短 EV 分不出 tlag
_MIN_WINDOW_S = 0.3


# ------------------------------------------------------------------ 读网格
def read_clustxy(path: str) -> list[dict]:
    """读 ``.clustxy`` → ``[{'i','wbeg','wend','phi','dphi','dt','ddt'}, ...]``。

    * 列数不足 7 的行、解析失败的行**跳过**（MFAST 的文件里偶有注释行/空行）；
    * 文件不存在或读失败返回 ``[]``，**不抛异常**（体检脚本要能扫全库）。

    注：MFAST 用 Fortran 格式写指数（``0.79950E+01``），``float()`` 能直接吃。
    """
    rows: list[dict] = []
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                p = line.split()
                if len(p) < 7:
                    continue
                try:
                    vals = [float(x) for x in p[:7]]
                except ValueError:
                    continue
                try:
                    idx = int(round(vals[0]))
                except (TypeError, ValueError):
                    continue
                rows.append({
                    "i": idx,
                    "wbeg": vals[1],
                    "wend": vals[2],
                    "phi": vals[3],
                    "dphi": vals[4],
                    "dt": vals[5],
                    "ddt": vals[6],
                })
    except OSError:
        return []
    return rows


def _band_of(path: Path) -> tuple[float, float] | None:
    """从文件名里解析频带 ``(lo, hi)``（Hz）；解析不出来返回 None。"""
    m = _BAND_RE.search(path.name)
    if not m:
        return None
    try:
        return float(m.group(1)), float(m.group(2))
    except ValueError:
        return None


def _band_close(a: float, b: float) -> bool:
    """两个频率是否在 ±10 % 容差内相等。"""
    ref = abs(float(b))
    tol = _BAND_TOL * ref if ref > 1e-9 else _BAND_TOL
    return abs(float(a) - float(b)) <= tol


def find_clustxy(root: str, lineage: str, station: str, event: str,
                 band: tuple[float, float] | None = None) -> str | None:
    """在 ``root/<lineage>/<station>/`` 下找 ``'<event>.<STA>*.clustxy'``。

    * ``band`` 给了就**只认频带匹配**的候选（文件名里的 ``<lo>-<hi>``，
      按 ±10 % 容差比较；匹配不到就返回 None —— 宁可没有，也不要给错频带的文件）；
    * 多个候选取 **mtime 最新**的；
    * 找不到返回 ``None``。

    ``event`` 可以带台站后缀（``2023.334.16.24.BAS``）也可以不带
    （``2023.334.16.24``）—— 两种写法都试。
    """
    base = Path(str(root)) / str(lineage) / str(station)
    if not base.is_dir():
        return None
    ev = str(event or "").strip()
    sta = str(station or "").strip()
    patterns: list[str] = []
    if ev and sta:
        patterns.append(f"{ev}.{sta}*.clustxy")
    if ev:
        patterns.append(f"{ev}*.clustxy")
    seen: set[Path] = set()
    cands: list[Path] = []
    for pat in patterns:
        for p in base.glob(pat):
            if p not in seen:
                seen.add(p)
                cands.append(p)
    if not cands:
        return None
    if band is not None:
        lo, hi = float(band[0]), float(band[1])
        matched = []
        for p in cands:
            fb = _band_of(p)
            if fb is not None and _band_close(fb[0], lo) and _band_close(fb[1], hi):
                matched.append(p)
        if not matched:
            return None
        cands = matched
    cands.sort(key=lambda p: p.stat().st_mtime)
    return str(cands[-1])


# ------------------------------------------------------------- 圆统计工具
def fold180(x: float) -> float:
    """把角度折到 ``[0, 180)``（轴向角，自正北顺时针）。"""
    return float(x) % 180.0


def _ang_diff(a: float, b: float) -> float:
    """两个轴向角（模 180）的最小夹角，∈ [0, 90]。"""
    d = abs(fold180(a) - fold180(b))
    return min(d, 180.0 - d)


def _clean_angles(vals) -> list[float]:
    """丢掉 None/NaN，返回折到 [0,180) 的角度列表。"""
    out: list[float] = []
    for v in vals or []:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isnan(f) or math.isinf(f):
            continue
        out.append(fold180(f))
    return out


def circ_median_deg(vals) -> float:
    """模 180 的**圆中位**（不能用算术平均）。

    定义：``argmin_c median_i(|x_i − c|)``（残差折到 ±90）——**中位型估计**，
    比算术平均抗离群窗，也比 L1 中位更「居中」；
    ⚠ 与主项目 ``scripts/cnn_sws/mfast_grid_spread.py`` 的 ``circ_median`` **逐位一致**
    （两边的数能直接对比，别各算各的）。
    求法：0.5° 网格搜索 + 步长逐次减半的局部细化 ⇒ 精度 ≈0.001°。
    空输入返回 ``nan``。

    ⚠ 注意它是「中位型」而不是样本中位数：``[10, 20, 30]`` ⇒ 15（不是 20）。
    """
    v = _clean_angles(vals)
    if not v:
        return float("nan")
    best = v[0]
    best_cost = float("inf")
    for k in range(0, 360):
        c = k * 0.5
        cost = statistics.median([_ang_diff(x, c) for x in v])
        if cost < best_cost - 1e-12:
            best_cost, best = cost, c
    step = 0.5
    while step > 1e-3:
        improved = False
        for delta in (-step, step):
            c = fold180(best + delta)
            cost = statistics.median([_ang_diff(x, c) for x in v])
            if cost < best_cost - 1e-12:
                best_cost, best = cost, c
                improved = True
        if not improved:
            step *= 0.5
    return float(fold180(best))


def circ_spread_deg(vals) -> float:
    """轴向角的稳健离散度：到圆中位的**残差中位**（折到 ±90）。

    少于 2 个值返回 ``nan``。
    """
    v = _clean_angles(vals)
    if len(v) < 2:
        return float("nan")
    m = circ_median_deg(v)
    return float(statistics.median([_ang_diff(x, m) for x in v]))


def circ_max_pairwise_deg(vals) -> float:
    """两两最大夹角（模 180，≤90）——「换个窗最多能差多少」。

    少于 2 个值返回 ``nan``。
    """
    v = _clean_angles(vals)
    if len(v) < 2:
        return float("nan")
    best = 0.0
    for i in range(len(v)):
        for j in range(i + 1, len(v)):
            d = _ang_diff(v[i], v[j])
            if d > best:
                best = d
    return float(best)


# ------------------------------------------------------------- 稳定性统计
def _is_null_window(row: dict) -> bool:
    """窗是否「null」（没有可用的分裂解）。

    判据：``Dφ ≥ 90``（误差大到等于轴向无定义）**或** ``δt ≤ 0``；
    没有 Dφ 时只按 ``δt ≤ 0``。
    """
    dphi = row.get("dphi")
    dt = row.get("dt")

    def _num(x):
        try:
            f = float(x)
        except (TypeError, ValueError):
            return None
        return None if (math.isnan(f) or math.isinf(f)) else f

    d = _num(dphi)
    t = _num(dt)
    if d is None and t is None:
        # 既没 Dφ 又没 δt ⇒ 这窗根本没解出来（EV 失败）⇒ 按 null 计
        return True
    if d is not None:
        if d >= 90.0:
            return True
        return bool(t is not None and t <= 0.0)
    return bool(t is not None and t <= 0.0)


def _none_if_nan(x: float | None):
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def summarize_windows(rows: list[dict], prod_phi: float | None = None,
                      prod_dt: float | None = None,
                      prod_window: tuple[float, float] | None = None,
                      prod_band: tuple[float, float] | None = None,
                      grid_band: tuple[float, float] | None = None) -> dict:
    """稳定性统计（对一份 ``.clustxy`` 逐窗网格做汇总）。

    返回键：

    ================== =========================================================
    ``n``              窗总数
    ``n_null``         null 窗数（Dφ ≥ 90 或 δt ≤ 0）
    ``null_frac``      null 占比
    ``n_valid``        非 null 窗数（= n − n_null）
    ``phi_median``     非 null 窗的 φ 圆中位（°）
    ``phi_spread``     φ 到圆中位的残差中位（°）
    ``phi_max_pair``   φ 两两最大夹角（°）
    ``dt_median``      非 null 窗的 δt 中位（s）
    ``dt_spread``      δt 到中位的**绝对偏差中位**（s，MAD）
    ``dt_max_pair``    δt 两两最大差（s）
    ``prod_phi``       生产解 φ（回显入参）
    ``prod_dt``        生产解 δt（回显入参）
    ``prod_phi_dev``   生产 φ 与 φ 圆中位的夹角（°，0–90）
    ``prod_dt_dev``    生产 δt − δt 中位（s）
    ``frac_phi_off15`` 偏离生产 φ >15° 的窗占比（无生产 φ 时 None）
    ``frac_phi_off30`` 偏离生产 φ >30° 的窗占比
    ``frac_phi_ortho`` 偏离生产 φ >60°（正交歧义）的窗占比
    ``frac_ddt_unc``   Dδt >0.1 s 的窗占比
    ``grid_has_prod``  网格里是否找得到生产 φ/δt（±0.01° / ±0.1 ms）且频带一致
    ``band_ok``        生产频带与网格频带是否一致（未知时 None）
    ``prod_wbeg/prod_wend`` 生产窗（回显入参）
    ``prod_band``      生产频带（回显入参）
    ================== =========================================================

    ⚠ φ/δt 的统计量只在**非 null 窗**上计算（null 窗的 φ/δt 没有意义）。
    空输入 / 全 null ⇒ 计数为 0、统计量为 ``None``，**不抛异常**。
    """
    rows = list(rows or [])
    n = len(rows)
    valid: list[dict] = []
    n_null = 0
    for r in rows:
        if _is_null_window(r):
            n_null += 1
        else:
            valid.append(r)

    phis = [float(r["phi"]) for r in valid if r.get("phi") is not None]
    dts = [float(r["dt"]) for r in valid if r.get("dt") is not None]

    phi_median = _none_if_nan(circ_median_deg(phis))
    phi_spread = _none_if_nan(circ_spread_deg(phis))
    phi_max_pair = _none_if_nan(circ_max_pairwise_deg(phis))

    if dts:
        dt_median: float | None = float(statistics.median(dts))
        dt_spread: float | None = (
            float(statistics.median([abs(x - dt_median) for x in dts]))
            if len(dts) >= 2 else None)
        dt_max_pair: float | None = (
            float(max(abs(a - b) for i, a in enumerate(dts) for b in dts[i + 1:]))
            if len(dts) >= 2 else None)
    else:
        dt_median = dt_spread = dt_max_pair = None

    prod_phi_dev = None
    if prod_phi is not None and phi_median is not None:
        prod_phi_dev = float(_ang_diff(float(prod_phi), phi_median))
    prod_dt_dev = None
    if prod_dt is not None and dt_median is not None:
        prod_dt_dev = float(float(prod_dt) - dt_median)

    # 以生产解为参照的「换窗偏离」占比（体检阈值用；没有生产 φ 时为 None）
    frac_off15 = frac_off30 = frac_ortho = frac_ddt_unc = None
    band_ok = None
    if prod_band and grid_band:
        try:
            band_ok = (abs(float(prod_band[0]) - float(grid_band[0])) < 1e-6
                       and abs(float(prod_band[1]) - float(grid_band[1])) < 1e-6)
        except (TypeError, ValueError, IndexError):
            band_ok = None
    grid_has_prod = None
    if prod_phi is not None and phis:
        p = float(prod_phi)
        devs = [_ang_diff(x, p) for x in phis]
        frac_off15 = float(sum(1 for d in devs if d > 15.0) / len(devs))
        frac_off30 = float(sum(1 for d in devs if d > 30.0) / len(devs))
        frac_ortho = float(sum(1 for d in devs if d > 60.0) / len(devs))
    if prod_dt is not None:
        ddts = [float(r["ddt"]) for r in valid if r.get("ddt") is not None]
        if ddts:
            frac_ddt_unc = float(sum(1 for x in ddts if x > 0.1) / len(ddts))
        # 「网格里能不能找到生产值」：严格一点（0.01° / 0.1 ms）
        try:
            grid_has_prod = any(
                _ang_diff(float(r["phi"]), float(prod_phi)) <= 0.01
                and abs(float(r["dt"]) - float(prod_dt)) <= 1e-4
                for r in valid
                if r.get("phi") is not None and r.get("dt") is not None)
            if band_ok is False:
                grid_has_prod = False
        except (TypeError, ValueError):
            grid_has_prod = None

    return {
        "n": int(n),
        "n_null": int(n_null),
        "null_frac": float(n_null / n) if n else 0.0,
        "n_valid": int(len(valid)),
        "phi_median": phi_median,
        "phi_spread": phi_spread,
        "phi_max_pair": phi_max_pair,
        "dt_median": dt_median,
        "dt_spread": dt_spread,
        "dt_max_pair": dt_max_pair,
        "prod_phi": None if prod_phi is None else float(prod_phi),
        "prod_dt": None if prod_dt is None else float(prod_dt),
        "prod_phi_dev": prod_phi_dev,
        "prod_dt_dev": prod_dt_dev,
        "frac_phi_off15": frac_off15,
        "frac_phi_off30": frac_off30,
        "frac_phi_ortho": frac_ortho,
        "frac_ddt_unc": frac_ddt_unc,
        "grid_has_prod": grid_has_prod,
        "band_ok": band_ok,
        "prod_wbeg": None if prod_window is None else float(prod_window[0]),
        "prod_wend": None if prod_window is None else float(prod_window[1]),
        "prod_band": None if prod_band is None else [float(prod_band[0]), float(prod_band[1])],
        "n_win": int(n),
    }


# ------------------------------------------------------------- EV 重算/兜底
def ev_solution(wf, window: tuple[float, float], band: tuple[float, float],
                tlag_max: float, phi_step: float = 1.0) -> dict:
    """在给定窗 + 频带上跑 Silver&Chan EV 解（``.clustxy`` 缺失时的兜底）。

    返回::

        {'phi', 'dt', 'surface'(n_phi × n_lag 的 λ² 归一化面),
         'phis', 'lag_s', 'rel_min', 'rect_before', 'rect_after'}

    实现要点（与 ``swsstudio.core.engines.ev_fast`` 的生产口径一致）：

    * 预处理用 :func:`preprocess_components`（锥化 + 带通）**对整道**做，
      再按 :func:`window_indices` 切窗（滤波边界不随窗变 ⇒ 换窗可比）；
    * δt 的可分辨性：lag 越大重叠样点越少 ⇒ λ² 面在重叠极少处系统性偏低
      ⇒ argmin 会被顶到 ``tlag_max``（伪分裂）⇒ 强制保留 25 % 重叠样点，
      不够就**报错**而不是给一个假 δt；
    * 窗太短（<20 采样）或分辨不了 ``tlag_max`` ⇒ 抛 ``ValueError``（中文消息）。
    """
    i0, i1 = window_indices(wf, float(window[0]), float(window[1]))
    band2 = (float(band[0]), float(band[1]))
    e, n, _z = preprocess_components(wf.e, wf.n, wf.z, wf.fs, band2)
    ew, nw = e[i0:i1], n[i0:i1]
    if ew.size < 20:
        raise ValueError("窗口太短（<20 采样）")
    maxlag_req = max(1, int(round(float(tlag_max) * wf.fs)))
    min_overlap = max(20, int(round(0.25 * ew.size)))
    maxlag = min(maxlag_req, ew.size - min_overlap)
    if maxlag < 1:
        raise ValueError(
            f"窗太短，无法分辨 tlag_max={tlag_max}s："
            f"窗长 {ew.size / wf.fs:.2f}s 至少要 {2 * float(tlag_max):.2f}s")
    # ⚠ 不能静默截短：δt 会被顶到截断后的边界，argmin 变成"边界伪解"，
    #   而调用方（检查页「目标函数」）会把它当最佳解画十字。docstring 承诺报错，
    #   这里就报错 —— 与 engines/ev_fast.py 的 25% 重叠保护同口径。
    if maxlag < maxlag_req:
        raise ValueError(
            f"窗太短，无法分辨 tlag_max={tlag_max}s："
            f"窗长 {ew.size / wf.fs:.2f}s，最多只能分辨 {maxlag / wf.fs:.2f}s"
            f"（需要 ≥{2 * float(tlag_max):.2f}s）")
    core = _measure_core(ew, nw, wf.fs, float(phi_step), maxlag)
    phi, dt = core["phi"], core["dt"]
    _fast, _slow, _slow_adv, e_rec, n_rec = _align(ew, nw, phi, dt, wf.fs)
    return {
        "phi": float(phi),
        "dt": float(dt),
        "surface": core["surface"],
        "phis": core["phis"],
        "lag_s": core["lag_s"],
        "rel_min": float(core["rel_min"]),
        "rect_before": float(rectilinearity(ew, nw)),
        "rect_after": float(rectilinearity(e_rec, n_rec)),
    }


def surface_sharpness(surface) -> dict:
    """λ² 目标函数面的**锐度**指标（判断解是否唯一/是否可信）。

    返回：

    ================== =======================================================
    ``n_local_min``    局部极小个数（值 ≤ 1.05×全局极小，且与全局极小点不相邻）
    ``valley_ratio``   次极小值 / 全局极小值（≥1，越大越平/多解）
    ``curvature``      全局极小沿 **φ 方向**的二阶差分（越大越尖）
    ``area_ratio``     值 ≤ 1.05×全局极小的格子占比（越大越平）
    ================== =======================================================

    空面 / 全 NaN ⇒ 返回全 0 的 dict，**不抛异常**。
    """
    out = {"n_local_min": 0, "valley_ratio": 0.0, "curvature": 0.0, "area_ratio": 0.0}
    try:
        arr = np.asarray(surface, dtype=float)
    except (TypeError, ValueError):
        return out
    if arr.ndim != 2 or arr.size == 0:
        return out
    finite = np.isfinite(arr)
    if not bool(finite.any()):
        return out
    work = np.where(finite, arr, np.inf)
    gmin = float(np.min(work))
    if not math.isfinite(gmin):
        return out
    thr = 1.05 * gmin
    n_phi, n_lag = work.shape

    # 局部极小（φ 方向环绕、lag 方向不环绕）：值不大于任一邻格
    nb_min = np.full(work.shape, np.inf)
    for di in (-1, 0, 1):
        rolled = np.roll(work, di, axis=0)
        padded = np.pad(rolled, ((0, 0), (1, 1)), constant_values=np.inf)
        for dj in (-1, 0, 1):
            if di == 0 and dj == 0:
                continue
            nb_min = np.minimum(nb_min, padded[:, 1 + dj:1 + dj + n_lag])
    is_min = finite & (work <= nb_min)

    gi, gj = (int(x) for x in np.unravel_index(int(np.argmin(work)), work.shape))
    near = np.zeros(work.shape, dtype=bool)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            jj = gj + dj
            if 0 <= jj < n_lag:
                near[(gi + di) % n_phi, jj] = True
    cand = is_min & (work <= thr) & (~near)
    n_local = int(cand.sum())

    if n_local:
        sec = float(np.min(work[cand]))
        if gmin > 0:
            valley_ratio = float(sec / gmin)
        else:
            valley_ratio = 1.0 if sec <= 0 else float("inf")
    else:
        valley_ratio = 1.0

    curvature = float(work[(gi - 1) % n_phi, gj] - 2.0 * work[gi, gj]
                      + work[(gi + 1) % n_phi, gj])
    area_ratio = float(np.count_nonzero(work <= thr) / work.size)

    return {
        "n_local_min": n_local,
        "valley_ratio": float(valley_ratio),
        "curvature": curvature,
        "area_ratio": area_ratio,
    }


def sweep_windows(wf, base_window: tuple[float, float], band: tuple[float, float],
                  tlag_max: float,
                  starts=(-0.4, -0.2, 0.0, 0.2, 0.4),
                  ends=(-0.2, 0.0, 0.2)) -> list[dict]:
    """EV 扰动扫窗（``.clustxy`` 缺失时的兜底）。

    以 ``base_window`` 为中心：窗起点按 ``starts`` 偏移、窗终点按 ``ends`` 偏移，
    每窗跑一次 :func:`ev_solution`，返回::

        [{'wbeg','wend','phi','dphi','dt','ddt','ok','note'}, ...]

    * ``dphi`` / ``ddt`` 恒为 ``None``（EV 不给 φ/δt 误差）；
    * 单窗失败**不抛**：``ok=False`` + ``note``=异常消息首行；
    * 偏移后窗长 < 0.3 s 的窗直接跳过（不产出条目）。
    """
    b0 = float(base_window[0])
    b1 = float(base_window[1])
    out: list[dict] = []
    for ds in starts:
        for de in ends:
            wbeg = b0 + float(ds)
            wend = b1 + float(de)
            if (wend - wbeg) < _MIN_WINDOW_S:
                continue
            try:
                sol = ev_solution(wf, (wbeg, wend), band, tlag_max)
            except Exception as exc:                    # noqa: BLE001 单窗失败不中断
                msg = str(exc)
                note = msg.splitlines()[0] if msg else exc.__class__.__name__
                out.append({"wbeg": wbeg, "wend": wend, "phi": None, "dphi": None,
                            "dt": None, "ddt": None, "ok": False, "note": note})
                continue
            out.append({"wbeg": wbeg, "wend": wend, "phi": sol["phi"], "dphi": None,
                        "dt": sol["dt"], "ddt": None, "ok": True, "note": ""})
    return out


__all__ = [
    "CLUSTXY_COLS",
    "read_clustxy", "find_clustxy",
    "fold180", "circ_median_deg", "circ_spread_deg", "circ_max_pairwise_deg",
    "summarize_windows",
    "ev_solution", "surface_sharpness", "sweep_windows",
]
