"""快速 EV 内核（Silver & Chan 1991，最小特征值法；手动窗 + 目标函数面）。

数学
----
对窗口内水平分量 (E, N)，按 φ（自正北顺时针）旋转到快/慢轴::

    fast(t) =  E(t)·sinφ + N(t)·cosφ
    slow(t) =  E(t)·cosφ − N(t)·sinφ

慢波相对快波延迟 δ（δ>0 表示慢波晚到）。把 slow 前移 δ 后二者应重合，于是对
协方差矩阵 [[Σf², Σf·s_δ], [Σf·s_δ, Σs_δ²]] 取最小特征值 λ2；在 (φ, δ) 上最小化 λ2。

实现
----
* 对每个 φ 预先算好 fast/slow（矩阵化），对整数采样 lag 用前缀和+点积求 λ2；
* 全局最小后用抛物线插值细化 φ 与 δ（亚度/亚采样）；
* 附：线性度（原始/校正后）、信噪比、窗口扰动稳定性、目标函数面（供 UI 画热图）。

约定：φ 折到 [0,180)；δt 秒；结果只依赖 E/N，Z 仅用于 SNR/显示。
"""
from __future__ import annotations

import time

import numpy as np

from ..models import Measurement, iso_now
from ..preprocess import preprocess_components, rectilinearity, snr_estimate, window_indices
from .base import Engine, MeasureRequest, cancelled_measurement, error_measurement

ENGINE_ID = "ev_fast"


def _scan_phi_lag(fast: np.ndarray, slow: np.ndarray, maxlag: int,
                  is_cancelled=None) -> np.ndarray:
    """返回归一化 λ2 面，shape (n_phi, maxlag+1)（越小越接近线偏振）。

    ``is_cancelled``：可选回调，每 10 个 lag 查一次；取消时剩余列填 1.0
    并提前返回（调用方随后会丢弃结果）。
    """
    n_phi, nw = fast.shape
    # ⚠ 防越界：lag 必须 < 窗长，否则 cs_s[:, lag] 越界（子窗比 maxlag 短时必炸）。
    maxlag = max(0, min(int(maxlag), nw - 1))
    cs_f = np.concatenate([np.zeros((n_phi, 1)), np.cumsum(fast * fast, axis=1)], axis=1)
    cs_s = np.concatenate([np.zeros((n_phi, 1)), np.cumsum(slow * slow, axis=1)], axis=1)
    surf = np.empty((n_phi, maxlag + 1), dtype=float)
    for lag in range(maxlag + 1):
        if is_cancelled is not None and lag % 10 == 0 and is_cancelled():
            surf[:, lag:] = 1.0
            break
        m = nw - lag
        a = cs_f[:, m] - cs_f[:, 0]                       # Σ fast[0:m]²
        c = cs_s[:, nw] - cs_s[:, lag]                    # Σ slow[lag:nw]²
        r = np.einsum("ij,ij->i", fast[:, :m], slow[:, lag:])
        lam2 = 0.5 * (a + c) - 0.5 * np.sqrt(np.maximum((a - c) ** 2 + 4.0 * r * r, 0.0))
        denom = 0.5 * (a + c)
        # ⚠ 别先除后选（0/0 会刷 RuntimeWarning: invalid value encountered in divide）
        surf[:, lag] = np.divide(lam2, denom, out=np.ones_like(lam2), where=denom > 1e-12)
    return surf


def _parabolic(y0: float, y1: float, y2: float) -> float:
    """三点抛物线顶点相对中心偏移（单位：格点）。"""
    denom = y0 - 2.0 * y1 + y2
    if abs(denom) < 1e-12:
        return 0.0
    return float(np.clip(0.5 * (y0 - y2) / denom, -0.75, 0.75))


def _measure_core(ew: np.ndarray, nw: np.ndarray, fs: float, phi_step: float,
                  maxlag: int, is_cancelled=None) -> dict:
    phis = np.arange(0.0, 180.0, phi_step)
    sinp = np.sin(np.deg2rad(phis))[:, None]
    cosp = np.cos(np.deg2rad(phis))[:, None]
    fast = ew[None, :] * sinp + nw[None, :] * cosp
    slow = ew[None, :] * cosp - nw[None, :] * sinp
    surf = _scan_phi_lag(fast, slow, maxlag, is_cancelled=is_cancelled)
    flat = int(np.argmin(surf))
    pi, li = np.unravel_index(flat, surf.shape)
    # 抛物线细化 φ（轴向循环）与 lag
    p_prev = surf[(pi - 1) % surf.shape[0], li]
    p_next = surf[(pi + 1) % surf.shape[0], li]
    dphi = _parabolic(p_prev, surf[pi, li], p_next) * phi_step
    phi = (phis[pi] + dphi) % 180.0
    if li > 0 and li < surf.shape[1] - 1:
        dlag = _parabolic(surf[pi, li - 1], surf[pi, li], surf[pi, li + 1])
    else:
        dlag = 0.0
    dt = max(0.0, (li + dlag) / fs)
    return dict(phi=float(phi), dt=float(dt), surface=surf, phis=phis,
                lag_s=np.arange(surf.shape[1]) / fs, rel_min=float(surf[pi, li]))


