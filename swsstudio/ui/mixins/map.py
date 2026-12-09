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
        """弹出当前记录的事件位置图（区域图 + 局部放大）。"""
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录，再看事件地图")
            return
        from ..event_map import show_event_map_dialog
        # 当前生产测量的快波方向/延迟（轴向；无生产行时不画）
        phi = dt = None
        row = self.best_mfast(rec) if hasattr(self, "best_mfast") else None
        if row and row.get("source") == "prod_ab":
            try:
                phi = float(row.get("phi_deg"))
                dt = abs(float(row.get("dt_s")))
            except (TypeError, ValueError):
                phi = dt = None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.status_left.setText(f"生成事件地图：{rec.station} {rec.event} …")
        QApplication.processEvents()
        try:
            result = render_event_map(rec, self.cfg.cache_dir,
                                      all_stations=self._station_coords(),
                                      phi_deg=phi, dt_s=dt)
        except MapError as exc:
            self.status_left.setText(f"地图不可用：{exc}")
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "事件地图不可用", str(exc))
            return
        except Exception as exc:  # noqa: BLE001 — 地图失败不能把 UI 槽打崩
            LOG.exception("事件地图生成异常")
            self.status_left.setText(f"地图生成失败：{exc}")
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "事件地图生成失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        old = getattr(self, "_event_map_dialog", None)
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        self._event_map_dialog = show_event_map_dialog(result, self)
        msg = (f"事件位置：{rec.station} {rec.event} · 震中 "
               f"{result.info.get('evla', 0):.3f}°N, {result.info.get('evlo', 0):.3f}°E · "
               f"震中距 {result.info.get('dist_km', 0):.1f} km")
        if result.info.get("phi_deg") is not None:
            msg += f" · 快波 φ={result.info['phi_deg']:+.1f}°"
        self.status_left.setText(msg)


__all__ = ["MapMixin"]
