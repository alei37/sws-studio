"""波形显示渲染（从 records.py 拆出，P0-2 缓存改造后控制文件长度）。"""
from __future__ import annotations

from ...core.models import Waveform
from ...core.preprocess import preprocess_components
from . import LOG


class RenderMixin:
    def _redraw_waveforms(self, wf=None, s_pick=None, win=None) -> None:
        """按「显示滤波后」复选框决定显示原始还是当前频带滤波后的波形。

        测量始终用滤波后数据（引擎内部处理）；这里只改*显示*，不改变测量输入。
        """
        wf = wf if wf is not None else self.current_wf
        if wf is None:
            return
        s_pick = s_pick if s_pick is not None else getattr(self, "current_s_pick", None)
        if win is None:
            try:
                win = self.wave_panel.get_window()
            except Exception:  # noqa: BLE001
                win = getattr(self, "_current_win", None)
        if win is None:
            dur = float(wf.t[-1])
            win = (max(0.0, (s_pick or 0.0) - self.cfg.default_window_pre),
                   min(dur, (s_pick or 0.0) + self.cfg.default_window_post))
        display = wf
        if self.filtered_check.isChecked():
            band = self._current_band()
            cache = getattr(self, "_cache", None)
            key = (getattr(self.current, "id", ""), band, True)
            cached = cache.get_filtered(key) if cache is not None else None
            if cached is not None:
                display = cached
            else:
                try:
                    e, n, z = preprocess_components(wf.e, wf.n, wf.z, wf.fs, band)
                    display = Waveform(fs=wf.fs, e=e, n=n, z=z, t0=wf.t0,
                                       sac_meta=wf.sac_meta)
                    if cache is not None:
                        cache.put_filtered(key, display)
                except Exception:  # noqa: BLE001
                    LOG.exception("显示滤波失败，退回原始波形")
                    display = wf
        self.wave_panel.set_waveform(display, s_pick, win)
        self._sync_window_spins(win)
