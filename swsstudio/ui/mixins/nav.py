"""记录切换：去抖 + 邻近预取 + 缓存（P0-2）。

``select_record`` 仍是同步入口（脚本/测试直接调用时行为不变）；表格选中
（键盘 ←/→、鼠标）走这里：标题立即更新，波形/历史加载延后 45 ms，
连续快速切换时只加载最后一条。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ..prefetch import PrefetchThread
from ..record_cache import RecordCache
from ..threads import orphan_thread

#: 连续切换时合并加载的延迟（ms）
NAV_DEBOUNCE_MS = 45


class NavMixin:
    def _init_nav(self) -> None:
        self._cache = RecordCache(40)
        self._pending_rec = None
        self._last_nav = 0.0
        self._prefetch_thread: PrefetchThread | None = None
        self._nav_timer = QTimer(self)
        self._nav_timer.setSingleShot(True)
        self._nav_timer.timeout.connect(self._apply_pending_selection)

    # ------------------------------------------------------------------
    # 选中 → 去抖
    # ------------------------------------------------------------------
    def _on_selection(self) -> None:
        rec = self._selected_record()
        if rec is None or rec is self.current:
            return
        # 选中即同步切记录（load_record 命中缓存时 <1 ms）；只有历史/自动测量
        # 这类“重”负载在连续快速切换时合并（见 _post_select）
        self._nav_from_table = True
        try:
            self.select_record(rec)
        finally:
            self._nav_from_table = False

    def _apply_pending_selection(self) -> None:
        pending = getattr(self, "_pending_post", None)
        self._pending_post = None
        if pending is not None:
            rec, wf, s_pick, win = pending
            if rec is self.current:
                self._run_post_select(rec, wf, s_pick, win)

    def _ensure_current_visible(self, fallback: bool = True) -> None:
        """过滤/去重后，若当前记录不在可见行里 ⇒ 自动切到第一条可见记录。

        否则右侧面板还停在一条看不见的记录上（标题里的「历史 MFAST」会与
        表格里同事件的行对不上 —— 血缘去重后只剩 real，而 current 仍指向
        被隐藏的 nlloc/velest 行）。
        """
        if not self._row_ids:
            # 一条可见行都没有 ⇒ 当前记录必然不可见 ⇒ 清掉，
            # 否则右栏还停在一条看不见的记录上（判定/测量会作用在看不见的行）。
            self._clear_current()
            return
        row = self._row_index.get(self.current.id, -1) if self.current is not None else -1
        if row < 0:
            if not fallback:
                return
            row = 0
        if self.table.currentRow() != row:
            self.table.selectRow(row)          # → rowSelected → _on_selection → select_record
        rec = self.rec_by_id.get(self._row_ids[row])
        if rec is not None and rec is not self.current:   # 信号没触发时的兜底
            self.select_record(rec)

    def _on_window_dragged(self, start: float, end: float) -> None:
        """拖动过程中只同步数字框，不启动测量（否则每个鼠标事件都可能起线程）。"""
        self._sync_window_spins((start, end))

    def _on_window_drag_finished(self, start: float, end: float) -> None:
        self._sync_window_spins((start, end))
        self._schedule_auto_measure()

    def _is_nav_burst(self) -> bool:
        """连续快速切换（80 ms 内又来一次）⇒ 合并加载。"""
        now = time.monotonic()
        burst = (now - getattr(self, "_last_nav", 0.0)) < 0.08
        self._last_nav = now
        return burst

    def _post_select(self, rec, wf, *, defer: bool = False,
                     s_pick=None, win=None) -> None:
        """波形重绘 / 历史 .res / 自动测量：键盘连续切换时 45 ms 合并。

        脚本/测试直接调 ``select_record`` 时 ``defer=False``，行为保持同步。
        """
        if defer:
            self._pending_post = (rec, wf, s_pick, win)
            self._nav_timer.start(NAV_DEBOUNCE_MS)
        else:
            self._pending_post = None
            self._run_post_select(rec, wf, s_pick, win)

    def _run_post_select(self, rec, wf, s_pick=None, win=None) -> None:
        if rec is not self.current:
            return
        # 唯一一次波形重绘（正常切换不再在 select_record 里先画一遍）
        self._redraw_waveforms(wf, s_pick, win)
        n_hist = self._show_history_mfast(rec, wf)
        if not n_hist:
            # 没有历史 MFAST：内存 → SQLite 摘要 → 空态；自动 EV 照常排队
            saved = self._latest_by_record.get(rec.id)
            if not saved and hasattr(self, "_restore_measurements"):
                saved = self._restore_measurements(rec.id)
            if saved:
                self._show_measurements(saved)
            else:
                self.result_panel.clear()
            has_wave = any((m.artifacts or {}).get("fast") is not None
                           for m in (saved or ()))
            if not has_wave:
                self._schedule_auto_measure(delay_ms=0)
        self._schedule_check()
        self._start_prefetch(rec)
        self._event_map_follow(rec)

    # ------------------------------------------------------------------
    # 预取
    # ------------------------------------------------------------------
    def _start_prefetch(self, rec) -> None:
        cache = getattr(self, "_cache", None)
        if cache is None or not self._row_ids:
            return
        idx = self._row_index.get(rec.id)
        if idx is None:
            return
        ids = self._row_ids
        targets = []
        for i in (idx + 1, idx + 2, idx - 1):
            if 0 <= i < len(ids):
                r = self.rec_by_id.get(ids[i])
                if r is not None and r is not rec:
                    targets.append(r)
        if not targets:
            return
        self._stop_prefetch()
        # 父对象挂 QApplication：预取线程可能在关窗瞬间还在读 SAC，
        # parent 是窗口时窗口析构会把运行中的 QThread 一起删掉
        app = QApplication.instance()
        band = None
        if getattr(self, "filtered_check", None) is not None                 and self.filtered_check.isChecked():
            band = self._current_band()
        th = PrefetchThread(cache, targets, getattr(self.cfg, "mfast_root", None),
                            parent=app, band=band)
        th.setObjectName("PrefetchThread")
        th.finished.connect(th.deleteLater)
        self._prefetch_thread = th
        th.start()

    def _stop_prefetch(self) -> None:
        th = getattr(self, "_prefetch_thread", None)
        if th is None:
            return
        try:
            running = th.isRunning()
        except RuntimeError:
            running = False
        if running:
            orphan_thread(self, th)
        self._prefetch_thread = None

    # ------------------------------------------------------------------
    # 缓存失效
    # ------------------------------------------------------------------
    def _cache_clear(self) -> None:
        cache = getattr(self, "_cache", None)
        if cache is not None:
            cache.clear()
        built = getattr(self, "_history_built", None)
        if built is not None:
            built.clear()
        self._latest_by_record.clear()
        order = getattr(self, "_latest_order", None)
        if order is not None:
            order.clear()
        self._stop_prefetch()
        if getattr(self, "_nav_timer", None) is not None:
            self._nav_timer.stop()
        self._pending_rec = None
