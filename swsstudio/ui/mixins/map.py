"""当前事件位置图（v0.24：matplotlib 交互版，切事件只更新选中要素）。"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt

from ...core.event_map import MapError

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
            pts[rec.station] = (rec.station, la, lo)
        cache = list(pts.values())
        self._station_coords_cache = cache
        return cache

    def _phi_dt_for(self, rec):
        if rec is None or not hasattr(self, "best_mfast"):
            return None, None
        row = self.best_mfast(rec)
        if not row or row.get("phi_deg") is None:
            return None, None
        try:
            return float(row.get("phi_deg")), abs(float(row.get("dt_s") or 0.0))
        except (TypeError, ValueError):
            return None, None

    def _current_phi_dt(self):
        phi, dt = self._phi_dt_for(getattr(self, "current", None))
        if phi is None:
            # 没有历史 MFAST 时，退回当前正在显示的测量（EV/手动）
            m = getattr(getattr(self, "result_panel", None), "_active_measurement", None)
            try:
                if m is not None and m.phi_deg is not None:
                    return float(m.phi_deg), (None if m.dt_s is None else abs(float(m.dt_s)))
            except (TypeError, ValueError):
                pass
        return phi, dt

    def _event_directions(self) -> dict:
        """全部记录的 (φ, δt)；没有生产测量的记录不进 map（画成灰点）。"""
        out: dict = {}
        for rec in self.records:
            phi, dt = self._phi_dt_for(rec)
            if phi is not None:
                out[rec.id] = (phi, dt)
        return out

    def show_event_map(self) -> None:
        """打开交互式事件图：灰点=筛选内事件，红星=当前事件；切记录实时跟随。"""
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录，再看事件地图")
            return
        from ..event_map_live import LiveEventMapDialog

        old = getattr(self, "_event_map_dialog", None)
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        phi, dt = self._current_phi_dt()
        row_ids = getattr(self, "_row_ids", None)
        ids = list(row_ids) if row_ids is not None else [r.id for r in self.records]
        dlg = LiveEventMapDialog(
            self, records=self.records, visible_ids=ids, current=rec,
            stations=self._station_coords(), cache_dir=self.cfg.cache_dir,
            phi=phi, dt=dt, directions=self._event_directions())
        self._event_map_dialog = dlg
        dlg.finished.connect(lambda *_: self._forget_event_map(dlg))
        dlg.show()
        self.status_left.setText(
            f"事件位置：{rec.station} {rec.event}（全部 {len(self.records)} 条，切记录自动跟随）")

    def _forget_event_map(self, dlg) -> None:
        if getattr(self, "_event_map_dialog", None) is dlg:
            self._event_map_dialog = None

    def _event_map_follow(self, rec) -> None:
        """选中记录变化 ⇒ 只更新红星/局部放大/信息，不重画底图。"""
        dlg = getattr(self, "_event_map_dialog", None)
        if dlg is None or rec is None:
            return
        try:
            if not dlg.isVisible():
                return
            phi, dt = self._current_phi_dt()
            dlg.set_current(rec, phi=phi, dt=dt)
        except RuntimeError:
            self._event_map_dialog = None
        except Exception:  # noqa: BLE001
            LOG.exception("更新事件地图失败")

    def _event_map_sync_visible(self) -> None:
        """筛选变化 ⇒ 只更新灰点集合。"""
        dlg = getattr(self, "_event_map_dialog", None)
        if dlg is None:
            return
        try:
            if dlg.isVisible():
                dlg.set_visible_ids(getattr(self, "_row_ids", []))
        except RuntimeError:
            self._event_map_dialog = None


__all__ = ["MapMixin"]
