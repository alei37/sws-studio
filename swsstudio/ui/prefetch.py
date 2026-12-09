"""邻近记录后台预取（P0-2）。

只做两件纯 I/O 的事：``load_record``（原生 SAC 读）与 ``find_rows``（读 .res）。
不碰 Qt 控件、不跑测量内核；每处理一条检查一次中断标志，关窗可立即退出。
"""
from __future__ import annotations

from PySide6.QtCore import QThread

from ..core.history import find_rows as find_history_rows
from ..core.models import Waveform
from ..core.preprocess import preprocess_components
from ..core.sacio import load_record


class PrefetchThread(QThread):
    def __init__(self, cache, records, mfast_root, parent=None, band=None):
        super().__init__(parent)
        self.cache = cache
        self.records = list(records or [])
        self.mfast_root = mfast_root
        self.band = tuple(band) if band else None
        self.setObjectName("PrefetchThread")

    def run(self) -> None:  # noqa: D401
        for rec in self.records:
            if self.isInterruptionRequested():
                return
            if self.cache.get_wf(rec.id) is None:
                try:
                    wf = load_record(rec)
                except Exception:  # noqa: BLE001 — 预取失败不打扰用户
                    wf = None
                if wf is not None and not self.isInterruptionRequested():
                    self.cache.put_wf(rec.id, wf)
                    if self.band is not None and self.cache.get_filtered(
                            (rec.id, self.band, True)) is None:
                        try:
                            e, n, z = preprocess_components(
                                wf.e, wf.n, wf.z, wf.fs, self.band)
                            if not self.isInterruptionRequested():
                                self.cache.put_filtered(
                                    (rec.id, self.band, True),
                                    Waveform(fs=wf.fs, e=e, n=n, z=z, t0=wf.t0,
                                             sac_meta=wf.sac_meta))
                        except Exception:  # noqa: BLE001 — 预取失败不打扰用户
                            pass
            if self.mfast_root and not self.isInterruptionRequested():
                key = (str(self.mfast_root), rec.lineage, rec.station, rec.event)
                if self.cache.get_history(key) is None:
                    try:
                        rows = find_history_rows(self.mfast_root, rec.lineage,
                                                 rec.station, rec.event)
                    except Exception:  # noqa: BLE001
                        rows = []
                    if not self.isInterruptionRequested():
                        self.cache.put_history(key, rows)
