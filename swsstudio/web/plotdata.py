"""绘图数据（唯一口径）：把 core 的计算结果转成前端可直接画的 JSON。

**为什么单独一层**：交互图（JS Canvas）与导出图（matplotlib SVG）必须使用
同一份数组，否则又会出现“界面和论文对不上”。这里只做「取数组 + 降采样」，
任何物理/符号/时间轴都在 ``core`` 里已经算好。

图形清单（与桌面版 v0.35.2 一致）：
- ``fs``      快慢波：t / fast / slow / slow_aligned / s_pick（绝对时间轴）
- ``motion``  质点运动：fast–slow 平面（原始 / 校正后）
- ``surface`` λ² 目标函数面：phis / lag_s / 二维数组 + 最优解
- ``stability`` 窗口稳定性：逐窗 φ/δt + 统计摘要 + 生产解参考
- ``map``     事件图：事件点 / 短棒 / 台站 / 断层 / 当前范围
"""
from __future__ import annotations

import numpy as np

from .serialize import num


def _downsample_xy(x, y, maxpts: int) -> tuple[list, list]:
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    n = x.size
    if maxpts > 0 and n > maxpts:
        idx = np.linspace(0, n - 1, int(maxpts)).round().astype(np.int64)
        x, y = x[idx], y[idx]
    return np.round(x, 7).tolist(), np.round(y, 8).tolist()


def fs_payload(art: dict, maxpts: int = 20000) -> dict | None:
    """快慢波图数据（``_align`` 的输出；绝对时间轴）。"""
    t = art.get("t")
    fast = art.get("fast")
    slow = art.get("slow")
    if t is None or fast is None or slow is None:
        return None
    aligned = art.get("slow_aligned")
    n = min(len(t), len(fast), len(slow),
            len(aligned) if aligned is not None else len(t))
    t, fast, slow = t[:n], fast[:n], slow[:n]
    if aligned is not None:
        aligned = aligned[:n]
    tx, fy = _downsample_xy(t, fast, maxpts)
    _, sy = _downsample_xy(t, slow, maxpts)
    ay = _downsample_xy(t, aligned, maxpts)[1] if aligned is not None else []
    # ⚠ 只按 fast 定标（v1.0-alpha 修）：若把 slow/aligned 也算进 max，
    # 归一化后的数组乘回 scale 就不再等于原 artifacts（对拍会差 1e-4 量级）。
    scale = max(float(np.max(np.abs(fast))), 1e-12)
    return {
        "t": tx,
        # 只对 fast 归一化（乘回 scale 即得原数组，口径可对拍）；slow 用同一分母
        "fast": [v / scale for v in fy],
        "slow": [v / scale for v in sy],
        "slowAligned": [v / scale for v in ay],
        "scale": num(scale),
        "unitScale": True,   # fast/slow 已除以 scale；乘回去即为原 artifacts 数组
        "sPick": num(art.get("s_pick")),
        "tMin": num(tx[0]) if tx else None,
        "tMax": num(tx[-1]) if tx else None,
    }


def motion_payload(art: dict, maxpts: int = 4000) -> dict | None:
    """质点运动：x=slow、y=fast（与 MFAST pm/pmc 一致）。"""
    fast_raw = art.get("fast")
    slow_raw = art.get("slow")
    out: dict = {}
    if fast_raw is not None and slow_raw is not None:
        sx, _ = _downsample_xy(slow_raw, fast_raw, maxpts)
        _, sy = _downsample_xy(slow_raw, fast_raw, maxpts)
        out["raw"] = {"slow": sx, "fast": sy}
    aligned = art.get("slow_aligned")
    if aligned is not None and fast_raw is not None:
        _, sy2 = _downsample_xy(aligned, fast_raw, maxpts)
        out["corrected"] = {"slow": np.round(np.asarray(aligned[:len(sy2)]), 5).tolist(),
                            "fast": sy2}
    if not out:
        e_raw, n_raw = art.get("e_raw"), art.get("n_raw")
        if e_raw is not None and n_raw is not None:
            ex, _ = _downsample_xy(e_raw, n_raw, maxpts)
            _, ny = _downsample_xy(e_raw, n_raw, maxpts)
            out["raw"] = {"slow": ex, "fast": ny}
        e_rec, n_rec = art.get("e_rec"), art.get("n_rec")
        if e_rec is not None and n_rec is not None:
            ex, _ = _downsample_xy(e_rec, n_rec, maxpts)
            _, ny = _downsample_xy(e_rec, n_rec, maxpts)
            out["corrected"] = {"slow": ex, "fast": ny}
    return out or None


