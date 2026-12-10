"""核心数据模型（无 Qt 依赖，可独立测试）。

设计原则
--------
* 所有 UI 与 IO 都只交换这些 dataclass / dict，方便未来替换视图或数据源。
* 测量结果 ``Measurement`` 只带标量与小型数组；大数组放 ``artifacts``（内存缓存）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import numpy as np

COMPONENTS = ("e", "n", "z")

# 人工判定状态
DECISION_PENDING = "pending"
DECISION_PASS = "pass"
DECISION_FAIL = "fail"
DECISION_FLAG = "flag"
#: 波峰与波谷对齐 ⇒ 半个周期跳跃（不是合格；独立记一档，便于统计）
DECISION_CYCLE = "cycle"
DECISIONS = (DECISION_PENDING, DECISION_PASS, DECISION_FAIL, DECISION_FLAG,
             DECISION_CYCLE)
DECISION_LABELS = {
    DECISION_PENDING: "待判定",
    DECISION_PASS: "合格",
    DECISION_FAIL: "不合格",
    DECISION_FLAG: "待复核",
    DECISION_CYCLE: "半周期跳跃",
}




def mfast_row_rank(row: dict) -> tuple:
    """生产重选规则的排序键：**AB 优先（A 与 B 同级）→ SNR 最大 → |Dfast| 最小**。

    ⚠ A 与 B **同级**（不是「A 优先于 B」）：生产脚本
    `scripts/mfast_snr_reselect.py` 的 pick() 用 key = (is_AB, snr, -|dfast|) 取 max。
    早期版本按评级字母排序（A<B<C<D），会在「同记录既有 ACl 又有 BCl」时
    取到**不是生产表那一条** ⇒ 面板数字与生产表对不上（审核锚点就废了）。
    用 max() 取最大 ⇒ 调用方别反着排。
    """
    grade = str(row.get("grade", "") or "").strip().upper()
    is_ab = 1 if grade[:1] in ("A", "B") else 0
    try:
        snr = float(row.get("snr") or 0.0)
    except (TypeError, ValueError):
        snr = 0.0
    try:
        dfast = abs(float(row.get("dfast_deg", row.get("phi_err_deg", row.get("dfast"))) or 0.0))
    except (TypeError, ValueError):
        dfast = 0.0
    return (is_ab, snr, -dfast)


def fold180(deg: float) -> float:
    """把角度折到 [0, 180)（轴向角，自正北顺时针）。"""
    return float(deg) % 180.0


def fold_pm90(deg: float) -> float:
    """把角度折到 (-90, 90]（有符号快轴/残差）。"""
    x = (float(deg) + 90.0) % 180.0 - 90.0
    return 90.0 if x == -90.0 else x


@dataclass
class Record:
    """一条三分量记录（一个事件 × 一个台站）。"""

    id: str
    station: str
    basename: str
    paths: dict[str, Path]
    event: str = ""
    lineage: str = ""
    period: str = ""
    s_pick: Optional[float] = None
    meta: dict[str, Any] = field(default_factory=dict)
    mfast: Optional[dict[str, Any]] = None   # 来自历史 .summ 的参考测量
    source: str = ""

    def path(self, comp: str) -> Path:
        return Path(self.paths[comp])

    @property
    def label(self) -> str:
        return f"{self.station} · {self.event}"


@dataclass
class Waveform:
    """等采样率三分量波形（相对文件起点，秒）。"""

    fs: float
    e: np.ndarray
    n: np.ndarray
    z: np.ndarray
    t0: float = 0.0
    sac_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def npts(self) -> int:
        return int(len(self.e))

    @property
    def t(self) -> np.ndarray:
        return self.t0 + np.arange(self.npts, dtype=float) / self.fs

    @property
    def duration(self) -> float:
        return self.npts / self.fs

    def sliced(self, i0: int, i1: int) -> "Waveform":
        return Waveform(
            fs=self.fs,
            e=self.e[i0:i1], n=self.n[i0:i1], z=self.z[i0:i1],
            t0=self.t0 + i0 / self.fs, sac_meta=dict(self.sac_meta),
        )


def iso_now() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Measurement:
    """一次测量结果（一个程序/口径 × 一个窗）。"""

    engine: str
    variant: str = ""
    mode: str = "manual"
    status: str = "ok"           # ok | null | no_measure | error
    phi_deg: Optional[float] = None
    dt_s: Optional[float] = None
    window: tuple[float, float] = (0.0, 0.0)
    band: tuple[float, float] = (0.0, 0.0)
    quality: dict[str, float] = field(default_factory=dict)
    grade: str = ""
    note: str = ""
    runtime_s: float = 0.0
    created_at: str = ""
    artifacts: dict[str, Any] = field(default_factory=dict)

    @property
    def is_ok(self) -> bool:
        return self.status == "ok" and self.phi_deg is not None and self.dt_s is not None

    @property
    def phi_folded(self) -> Optional[float]:
        return None if self.phi_deg is None else fold180(self.phi_deg)

    @property
    def sigma_phi(self) -> Optional[float]:
        v = self.quality.get("sigma_phi_deg")
        return None if v is None else float(v)

    @property
    def sigma_dt_ms(self) -> Optional[float]:
        v = self.quality.get("sigma_dt_s")
        return None if v is None else float(v) * 1000.0

    def summary(self) -> str:
        if not self.is_ok:
            return f"{self.engine}/{self.variant}: {self.status}"
        return (
            f"{self.engine}/{self.variant}: φ={self.phi_folded:.0f}° δt={self.dt_s * 1000:.0f} ms"
        )


@dataclass
class Review:
    """人工判定记录。"""

    record_id: str
    decision: str = DECISION_PENDING
    comment: str = ""
    reviewer: str = "ljl"
    updated_at: str = field(default_factory=iso_now)


@dataclass
class Workspace:
    """数据工作区（只描述，不加载）。"""

    root: Path
    name: str = ""
    records: list[Record] = field(default_factory=list)
    engine_ids: tuple[str, ...] = ()
    notes: str = ""


def axial_std(deg_values: list[float]) -> float:
    """轴向角（mod 180）的标准差：折到 ±90 的残差 SD（禁止 sin/cos 半圆平均）。"""
    vals = np.asarray([fold_pm90(v) for v in deg_values if v is not None and not math.isnan(v)],
                      dtype=float)
    if vals.size < 2:
        return float("nan")
    return float(np.std(vals, ddof=1))
