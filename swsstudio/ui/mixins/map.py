"""当前事件位置图：收集台站坐标 + 调用 GMT 出图 + 弹出窗口（v0.18）。"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from ...core.event_map import MapError, render_event_map

LOG = logging.getLogger("swsstudio.ui.main_window")


class MapMixin:
    """MainWindow 的「当前事件在哪里」行为。"""

    def _station_coords(self) -> list[tuple[str, float, float]]:
        """当前 records 里所有有效台站坐标（去重；给区域图做背景）。"""
        cache = getattr(self, "_station_coords_cache", None)
        if cache is not None:
            return cache
        pts: dict[str, tuple[str, float, float]] = {}
        for rec in getattr(self, "records", []) or []:
            meta = rec.meta or {}
            try:
                la = float(meta.get("stla"))
                lo = float(meta.get("stlo"))
            except (TypeError, ValueError):
                continue
            if abs(la) >= 999.0 or abs(lo) >= 999.0:
                continue
            if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
                continue
            # 用**最新**一条事件的坐标（TNC1/TNC2 按日有坐标变化，不能取最早一条）
            pts[rec.station] = (rec.station, la, lo)
        cache = list(pts.values())
        self._station_coords_cache = cache
        return cache

    def show_event_map(self) -> None:
        """弹出当前记录的事件位置图（区域图 + 局部放大），后台渲染不卡界面。"""
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录，再看事件地图")
            return
        from ..event_map import show_pending_map_dialog
        from ..workers import MapThread
        # 当前生产测量的快波方向/延迟（轴向；无生产行时不画）
        phi = dt = None
        row = self.best_mfast(rec) if hasattr(self, "best_mfast") else None
        if row and row.get("source") == "prod_ab":
            try:
                phi = float(row.get("phi_deg"))
                dt = abs(float(row.get("dt_s")))
            except (TypeError, ValueError):
                phi = dt = None
        old = getattr(self, "_event_map_dialog", None)
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        dlg = show_pending_map_dialog(self)
        self._event_map_dialog = dlg
        self.status_left.setText(f"生成事件地图：{rec.station} {rec.event} …")

        self._stop_map_thread()
        # 父对象挂到 QApplication：关窗时线程可能还在跑 GMT（>3 s），
        # 若 parent 是窗口，窗口析构会把运行中的 QThread 一起删掉 ⇒ abort。
        app = QApplication.instance()
        th = MapThread(rec, self.cfg.cache_dir, self._station_coords(),
                       phi=phi, dt=dt, parent=app)

        def _ok(result, _dlg=dlg):
            from shiboken6 import isValid
            if not isValid(self) or not isValid(_dlg):
                return
            if _dlg is not self._event_map_dialog:
                return
            _dlg.set_result(result)
            info = result.info or {}
            msg = (f"事件位置：{rec.station} {rec.event} · 震中 "
                   f"{info.get('evla', 0):.3f}°N, {info.get('evlo', 0):.3f}°E · "
                   f"震中距 {info.get('dist_km', 0):.1f} km")
            if info.get("phi_deg") is not None:
                msg += f" · 快波 φ={info['phi_deg']:+.1f}°"
            self.status_left.setText(msg)

        def _fail(message, _dlg=dlg):
            from shiboken6 import isValid
            if not isValid(self) or not isValid(_dlg):
                return
            if _dlg is not self._event_map_dialog:
                return
            _dlg.set_error(message)
            self.status_left.setText(f"地图生成失败：{message}")

        th.done.connect(_ok)
        th.failed.connect(_fail)
        th.finished.connect(th.deleteLater)
        self._map_thread = th
        th.start()

    def _stop_map_thread(self) -> None:
        th = getattr(self, "_map_thread", None)
        if th is None:
            return
        try:
            running = th.isRunning()
        except RuntimeError:
            running = False
        if running:
            from ..threads import orphan_thread
            orphan_thread(self, th)
        self._map_thread = None


__all__ = ["MapMixin"]
