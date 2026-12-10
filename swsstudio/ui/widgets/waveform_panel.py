"""三分量波形面板（pyqtgraph）。

- 三个联动子图（E/N/Z）共享时间轴（秒，相对 SAC 文件起点）；
- 可拖拽/缩放的测量窗（LinearRegionItem），拖动即向下游发信号；
- S 拾取与 t0 用竖线标注；
- 只负责"看"，不负责计算。
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...core.models import Waveform
from .. import theme as T

#: 单击/双击判定的等待时间（ms）：单击先等这么久，没等到双击才发 clickedAt
CLICK_DELAY_MS = 200


def _rgb(color: str) -> tuple[int, int, int]:
    """'#rrggbb' → (r, g, b)。"""
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


pg.setConfigOptions(antialias=True, background=T.BG1, foreground=T.FG_DIM)


class WaveformPanel(QWidget):
    windowChanged = Signal(float, float)      # start, end (秒)，拖动过程中连续发
    windowChangeFinished = Signal(float, float)  # 拖动结束（松开鼠标）——只在这里触发测量
    doubleClickSet = Signal(float, str)       # 时间(秒), "start"/"end"
    clickedAt = Signal(float)                 # 左键单击 → 时间(秒)（标注模式用）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wf: Waveform | None = None
        self._guard = False
        self._s_pick: float | None = None
        # 最近一次单击的修饰键（Qt.KeyboardModifier 组合，int）：
        # 标注模式据此判定 Shift=强制设 B 点、Ctrl=强制设 A 点。
        self.last_click_modifiers: int = 0
        self._anno_a: float | None = None
        self._anno_b: float | None = None
        # 单击/双击判定：单击先按住不发，等 CLICK_DELAY_MS 没等到双击再发
        # （否则双击会先落一个 A 点、再改测量窗 —— 标注模式里多出一个点）。
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(CLICK_DELAY_MS)
        self._click_timer.timeout.connect(self._emit_pending_click)
        self._pending_click: tuple[float, int] | None = None
        #: 标注模式：单击立即发 clickedAt（不等 200 ms 双击判定）
        self._instant_click = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.glw = pg.GraphicsLayoutWidget()
        layout.addWidget(self.glw)

        self.plots: dict[str, pg.PlotItem] = {}
        self.curves: dict[str, pg.PlotDataItem] = {}
        self.s_lines: list[pg.InfiniteLine] = []
        self.t0_lines: list[pg.InfiniteLine] = []
        colors = {"e": T.COLOR_E, "n": T.COLOR_N, "z": T.COLOR_Z}
        for i, comp in enumerate(("e", "n", "z")):
            p = self.glw.addPlot(row=i, col=0)
            p.disableAutoRange()          # 每次都显式 setXRange/setYRange，省掉包围盒重算
            # 交互约束：只允许横向缩放/平移，纵向由 setYRange 固定（滚轮不会把波形压扁）
            p.setMouseEnabled(x=True, y=False)
            p.showGrid(x=True, y=True, alpha=0.12)
            p.setMenuEnabled(False)
            p.setLabel("bottom", "time (s)", **({"color": T.FG_DIM} if i == 2 else {}))
            p.setLabel("left", comp.upper(), **{"color": colors[comp]})
            p.getAxis("left").setWidth(42)
            if i < 2:
                p.getAxis("bottom").setStyle(showValues=False)
            else:
                p.setLabel("bottom", "time since file start (s)")
            if i > 0:
                p.setXLink(self.plots["e"])
            self.plots[comp] = p
            self.curves[comp] = p.plot(
                [], [], pen=pg.mkPen(colors[comp], width=1.0),
                clipToView=True, autoDownsample=True, antialias=False)
            self.curves[comp].setClipToView(True)
            self.curves[comp].setDownsampling(auto=True, method="peak")
            s_line = pg.InfiniteLine(angle=90, movable=False,
                                     pen=pg.mkPen(T.FG, width=1, style=Qt.DashLine))
            s_line.setZValue(20)
            p.addItem(s_line)
            self.s_lines.append(s_line)
            t0_line = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen(T.GRID, width=1, style=Qt.DotLine))
            p.addItem(t0_line)
            self.t0_lines.append(t0_line)

        # 测量窗（只画在 E 分量上，但三个子图共用时间轴）
        self.region = pg.LinearRegionItem(values=(0.0, 1.0), movable=True, brush=pg.mkBrush(79, 195, 247, 34),
                                          pen=pg.mkPen(T.ACCENT, width=1))
        self.region.setZValue(5)
        self.plots["e"].addItem(self.region)
        self.region.sigRegionChanged.connect(self._on_region_changed)
        self.region.sigRegionChangeFinished.connect(self._on_region_finished)

        self.glw.ci.layout.setSpacing(4)

        # 标注点：A/B 竖线（三个分量都画，E 分量带 "A"/"B" 标签）
        #         + 派生窗（半透明矩形，只画在 E 分量上）。
        self._anno_lines: dict[str, list[pg.InfiniteLine]] = {"a": [], "b": []}
        for i, comp in enumerate(("e", "n", "z")):
            p = self.plots[comp]
            for key, color, text in (("a", T.COLOR_FAST, "A"), ("b", T.COLOR_SLOW, "B")):
                pen = pg.mkPen(color, width=1.6)
                opts = {"position": 0.92, "color": color, "movable": False}
                if i == 0:
                    line = pg.InfiniteLine(angle=90, movable=False, pen=pen,
                                          label=text, labelOpts=opts)
                else:
                    line = pg.InfiniteLine(angle=90, movable=False, pen=pen)
                line.setZValue(18)
                p.addItem(line)
                line.setVisible(False)
                self._anno_lines[key].append(line)
        self._anno_region = pg.LinearRegionItem(values=(0.0, 1.0), movable=False,
                                               brush=pg.mkBrush(255, 193, 7, 36),
                                               pen=pg.mkPen(T.WARN, width=1,
                                                            style=Qt.DashLine))
        self._anno_region.setZValue(6)
        self._anno_region.setVisible(False)
        self.plots["e"].addItem(self._anno_region)

        # MFAST 自选窗（每个滤波带一条半透明带）：用来核对 MFAST 到底测了哪一段
        self._mfast_windows: list = []
        self._mfast_pool: list = []

        # 双击设窗：左键双击 = 把窗起点/终点挪到点击处（离得近的那个边）；
        #            Shift+双击 = 强制设窗终点；Ctrl+双击 = 强制设窗起点。
        self.glw.scene().sigMouseClicked.connect(self._on_scene_clicked)
        # 单击：标注模式下把当前点设到点击处（只加信号，不影响双击设窗）。
        self.glw.scene().sigMouseClicked.connect(self._on_scene_clicked_single)
        # 按当前主题上色（模块级颜色常量在 import 时是深色，apply_theme 之后才切）
        self.restyle()


    # ------------------------------------------------------------------
    def set_mfast_windows(self, windows) -> None:
        """画 MFAST 自己选的窗（``[{wbeg, wend, band_lo, band_hi, phi, dt_s}]``）。"""
        # 复用 LinearRegionItem 池：切记录时只改 values/显隐，不反复 add/remove
        for reg in self._mfast_windows:
            reg.hide()
        self._mfast_windows.clear()
        for w in windows or []:
            try:
                beg, end = float(w["wbeg"]), float(w["wend"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (end > beg):
                continue
            if len(self._mfast_windows) < len(self._mfast_pool):
                reg = self._mfast_pool[len(self._mfast_windows)]
            else:
                reg = pg.LinearRegionItem(values=(beg, end), movable=False,
                                          brush=pg.mkBrush(*_rgb(T.WARN), 26),
                                          pen=pg.mkPen(T.WARN, width=1, style=Qt.DotLine))
                reg.setZValue(4)
                self.plots["e"].addItem(reg)
                self._mfast_pool.append(reg)
            reg.setRegion((beg, end))
            reg.show()
            self._mfast_windows.append(reg)
        if self._mfast_windows:
            self.plots["e"].setLabel("top", "橙色虚线带 = MFAST 自选窗", color=T.WARN, size="9pt")
        else:
            self.plots["e"].setLabel("top", "")

    def clear_mfast_windows(self) -> None:
        for reg in self._mfast_windows:
            reg.hide()
        self._mfast_windows.clear()
        self.plots["e"].setLabel("top", "")

    # ------------------------------------------------------------------
    def restyle(self) -> None:
        """按当前主题重上色（pyqtgraph 不吃 QSS，切主题后必须调用）。"""
        self.glw.setUpdatesEnabled(False)
        try:
            self._restyle_impl()
        finally:
            self.glw.setUpdatesEnabled(True)
            self.glw.update()

    def _restyle_impl(self) -> None:
        colors = {"e": T.COLOR_E, "n": T.COLOR_N, "z": T.COLOR_Z}
        self.glw.setBackground(T.BG1)
        last = "z"
        for comp, p in self.plots.items():
            p.setLabel("left", comp.upper(), color=colors[comp])
            if comp == last:
                p.setLabel("bottom", "time since file start (s)", color=T.FG_DIM)
            for name in ("left", "bottom"):
                ax = p.getAxis(name)
                ax.setPen(pg.mkPen(T.GRID))
                ax.setTextPen(pg.mkPen(T.FG_DIM))
            self.curves[comp].setPen(pg.mkPen(colors[comp], width=1.0))
        for line in self.s_lines:
            line.setPen(pg.mkPen(T.FG, width=1, style=Qt.DashLine))
        for line in self.t0_lines:
            line.setPen(pg.mkPen(T.GRID, width=1, style=Qt.DotLine))
        for line in getattr(self.region, "lines", []):
            line.setPen(pg.mkPen(T.ACCENT, width=1))
        for reg in getattr(self, "_mfast_pool", []):
            reg.setBrush(pg.mkBrush(*_rgb(T.WARN), 26))
            # LinearRegionItem 没有 setPen：逐条改它内部的线
            for line in getattr(reg, "lines", []):
                line.setPen(pg.mkPen(T.WARN, width=1, style=Qt.DotLine))
        for key, color in (("a", T.COLOR_FAST), ("b", T.COLOR_SLOW)):
            for line in self._anno_lines.get(key, []):
                line.setPen(pg.mkPen(color, width=1.6))
        self._anno_region.setBrush(pg.mkBrush(*_rgb(T.WARN), 36))
        for line in getattr(self._anno_region, "lines", []):
            line.setPen(pg.mkPen(T.WARN, width=1, style=Qt.DashLine))

    # ------------------------------------------------------------------
    def _scene_time(self, ev) -> float | None:
        """场景坐标 → 时间(秒)；点不在任何子图内返回 None。"""
        pos = ev.scenePos()
        for comp, p in self.plots.items():
            vb = p.vb
            if not vb.sceneBoundingRect().contains(pos):
                continue
            return float(vb.mapSceneToView(pos).x())
        return None

    def _on_scene_clicked(self, ev) -> None:
        """场景级双击 → 换算成时间 → 发 doubleClickSet。"""
        if self._wf is None:
            return
        try:
            if not ev.double() or ev.button() != Qt.MouseButton.LeftButton:
                return
        except Exception:  # noqa: BLE001
            return
        x = self._scene_time(ev)
        if x is None:
            return
        mods = ev.modifiers()
        # 双击也要更新修饰键（否则 Shift/Ctrl+双击读到的是上一次单击的旧值）
        self.last_click_modifiers = int(getattr(mods, "value", mods))
        # 双击 ⇒ 取消那次待发的单击（不多落一个标注点）
        self._cancel_pending_click()
        if mods & Qt.KeyboardModifier.ShiftModifier:
            which = "end"
        elif mods & Qt.KeyboardModifier.ControlModifier:
            which = "start"
        else:
            start, end = self.get_window()
            which = "start" if abs(x - start) <= abs(x - end) else "end"
        self.doubleClickSet.emit(x, which)

    def _on_scene_clicked_single(self, ev) -> None:
        """场景级左键单击 → 换算成时间 → 发 clickedAt（标注模式用）。

        单击先**延迟** CLICK_DELAY_MS 再发：万一用户是在双击，就取消这次单击
        （双击要改测量窗，不能顺手多落一个 A/B 点）。
        """
        if self._wf is None:
            return
        try:
            if ev.double() or ev.button() != Qt.MouseButton.LeftButton:
                return
        except Exception:  # noqa: BLE001
            return
        x = self._scene_time(ev)
        if x is None:
            return
        try:
            mods = ev.modifiers()
            mod_bits = int(getattr(mods, "value", mods))
        except Exception:  # noqa: BLE001
            mod_bits = 0
        self.last_click_modifiers = mod_bits
        if self._instant_click:
            self._pending_click = None
            self.clickedAt.emit(x)
            return
        self._pending_click = (x, mod_bits)
        self._click_timer.start()

    def _emit_pending_click(self) -> None:
        """延迟到期的单击 → 发 clickedAt。"""
        pending = self._pending_click
        self._pending_click = None
        if pending is None:
            return
        x, mod_bits = pending
        self.last_click_modifiers = mod_bits
        self.clickedAt.emit(x)

    def set_instant_click(self, instant: bool) -> None:
        """标注模式开启后单击 0 ms 响应；退出恢复「单击等双击」判定。"""
        self._instant_click = bool(instant)
        if not self._instant_click:
            self._cancel_pending_click()

    def _cancel_pending_click(self) -> None:
        """取消待发的单击（双击 / 清空波形时）。"""
        self._click_timer.stop()
        self._pending_click = None

    # ------------------------------------------------------------------
    def set_waveform(self, wf: Waveform, s_pick: float | None = None,
                     window: tuple[float, float] | None = None) -> None:
        self._wf = wf
        self._s_pick = s_pick
        t = wf.t
        # 时间范围先定：clipToView/autoDownsample 按旧时间轴算一遍再改范围等于白算
        dur = float(t[-1]) if len(t) else 0.0
        s = s_pick if (s_pick is not None and 0 <= s_pick <= dur) else dur * 0.2
        x0 = max(0.0, s - 5.0)
        x1 = min(dur, s + 9.0)
        self.glw.setUpdatesEnabled(False)
        try:
            for p in self.plots.values():
                p.setLimits(xMin=0.0, xMax=max(dur, 0.02))
            self.plots["e"].setXRange(x0, x1, padding=0, update=False)
            for comp, arr in (("e", wf.e), ("n", wf.n), ("z", wf.z)):
                p = self.plots[comp]
                self.curves[comp].setData(t, arr)
                p.setYRange(float(np.min(arr)), float(np.max(arr)),
                            padding=0.06, update=False)
            for line in self.s_lines:
                line.setPos(s if s_pick is not None else 0.0)
                line.setVisible(s_pick is not None)
            for line in self.t0_lines:
                line.setPos(float(wf.t0))
            if window is None:
                # 兜底默认窗与 config 一致：S−0.5 … S+0.9（1.4 s）
                window = (max(0.0, s - 0.5), min(dur, s + 0.9))
            self.set_window(*window)
            self.glw.update()          # 三幅图合并成一次重算/重绘
        finally:
            self.glw.setUpdatesEnabled(True)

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

    # ------------------------------------------------------------------
    # 标注模式：A/B 点 + 派生窗
    # ------------------------------------------------------------------
    def set_annotation(self, point_a: float | None, point_b: float | None,
                       derived: tuple[float | None, float | None] | None = None) -> None:
        """画标注点 A/B（竖线 + "A"/"B" 标签）与派生窗（半透明矩形）。

        point_a/point_b: 相对记录起点的秒；None = 不画该点。
        derived: 派生窗 (起, 止)；None 或含 None = 不画。
        """
        self._anno_a = None if point_a is None else float(point_a)
        self._anno_b = None if point_b is None else float(point_b)
        for key, val in (("a", self._anno_a), ("b", self._anno_b)):
            for line in self._anno_lines[key]:
                if val is None:
                    line.setVisible(False)
                else:
                    line.setPos(val)
                    line.setVisible(True)
        if derived is None:
            self._anno_region.setVisible(False)
        else:
            d0, d1 = derived
            if d0 is None or d1 is None:
                self._anno_region.setVisible(False)
            else:
                d0, d1 = float(d0), float(d1)
                if d1 < d0:
                    d0, d1 = d1, d0
                self._anno_region.setRegion((d0, d1))
                self._anno_region.setVisible(True)

    def clear_annotation(self) -> None:
        """清掉标注点与派生窗。"""
        self.set_annotation(None, None, None)

    def get_annotation(self) -> tuple[float | None, float | None]:
        return self._anno_a, self._anno_b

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
        self._cancel_pending_click()
        for comp in self.curves:
            self.curves[comp].setData([], [])
        self.clear_annotation()

    def _on_region_changed(self) -> None:
        if self._guard:
            return
        start, end = self.get_window()
        self.windowChanged.emit(start, end)

    def _on_region_finished(self) -> None:
        """拖动结束才发“该测量了”，避免拖窗过程中反复起 EV 测量。"""
        if self._guard:
            return
        start, end = self.get_window()
        self.windowChangeFinished.emit(start, end)
