"""窗口稳定性视图：φ/δt 随候选窗的散布 + 统计摘要。

为什么有这个部件
----------------
MFAST 每条记录会扫 75 个候选窗（5 起点 × 15 终点），EV 扰动扫窗会算 15 个窗。
审核人真正要判断的是「换个窗结果动多少」—— 本部件把每个候选窗的
(窗起点, 窗终点, φ, Dφ, δt, Dδt) 画成散点，并给出统计摘要
（φ 圆中位 / 离散中位 / 两两最大差、δt 中位 / 离散、与生产解的偏离）。

- 上图：x = 窗起点 wbeg (s)，y = φ (°) —— 起点位置变了，φ 动多少；
- 下图：x = 窗终点 wend (s)，y = δt (s) —— 终点位置变了，δt 动多少；
- summary 里有 ``prod_phi`` / ``prod_dt`` 时画一条红色虚线 = 生产解。

数据形状（core 层算好传进来；**本部件不 import** ``core.stability``）：

- ``rows``：``[{'i','wbeg','wend','phi','dphi','dt','ddt'}, ...]``，缺失值可为 None；
- ``summary``：统计 dict，键都可能缺（用 ``.get`` 取，缺了不报错）。

单位约定：``wbeg``/``wend``/``dt``/``dt_*``/``prod_dt``/``prod_dt_dev`` 是**秒**；
``phi``/``dphi``/``phi_*``/``prod_phi``/``prod_phi_dev`` 是**度**。
显示时 δt 一律换算成 ms。
"""
from __future__ import annotations

import math
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .. import theme as T
from .hint_label import HintLabel

#: 无数据时的占位文字
EMPTY_TEXT = "（无窗口稳定性数据）"

pg.setConfigOptions(antialias=True, background=T.BG2, foreground=T.FG_DIM)