def surface_payload(art: dict, max_cells: int = 90000) -> dict | None:
    """λ² 面：行 = φ（0…180），列 = lag。大网格按整数步长抽稀（不插值）。"""
    surf = art.get("surface")
    phis = art.get("phis")
    lag = art.get("lag_s")
    if surf is None or phis is None or lag is None:
        return None
    z = np.asarray(surf, dtype=float)
    step_r = max(1, int(np.ceil(np.sqrt(z.size / max(1, max_cells)))))
    zs = z[::step_r, ::step_r]
    ph = np.asarray(phis, dtype=float)[::step_r]
    lg = np.asarray(lag, dtype=float)[::step_r]
    flat = int(np.nanargmin(z))
    pi, li = np.unravel_index(flat, z.shape)
    return {
        "phi": np.round(ph, 3).tolist(),
        "lag": np.round(lg, 5).tolist(),
        "z": np.round(zs, 5).tolist(),
        "vmin": num(np.nanmin(z)),
        "vmax": num(np.nanmax(z)),
        "best": {"phi": num(phis[pi]), "lag": num(lag[li]), "relMin": num(z[pi, li])},
        "step": int(step_r),
    }


def stability_payload(rows: list[dict], summary: dict) -> dict:
    """窗口稳定性：逐窗点（φ 相对生产解 / 直 φ，δt）+ 摘要 + 参考线。

    口径与桌面版 ``StabilityPanel`` 完全一致：φ 用**相对生产解的轴向差**
    （``[-90,90)``），δt 用秒。
    """
    prod_phi = num(summary.get("prod_phi"))
    prod_dt = num(summary.get("prod_dt"))
    ref_phi = prod_phi if prod_phi is not None else num(summary.get("phi_median"))
    pts = []
    for r in rows or []:
        phi = num(r.get("phi"))
        wbeg = num(r.get("wbeg"))
        wend = num(r.get("wend"))
        dt = num(r.get("dt"))
        rel = None
        if phi is not None and ref_phi is not None:
            rel = ((phi - ref_phi + 90.0) % 180.0) - 90.0
        pts.append({
            "i": int(r.get("i") or 0),
            "wbeg": wbeg, "wend": wend,
            "phi": phi, "phiRel": rel,
            "dphi": num(r.get("dphi")),
            "dt": dt, "ddt": num(r.get("ddt")),
            "null": bool(r.get("null")) if "null" in r else False,
        })
    return {
        "rows": pts,
        "prodPhi": prod_phi,
        "prodDt": prod_dt,
        "prodWbeg": num(summary.get("prod_wbeg")),
        "prodWend": num(summary.get("prod_wend")),
        "refPhi": ref_phi,
        "summary": {k: (num(v) if isinstance(v, (int, float, np.floating)) else v)
                    for k, v in (summary or {}).items()},
        "fixed": {"xMin": 0.0, "xMax": 30.0, "phiMin": -90.0, "phiMax": 90.0,
                  "dtMin": 0.0, "dtMax": 1.0},
    }


def map_payload(events: list[dict], stations: list, faults: list,
                current: dict | None, bounds: tuple) -> dict:
    """事件图：一次性给出所有静态要素（前端 Canvas 直接画）。"""
    return {
        "events": events,
        "stations": [{"station": s[0], "lon": num(s[1]), "lat": num(s[2]),
                      "elev": num(s[3]) if len(s) > 3 else None} for s in stations],
        "faults": [[[round(float(x), 5), round(float(y), 5)] for x, y in seg]
                   for seg in faults],
        "current": current,
        "bounds": [num(b) for b in bounds],
    }