def _align(ew: np.ndarray, nw: np.ndarray, phi: float, dt: float, fs: float):
    """按 (φ, δ) 旋转并校正慢波延迟，返回快/慢与反旋转后的 E/N。

    ⚠ slow 的符号必须与 MFAST 的 ``.ss`` 一致：
      MFAST ``zrotate2d`` 的慢轴 = φ−90°（顺时针），即
      ``slow = N·sinφ − E·cosφ``；若写成 ``E·cosφ − N·sinφ``（φ+90°），
      曲线形状相同但整体反号，``slow(t+δt)`` 会与 fast **反相**——
      于是画出来“波峰对波谷”（实测 MFAST .ss/.ssc 逐点比对的结论）。
    """
    s, c = np.sin(np.deg2rad(phi)), np.cos(np.deg2rad(phi))
    fast = ew * s + nw * c
    slow = nw * s - ew * c
    t = np.arange(ew.size) / fs
    slow_adv = np.interp(t + dt, t, slow, left=slow[0], right=slow[-1])
    # 慢轴符号是轴向自由度：不同 .res 解可能落在 φ−90° 或 φ+90°（两者只差整体符号）。
    # 选“校正后与 fast 正相关”的那一支，保证快慢波图是峰对峰（MFAST .ssc 口径）；
    # 不选这一支就会出现“峰对谷”的伪半周期。
    fast0 = fast - np.mean(fast)
    adv0 = slow_adv - np.mean(slow_adv)
    if float(np.dot(fast0, adv0)) < 0.0:
        slow = -slow
        slow_adv = -slow_adv
    e_rec = fast * s + slow_adv * c
    n_rec = fast * c - slow_adv * s
    return fast, slow, slow_adv, e_rec, n_rec


