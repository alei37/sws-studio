"""补强对拍（rev-data 审查提出）：覆盖 v1.0-alpha 测试漏掉的口径面。

变异测试证明以下几条**原先完全测不出**：
  M2 fs 的 scale 若把 slow/aligned 也算进 max；
  M3 slowAligned 用了独立分母；
  M4 motion 的 raw 轴序被对调；
  M7/M9 检查摘要的其余字段。
"""
from __future__ import annotations

import json

import numpy as np
import pytest


def test_fs_scale_is_fast_only_and_all_arrays_share_it():
    """scale 必须只由 |fast| 决定；fast/slow/slowAligned 乘回 scale 等于原数组。"""
    from swsstudio.web.plotdata import fs_payload

    n = 40
    t = np.linspace(0.0, 1.0, n)
    fast = 0.2 * np.sin(10 * t)
    slow = 3.0 * fast                 # 故意让 slow 比 fast 大 3 倍
    aligned = 0.5 * slow
    art = {"t": t, "fast": fast, "slow": slow, "slow_aligned": aligned}

    d = fs_payload(art)
    assert d is not None
    scale = float(d["scale"])
    assert scale == pytest.approx(float(np.max(np.abs(fast))), rel=1e-12), \
        "scale 若把 slow/aligned 算进去就说明口径漂了"

    assert np.allclose(np.asarray(d["fast"]) * scale, fast, rtol=1e-5, atol=0)
    assert np.allclose(np.asarray(d["slow"]) * scale, slow, rtol=1e-5, atol=0)
    assert np.allclose(np.asarray(d["slowAligned"]) * scale, aligned, rtol=1e-5, atol=0)


def test_motion_axes_order():
    """质点运动 x=slow、y=fast：对调必须被抓到。"""
    from swsstudio.web.plotdata import motion_payload

    n = 24
    fast = np.array([np.sin(i / 3.0) for i in range(n)])
    slow = np.array([0.7 * np.cos(i / 5.0) for i in range(n)])
    d = motion_payload({"fast": fast, "slow": slow})
    assert d is not None
    raw = d["raw"]
    # 抽稀后第 k 点 = 原数组某个下标；按值找回去，确认 x 列确实来自 slow
    idx_f = [int(np.argmin(np.abs(fast - v))) for v in raw["fast"]]
    idx_s = [int(np.argmin(np.abs(slow - v))) for v in raw["slow"]]
    for k, (i, j) in enumerate(zip(idx_f, idx_s)):
        assert i == j, f"第 {k} 点 fast/slow 不同步（轴序或抽稀口径不一致）"
        assert abs(fast[i] - raw["fast"][k]) < 1e-6
        assert abs(slow[i] - raw["slow"][k]) < 1e-6


def test_stability_relative_phi_fold180():
    """稳定性：φ 相对生产解做 fold180，落在 [-90, 90)；δt 非负；固定坐标不变。"""
    from swsstudio.web.plotdata import stability_payload

    rows = [
        {"i": 0, "wbeg": 1.0, "wend": 2.0, "phi": 10.0, "dt": 0.1},
        {"i": 1, "wbeg": 1.0, "wend": 2.0, "phi": -80.0, "dt": 0.2},
        {"i": 2, "wbeg": 3.0, "wend": 4.0, "phi": 95.0, "dt": 0.3},
    ]
    d = stability_payload(rows, {"prod_phi": 80.0, "prod_dt": 0.1})
    assert d["fixed"] == {"xMin": 0.0, "xMax": 30.0, "phiMin": -90.0, "phiMax": 90.0,
                          "dtMin": 0.0, "dtMax": 1.0}
    rel = {p["i"]: p["phiRel"] for p in d["rows"]}
    assert rel[0] == pytest.approx(-70.0, abs=1e-9)
    assert rel[1] == pytest.approx(20.0, abs=1e-9)     # (−80−80 = −160) fold180 → 20
    assert rel[2] == pytest.approx(15.0, abs=1e-9)     # (95−80 = 15)
    for p in d["rows"]:
        assert -90.0 <= p["phiRel"] < 90.0
        assert p["dt"] >= 0.0
    assert d["refPhi"] == pytest.approx(80.0)


def test_surface_payload_handles_nan():
    """λ² 面里的 NaN/Inf 必须被清掉（前端 JSON.parse 遇 NaN 直接崩）。"""
    from swsstudio.web.plotdata import surface_payload

    z = np.array([[1.0, np.nan], [np.inf, 4.0]])
    d = surface_payload({"surface": z, "phis": [0.0, 90.0], "lag_s": [0.0, 0.1]})
    assert d is not None
    json.dumps(d, allow_nan=False)         # 有 NaN 会抛 ValueError
    assert all(np.isfinite(v) for row in d["z"] for v in row)


def test_mfast_panels_solution_indices():
    """MFAST .soln 一行 = [κ, δt, φ]；六联图元数据必须按这个索引取（别把 κ 当 δt）。"""
    from swsstudio.core import mfast_panels

    assert mfast_panels.base_for_record is not None
    # 用真实样本验证解析（缺数据时跳过）
    from conftest import REAL_CUT_ROOT, REAL_MFAST_ROOT, has_real_data
    if not has_real_data():
        pytest.skip("本机没有真实 MFAST 数据")
    from swsstudio.core.catalog import scan_workspace

    recs, _ = scan_workspace([REAL_CUT_ROOT], mfast_root=str(REAL_MFAST_ROOT))
    rec = next((r for r in recs if r.event.startswith("2023.334.16.24.BAS")
                and r.lineage == "real"), None)
    if rec is None:
        pytest.skip("样本记录不存在")
    d = mfast_panels.load_panels(rec, {"band": [2, 3]}, str(REAL_MFAST_ROOT))
    assert d and d.get("soln") is not None
    sol = d["soln"][0]
    assert 0.0 <= sol[1] <= 0.5, f"soln[1] 应是 δt（s），实际 {sol[1]}"
    assert -90.0 <= sol[2] <= 90.0, f"soln[2] 应是 φ（°），实际 {sol[2]}"