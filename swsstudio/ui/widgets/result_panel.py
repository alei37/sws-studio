"""结果可视化面板：质点运动 / 快慢波对齐 / λ² 目标函数 / 测量列表。"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.models import Measurement
from .. import theme as T
from .hint_label import HintLabel

try:  # 稳定性面板（检查 MFAST 模式）；缺失时退化成空页签（不炸）
    from .stability_panel import StabilityPanel
except Exception:  # pragma: no cover - 只有组件没装上才会走
    StabilityPanel = None

pg.setConfigOptions(antialias=True, background=T.BG2, foreground=T.FG_DIM)

FS_HINT = ("与 MFAST plot_fs 一致：fast 实线、slow 蓝虚线，纵轴按共同比例缩到 ±1；"
           "对齐后 slow(δt 校正) 与 fast 同相 ⇒ 快慢波分离可信；90° 模糊时 φ 相差 90° 而 δt 变号。")
FS_HINT_EMPTY = "（空白：当前记录还没有成功的测量 —— 按 Space 测量，或等自动 EV 完成后显示）"
FS_HINT_NODATA = "（空白：这条测量没有快/慢波分量 —— 测量失败或 null 测量；看「测量」页签的原因）"
MOTION_HINT = ("fast–slow 平面（与 MFAST pm 一致）；颜色由深到亮表示时间先后。"
               "校正后应接近一条直线（若单层各向异性假设成立）。")
MOTION_HINT_EMPTY = "（空白：当前记录还没有成功的测量 —— 按 Space 测量，或等自动 EV 完成后显示）"

#: 质点运动配色缓存（按唯一 RGB 值）—— 一个测量几千个点，别每次新建 QColor
_COLOR_CACHE: dict[tuple[int, int, int], "pg.QtGui.QColor"] = {}


def _style(plot: pg.PlotItem, xlabel: str = "", ylabel: str = "") -> None:
    plot.showGrid(x=True, y=True, alpha=0.1)
    plot.setMenuEnabled(False)
    if xlabel:
        plot.setLabel("bottom", xlabel)
    if ylabel:
        plot.setLabel("left", ylabel)
    plot.getAxis("left").setWidth(40)


#: 256 级固定颜色查表（v0.21.2：不再每个采样点新建 QColor）
_MOTION_LUT: list = []


def _motion_lut():
    if not _MOTION_LUT:
        for i in range(256):
            f = i / 255.0
            _MOTION_LUT.append(pg.mkColor(int(60 + 180 * f),
                                          int(170 - 90 * f),
                                          int(240 - 140 * f)))
    return _MOTION_LUT


class MotionPlot(pg.PlotItem):
    """E–N 质点运动，按时间着色。"""

    def __init__(self):
        super().__init__()
        self.showGrid(x=True, y=True, alpha=0.1)
        self.setMenuEnabled(False)
        self.setLabel("bottom", "slow rel. amp.")
        self.setLabel("left", "fast rel. amp.")
        self.getAxis("top").setVisible(False)
        self.getAxis("right").setVisible(False)
        self.showAxis("bottom")
        self.showAxis("left")
        self.getAxis("left").setWidth(34)
        self.getAxis("bottom").setHeight(28)
        self.setAspectLocked(True)
        self.setMouseEnabled(x=False, y=False)     # 固定 ±1 视口，避免滚轮把质点运动压扁
        self.scatter = pg.ScatterPlotItem(size=4, pen=None)
        self.addItem(self.scatter)
        self.curve = self.plot([], [], pen=pg.mkPen(T.ACCENT, width=1))
        self.disableAutoRange()
        self.setXRange(-1.1, 1.1, padding=0)
        self.setYRange(-1.1, 1.1, padding=0)

    def set_motion(self, e: np.ndarray, n: np.ndarray) -> None:
        if e is None or n is None or len(e) == 0:
            self.scatter.setData([], [])
            self.curve.setData([], [])
            return
        m = max(np.max(np.abs(e)), np.max(np.abs(n)), 1e-12)
        e = np.asarray(e) / m
        n = np.asarray(n) / m
        lut = _motion_lut()
        idx = np.clip((np.linspace(0.0, 255.0, len(e))).astype(np.int32), 0, 255)
        brushes = [lut[i] for i in idx]
        self.scatter.setData(e, n, brushes=brushes)
        self.curve.setData(e, n)


class ResultPanel(QWidget):
    #: 用户单击「测量」表的一行（参数 = Measurement 对象）
    measurementActivated = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # 当前显示的测量来源（EV 预览 vs MFAST 生产链）——避免把 EV 快核当成 MFAST 结果
        self.source_label = HintLabel("")
        self.source_label.setObjectName("dim")
        layout.addWidget(self.source_label)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # ---------------- 质点运动
        page_motion = QWidget()
        lay = QVBoxLayout(page_motion)
        lay.setContentsMargins(4, 4, 4, 4)
        self.motion_glw = pg.GraphicsLayoutWidget()
        self.motion_raw = MotionPlot()
        self.motion_corr = MotionPlot()
        self.motion_raw.setTitle("原始 fast–slow")
        self.motion_corr.setTitle("校正后 fast–slow")
        self.motion_glw.addItem(self.motion_raw, row=0, col=0)
        self.motion_glw.addItem(self.motion_corr, row=0, col=1)
        lay.addWidget(self.motion_glw)
        self.motion_hint = HintLabel(MOTION_HINT)
        self.motion_hint.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")
        lay.addWidget(self.motion_hint)
        self.tabs.addTab(page_motion, "质点运动")
        self._motion_tab_index = self.tabs.indexOf(page_motion)

        # ---------------- 快慢波
        page_fs = QWidget()
        lay = QVBoxLayout(page_fs)
        lay.setContentsMargins(4, 4, 4, 4)
        self.fs_glw = pg.GraphicsLayoutWidget()
        # MFAST plot_fs 布局：上=原始，下=校正后；两图共用 x 轴
        self.p_fs_raw = self.fs_glw.addPlot(row=0, col=0)
        self.p_fs = self.fs_glw.addPlot(row=1, col=0)
        self.p_fs.setXLink(self.p_fs_raw)
        _style(self.p_fs_raw, "", "rel. amp.")
        _style(self.p_fs, "time (s)", "rel. amp.")
        self.p_fs_raw.getAxis("bottom").setStyle(showValues=False)
        self.p_fs_raw.setTitle("原始：fast(白实线) / slow(蓝虚线)", size="9pt")
        self.p_fs.setTitle("校正后：fast / slow(δt)(浅蓝)", size="9pt")
        # 与 MFAST plot_fs.gmt 一致：fast 实线、slow 蓝虚线、纵轴归一化到 ±1
        self.fast_raw_curve = self.p_fs_raw.plot(
            [], [], pen=pg.mkPen("#e8e8e8", width=2.0), name="fast")
        self.slow_raw_curve = self.p_fs_raw.plot(
            [], [], pen=pg.mkPen("#4a90e2", width=1.6, style=Qt.DashLine), name="slow")
        self.slow_curve = self.slow_raw_curve    # 兼容旧测试/外部代码
        self.fast_curve = self.p_fs.plot([], [], pen=pg.mkPen("#e8e8e8", width=2.0),
                                         name="fast")
        self.slow_aligned_curve = self.p_fs.plot(
            [], [], pen=pg.mkPen("#8fd3ff", width=2.2), name="slow (δt 校正)")
        self.p_fs.addLegend(offset=(-8, 8))
        self.s_line = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen("#bbbbbb", width=1, style=Qt.DashLine))
        self.s_line_raw = pg.InfiniteLine(angle=90, movable=False,
                                          pen=pg.mkPen("#bbbbbb", width=1, style=Qt.DashLine))
        self.s_line.setVisible(False)
        self.s_line_raw.setVisible(False)
        for _p in (self.p_fs_raw, self.p_fs):
            _p.addItem(pg.InfiniteLine(pos=0, angle=0, movable=False,
                                       pen=pg.mkPen("#666666", width=0.8)))
            _p.disableAutoRange()
            _p.setMouseEnabled(x=True, y=False)    # 只横向缩放；纵向固定 ±1
            _p.setYRange(-1.08, 1.08, padding=0)
        self.p_fs.addItem(self.s_line)
        self.p_fs_raw.addItem(self.s_line_raw)
        lay.addWidget(self.fs_glw)
        self.fs_hint = HintLabel(FS_HINT)
        self.fs_hint.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")
        lay.addWidget(self.fs_hint)
        self.tabs.addTab(page_fs, "快慢波")
        self._fs_tab_index = self.tabs.indexOf(page_fs)

        # ---------------- 目标函数
        page_surf = QWidget()
        lay = QVBoxLayout(page_surf)
        lay.setContentsMargins(4, 4, 4, 4)
        self.surf_glw = pg.GraphicsLayoutWidget()
        self.p_surf = self.surf_glw.addPlot(row=0, col=0)
        _style(self.p_surf, "delay (s)", "fast direction φ (deg)")
        self.surf_img = pg.ImageItem()
        self.p_surf.addItem(self.surf_img)
        self.surf_marker = pg.ScatterPlotItem(size=12, brush=pg.mkBrush(255, 255, 255), pen=pg.mkPen("#000", width=1))
        self.p_surf.addItem(self.surf_marker)
        # MFAST 生产解标记（检查模式用）：红圈
        self.prod_marker = pg.ScatterPlotItem(size=14, brush=pg.mkBrush(0, 0, 0, 0),
                                              pen=pg.mkPen("#ef5350", width=2))
        self.p_surf.addItem(self.prod_marker)
        self.p_surf.invertY(False)
        self.p_surf.setMouseEnabled(x=True, y=True)
        lay.addWidget(self.surf_glw)
        self.surf_hint = HintLabel("λ² 归一化面（越暗越接近极小）；白色十字 = 最优解。MFAST 无此输出时显示空。")
        self.surf_hint.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")
        lay.addWidget(self.surf_hint)
        self.tabs.addTab(page_surf, "目标函数")
        self._surface_tab_index = self.tabs.indexOf(page_surf)

        # ---------------- 测量列表
        page_tab = QWidget()
        lay = QVBoxLayout(page_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            ["内核", "口径", "状态", "φ (°)", "δt (ms)", "等级", "质量", "耗时(s)", "备注"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setToolTip("单击一行切换上方图/波形显示的是哪条测量（历史 MFAST / EV / 重测）")
        self.table.cellClicked.connect(self._on_measurement_cell)
        lay.addWidget(self.table, 1)
        self.measurements_hint = HintLabel(
            "单击测量行切换显示：历史 MFAST ↔ EV / 重测，便于同窗对比；双击/空格测量不会覆盖历史。")
        self.measurements_hint.setObjectName("dim")
        lay.addWidget(self.measurements_hint)
        self._measurements: list[Measurement] = []
        self.tabs.addTab(page_tab, "测量")

        # ---------------- 窗口稳定性（检查 MFAST 模式）
        self.stability_panel = StabilityPanel() if StabilityPanel is not None else QWidget()
        page_stab = QWidget()
        lay = QVBoxLayout(page_stab)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stability_panel)
        self.tabs.addTab(page_stab, "稳定性")
        self._stability_tab_index = self.tabs.indexOf(page_stab)
        # 默认隐藏：只有「检查 MFAST」模式才需要（见 set_stability_visible）
        try:
            self.tabs.setTabVisible(self._stability_tab_index, False)
        except Exception:  # pragma: no cover - 老 Qt 没有 setTabVisible
            pass
        self._check_surface: dict | None = None
        # 按 Tab 懒渲染（v0.22.3）：只画当前可见页，其余标 dirty
        self._active_measurement: Measurement | None = None
        self._dirty_tabs: set[int] = set()
        self._view_record_id: str | None = None
        self._fs_view_record_changed = False
        self.tabs.currentChanged.connect(self._render_tab)
        # 按当前主题上色（见 WaveformPanel 同名注释）
        self.restyle()

    # ------------------------------------------------------------------
    def restyle(self) -> None:
        """按当前主题重上色（切换主题后调用；QSS 管不到 pyqtgraph 画布）。"""
        glws = [g for g in (getattr(self, "motion_glw", None),
                            getattr(self, "fs_glw", None),
                            getattr(self, "surf_glw", None)) if g is not None]
        for glw in glws:
            glw.setUpdatesEnabled(False)
        try:
            self._restyle_impl()
        finally:
            for glw in glws:
                glw.setUpdatesEnabled(True)
                glw.update()

    def _restyle_impl(self) -> None:
        for glw in (getattr(self, "motion_glw", None), getattr(self, "fs_glw", None),
                    getattr(self, "surf_glw", None)):
            if glw is not None:
                glw.setBackground(T.BG2)
        for plot in (self.motion_raw, self.motion_corr, self.p_fs_raw,
                     self.p_fs, self.p_surf):
            for name in ("left", "bottom", "top"):
                ax = plot.getAxis(name)
                if ax is None:
                    continue
                ax.setPen(pg.mkPen(T.GRID))
                ax.setTextPen(pg.mkPen(T.FG_DIM))
        for mp in (self.motion_raw, self.motion_corr):
            mp.curve.setPen(pg.mkPen(T.ACCENT, width=1))
        self.fast_curve.setPen(pg.mkPen("#e8e8e8", width=2.0))
        self.fast_raw_curve.setPen(pg.mkPen("#e8e8e8", width=2.0))
        self.slow_raw_curve.setPen(pg.mkPen("#4a90e2", width=1.6, style=Qt.DashLine))
        self.slow_aligned_curve.setPen(pg.mkPen("#8fd3ff", width=2.2))
        self.surf_marker.setBrush(pg.mkBrush(T.FG))
        self.surf_marker.setPen(pg.mkPen(T.BG0, width=1))
        self.prod_marker.setPen(pg.mkPen(T.BAD, width=2))
        panel = getattr(self, "stability_panel", None)
        if panel is not None and hasattr(panel, "restyle"):
            try:
                panel.restyle()
            except Exception:  # noqa: BLE001
                pass
        for lab in (self.motion_hint, self.fs_hint, self.surf_hint, self.source_label):
            lab.setStyleSheet(f"color:{T.FG_DIM}; font-size:11px;")

    # ------------------------------------------------------------------
    def clear_plots(self) -> None:
        """只清空图形（不动测量表）——set_active 使用。"""
        self._active_measurement = None
        self._dirty_tabs.clear()
        self.motion_raw.set_motion(None, None)
        self.motion_corr.set_motion(None, None)
        for c in (self.fast_curve, self.slow_aligned_curve,
                  self.fast_raw_curve, self.slow_raw_curve):
            c.setData([], [])
        for line in (getattr(self, "s_line", None), getattr(self, "s_line_raw", None)):
            if line is not None:
                line.setVisible(False)
        self.surf_img.clear()
        self.surf_marker.setData([], [])
        self.prod_marker.setData([], [])
        self.fs_hint.setText(FS_HINT_EMPTY)
        self.motion_hint.setText(MOTION_HINT_EMPTY)

    def clear(self) -> None:
        self.clear_plots()
        self.table.setRowCount(0)
        self._check_surface = None
        self.set_stability([], {}, "")

    # ------------------------------------------------------------------
    # 检查 MFAST 模式：窗口稳定性 + 目标函数
    # ------------------------------------------------------------------
    def clear_check_surface(self) -> None:
        """退出检查模式时清掉检查面，避免它粘住测量模式的目标函数页。"""
        self._check_surface = None
        self.surf_img.clear()
        self.surf_marker.setData([], [])
        self.prod_marker.setData([], [])
        self.surf_hint.setText("（切到「目标函数」页会自动算当前测量的 λ² 面）")

    def set_stability_visible(self, visible: bool) -> None:
        """显示/隐藏「稳定性」页签（检查 MFAST 模式）。"""
        idx = getattr(self, "_stability_tab_index", -1)
        if idx < 0:
            return
        try:
            self.tabs.setTabVisible(idx, bool(visible))
        except Exception:  # pragma: no cover - 老 Qt 没有 setTabVisible
            return
        if visible:
            self.tabs.setCurrentIndex(idx)
        elif self.tabs.currentIndex() == idx:
            # 隐藏当前页签时 Qt 不会自动换页 ⇒ 会显示“没有页签的稳定性页”
            self.tabs.setCurrentIndex(0)

    def set_mfast_panels(self, data: dict | None) -> None:
        """检查模式：显示自绘 MFAST 六联图（None = 回自绘稳定性图）。"""
        panel = getattr(self, "stability_panel", None)
        if panel is not None and hasattr(panel, "set_mfast_panels"):
            try:
                panel.set_mfast_panels(data)
            except Exception:  # noqa: BLE001
                pass

    def set_mfast_six_image(self, png_path) -> None:
        """检查模式：显示 MFAST 原生六联图（None = 回到自绘稳定性图）。"""
        panel = getattr(self, "stability_panel", None)
        if panel is not None and hasattr(panel, "set_mfast_six_image"):
            try:
                panel.set_mfast_six_image(png_path)
            except Exception:  # noqa: BLE001
                pass

    def set_stability(self, rows: list[dict], summary: dict, source: str = "") -> None:
        """把窗口稳定性数据交给稳定性面板（没有面板就忽略）。"""
        panel = getattr(self, "stability_panel", None)
        if panel is None or not hasattr(panel, "set_data"):
            return
        try:
            panel.set_data(rows or [], summary or {}, source or "")
        except Exception:  # noqa: BLE001 - 面板出错不该拖垮主界面
            pass

    def set_check_surface(self, surface: dict, prod: dict | None = None,
                          sharpness: dict | None = None) -> None:
        """「目标函数」页显示检查模式的 λ² 面。

        白十字 = EV 在该窗上的最优解；红圈 = MFAST 生产解（折到 [0,180) 与网格对齐）。
        """
        self._check_surface = dict(surface or {})
        prod = prod or {}
        sharp = sharpness or {}
        surf = self._check_surface.get("surface")
        phis = self._check_surface.get("phis")
        lag = self._check_surface.get("lag_s")
        if surf is None or phis is None or lag is None:
            self.surf_img.clear()
            self.surf_marker.setData([], [])
            self.prod_marker.setData([], [])
            self.surf_hint.setText(
                "（检查模式：没有目标函数面 —— 该记录没有 MFAST 生产窗，或窗太短分辨不了 δt）")
            return
        surf = np.asarray(surf, dtype=float)
        vmin = float(np.nanmin(surf)) if surf.size else 0.0
        vmax = float(np.nanmax(surf)) if surf.size else 1.0
        if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
            vmin, vmax = 0.0, 1.0
        surf = np.nan_to_num(surf, nan=vmax)
        self.surf_img.setOpts(axisOrder="row-major")
        self.surf_img.setImage(surf, autoLevels=False, levels=(vmin, vmax))
        self.surf_img.setRect(QRectF(float(lag[0]), float(phis[0]),
                                     float(lag[-1] - lag[0]), float(phis[-1] - phis[0])))
        phi = self._check_surface.get("phi")
        self.p_surf.setLimits(xMin=float(lag[0]), xMax=float(lag[-1]),
                              yMin=float(phis[0]), yMax=float(phis[-1]))
        dt = self._check_surface.get("dt")
        if phi is not None and dt is not None:
            self.surf_marker.setData([float(dt)], [float(phi)])
        pphi = prod.get("phi")
        pdt = prod.get("dt")
        if pphi is not None and pdt is not None:
            self.prod_marker.setData([abs(float(pdt))], [float(pphi) % 180.0])
        else:
            self.prod_marker.setData([], [])
        bits = ["λ² 归一化面（越暗越接近极小）；白十字 = EV 最优解"]
        if pphi is not None:
            bits.append(f"红圈 = MFAST 生产解 φ={float(pphi):.1f}° δt={abs(float(pdt)) * 1000:.0f} ms")
        if sharp:
            n_min = sharp.get("n_local_min")
            vr = sharp.get("valley_ratio")
            ar = sharp.get("area_ratio")
            if n_min is None:
                pass
            elif int(n_min) == 0:
                bits.append("面锐度：无竞争极小 ⇒ 解唯一")
            else:
                txt = f"面锐度：竞争极小 {int(n_min)} 个"
                if vr is not None:
                    txt += f" · 次极小/极小 {float(vr):.3f}"
                if ar is not None:
                    txt += f" · 近平坦区占比 {float(ar) * 100:.0f}%"
                bits.append(txt)
        self.surf_hint.setText("；".join(bits))

    def _on_measurement_cell(self, row: int, _col: int) -> None:
        rows = getattr(self, "_measurements", [])
        if 0 <= row < len(rows):
            self.measurementActivated.emit(rows[row])

    def set_measurements(self, rows: list[Measurement]) -> None:
        """填测量表（**差量更新**：复用已有行，只改变化的单元格）。"""
        self._measurements = list(rows)
        n = len(rows)
        if self.table.rowCount() != n:
            self.table.setRowCount(n)
        self.table.setUpdatesEnabled(False)
        try:
            for i, m in enumerate(rows):
                quality = m.quality or {}
                qtxt = " ".join(f"{k}={quality[k]:.3g}" for k in ("rel_min", "rect_after", "snr")
                                if k in quality)
                if not qtxt and "snr" in quality:
                    qtxt = f"snr={quality['snr']:.3g}"
                vals = [
                    m.engine, m.variant or m.mode, m.status,
                    "" if m.phi_deg is None else f"{m.phi_deg:.1f}",
                    "" if m.dt_s is None else f"{m.dt_s * 1000:.0f}",
                    m.grade or "",
                    qtxt,
                    "" if m.runtime_s is None else f"{m.runtime_s:.2f}",
                    (m.note or "")[:120],
                ]
                for j, v in enumerate(vals):
                    item = self.table.item(i, j)
                    if item is None:
                        item = QTableWidgetItem()
                        self.table.setItem(i, j, item)
                    text = str(v)
                    if item.text() != text:
                        item.setText(text)
                    if j == 2:
                        item.setForeground(pg.mkColor(T.OK if m.is_ok else T.WARN))
        finally:
            self.table.setUpdatesEnabled(True)

    def _describe(self, m: Measurement) -> str:
        """一行说明「当前页签画的是谁的测量」。"""
        if m is None:
            return ""
        kind = "EV 快核（预览）" if m.engine == "ev_fast" else (
            "MFAST 生产链" if m.engine == "mfast" else m.engine)
        parts = [f"当前显示：{kind}"]
        if getattr(m, "variant", ""):
            parts.append(m.variant)
        if m.status != "ok":
            parts.append(f"status={m.status}")
        if m.grade:
            parts.append(f"评级 {m.grade}")
        if m.phi_deg is not None:
            parts.append(f"φ={m.phi_deg:.1f}°")
        if m.dt_s is not None:
            parts.append(f"δt={m.dt_s * 1000:.0f} ms")
        if m.runtime_s:
            parts.append(f"耗时 {m.runtime_s:.2f} s")
        q = m.quality or {}
        if q.get("dt_at_maxlag") or q.get("underdetermined"):
            parts.append("δt 顶到 tlag_max ⚠")
        return " · ".join(parts)

    def set_active(self, m: Measurement | None, record_id: str | None = None) -> None:
        if record_id is not None and record_id != self._view_record_id:
            self._view_record_id = record_id
            self._fs_view_record_changed = True
        if m is not None and m is self._active_measurement:
            # 同一对象重复 set_active（表格刷新/切页回调）不再重建曲线，避免闪烁
            self.source_label.setText(self._describe(m))
            return
        # 表格里同步选中当前显示的那条（用户单击时也走这里）
        try:
            idx = next((i for i, x in enumerate(self._measurements) if x is m), -1)
            if idx >= 0:
                self.table.selectRow(idx)
        except Exception:  # noqa: BLE001
            pass
        self._active_measurement = m
        self.source_label.setText(self._describe(m) if m is not None else "")
        if m is None:
            self.clear_plots()
            return
        art = m.artifacts or {}
        has_fs = art.get("fast") is not None and art.get("slow") is not None
        self.fs_hint.setText(FS_HINT if has_fs else FS_HINT_NODATA)
        self.motion_hint.setText(MOTION_HINT if art.get("e_raw") is not None else MOTION_HINT_EMPTY)
        if art.get("t") is None:
            # 空/失败测量：曲线与 S 线立即清空（很便宜，测试也依赖这一行为）
            for curve in (self.fast_curve, self.slow_curve, self.slow_aligned_curve,
                          self.fast_raw_curve, self.slow_raw_curve):
                curve.setData([], [])
            for line in (getattr(self, "s_line", None), getattr(self, "s_line_raw", None)):
                if line is not None:
                    line.setVisible(False)
        self._dirty_tabs = {self._motion_tab_index, self._fs_tab_index,
                            self._surface_tab_index}
        self._render_tab(self.tabs.currentIndex())

    def _render_tab(self, idx: int) -> None:
        """只渲染当前 Tab；切页时补画 dirty 的页。"""
        m = self._active_measurement
        if m is None or idx not in self._dirty_tabs:
            return
        art = m.artifacts or {}
        if idx == self._motion_tab_index:
            fast, slow = art.get("fast"), art.get("slow")
            aligned = art.get("slow_aligned")
            if fast is not None and slow is not None:
                self.motion_raw.set_motion(slow, fast)
                self.motion_corr.set_motion(aligned if aligned is not None else slow, fast)
            else:      # 旧测量没有分解结果 ⇒ 退回 E/N，别空白
                self.motion_raw.set_motion(art.get("e_raw"), art.get("n_raw"))
                self.motion_corr.set_motion(art.get("e_rec"), art.get("n_rec"))
        elif idx == self._fs_tab_index:
            t = art.get("t")
            if t is not None and art.get("fast") is not None:
                t = np.asarray(t)
                fast = np.asarray(art["fast"], dtype=float)
                slow = np.asarray(art.get("slow", fast), dtype=float)
                aligned = np.asarray(art.get("slow_aligned", slow), dtype=float)
                # MFAST 的 .sf/.ss 是相对振幅（±1）：统一用一个比例因子，
                # 保留快/慢波之间的振幅比，同时让纵轴可比。
                scale = max(float(np.max(np.abs(fast))), float(np.max(np.abs(slow))),
                            float(np.max(np.abs(aligned))), 1e-12)
                self.fast_raw_curve.setData(t, fast / scale)
                self.slow_raw_curve.setData(t, slow / scale)
                self.fast_curve.setData(t, fast / scale)
                self.slow_aligned_curve.setData(t, aligned / scale)
                for _plot in (self.p_fs_raw, self.p_fs):
                    _plot.setYRange(-1.08, 1.08, padding=0)
                    _plot.setLimits(xMin=float(t[0]), xMax=float(t[-1]),
                                    yMin=-1.08, yMax=1.08)
                # 用户在同一记录内缩放/平移过就保留；换记录（新 t 范围）才重置
                cur = self.p_fs_raw.viewRange()[0]
                if (self._fs_view_record_changed
                        or not (float(t[0]) - 1e-6 <= cur[0]
                                and cur[1] <= float(t[-1]) + 1e-6)):
                    self.p_fs_raw.setXRange(float(t[0]), float(t[-1]), padding=0.02)
                self._fs_view_record_changed = False
                sp = art.get("s_pick")
                if sp is not None and float(t[0]) <= float(sp) <= float(t[-1]):
                    self.s_line.setPos(float(sp))
                    self.s_line_raw.setPos(float(sp))
                    self.s_line.setVisible(True)
                    self.s_line_raw.setVisible(True)
                else:
                    self.s_line.setVisible(False)
                    self.s_line_raw.setVisible(False)
            else:
                for c in (self.fast_curve, self.slow_aligned_curve,
                          self.fast_raw_curve, self.slow_raw_curve):
                    c.setData([], [])
                self.s_line.setVisible(False)
                self.s_line_raw.setVisible(False)
        elif idx == self._surface_tab_index:
            if self._check_surface is None:
                self._render_surface(art, m)
        self._dirty_tabs.discard(idx)

    def _render_surface(self, art: dict, m: Measurement) -> None:
        surf = art.get("surface")
        phis = art.get("phis")
        lag = art.get("lag_s")
        if surf is not None and phis is not None and lag is not None:
            surf = np.asarray(surf, dtype=float)
            vmin = float(np.nanmin(surf)) if surf.size else 0.0
            vmax = float(np.nanmax(surf)) if surf.size else 1.0
            if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
                vmin, vmax = 0.0, 1.0
            surf = np.nan_to_num(surf, nan=vmax)
            self.surf_img.setOpts(axisOrder="row-major")
            self.surf_img.setImage(surf, autoLevels=False, levels=(vmin, vmax))
            self.surf_img.setRect(QRectF(float(lag[0]), float(phis[0]),
                                         float(lag[-1] - lag[0]), float(phis[-1] - phis[0])))
            self.p_surf.setLimits(xMin=float(lag[0]), xMax=float(lag[-1]),
                                  yMin=float(phis[0]), yMax=float(phis[-1]))
            if m.phi_deg is not None and m.dt_s is not None:
                self.surf_marker.setData([m.dt_s], [m.phi_deg])
        else:
            self.surf_img.clear()
            self.surf_marker.setData([], [])
            self.prod_marker.setData([], [])