class FastEVEngine(Engine):
    id = ENGINE_ID
    name = "快速 EV（Silver & Chan）"
    version = "0.1"
    kind = "内置快速内核"
    description = ("Silver & Chan (1991) 最小特征值法；手动窗；含目标函数面、"
                   "线性度与窗口扰动稳定性。适合交互式实时测量。")
    capabilities = ("manual_window", "auto", "surface", "fast")

    def measure(self, req: MeasureRequest) -> list[Measurement]:
        t_start = time.perf_counter()
        try:
            return self._measure(req, t_start)
        except Exception as exc:                       # noqa: BLE001 引擎绝不抛异常
            return [error_measurement(self.id, req, exc, self.version)]

    # ------------------------------------------------------------------
    def _measure(self, req: MeasureRequest, t_start: float) -> list[Measurement]:
        wf = req.waveform
        i0, i1 = window_indices(wf, req.window[0], req.window[1])
        t0 = wf.t0 + i0 / wf.fs
        t1 = wf.t0 + i1 / wf.fs
        band = (float(req.band[0]), float(req.band[1]))
        if req.is_cancelled():
            return [cancelled_measurement(self.id, req, self.version)]
        req.report(0.05, "预处理")
        e, n, z = preprocess_components(wf.e, wf.n, wf.z, wf.fs, band)
        ew, nw = e[i0:i1], n[i0:i1]
        if ew.size < 20:
            raise ValueError("窗口太短（<20 采样）")
        # ⚠ δt 的可分辨性：lag 越大，重叠样点越少 ⇒ λ2 面在重叠极少处系统性偏低
        #   ⇒ argmin 会被顶到 tlag_max（伪分裂，status 仍是 ok）。
        #   ⇒ 强制保留 min_overlap 个重叠样点；不够就报错，而不是给一个假 δt。
        maxlag_req = max(1, int(round(float(req.tlag_max) * wf.fs)))
        min_overlap = max(20, int(round(0.25 * ew.size)))
        maxlag = min(maxlag_req, ew.size - min_overlap)
        if maxlag < 1:
            raise ValueError(
                f"窗太短，无法分辨 tlag_max={req.tlag_max}s："
                f"窗长 {ew.size / wf.fs:.2f}s 至少要 {2 * float(req.tlag_max):.2f}s")
        underdetermined = maxlag < maxlag_req
        phi_step = float(req.options.get("phi_step", 1.0))
        req.report(0.2, "扫描 φ–δ 面")
        core = _measure_core(ew, nw, wf.fs, phi_step, maxlag,
                             is_cancelled=req.is_cancelled)
        if req.is_cancelled():
            return [cancelled_measurement(self.id, req, self.version)]
        req.report(0.65, "细化与质量评估")
        phi, dt = core["phi"], core["dt"]

        fast, slow, slow_adv, e_rec, n_rec = _align(ew, nw, phi, dt, wf.fs)
        q: dict[str, float] = {
            "rel_min": core["rel_min"],
            "rect_before": float(rectilinearity(ew, nw)),
            "rect_after": float(rectilinearity(e_rec, n_rec)),
            "snr_kind": "raw_rms",          # EV 的 SNR 是**未滤波**原始分量的 RMS 比
        }
        if underdetermined:
            # tlag_max 被窗长截断 ⇒ δt 可能顶到上限（不是真分裂）
            q["underdetermined"] = 1.0
            q["tlag_max_effective_s"] = float(maxlag / wf.fs)
        if float(dt) >= 0.999 * float(maxlag) / wf.fs:
            # δt 顶到 tlag_max 边界：λ² 面在重叠极少处系统性偏低，多半是伪分裂
            q["dt_at_maxlag"] = 1.0
        snr = snr_estimate(wf.e, wf.n, wf.z, wf.fs, req.options.get("s_pick") or wf.sac_meta.get("t5"),
                           wf.t0)
        if snr is not None:
            q["snr"] = float(snr)
        # 窗口扰动稳定性（三段 60% 子窗）
        stab_phi, stab_dt = [], []
        frac = 0.6
        nw_len = ew.size
        for sub in (0.0, 0.2, 0.4):
            a = int(sub * nw_len * (1 - frac))
            b = a + int(frac * nw_len)
            if b - a < 20:
                continue
            # ⚠ 子窗比整窗短 ⇒ maxlag 必须按子窗重算（原来沿用整窗的 ⇒ 越界 IndexError）
            sub_size = b - a
            sub_min_overlap = max(20, int(round(0.25 * sub_size)))
            sub_maxlag = min(maxlag, sub_size - sub_min_overlap)
            if sub_maxlag < 1:
                continue
            c2 = _measure_core(ew[a:b], nw[a:b], wf.fs, max(2.0, phi_step), sub_maxlag)
            stab_phi.append(c2["phi"])
            stab_dt.append(c2["dt"])
        if len(stab_phi) >= 2:
            d = np.asarray([((v - phi + 90) % 180) - 90 for v in stab_phi])
            q["sigma_phi_deg"] = float(np.std(d, ddof=1))
            q["sigma_dt_s"] = float(np.std(np.asarray(stab_dt), ddof=1))
            q["n_window_tests"] = float(len(stab_phi))
        duration = t1 - t0
        req.report(0.95, "完成")
        meas = Measurement(
            engine=self.id, variant="EV", mode="manual", status="ok",
            phi_deg=float(phi), dt_s=float(dt), window=(t0, t1), band=band,
            quality=q, grade="", note="", runtime_s=time.perf_counter() - t_start,
            created_at=iso_now(),
            artifacts=dict(
                t=t0 + np.arange(ew.size) / wf.fs,
                e_raw=wf.e[i0:i1].copy(), n_raw=wf.n[i0:i1].copy(), z_raw=wf.z[i0:i1].copy(),
                e=ew.copy(), n=nw.copy(),
                fast=fast, slow=slow, slow_aligned=slow_adv,
                # slow_adv 用 np.interp(..., right=slow[-1]) 补边 ⇒ 末尾 dt 秒被
                # 夹成一条水平直线。标出长度，画图时裁掉（否则看着像真的平坦段）。
                align_tail=int(round(abs(float(dt)) * wf.fs)),
                e_rec=e_rec, n_rec=n_rec,
                phis=core["phis"], lag_s=core["lag_s"], surface=core["surface"],
                duration=duration, n_samples=int(ew.size),
                s_pick=(req.options or {}).get("s_pick"),
                alternative=dict(phi_deg=(phi + 90.0) % 180.0, dt_s=-dt),
            ),
        )
        return [meas]
