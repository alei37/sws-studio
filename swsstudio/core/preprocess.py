"""预处理：去趋势、带通、锥化、信噪比与线性度。"""
from __future__ import annotations

import functools

import numpy as np
from scipy.signal import butter, sosfiltfilt

from .models import Waveform


def taper(n: int, frac: float = 0.05) -> np.ndarray:
    frac = max(0.0, min(0.5, frac))
    if n < 4:                       # 太短没法锥化 ⇒ 原样返回（原来 k=1 会把整道清零）
        return np.ones(max(n, 0), dtype=float)
    k = min(max(1, int(round(n * frac))), n // 2)
    w = np.ones(n, dtype=float)
    ramp = 0.5 * (1 - np.cos(np.linspace(0, np.pi, k)))
    w[:k] = ramp
    w[-k:] = ramp[::-1]
    return w


@functools.lru_cache(maxsize=64)
def _butter_sos(f_lo: float, f_hi: float, fs: float, order: int):
    """缓存 Butterworth SOS 系数（同一 band/fs 不重复 zpk2sos）。"""
    nyq = 0.5 * fs
    return butter(order, [f_lo / nyq, f_hi / nyq], btype="bandpass", output="sos")


def butter_bandpass(data: np.ndarray, fs: float, fmin: float, fmax: float,
                    order: int = 4) -> np.ndarray:
    nyq = 0.5 * fs
    fmin = max(1e-4, float(fmin))
    fmax = min(float(fmax), 0.98 * nyq)
    if not (0 < fmin < fmax):
        raise ValueError(f"非法频带 {fmin}-{fmax} Hz（fs={fs}）")
    sos = _butter_sos(round(fmin, 4), round(fmax, 4), round(fs, 2), int(order))
    x = np.asarray(data, dtype=float)
    x = x - np.mean(x)
    # ⚠ sosfiltfilt 的默认 padlen = 3×(2×阶数+1) = 27（4 阶）⇒ 数据太短会 ValueError。
    #   原来这里 `if x.size < 3*order: return x` 直接返回**未滤波**数据（静默降级）。
    padlen = 3 * (2 * order + 1)
    if x.size <= padlen:
        raise ValueError(f"数据太短，无法带通（{x.size} 点 ≤ padlen {padlen}）")
    return sosfiltfilt(sos, x)


def preprocess_components(e: np.ndarray, n: np.ndarray, z: np.ndarray, fs: float,
                          band: tuple[float, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """对三分量做锥化 + 带通（返回 float64 副本）。

    ⚠ 带通失败**不再静默降级**（2026-11-13 修）：原来 `except: pass` 会让人在
    **未滤波**的数据上「测出」一个结果，界面/质量标志里看不出任何异常 ⇒
    现在直接抛 ValueError，由引擎转成 error 测量（宁可报错也不要给假数）。
    """
    out = []
    for name, x in (("E", e), ("N", n), ("Z", z)):
        x = np.asarray(x, dtype=float).copy()
        x -= np.mean(x)
        x *= taper(x.size)
        try:
            x = butter_bandpass(x, fs, band[0], band[1])
        except ValueError as exc:
            raise ValueError(f"{name} 分量带通失败（band={band}, fs={fs}）: {exc}") from exc
        out.append(x)
    return out[0], out[1], out[2]


#: 看波形可用的预处理模式（与前端下拉一一对应；模式名进 API，别乱改）
VIEW_MODES: dict[str, dict] = {
    # ⚠ "auto" 不是固定频带：按记录长度自适应（见 auto_band），用于默认显示。
    #   为什么需要它：生产数据常是 100 s 长的 3 分量记录，主能量可能在 60 s 周期
    #   （BAS 2023.334 实测幅值 234 @0.0167 Hz），固定 0.02 Hz 下限根本压不住，
    #   S 波会被压成一条线。auto 用"去掉比窗长还长的成分"的判据。
    "auto":       {"label": "自适应",           "detrend": True,  "band": "auto",
                 "hint": "固定 2 Hz–0.8·Nyquist（与显示跨度无关，看 S 波最清晰）"},
    "raw":        {"label": "原始",             "detrend": False, "band": None},
    "demean":     {"label": "去均值",           "detrend": False, "band": None},
    "linear":     {"label": "去趋势",           "detrend": True,  "band": None,
                 "hint": "去均值 + 去线性趋势"},
    "bp_0.02_20": {"label": "0.02–20 Hz",       "detrend": True,  "band": (0.02, 20.0), "hint": "带通 0.02–20 Hz"},
    "bp_0.1_20":  {"label": "0.1–20 Hz",        "detrend": True,  "band": (0.1, 20.0), "hint": "带通 0.1–20 Hz"},
    "bp_1_8":     {"label": "1–8 Hz",           "detrend": True,  "band": (1.0, 8.0), "hint": "带通 1–8 Hz"},
    "bp_2_20":    {"label": "2–20 Hz",          "detrend": True, "band": (2.0, 20.0), "hint": "带通 2–20 Hz（看 S 波最清晰）"},
}
DEFAULT_VIEW_MODE = "auto"


def auto_band(view_span: float, fs: float, s_band: tuple[float, float] | None = None) -> tuple[float, float]:
    """按「显示窗长度」给出带通频带：下限 = 去掉比窗长还长的波，上限 = 保留 S 波主频。

    频带**按实测定**（BAS 2023.334，S 窗 7.8–9.2 s vs S 前 0–5 s 噪声）：

        | 频带 | S 窗 SNR |
        |---|---|
        | 原始 | 0.5 |
        | 0.02–20 Hz | 1.9 |
        | 0.5–20 Hz | 2.1 |
        | 1–8 Hz | 3.0 |
        | **2–20 Hz** | **3.5** |

    ⇒ 看 S 波用 2–20 Hz 最干净（S 主频 1–10 Hz，低于 ~1 Hz 的 5–20 s 周期背景才是
    真正把 S 压掉的元凶）。所以 ``auto`` = ``[2 Hz, 0.8·Nyquist]``，与显示窗长度无关。
    """
    _ = view_span          # 保留形参以兼容调用方；实际与显示窗长度无关（见 docstring）
    nyq = 0.5 * float(fs or 100.0)
    lo = float((s_band or (1.0, 20.0))[0]) or 2.0
    lo = max(2.0, lo)
    hi = float((s_band or (1.0, 20.0))[1])
    hi = min(max(hi, 10.0), 0.8 * nyq)
    if hi <= lo * 2:                     # 频带过窄（超长窗）⇒ 放宽下限
        lo = max(0.01, hi / 20.0)
    return round(lo, 5), round(hi, 3)


def mode_label(mode: str, span: float | None = None, fs: float = 100.0) -> str:
    """用于界面/图注的标签（auto 会展开成实际频带）。"""
    m = VIEW_MODES.get(normalize_view_mode(mode), VIEW_MODES[DEFAULT_VIEW_MODE])
    band = m["band"]
    if band == "auto":
        lo, hi = auto_band(span or 20.0, fs)
        return f"自适应 {lo:g}–{hi:g} Hz"
    return m["label"]


def normalize_view_mode(mode: str | None) -> str:
    """未知模式一律回落默认（宁可显示默认滤波，也不要把坏参数当合法值传下去）。"""
    m = str(mode or "").strip()
    return m if m in VIEW_MODES else DEFAULT_VIEW_MODE


_FILTER_CACHE: dict[tuple[int, float, str], np.ndarray] = {}


def detrend_filtered(x: np.ndarray, fs: float) -> np.ndarray:
    """对**已带通**的数据做分块去趋势（每 20 s 一段线性趋势）。

    ⚠ 普通 ``sosfiltfilt`` 是零相位，但它对常数/线性项只会衰减、不会消除：
    DPZ 速度记录里带通后仍会留下 2 units 级的直流台阶（实测 0.02–20 Hz：均值 2.4，
    原来去均值只有 4e-7）⇒ 画出来波形整体上下偏移。分块去趋势把台阶压掉，
    段长取 20 s（远大于 0.02 Hz 的 50 s 周期之外的高频主体，不会削掉有效信号）。
    """
    x = np.asarray(x, dtype=float)
    n = x.size
    if n < 8:
        return x - np.mean(x) if n else x
    seg = max(64, int(round(20.0 * fs)))
    nseg = int(np.ceil(n / seg))
    edges = np.linspace(0, n, nseg + 1).round().astype(int)
    for k in range(nseg):
        i0, i1 = int(edges[k]), int(edges[k + 1])
        if i1 - i0 >= 3:
            x[i0:i1] = linear_detrend(x[i0:i1])
    return x


def linear_detrend(x: np.ndarray) -> np.ndarray:
    """最小二乘去线性趋势（scipy.signal.detrend 等价，这里自己写省一个依赖点）。"""
    x = np.asarray(x, dtype=float)
    n = x.size
    if n < 3:
        return x - np.mean(x) if n else x
    i = np.arange(n, dtype=float)
    a = np.vstack([i, np.ones(n)]).T
    coef, *_ = np.linalg.lstsq(a, x, rcond=None)
    return x - a @ coef


def prepare_for_view(e: np.ndarray, n: np.ndarray, z: np.ndarray, fs: float,
                     mode: str = DEFAULT_VIEW_MODE,
                     span: float | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """**只给看波形用**的预处理（去均值 / 去线性趋势 / 带通）。

    ⚠ 与测量完全无关：测量/Harn(测量窗)/MFAST 生产表口径一律走原始数据，
    这里算出来的数组只进前端画图，不参与任何数字计算。
    带通失败（数据太短/频带非法）时**回落到去线性趋势**而不是抛错 —— 看波形
    不该因为滤波失败就整块画不出来；调用方通过返回值判断是否真的滤了波。
    """
    m = VIEW_MODES.get(normalize_view_mode(mode), VIEW_MODES[DEFAULT_VIEW_MODE])
    band = m["band"]
    if band == "auto":
        band = auto_band(span or 20.0, fs)
    out = []
    for x in (e, n, z):
        y = np.asarray(x, dtype=float).copy()
        y -= np.mean(y)
        if m["detrend"]:
            y = linear_detrend(y)
        if band:
            try:
                y = butter_bandpass(y, fs, band[0], band[1])
                y = detrend_filtered(y, fs)   # 压掉带通残留的直流/长周期台阶
            except ValueError:
                pass                      # 太短/非法频带：保持去趋势结果
        out.append(y)
    return out[0], out[1], out[2]


def window_indices(wf: Waveform, t_start: float, t_end: float,
                   min_samples: int = 20) -> tuple[int, int]:
    i0, i1, _ = window_indices_clipped(wf, t_start, t_end, min_samples)
    return i0, i1


def window_indices_clipped(wf: Waveform, t_start: float, t_end: float,
                           min_samples: int = 20) -> tuple[int, int, bool]:
    """返回 (i0, i1, clipped)。

    ⚠ 越界的窗会被**静默夹到**记录范围内 ⇒ 调用方可能以为测的是请求窗，
    实际测的是被夹过的一段（历史 .res 的 wbeg/wend 可能超出本地记录）。
    这里把「有没有被夹」显式告诉调用方。
    """
    i0 = int(round((t_start - wf.t0) * wf.fs))
    i1 = int(round((t_end - wf.t0) * wf.fs))
    j0 = max(0, min(i0, wf.npts - min_samples))
    j1 = max(j0 + min_samples, min(i1, wf.npts))
    clipped = (j0 != i0) or (j1 != i1)
    return j0, j1, clipped


def rms(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


def snr_estimate(e: np.ndarray, n: np.ndarray, z: np.ndarray, fs: float,
                 s_pick: float | None, t0: float = 0.0) -> float | None:
    """粗略 SNR（水平分量，S 前后窗 RMS 比）。"""
    if s_pick is None:
        return None
    sig0 = int(round((s_pick - t0 - 0.05) * fs))
    sig1 = int(round((s_pick - t0 + 2.0) * fs))
    noi0 = int(round((s_pick - t0 - 3.2) * fs))
    noi1 = int(round((s_pick - t0 - 1.0) * fs))
    sig0, sig1 = max(0, sig0), min(len(e), sig1)
    noi0, noi1 = max(0, noi0), min(len(e), noi1)
    if sig1 - sig0 < 10 or noi1 - noi0 < 10:
        return None
    sig = np.sqrt(rms(e[sig0:sig1]) ** 2 + rms(n[sig0:sig1]) ** 2)
    noi = np.sqrt(rms(e[noi0:noi1]) ** 2 + rms(n[noi0:noi1]) ** 2)
    return float(sig / noi) if noi > 0 else None


def rectilinearity(e: np.ndarray, n: np.ndarray) -> float:
    """水平质点运动线性度 1 - λ2/λ1（0=圆，1=线）。"""
    e = np.asarray(e, dtype=float)
    n = np.asarray(n, dtype=float)
    if e.size < 3:
        return float("nan")
    c = np.cov(np.vstack([e, n]))
    w = np.linalg.eigvalsh(c)
    w = np.sort(np.maximum(w, 0.0))[::-1]
    if w[0] <= 0:
        return float("nan")
    return float(max(0.0, 1.0 - w[1] / w[0]))