def _num(v: Any) -> float | None:
    """把可能是 None / 字符串 / NaN 的值变成 float；不行就返回 None。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _fmt_deg(v: Any) -> str:
    """角度：1 位小数。"""
    f = _num(v)
    return "—" if f is None else f"{f:.1f}°"


def _fmt_ms(v: Any) -> str:
    """秒 → 毫秒（0 位小数）。"""
    f = _num(v)
    return "—" if f is None else f"{f * 1000.0:.0f} ms"


def _tip_phi(x: float, y: float, data: Any) -> str:
    """φ 图散点的 tooltip：窗止 / δt / Dφ。"""
    d = data if isinstance(data, dict) else {}
    wend = _num(d.get("wend"))
    dt = _num(d.get("dt"))
    dphi = _num(d.get("dphi"))
    lines = [f"φ = {float(y):.1f}°"]
    lines.append("窗止 = —" if wend is None else f"窗止 = {wend:.2f} s")
    lines.append("δt = —" if dt is None else f"δt = {dt * 1000.0:.0f} ms")
    lines.append("Dφ = —" if dphi is None else f"Dφ = {dphi:.1f}°")
    return "\n".join(lines)


def _tip_dt(x: float, y: float, data: Any) -> str:
    """δt 图散点的 tooltip：窗起 / φ / Dδt。"""
    d = data if isinstance(data, dict) else {}
    wbeg = _num(d.get("wbeg"))
    phi = _num(d.get("phi"))
    ddt = _num(d.get("ddt"))
    lines = [f"δt = {float(y) * 1000.0:.0f} ms"]
    lines.append("窗起 = —" if wbeg is None else f"窗起 = {wbeg:.2f} s")
    lines.append("φ = —" if phi is None else f"φ = {phi:.1f}°")
    lines.append("Dδt = —" if ddt is None else f"Dδt = {ddt * 1000.0:.0f} ms")
    return "\n".join(lines)


class StabilityPanel(QWidget):
    """窗口稳定性视图：上=φ 对窗起点的散布，下=δt 对窗终点的散布 + 统计摘要。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._summary: dict = {}
        self._source: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(2)

        self.glw = pg.GraphicsLayoutWidget()
        layout.addWidget(self.glw, 1)

        # ---------------- 上图：φ ~ 窗起点
        self.p_phi = self.glw.addPlot(row=0, col=0, title="φ 随窗起点散布")
        # ---------------- 下图：δt ~ 窗终点
        self.p_dt = self.glw.addPlot(row=1, col=0, title="δt 随窗终点散布")
        for plot, xlabel, ylabel in (
            (self.p_phi, "窗起点 wbeg (s)", "φ (°)"),
            (self.p_dt, "窗终点 wend (s)", "δt (s)"),
        ):
            plot.showGrid(x=True, y=True, alpha=0.12)
            plot.setMenuEnabled(False)
            plot.setLabel("bottom", xlabel, color=T.FG_DIM)
            plot.setLabel("left", ylabel, color=T.FG_DIM)
            plot.getAxis("left").setWidth(62)
            # 纵轴就是「度 / 秒」本身 ⇒ 别让 pyqtgraph 加 SI 前缀（0.28 会显示成 "280 m"）
            plot.getAxis("left").enableAutoSIPrefix(False)
            # 底轴标签：pyqtgraph 把标签画在轴框**外侧**（底部往下 5 px），而固定轴高时
            # 并不会自动给标签留位（与文档说的不一致）⇒ 手动留够「刻度字 + 标签字」的高度，
            # 否则窄面板里标签会压在刻度数字上。
            plot.getAxis("bottom").setHeight(34)
        # 行距要容得下上幅图探出来的轴标签，否则会压到下一幅图的标题
        self.glw.ci.layout.setSpacing(20)

        # 散点（φ 用快波色、δt 用慢波色，与波形面板一致）
        self.scatter_phi = pg.ScatterPlotItem(size=8, pen=pg.mkPen(T.BG2, width=0.6),
                                              brush=pg.mkBrush(T.COLOR_FAST))
        self.p_phi.addItem(self.scatter_phi)
        self.scatter_dt = pg.ScatterPlotItem(size=8, pen=pg.mkPen(T.BG2, width=0.6),
                                             brush=pg.mkBrush(T.COLOR_SLOW))
        self.p_dt.addItem(self.scatter_dt)

        # 生产解参考线（红色虚线）
        self.prod_phi_line = pg.InfiniteLine(angle=0, movable=False,
                                             pen=pg.mkPen(T.BAD, width=1.2, style=Qt.DashLine))
        self.prod_dt_line = pg.InfiniteLine(angle=0, movable=False,
                                            pen=pg.mkPen(T.BAD, width=1.2, style=Qt.DashLine))
        self.prod_phi_line.setZValue(10)
        self.prod_dt_line.setZValue(10)
        self.p_phi.addItem(self.prod_phi_line)
        self.p_dt.addItem(self.prod_dt_line)

        # 空态提示文字（画在图中央）
        self.empty_phi_text = pg.TextItem(EMPTY_TEXT, color=T.FG_DIM, anchor=(0.5, 0.5))
        self.empty_dt_text = pg.TextItem(EMPTY_TEXT, color=T.FG_DIM, anchor=(0.5, 0.5))
        self.p_phi.addItem(self.empty_phi_text)
        self.p_dt.addItem(self.empty_dt_text)
        self.p_phi.getViewBox().sigRangeChanged.connect(self._recenter_placeholders)
        self.p_dt.getViewBox().sigRangeChanged.connect(self._recenter_placeholders)

        # 统计摘要（多行）
        self.summary_label = HintLabel("")
        self.summary_label.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")
        layout.addWidget(self.summary_label)

        self.clear()
        self.restyle()

    # ------------------------------------------------------------------
    # 数据
    # ------------------------------------------------------------------
    def set_data(self, rows: list[dict], summary: dict, source: str = "") -> None:
        """填数据。

        rows：每行 ``{'i','wbeg','wend','phi','dphi','dt','ddt'}``（缺失值可为 None）。
        summary：统计 dict，可能有这些键（缺了不报错）：
            n, n_null, null_frac, phi_median, phi_spread, phi_max_pair,
            dt_median, dt_spread, dt_max_pair, prod_phi, prod_dt,
            prod_phi_dev, prod_dt_dev
        source：来源文字，如 "MFAST .clustxy（自带 75 窗网格）" 或
            "EV 扰动扫窗（自算 15 窗）"。
        """
        self._rows = list(rows or [])
        self._summary = dict(summary or {})
        self._source = source or ""

        phi_x: list[float] = []
        phi_y: list[float] = []
        phi_d: list[dict] = []
        dt_x: list[float] = []
        dt_y: list[float] = []
        dt_d: list[dict] = []
        for row in self._rows:
            row = row if isinstance(row, dict) else {}
            wbeg = _num(row.get("wbeg"))
            wend = _num(row.get("wend"))
            phi = _num(row.get("phi"))
            dt = _num(row.get("dt"))
            dphi = _num(row.get("dphi"))
            ddt = _num(row.get("ddt"))
            if wbeg is not None and phi is not None:
                phi_x.append(wbeg)
                phi_y.append(phi)
                phi_d.append({"wend": wend, "dt": dt, "dphi": dphi})
            if wend is not None and dt is not None:
                dt_x.append(wend)
                dt_y.append(dt)
                dt_d.append({"wbeg": wbeg, "phi": phi, "ddt": ddt})

        self.scatter_phi.setData(phi_x, phi_y, data=phi_d, hoverable=True, tip=_tip_phi)
        self.scatter_dt.setData(dt_x, dt_y, data=dt_d, hoverable=True, tip=_tip_dt)

        # 生产解参考线
        prod_phi = _num(self._summary.get("prod_phi"))
        prod_dt = _num(self._summary.get("prod_dt"))
        self._set_ref_line(self.prod_phi_line, prod_phi)
        self._set_ref_line(self.prod_dt_line, prod_dt)

        # 纵轴范围：把生产解一起算进去（否则参考线可能落在视野外）
        self._set_y_range(self.p_phi, phi_y, prod_phi, min_span=1.0)
        self._set_y_range(self.p_dt, dt_y, prod_dt, min_span=0.02)

        self.empty_phi_text.setVisible(not phi_x)
        self.empty_dt_text.setVisible(not dt_x)
        self._recenter_placeholders()

        self._set_summary_text(self._summary_text())

    # ------------------------------------------------------------------
    def clear(self) -> None:
        """清空图形与统计文字（显示占位提示）。"""
        self._rows = []
        self._summary = {}
        self._source = ""
        self.scatter_phi.setData([], [])
        self.scatter_dt.setData([], [])
        self.prod_phi_line.setVisible(False)
        self.prod_dt_line.setVisible(False)
        self.empty_phi_text.setVisible(True)
        self.empty_dt_text.setVisible(True)
        self._set_summary_text("")
        self._recenter_placeholders()

    # ------------------------------------------------------------------
    def restyle(self) -> None:
        """按当前主题重上色（切换浅色/深色主题时由 Lead 调用）。

        QSS 管不到 pyqtgraph 画布 ⇒ 背景/轴/散点/参考线都要自己设。
        """
        self.glw.setBackground(T.BG2)
        for plot in (self.p_phi, self.p_dt):
            for name in ("left", "bottom", "top"):
                ax = plot.getAxis(name)
                if ax is None:
                    continue
                ax.setPen(pg.mkPen(T.GRID))
                ax.setTextPen(pg.mkPen(T.FG_DIM))
        self.scatter_phi.setBrush(pg.mkBrush(T.COLOR_FAST))
        self.scatter_phi.setPen(pg.mkPen(T.BG2, width=0.6))
        self.scatter_dt.setBrush(pg.mkBrush(T.COLOR_SLOW))
        self.scatter_dt.setPen(pg.mkPen(T.BG2, width=0.6))
        self.prod_phi_line.setPen(pg.mkPen(T.BAD, width=1.2, style=Qt.DashLine))
        self.prod_dt_line.setPen(pg.mkPen(T.BAD, width=1.2, style=Qt.DashLine))
        self.empty_phi_text.setColor(T.FG_DIM)
        self.empty_dt_text.setColor(T.FG_DIM)
        self.summary_label.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")

    # ------------------------------------------------------------------
    # 内部小工具
    # ------------------------------------------------------------------
    def has_data(self) -> bool:
        """当前有没有画上散点。"""
        return bool(len(self.scatter_phi.getData()[0]) or len(self.scatter_dt.getData()[0]))

    def _set_ref_line(self, line: pg.InfiniteLine, value: float | None) -> None:
        if value is None:
            line.setVisible(False)
            return
        line.setPos(float(value))
        line.setVisible(True)

    @staticmethod
    def _set_y_range(plot: pg.PlotItem, ys: list[float], extra: float | None,
                     min_span: float) -> None:
        """按数据 + 生产解设定纵轴范围（不用自动范围，免得参考线被切掉）。"""
        vals = list(ys)
        if extra is not None:
            vals.append(float(extra))
        if not vals:
            return
        lo, hi = min(vals), max(vals)
        span = hi - lo
        if span < min_span:                       # 点太少/全重合 ⇒ 给个最小跨度
            mid = 0.5 * (lo + hi)
            lo, hi = mid - 0.5 * min_span, mid + 0.5 * min_span
            span = min_span
        pad = 0.08 * span
        plot.setYRange(lo - pad, hi + pad, padding=0)

    def _recenter_placeholders(self, *args) -> None:
        """占位文字跟着视图范围挪到中央。"""
        for plot, item in ((self.p_phi, self.empty_phi_text), (self.p_dt, self.empty_dt_text)):
            if not item.isVisible():
                continue
            vr = plot.getViewBox().viewRange()
            item.setPos((vr[0][0] + vr[0][1]) / 2.0, (vr[1][0] + vr[1][1]) / 2.0)

    def _set_summary_text(self, text: str) -> None:
        """写统计摘要（多行；HintLabel 默认只算一行高 ⇒ 手动给足高度）。"""
        self.summary_label.setText(text)
        fm = self.summary_label.fontMetrics()
        nlines = (text.count("\n") + 1) if text else 1
        self.summary_label.setMinimumHeight(fm.height() * nlines + 2)

    def _summary_text(self) -> str:
        """统计摘要的文字（φ 1 位小数、δt 用 ms）。"""
        s = self._summary
        n = _num(s.get("n"))
        n_null = _num(s.get("n_null"))
        head = "窗口数 n = —" if n is None else f"窗口数 n = {int(n)}"
        if n_null is not None:
            head += f"（null {int(n_null)}"
            frac = _num(s.get("null_frac"))
            if frac is None and n:
                frac = n_null / n
            if frac is not None:
                head += f"，{frac * 100.0:.0f}%"
            head += "）"
        lines = [head]
        lines.append(
            "φ 圆中位 {} · 离散中位 {} · 两两最大差 {}".format(
                _fmt_deg(s.get("phi_median")), _fmt_deg(s.get("phi_spread")),
                _fmt_deg(s.get("phi_max_pair"))))
        lines.append("δt 中位 {} · 离散 {}".format(
            _fmt_ms(s.get("dt_median")), _fmt_ms(s.get("dt_spread"))))
        prod_phi = _num(s.get("prod_phi"))
        prod_dt = _num(s.get("prod_dt"))
        lines.append("生产解：φ {} · δt {}（偏离：φ {} · δt {}）".format(
            _fmt_deg(prod_phi), _fmt_ms(prod_dt),
            _fmt_deg(s.get("prod_phi_dev")), _fmt_ms(s.get("prod_dt_dev"))))
        if self._source:
            lines.append(f"来源：{self._source}")
        return "\n".join(lines)
