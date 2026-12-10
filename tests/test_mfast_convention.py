"""与真实 MFAST 输出对拍：慢轴符号/对齐方向必须与 .ss/.ssc 一致。

这条测试是 v0.33.0 的“信任补丁”：之前只用合成波验证 _align，而合成波按
我们自己的错误符号构造 ⇒ 测试通过但图是峰对谷。这里直接拿 MFAST 写的
.sf/.ss/.ssc 做权威口径（机器上没有该数据时跳过）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from swsstudio.core.sacio import read_sac
from swsstudio.core.history import _align

MF = Path("/mnt/wdblue3t/mfast_in/nlloc/BAS")
BASE = MF / "2023.334.16.24.BAS.2-3.fb1"


SF, SS, SSC = (Path(str(BASE) + ext) for ext in (".sf", ".ss", ".ssc"))


@pytest.mark.skipif(not SF.exists(), reason="本机无 MFAST 输出")
def test_align_matches_mfast_ss_and_ssc():
    e, fs, _ = read_sac(Path(str(BASE) + ".e"))
    n, _, _ = read_sac(Path(str(BASE) + ".n"))
    sf = np.loadtxt(SF)
    ss = np.loadtxt(SS)
    ssc = np.loadtxt(SSC)
    fast, slow, adv, _e_rec, _n_rec = _align(
        e - e.mean(), n - n.mean(), 23.0, 0.065, fs)
    t = np.arange(len(e)) / fs

    def corr(x, y):
        return float(np.corrcoef(np.interp(sf[:, 0], t, x), y)[0, 1])

    assert corr(fast, sf[:, 1]) > 0.99
    assert corr(slow, ss[:, 1]) > 0.99      # 慢轴符号必须与 MFAST 一致
    assert corr(adv, ssc[:, 1]) > 0.99      # 校正后必须与 MFAST 同相
