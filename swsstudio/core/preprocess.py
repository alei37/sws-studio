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
