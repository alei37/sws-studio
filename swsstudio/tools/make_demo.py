#!/usr/bin/env python
"""生成 demo 数据：已知真值的合成三分量 SAC，用于自检 / 演示 / 单元测试。

用法：
    .venv/bin/python -m swsstudio.tools.make_demo            # 默认 18 条
    .venv/bin/python -m swsstudio.tools.make_demo --n 30 --seed 7

真值写入 demo_data/manifest.json：
    {"station","event","basename","paths","s_pick","phi_true","dt_true","band","snr"}
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

from ..config import DEMO_DATA_DIR
from ..core.sacio import write_sac

FS = 100.0
DUR = 60.0
S_PICK = 8.0


def _wavelet(t: np.ndarray) -> np.ndarray:
    """S 子波：锐起 + 指数衰减的正弦（避免污染 MFAST 的噪声窗）。"""
    tau = t - S_PICK
    out = np.zeros_like(tau)
    mask = tau >= 0
    out[mask] = np.sin(2 * math.pi * 4.0 * tau[mask]) * np.exp(-tau[mask] / 0.35)
    # 平滑起始（0.05 s 余弦窗），保持锐起但不给阶跃
    ramp = np.clip(tau / 0.05, 0, 1)
    return out * (0.5 - 0.5 * np.cos(np.pi * ramp))


def _noise(n: int, rng: np.random.Generator, snr: float) -> np.ndarray:
    if not np.isfinite(snr) or snr <= 0:
        return np.zeros(n)
    return rng.normal(0, 1.0 / snr, n)


def synthetic_record(phi_deg: float, dt_s: float, snr: float, rng: np.random.Generator,
                     band=(1.0, 8.0)) -> dict[str, np.ndarray]:
    """按 (φ, δt) 生成 E/N/Z 三分量（快波 = E sinφ + N cosφ）。"""
    t = np.arange(0.0, DUR, 1.0 / FS)
    w = _wavelet(t)
    # 慢波 = 快波延迟 δt（线性相位平移）
    ns = int(round(dt_s * FS))
    slow = np.zeros_like(w)
    if ns > 0:
        slow[ns:] = w[:-ns]
    phi = math.radians(phi_deg)
    fast = w
    # 反旋转：E = fast·sinφ + slow·cosφ；N = fast·cosφ − slow·sinφ
    e = fast * math.sin(phi) + slow * math.cos(phi)
    n = fast * math.cos(phi) - slow * math.sin(phi)
    z = 0.4 * _wavelet(t - 2.0)  # 转换 P（只放 Z，S 前 2 s）
    for comp in (e, n, z):
        comp += _noise(len(t), rng, snr)
    # 去均值，比例缩放到 ~1
    for comp in (e, n, z):
        comp -= comp.mean()
    return {"t": t, "e": e, "n": n, "z": z}


def build_demo(n: int = 18, seed: int = 42, out_dir: Path | None = None) -> Path:
    out = Path(out_dir or DEMO_DATA_DIR)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    phis = [0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150, 165]
    dts = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35]
    stations = ["BAS", "LUS", "MAS", "WAD", "YOD", "TNC1"]
    manifest = []
    for i in range(n):
        phi = float(phis[i % len(phis)] + rng.integers(0, 4) * 2.5)
        phi = phi % 180.0
        dt = float(dts[i % len(dts)])
        snr = float(rng.choice([np.inf, 20.0, 10.0, 6.0]))
        sta = stations[i % len(stations)]
        event = f"2025.{int(rng.integers(1, 365)):03d}.{i % 24:02d}.00"
        base = f"{event}.{sta}"
        wf = synthetic_record(phi, dt, snr, rng)
        hdr = {
            "kstnm": sta, "knetwk": "YN", "kinst": "DEMO",
            "stla": 25.0 + 0.1 * (i % 5), "stlo": 98.5 + 0.1 * (i % 7),
            "stel": 1600.0, "stdp": 0.0,
            "evla": 24.9 + 0.05 * (i % 3), "evlo": 98.6 + 0.05 * (i % 3),
            "evdp": 15.0 + (i % 7) * 2.0,
            "o": 0.0, "a": 0.0, "t0": float(S_PICK), "t5": float(S_PICK),
            "b": 0.0, "e": float(DUR - 1.0 / FS),
            "dist": 20.0 + i % 9, "baz": 150.0 + (i * 7) % 60,
        }
        for comp in ("e", "n", "z"):
            write_sac(out / f"{base}.{comp}", wf[comp], FS, hdr)
        manifest.append({
            "station": sta, "event": event, "basename": base,
            "paths": {c: str(out / f"{base}.{c}") for c in ("e", "n", "z")},
            "s_pick": S_PICK, "phi_true": round(phi, 2), "dt_true": dt,
            "snr": None if not np.isfinite(snr) else round(snr, 1),
            "band": [1.0, 8.0], "duration": DUR, "fs": FS,
        })
    (out / "manifest.json").write_text(json.dumps({
        "n": n, "seed": seed, "fs": FS, "duration": DUR, "s_pick": S_PICK,
        "records": manifest,
    }, ensure_ascii=False, indent=1))
    return out


def load_manifest(demo_dir: Path | None = None) -> list[dict]:
    path = Path(demo_dir or DEMO_DATA_DIR) / "manifest.json"
    if not path.exists():
        return []
    return json.loads(path.read_text()).get("records", [])


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 SWS demo 合成记录（已知真值）")
    ap.add_argument("--n", type=int, default=18)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    out = build_demo(n=args.n, seed=args.seed, out_dir=args.out)
    print(f"demo 数据已生成: {out}  ({args.n} 条)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
