"""交互式事件位置图（matplotlib 客户端绘制，切事件只动 scatter）。

底图（灰度地形）由 GMT 只渲染一次并缓存；断层/台站/事件/快波方向全部是
matplotlib artist。切记录时只更新选中的星标、连线、局部范围和信息文字，
不再起 GMT 子进程。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox,
                               QFileDialog, QLabel, QPushButton, QVBoxLayout)

from ..core.event_map import MapError, _event_info, event_time
from ..core.event_map_live import (event_points, fault_segments, local_bounds,
                                   map_bounds, station_points)
from . import theme as T

LOG = logging.getLogger("swsstudio.ui.event_map_live")

_NOTE = (
    "灰色短棒=事件快波方向 φ（轴向，长度固定）　灰点=没有 φ 的事件　红星=当前事件　"
    "蓝色三角=当前台站　灰色三角=其他台站　红色粗线=当前事件的 φ　"
    "红虚线框=右侧局部放大范围　深灰线=活动断层。白底，不画地形。"
)


class LiveEventMapDialog(QDialog):
    """区域图 + 局部放大；``set_current`` 只更新选中要素，毫秒级。"""

    def __init__(self, parent=None, *, records, visible_ids, current,
                 stations, cache_dir, phi=None, dt=None, directions=None):
        super().__init__(parent)
        self._all_records = list(records or [])
        self._visible_ids = None if visible_ids is None else set(visible_ids)
        self._current = current
        self._stations = list(stations or [])
        self._phi = phi
        self._dt = dt
        self._directions = dict(directions or {})
        self._cache_root = str(cache_dir or (Path.home() / ".cache" / "swsstudio"))
        self._bounds = map_bounds(self._all_records, self._stations, current)
        self._bg = None
        self._bg_path = None

        self.resize(1240, 760)
        self.setWindowTitle("事件位置")
        lay = QVBoxLayout(self)
        self.title_label = QLabel("<b>事件位置</b>")
        self.title_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.title_label)

        self.fig = Figure(figsize=(12.0, 5.6), dpi=100, facecolor="white")
        self.canvas = FigureCanvas(self.fig)
        lay.addWidget(self.canvas, 1)
        self.ax_reg = self.fig.add_axes([0.05, 0.08, 0.55, 0.86])
        self.ax_loc = self.fig.add_axes([0.66, 0.08, 0.32, 0.86])
        for ax in (self.ax_reg, self.ax_loc):
            ax.set_facecolor("white")
            ax.tick_params(labelsize=8, colors="#555")
            for sp in ax.spines.values():
                sp.set_color("#999")

        self.info_label = QLabel("")
        self.info_label.setTextFormat(Qt.RichText)
        self.info_label.setWordWrap(True)
        lay.addWidget(self.info_label)
        note = QLabel(_NOTE)
        note.setStyleSheet("color:#888; font-size:11px;")
        note.setWordWrap(True)
        lay.addWidget(note)

        row = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        row.button(QDialogButtonBox.Close).setText("关闭")
        row.rejected.connect(self.reject)
        self.only_filtered = QCheckBox("只显示当前筛选结果")
        self.only_filtered.setChecked(False)   # 默认画**全部**事件；勾选后才只看筛选
        self.only_filtered.toggled.connect(lambda _: self._refresh_events())
        row.addButton(self.only_filtered, QDialogButtonBox.ActionRole)
        self.save_btn = QPushButton("保存当前图…", self)
        self.save_btn.clicked.connect(self._save)
        row.addButton(self.save_btn, QDialogButtonBox.ActionRole)
        lay.addWidget(row)

        self._build_base()
        self._refresh_events()
        self.set_current(current, phi=phi, dt=dt)

    # ------------------------------------------------------------------
    def _build_base(self) -> None:
        x0, x1, y0, y1 = self._bounds
        for ax in (self.ax_reg, self.ax_loc):
            ax.set_xlim(x0, x1)
            ax.set_ylim(y0, y1)
            ax.set_aspect(1.0 / max(0.2, np.cos(np.deg2rad((y0 + y1) / 2.0))))
            ax.grid(True, ls=":", color="#cfcac0", lw=0.5, zorder=1)
        self.ax_reg.set_xlabel("Longitude (°E)", fontsize=8)
        self.ax_reg.set_ylabel("Latitude (°N)", fontsize=8)
        self.ax_loc.set_xlabel("Longitude (°E)", fontsize=8)

        for lon, lat in fault_segments():
            for ax in (self.ax_reg, self.ax_loc):
                ax.plot(lon, lat, color="#555", lw=0.9, zorder=2)

        st = station_points(self._stations)
        if st:
            arr = np.array([[p[0], p[1]] for p in st])
            for ax in (self.ax_reg, self.ax_loc):
                ax.scatter(arr[:, 0], arr[:, 1], marker="^", s=26,
                           facecolor="#9a9a9a", edgecolor="#555", lw=0.5,
                           zorder=4, label="stations")
        # 事件：有 φ 的画短棒（LineCollection），没有 φ 的退化成小灰点
        self._bars_reg = LineCollection([], colors="#777", linewidths=0.9,
                                        alpha=0.65, zorder=3)
        self._bars_loc = LineCollection([], colors="#777", linewidths=0.9,
                                        alpha=0.65, zorder=3)
        self._nodir_reg = self.ax_reg.scatter([], [], s=8, c="#888", alpha=0.5,
                                             lw=0, zorder=3)
        self._nodir_loc = self.ax_loc.scatter([], [], s=8, c="#888", alpha=0.5,
                                             lw=0, zorder=3)
        self.ax_reg.add_collection(self._bars_reg)
        self.ax_loc.add_collection(self._bars_loc)

        self._sel_reg = self.ax_reg.scatter([], [], marker="*", s=190, c="#d62728",
                                            edgecolor="white", lw=0.6, zorder=7)
        self._sel_loc = self.ax_loc.scatter([], [], marker="*", s=190, c="#d62728",
                                            edgecolor="white", lw=0.6, zorder=7)
        self._cur_sta_reg = self.ax_reg.scatter([], [], marker="^", s=70, c="#1f77b4",
                                                edgecolor="white", lw=0.6, zorder=8)
        self._cur_sta_loc = self.ax_loc.scatter([], [], marker="^", s=70, c="#1f77b4",
                                                edgecolor="white", lw=0.6, zorder=8)
        self._line_reg, = self.ax_reg.plot([], [], "--", color="#d62728", lw=1.0, zorder=6)
        self._line_loc, = self.ax_loc.plot([], [], "--", color="#d62728", lw=1.0, zorder=6)
        # 当前事件的 φ：白色描边 + 红色粗线，保证在白底/灰棒背景上够醒目
        for ax, name in ((self.ax_reg, "_phi_halo_reg"), (self.ax_loc, "_phi_halo_loc")):
            setattr(self, name, ax.plot([], [], "-", color="white", lw=5.5, zorder=5)[0])
        self._phi_reg, = self.ax_reg.plot([], [], "-", color="#d62728", lw=3.0, zorder=6)
        self._phi_loc, = self.ax_loc.plot([], [], "-", color="#d62728", lw=3.0, zorder=6)
        self._zoom = Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False,
                               ec="#d62728", ls="--", lw=1.0, zorder=5)
        self.ax_reg.add_patch(self._zoom)

    # ------------------------------------------------------------------
    def _refresh_events(self) -> None:
        recs = self._all_records
        if self.only_filtered.isChecked() and self._visible_ids is not None:
            recs = [r for r in recs if r.id in self._visible_ids]
        segs_reg = []
        segs_loc = []
        nodir = []
        for lon, lat, rid in event_points(recs):
            d = self._directions.get(rid)
            if not d:
                nodir.append((lon, lat))
                continue
            phi = float(d[0])
            ang = np.deg2rad(phi)
            # 「短棒」按图幅给固定屏长：区域图约 0.03°，局部图约 0.011°
            for L, out in ((0.015, segs_reg), (0.0055, segs_loc)):
                dx, dy = np.sin(ang) * L, np.cos(ang) * L
                out.append([(lon - dx, lat - dy), (lon + dx, lat + dy)])
        self._bars_reg.set_segments(segs_reg)
        self._bars_loc.set_segments(segs_loc)
        arr = np.array(nodir) if nodir else np.empty((0, 2))
        for scatter in (self._nodir_reg, self._nodir_loc):
            scatter.set_offsets(arr)
        self.canvas.draw_idle()

    def _event_count(self) -> int:
        """当前画在图上的事件数（短棒 + 无 φ 灰点）。"""
        return len(self._bars_reg.get_segments()) + len(self._nodir_reg.get_offsets())

    def set_visible_ids(self, ids) -> None:
        self._visible_ids = set(ids or ())
        if self.only_filtered.isChecked():
            self._refresh_events()

    # ------------------------------------------------------------------
    def _clear_current_artists(self) -> None:
        empty = np.empty((0, 2))
        for scatter in (self._sel_reg, self._sel_loc, self._cur_sta_reg, self._cur_sta_loc):
            scatter.set_offsets(empty)
        for line in (self._line_reg, self._line_loc):
            line.set_data([], [])
        for line in (self._phi_reg, self._phi_loc, self._phi_halo_reg, self._phi_halo_loc):
            line.set_data([], [])
            line.set_visible(False)

    def set_current(self, rec, phi=None, dt=None) -> None:
        self._current = rec
        if phi is None and rec is not None:
            d = self._directions.get(rec.id)
            if d:
                phi, dt = d
        self._phi, self._dt = phi, dt
        if rec is None:
            self._clear_current_artists()
            self.info_label.setText("没有选中记录")
            self.canvas.draw_idle()
            return
        meta = rec.meta or {}
        try:
            info = _event_info(rec)
        except MapError as exc:
            self._clear_current_artists()
            self.info_label.setText(f"<span style='color:#c00'>{exc}</span>")
            self.canvas.draw_idle()
            return
        evlo, evla = info["evlo"], info["evla"]
        stlo, stla = info["stlo"], info["stla"]
        self._sel_reg.set_offsets([[evlo, evla]])
        self._sel_loc.set_offsets([[evlo, evla]])
        self._cur_sta_reg.set_offsets([[stlo, stla]])
        self._cur_sta_loc.set_offsets([[stlo, stla]])
        for line in (self._line_reg, self._line_loc):
            line.set_data([evlo, stlo], [evla, stla])
        if phi is not None:
            ang = np.deg2rad(float(phi))
            for line, halo, L in ((self._phi_reg, self._phi_halo_reg, 0.085),
                                  (self._phi_loc, self._phi_halo_loc, 0.028)):
                dx, dy = np.sin(ang) * L, np.cos(ang) * L
                xs = [evlo - dx, evlo + dx]
                ys = [evla - dy, evla + dy]
                line.set_data(xs, ys)
                halo.set_data(xs, ys)
                line.set_visible(True)
                halo.set_visible(True)
        else:
            for line in (self._phi_reg, self._phi_loc,
                         self._phi_halo_reg, self._phi_halo_loc):
                line.set_visible(False)

        x0, x1, y0, y1 = local_bounds(evlo, evla, stlo, stla)
        self.ax_loc.set_xlim(x0, x1)
        self.ax_loc.set_ylim(y0, y1)
        self._zoom.set_xy((x0, y0))
        self._zoom.set_width(x1 - x0)
        self._zoom.set_height(y1 - y0)
        self.ax_loc.set_title(f"{rec.station} {rec.event}", fontsize=8, color="#333")

        t = info.get("time")
        time_txt = t.strftime("%Y-%m-%d %H:%M") if t is not None else "时间未知"
        bits = [f"<b>{rec.station}</b> {rec.event}",
                f"事件 {time_txt}（{info.get('time_basis', '文件时基')}）",
                f"震中 {evla:.4f}°N, {evlo:.4f}°E",
                f"台站 {stla:.4f}°N, {stlo:.4f}°E",
                f"震中距 {info.get('dist_km', 0):.1f} km"]
        if phi is not None:
            bits.append(f"快波 φ={float(phi):+.1f}°（轴向）")
            if dt is not None:
                bits.append(f"δt={float(dt) * 1000:.0f} ms")
        if info.get("mag") is not None:
            bits.append(f"M {info['mag']:.1f}")
        if info.get("evdp") is not None:
            bits.append(f"深度 {info['evdp']:.1f} km")
        self.info_label.setText("　".join(bits))
        self.setWindowTitle(f"事件位置 — {rec.station} {rec.event}")
        self.title_label.setText(
            f"<b>{rec.station}</b> {rec.event} "
            f"<span style='color:#888'>[{rec.period or ''} · {rec.lineage or ''}]</span>")
        self.canvas.draw_idle()

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存事件地图", "event_map.png",
                                              "PNG (*.png)")
        if path:
            self.fig.savefig(path, dpi=160, bbox_inches="tight")
