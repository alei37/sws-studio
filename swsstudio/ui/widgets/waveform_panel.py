"""三分量波形面板（pyqtgraph）。

- 三个联动子图（E/N/Z）共享时间轴（秒，相对 SAC 文件起点）；
- 可拖拽/缩放的测量窗（LinearRegionItem），拖动即向下游发信号；
- S 拾取与 t0 用竖线标注；
- 只负责"看"，不负责计算。
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...core.models import Waveform
from ..theme import BG1, COLOR_E, COLOR_N, COLOR_Z, FG_DIM, GRID, ACCENT

pg.setConfigOptions(antialias=True, background=BG1, foreground=FG_DIM)


class WaveformPanel(QWidget):
    windowChanged = Signal(float, float)      # start, end (秒)
    doubleClickSet = Signal(float, str)       # 时间(秒), "start"/"end"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wf: Waveform | None = None
        self._guard = False
        self._s_pick: float | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.glw = pg.GraphicsLayoutWidget()
        layout.addWidget(self.glw)

        self.plots: dict[str, pg.PlotItem] = {}
        self.curves: dict[str, pg.PlotDataItem] = {}
        self.s_lines: list[pg.InfiniteLine] = []
        self.t0_lines: list[pg.InfiniteLine] = []
        colors = {"e": COLOR_E, "n": COLOR_N, "z": COLOR_Z}
        for i, comp in enumerate(("e", "n", "z")):
            p = self.glw.addPlot(row=i, col=0)
            p.showGrid(x=True, y=True, alpha=0.12)
            p.setMenuEnabled(False)
            p.setLabel("bottom", "time (s)", **({"color": FG_DIM} if i == 2 else {}))
            p.setLabel("left", comp.upper(), **{"color": colors[comp]})
            p.getAxis("left").setWidth(42)
            if i < 2:
                p.getAxis("bottom").setStyle(showValues=False)
            else:
                p.setLabel("bottom", "time since file start (s)")
            if i > 0:
                p.setXLink(self.plots["e"])
            self.plots[comp] = p
            self.curves[comp] = p.plot([], [], pen=pg.mkPen(colors[comp], width=1.0))
            s_line = pg.InfiniteLine(angle=90, movable=False,
                                     pen=pg.mkPen("#ffffff", width=1, style=Qt.DashLine))
            s_line.setZValue(20)
            p.addItem(s_line)
            self.s_lines.append(s_line)
            t0_line = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen(GRID, width=1, style=Qt.DotLine))
            p.addItem(t0_line)
            self.t0_lines.append(t0_line)

        # 测量窗（只画在 E 分量上，但三个子图共用时间轴）
        self.region = pg.LinearRegionItem(values=(0.0, 1.0), movable=True, brush=pg.mkBrush(79, 195, 247, 34),
                                          pen=pg.mkPen(ACCENT, width=1))
        self.region.setZValue(5)
        self.plots["e"].addItem(self.region)
        self.region.sigRegionChanged.connect(self._on_region_changed)

        self.glw.ci.layout.setSpacing(4)

        # 双击设窗：左键双击 = 把窗起点/终点挪到点击处（离得近的那个边）；
        #            Shift+双击 = 强制设窗终点；Ctrl+双击 = 强制设窗起点。
        self.glw.scene().sigMouseClicked.connect(self._on_scene_clicked)

    # ------------------------------------------------------------------
    def _on_scene_clicked(self, ev) -> None:
        """场景级双击 → 换算成时间 → 发 doubleClickSet。"""
        if self._wf is None:
            return
        try:
            if not ev.double() or ev.button() != Qt.MouseButton.LeftButton:
                return
        except Exception:  # noqa: BLE001
            return
        pos = ev.scenePos()
        for comp, p in self.plots.items():
            vb = p.vb
            if not vb.sceneBoundingRect().contains(pos):
                continue
            x = float(vb.mapSceneToView(pos).x())
            mods = ev.modifiers()
            if mods & Qt.KeyboardModifier.ShiftModifier:
                which = "end"
            elif mods & Qt.KeyboardModifier.ControlModifier:
                which = "start"
            else:
                start, end = self.get_window()
                which = "start" if abs(x - start) <= abs(x - end) else "end"
            self.doubleClickSet.emit(x, which)
            return

    # ------------------------------------------------------------------
    def set_waveform(self, wf: Waveform, s_pick: float | None = None,
                     window: tuple[float, float] | None = None) -> None:
        self._wf = wf
        self._s_pick = s_pick
        t = wf.t
        for comp, arr in (("e", wf.e), ("n", wf.n), ("z", wf.z)):
            p = self.plots[comp]
            self.curves[comp].setData(t, arr)
            p.setYRange(float(np.min(arr)), float(np.max(arr)), padding=0.06)
        # 时间范围：S 前后取合适窗口
        dur = float(t[-1]) if len(t) else 0.0
        s = s_pick if (s_pick is not None and 0 <= s_pick <= dur) else dur * 0.2
        x0 = max(0.0, s - 5.0)
        x1 = min(dur, s + 9.0)
        self.plots["e"].setXRange(x0, x1, padding=0)
        for line in self.s_lines:
            line.setPos(s if s_pick is not None else 0.0)
            line.setVisible(s_pick is not None)
        for line in self.t0_lines:
            line.setPos(float(wf.t0))
        if window is None:
            window = (max(0.0, s - 0.5), min(dur, s + 2.0))
        self.set_window(*window)

    def set_window(self, start: float, end: float) -> None:
        if self._wf is None:
            return
        dur = float(self._wf.t[-1])
        start = max(0.0, min(float(start), dur))
        end = max(start + 0.02, min(float(end), dur))
        self._guard = True
        self.region.setRegion((start, end))
        self._guard = False

    def get_window(self) -> tuple[float, float]:
        start, end = self.region.getRegion()
        return float(start), float(end)

    def focus_window(self) -> None:
        """把视图缩放到测量窗附近。"""
        start, end = self.get_window()
        pad = max(0.5, 0.3 * (end - start))
        self.plots["e"].setXRange(start - pad, end + pad, padding=0)

    def reset_zoom(self) -> None:
        if self._wf is None:
            return
        dur = float(self._wf.t[-1])
        s = self._s_pick if self._s_pick is not None else dur * 0.2
        self.plots["e"].setXRange(max(0.0, s - 5.0), min(dur, s + 9.0), padding=0)

    def clear(self) -> None:
        self._wf = None
        for comp in self.curves:
            self.curves[comp].setData([], [])

    def _on_region_changed(self) -> None:
        if self._guard:
            return
        start, end = self.get_window()
        self.windowChanged.emit(start, end)
