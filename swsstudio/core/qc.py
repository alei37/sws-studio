"""MFAST 结果体检：逐窗稳定性指标 + 分级 + 缓存（纯计算，无 Qt）。

体检只看 **MFAST 自己扫过的候选窗**（``.clustxy``），不重跑、不读波形：

* φ 离散（圆中位残差中位）—— 换个窗 φ 动多少；
* 生产 φ 偏离圆中位 —— MFAST 是否挑了一个「非典型」窗；
* δt 离散（MAD）与生产 δt 偏离 —— 延迟时间是否稳；
* 偏离生产 φ >30° / >60° 的窗占比 —— 极端窗、正交歧义；
* 网格里有没有生产 φ/δt、生产窗与网格是否一致 —— 口径自洽；
* 跨血缘 Δφ/Δδt —— 同一事件三条定位血缘是否一致（沿用 F7/F8）。

阈值集中在 :data:`THRESHOLDS`；分级只给「稳 / 可疑 / 不可信 / 无网格 / 无生产测量」，
不自动改任何判定或数据。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from .stability import _ang_diff, read_clustxy, summarize_windows

#: 体检算法/字段版本（改字段就 +1，旧缓存自动作废）
QC_VERSION = 4


@dataclass(frozen=True)
class QcThresholds:
    """体检阈值（可按项目口径调整；改完 QC_VERSION 不用变，缓存里记了 tag）。"""

    phi_spread_warn: float = 10.0      # °（圆中位残差中位）
    phi_spread_bad: float = 15.0
    prod_phi_dev_warn: float = 10.0    # °
    prod_phi_dev_bad: float = 20.0
    dt_spread_warn: float = 0.020      # s（MAD）
    dt_spread_bad: float = 0.050
    prod_dt_dev_warn: float = 0.020    # s
    prod_dt_dev_bad: float = 0.050
    frac_off30_warn: float = 0.40      # 偏离生产 φ >30° 的窗占比
    frac_off30_bad: float = 0.60
    frac_ortho_warn: float = 0.30      # 偏离生产 φ >60° 的窗占比
    cross_phi_warn: float = 20.0       # °（跨血缘）
    cross_dt_warn: float = 0.15        # s
    min_win_warn: int = 30
    min_valid_warn: int = 10
    null_frac_warn: float = 0.10
    null_frac_bad: float = 0.30
    #: 按 3638 条实测分布标定：p98≈0.90、p99≈0.95（median 0.21）
    frac_ddt_unc_warn: float = 0.90
    frac_ddt_unc_bad: float = 0.97

    @property
    def tag(self) -> str:
        """阈值指纹（缓存失效用）。"""
        return ("v1:" + ",".join(f"{k}={float(v):g}" for k, v in asdict(self).items()))


THRESHOLDS = QcThresholds()

#: 分级 → 中文（对话框/状态栏共用）
LEVEL_LABELS = {
    "ok": "稳",
    "warn": "可疑",
    "bad": "不可信",
    "no_data": "无网格",
    "no_prod": "无生产测量",
}

_LEVEL_RANK = {"bad": 0, "warn": 1, "no_data": 2, "ok": 3, "no_prod": 4}


@dataclass
class QcResult:
    """一条生产测量的体检结果（同时用于缓存/对话框/检查页）。"""

    record_id: str
    lineage: str
    station: str
    event: str
    period: str = ""
    record: str = ""
    grade: str = ""
    snr: float = 0.0
    phi_deg: float | None = None
    dt_s: float | None = None
    phi_err_deg: float | None = None
    dt_err_s: float | None = None
    band_lo: float | None = None
    band_hi: float | None = None
    wbeg: float | None = None
    wend: float | None = None
    # 逐窗指标
    n_win: int = 0
    phi_median: float | None = None
    phi_spread: float | None = None
    phi_max_pair: float | None = None
    prod_phi_dev: float | None = None
    dt_median: float | None = None
    dt_spread: float | None = None
    dt_max_pair: float | None = None
    prod_dt_dev: float | None = None
    frac_phi_off15: float | None = None
    frac_phi_off30: float | None = None
    frac_phi_ortho: float | None = None
    frac_ddt_unc: float | None = None
    grid_has_prod: bool | None = None
    band_ok: bool | None = None
    window_ok: bool | None = None
    # 跨血缘
    cross_phi: float | None = None
    cross_dt: float | None = None
    cross_n: int = 1
    # 结论
    level: str = "ok"
    reasons: list[str] = field(default_factory=list)
    score: float = 0.0
    clustxy_path: str = ""
    res_path: str = ""
    source: str = ""

    @property
    def level_label(self) -> str:
        return LEVEL_LABELS.get(self.level, self.level)

    @property
    def level_rank(self) -> int:
        return _LEVEL_RANK.get(self.level, 9)

    @property
    def suspicious(self) -> bool:
        return self.level in ("bad", "warn", "no_data")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["level_label"] = self.level_label
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "QcResult":
        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        clean = {k: v for k, v in (data or {}).items() if k in keys}
        clean.setdefault("reasons", [])
        return cls(**clean)


# --------------------------------------------------------------------- 分级
def _num(x) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(f) or math.isinf(f)) else f


def classify(summary: dict, cross_phi: float | None = None,
             cross_dt: float | None = None, window_ok: bool | None = None,
             thresholds: QcThresholds = THRESHOLDS) -> tuple[str, list[str], float]:
    """把逐窗指标变成 (level, reasons, score)。纯函数，不读盘。"""
    th = thresholds
    reasons: list[str] = []
    bad = warn = False

    grid_ok = summary.get("grid_has_prod")
    if grid_ok is False:
        reasons.append("网格里找不到生产 φ/δt")
        bad = True
    if summary.get("band_ok") is False:
        reasons.append("网格频带与生产频带不一致")
        bad = True
    if window_ok is False:
        reasons.append("生产窗与网格不一致")
        bad = True

    n = summary.get("n_win") or summary.get("n") or 0
    if n and n < th.min_win_warn:
        reasons.append(f"窗数 {int(n)}<{th.min_win_warn}")
        warn = True
    n_valid = summary.get("n_valid")
    if n_valid is not None and n and n_valid < th.min_valid_warn:
        reasons.append(f"有效窗 {int(n_valid)}<{th.min_valid_warn}")
        bad = True
    null_frac = _num(summary.get("null_frac"))
    if null_frac is not None:
        if null_frac > th.null_frac_bad:
            reasons.append(f"null 窗 {null_frac:.0%}>{th.null_frac_bad:.0%}")
            bad = True
        elif null_frac > th.null_frac_warn:
            reasons.append(f"null 窗 {null_frac:.0%}>{th.null_frac_warn:.0%}")
            warn = True

    ps = _num(summary.get("phi_spread"))
    if ps is not None:
        if ps > th.phi_spread_bad:
            reasons.append(f"φ离散 {ps:.1f}°>{th.phi_spread_bad:g}°")
            bad = True
        elif ps > th.phi_spread_warn:
            reasons.append(f"φ离散 {ps:.1f}°>{th.phi_spread_warn:g}°")
            warn = True

    pd = _num(summary.get("prod_phi_dev"))
    if pd is not None:
        if pd > th.prod_phi_dev_bad:
            reasons.append(f"生产φ偏离 {pd:.1f}°>{th.prod_phi_dev_bad:g}°")
            bad = True
        elif pd > th.prod_phi_dev_warn:
            reasons.append(f"生产φ偏离 {pd:.1f}°>{th.prod_phi_dev_warn:g}°")
            warn = True

    ds = _num(summary.get("dt_spread"))
    if ds is not None:
        if ds > th.dt_spread_bad:
            reasons.append(f"δt离散 {ds * 1000:.0f}ms>{th.dt_spread_bad * 1000:g}ms")
            bad = True
        elif ds > th.dt_spread_warn:
            reasons.append(f"δt离散 {ds * 1000:.0f}ms>{th.dt_spread_warn * 1000:g}ms")
            warn = True

    dd = _num(summary.get("prod_dt_dev"))
    dd_abs = abs(dd) if dd is not None else None
    if dd_abs is not None:
        if dd_abs > th.prod_dt_dev_bad:
            reasons.append(f"生产δt偏离 {dd * 1000:+.0f}ms>{th.prod_dt_dev_bad * 1000:g}ms")
            bad = True
        elif dd_abs > th.prod_dt_dev_warn:
            reasons.append(f"生产δt偏离 {dd * 1000:+.0f}ms>{th.prod_dt_dev_warn * 1000:g}ms")
            warn = True

    off30 = _num(summary.get("frac_phi_off30"))
    if off30 is not None:
        if off30 > th.frac_off30_bad:
            reasons.append(f">30°窗 {off30:.0%}>{th.frac_off30_bad:.0%}")
            bad = True
        elif off30 > th.frac_off30_warn:
            reasons.append(f">30°窗 {off30:.0%}>{th.frac_off30_warn:.0%}")
            warn = True

    ortho = _num(summary.get("frac_phi_ortho"))
    if ortho is not None and ortho > th.frac_ortho_warn:
        reasons.append(f"正交窗 {ortho:.0%}>{th.frac_ortho_warn:.0%}")
        warn = True
    unc = _num(summary.get("frac_ddt_unc"))
    if unc is not None:
        if unc > th.frac_ddt_unc_bad:
            reasons.append(f"Dδt 不可用窗 {unc:.0%}>{th.frac_ddt_unc_bad:.0%}")
            bad = True
        elif unc > th.frac_ddt_unc_warn:
            reasons.append(f"Dδt 不可用窗 {unc:.0%}>{th.frac_ddt_unc_warn:.0%}")
            warn = True

    xp = _num(cross_phi)
    if xp is not None and xp > th.cross_phi_warn:
        reasons.append(f"跨血缘 Δφ {xp:.0f}°>{th.cross_phi_warn:g}°")
        warn = True
    xd = _num(cross_dt)
    if xd is not None and xd > th.cross_dt_warn:
        reasons.append(f"跨血缘 Δδt {xd * 1000:.0f}ms>{th.cross_dt_warn * 1000:g}ms")
        warn = True

    # 连续严重度：用于同一级内排序；透明、可复算
    parts = [
        (ps or 0.0) / th.phi_spread_bad,
        (pd or 0.0) / th.prod_phi_dev_bad,
        (ds or 0.0) / th.dt_spread_bad,
        (dd_abs or 0.0) / th.prod_dt_dev_bad,
        (off30 or 0.0) / th.frac_off30_bad,
        (ortho or 0.0) / th.frac_ortho_warn,
        (null_frac or 0.0) / th.null_frac_bad,
        (unc or 0.0) / th.frac_ddt_unc_bad,
        (xp or 0.0) / th.cross_phi_warn,
        (xd or 0.0) / th.cross_dt_warn,
    ]
    score = float(max(parts)) if parts else 0.0
    if bad:
        score += 1.0
    elif warn:
        score += 0.5
    level = "bad" if bad else ("warn" if warn else "ok")
    return level, reasons, round(score, 4)


# --------------------------------------------------------------------- 单条
def band_from_record(record: str | None) -> tuple[float, float] | None:
    """从 ``...0.2-3.fb3`` 解析滤波带；解析不了返回 None。"""
    import re
    m = re.search(r"\.(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\.", record or "")
    if not m:
        return None
    try:
        return (float(m.group(1)), float(m.group(2)))
    except ValueError:
        return None


def _window_ok(rows: list[dict], wbeg: float | None, wend: float | None,
               phi: float | None, dt: float | None) -> bool | None:
    """生产窗是否在网格里、且同窗 φ/δt 与生产表一致。"""
    if wbeg is None or wend is None or phi is None or dt is None or not rows:
        return None
    near = min(rows, key=lambda r: abs(float(r["wbeg"]) - float(wbeg))
               + abs(float(r["wend"]) - float(wend)))
    if abs(float(near["wbeg"]) - float(wbeg)) > 0.005 or abs(float(near["wend"]) - float(wend)) > 0.005:
        return False
    try:
        return (_ang_diff(float(near["phi"]), float(phi)) <= 0.01
                and abs(float(near["dt"]) - abs(float(dt))) <= 1e-4)
    except (TypeError, ValueError, KeyError):
        return None


def analyze_target(rec, table_row: dict | None, entry,
                   cross: tuple[float | None, float | None] | None = None,
                   thresholds: QcThresholds = THRESHOLDS,
                   grid_rows: list[dict] | None = None) -> QcResult:
    """一条记录的完整体检（不读波形；只读该条的 `.clustxy`）。

    ``table_row`` 是 ``best_row(rec)``（``source == "prod_ab"``）；``entry`` 是
    :class:`core.production.ProductionEntry`；任缺一项就返回明确状态。
    """
    base = dict(
        record_id=getattr(rec, "id", ""),
        lineage=getattr(rec, "lineage", "") or "",
        station=getattr(rec, "station", "") or "",
        event=getattr(rec, "event", "") or "",
        period=getattr(rec, "period", "") or "",
    )
    if not table_row or table_row.get("source") != "prod_ab":
        return QcResult(**base, level="no_prod", reasons=["不在生产表（无 A/B 生产测量）"],
                        score=0.0)
    phi = _num(table_row.get("phi_deg"))
    dt = _num(table_row.get("dt_s"))
    dt = abs(dt) if dt is not None else None
    base.update(
        record=getattr(entry, "record", "") if entry is not None else "",
        grade=str(table_row.get("grade", "") or ""),
        snr=_num(table_row.get("snr")) or 0.0,
        phi_deg=phi, dt_s=dt,
        phi_err_deg=_num(table_row.get("phi_err_deg")),
        dt_err_s=_num(table_row.get("dt_err_s")),
        clustxy_path=getattr(entry, "clustxy_path", "") if entry is not None else "",
        res_path=getattr(entry, "res_path", "") if entry is not None else "",
    )
    if entry is not None:
        base.update(band_lo=getattr(entry, "band_lo", None),
                    band_hi=getattr(entry, "band_hi", None),
                    wbeg=getattr(entry, "wbeg", None),
                    wend=getattr(entry, "wend", None),
                    source=getattr(entry, "source", "") or "")
    if entry is None or not getattr(entry, "has_grid", False):
        return QcResult(**base, level="no_data",
                        reasons=["没有 .clustxy（无法评估窗稳定性）"], score=0.0)

    rows = (list(grid_rows) if grid_rows is not None
            else read_clustxy(str(entry.clustxy_path)))
    if not rows:
        return QcResult(**base, level="no_data",
                        reasons=[".clustxy 为空/格式坏"], score=0.0)
    summary = summarize_windows(rows, phi, dt,
                                prod_window=((entry.wbeg, entry.wend)
                                             if entry.wbeg is not None and entry.wend is not None
                                             else None),
                                prod_band=entry.band,
                                grid_band=band_from_record(entry.record))
    win_ok = _window_ok(rows, entry.wbeg, entry.wend, phi, dt)
    xp, xd = (None, None) if cross is None else cross
    level, reasons, score = classify(summary, xp, xd, win_ok, thresholds)
    if entry.wbeg is None or entry.wend is None or entry.band is None:
        # 没有生产窗/频带 ⇒ 不能把当前窗冒充生产窗；这是映射/数据问题，不能判稳
        level = "bad"
        reasons = ["缺生产窗/频带（不能对比目标函数面）"] + reasons
        score = max(score, 1.5)
    base.update(
        n_win=int(summary.get("n_win") or summary.get("n") or 0),
        phi_median=summary.get("phi_median"),
        phi_spread=summary.get("phi_spread"),
        phi_max_pair=summary.get("phi_max_pair"),
        prod_phi_dev=summary.get("prod_phi_dev"),
        dt_median=summary.get("dt_median"),
        dt_spread=summary.get("dt_spread"),
        dt_max_pair=summary.get("dt_max_pair"),
        prod_dt_dev=summary.get("prod_dt_dev"),
        frac_phi_off15=summary.get("frac_phi_off15"),
        frac_phi_off30=summary.get("frac_phi_off30"),
        frac_phi_ortho=summary.get("frac_phi_ortho"),
        frac_ddt_unc=summary.get("frac_ddt_unc"),
        grid_has_prod=summary.get("grid_has_prod"),
        band_ok=summary.get("band_ok"),
        window_ok=win_ok,
        cross_phi=xp, cross_dt=xd,
        cross_n=2 if (xp is not None or xd is not None) else 1,
        level=level, reasons=reasons, score=score,
    )
    return QcResult(**base)


def analyze_rows(rows: list[dict], prod_phi: float | None,
                 prod_dt: float | None) -> dict:
    """只算逐窗指标（CLI/测试用；不碰文件）。"""
    return summarize_windows(rows, prod_phi, prod_dt)


def cross_max(group: Iterable[dict]) -> tuple[float | None, float | None]:
    """同一 (台站, 期, 事件) 的三条血缘 → 两两最大 Δφ / Δδt。"""
    vals: list[tuple[float, float]] = []
    for row in group:
        phi = _num(row.get("phi_deg"))
        dt = _num(row.get("dt_s"))
        if phi is None or dt is None:
            continue
        vals.append((phi, abs(dt)))
    if len(vals) < 2:
        return None, None
    dphi = 0.0
    ddt = 0.0
    for i, (p1, d1) in enumerate(vals):
        for p2, d2 in vals[i + 1:]:
            dphi = max(dphi, _ang_diff(p1, p2))
            ddt = max(ddt, abs(d1 - d2))
    return float(dphi), float(ddt)


# --------------------------------------------------------------------- 缓存
class QcCache:
    """`~/.cache/swsstudio/qc_v1_<namespace>_<tablehash>.json`（原子写）。"""

    def __init__(self, cfg, thresholds: QcThresholds = THRESHOLDS,
                 namespace: str = "gui"):
        self.cfg = cfg
        self.thresholds = thresholds
        self.namespace = namespace
        self.entries: dict[str, dict] = {}
        self._path = self._make_path()
        self._loaded = False

    def _make_path(self) -> Path:
        try:
            table = Path(self.cfg.effective_table_tsv())
            st = table.stat()
            fingerprint = f"{st.st_size:x}-{st.st_mtime_ns:x}"
        except Exception:  # noqa: BLE001
            fingerprint = "missing"
        cache_dir = Path(getattr(self.cfg, "cache_dir", "") or ".")
        return cache_dir / f"qc_v{QC_VERSION}_{self.namespace}_{fingerprint}.json"

    def load(self) -> dict[str, dict]:
        if self._loaded:
            return self.entries
        self._loaded = True
        path = self._path
        if not path.is_file():
            return self.entries
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("version") != QC_VERSION:
                return self.entries
            if raw.get("thresholds") != self.thresholds.tag:
                return self.entries
            entries = raw.get("entries") or {}
            if isinstance(entries, dict):
                self.entries = entries
        except (OSError, ValueError):
            self.entries = {}
        return self.entries

    @staticmethod
    def _file_meta(path: str) -> list:
        try:
            st = Path(path).stat()
            return [os.path.abspath(path), st.st_mtime_ns, st.st_size]
        except OSError:
            return []

    def get(self, record_id: str, clustxy_path: str,
            cross: tuple[float | None, float | None] | None = None) -> QcResult | None:
        raw = self.load().get(record_id)
        if not raw:
            return None
        meta = raw.get("_file") or []
        now = self._file_meta(clustxy_path) if clustxy_path else []
        if meta != now or not now:
            return None
        # 跨血缘变了 ⇒ level/reasons 要重算，别拿旧结论（v0.18 修）
        old_cross = raw.get("_cross")
        new_cross = None if cross is None else [cross[0], cross[1]]
        if old_cross != new_cross:
            return None
        data = dict(raw)
        for key in ("_file", "_cross"):
            data.pop(key, None)
        try:
            return QcResult.from_dict(data)
        except TypeError:
            return None

    def put(self, result: QcResult, clustxy_path: str,
            cross: tuple[float | None, float | None] | None = None) -> None:
        data = result.to_dict()
        data["_file"] = self._file_meta(clustxy_path) if clustxy_path else []
        data["_cross"] = None if cross is None else [cross[0], cross[1]]
        self.entries[result.record_id] = data

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = {"version": QC_VERSION, "thresholds": self.thresholds.tag,
                    "entries": self.entries}
            tmp = self._path.with_suffix(self._path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError:
            return


def summarize_counts(results: Iterable[QcResult]) -> dict:
    counts = {k: 0 for k in LEVEL_LABELS}
    for r in results:
        counts[r.level] = counts.get(r.level, 0) + 1
    counts["suspicious"] = counts.get("bad", 0) + counts.get("warn", 0) + counts.get("no_data", 0)
    counts["total"] = sum(counts.get(k, 0) for k in LEVEL_LABELS)
    return counts


__all__ = [
    "QC_VERSION", "QcThresholds", "THRESHOLDS", "LEVEL_LABELS",
    "QcResult", "classify", "analyze_target", "analyze_rows",
    "cross_max", "QcCache", "summarize_counts",
]
