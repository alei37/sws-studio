"""记录表功能：数据集扫描/加载、表格填充、过滤去重、选中记录与波形重绘。"""
from __future__ import annotations

from . import (LOG)
import csv
from PySide6.QtCore import (
    QTimer,
    Qt,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)
from pathlib import Path
from .. import theme as T
from ...config import DEMO_DATA_DIR
from ...core.catalog import (
    best_grade,
    best_row,
)
from ...core.models import (
    DECISION_CYCLE,
    DECISION_FAIL,
    DECISION_FLAG,
    DECISION_LABELS,
    DECISION_PASS,
    DECISION_PENDING,
    Record,
    Waveform,
)
from ...core.preprocess import preprocess_components
from ...core.queue import lineage_rank
from ...core.sacio import load_record
from ..record_table import TableRow
from ..workers import ScanThread


class RecordsMixin:
    """MainWindow 的记录表相关行为（数据集、表格、过滤、选中）。"""

    def _on_dataset_changed(self) -> None:
        if self.dataset_combo.currentData() == "browse":
            self.browse_dataset()
            return
        kind = self.dataset_combo.currentData()
        if kind in ("demo", "config"):
            self.cfg.last_dataset = kind
            self._schedule_config_save()
        self.load_dataset(kind)

    def load_dataset(self, kind: str | None = None) -> None:
        """按 ``kind`` 扫描（``None`` = 用下拉框当前项）。

        注意：不能只看下拉框 —— 调用方可能还没切下拉就直接传 "config"，
        之前就是这样导致 ``load_dataset("config")`` 静默又扫了一遍 demo。
        """
        kind = kind or self.dataset_combo.currentData()
        if kind == "demo":
            self._scan_roots([str(DEMO_DATA_DIR)], None, "demo")
            return
        roots = [str(Path(p).expanduser()) for p in self.cfg.data_roots]
        self._scan_roots(roots, str(self.cfg.mfast_root), "real",
                         table_tsv=self.cfg.effective_table_tsv())

    def _scan_roots(self, roots: list[str], mfast_root: str | None, label: str,
                    table_tsv: str | None = None, force: bool = False) -> None:
        if self._scan_thread is not None and self._scan_thread.isRunning():
            # 首次启动的 demo 扫描可能还没结束；此时切数据源不能静默丢弃请求，
            # 排队等当前扫描结束再跑（先进先出，别互相覆盖）。
            self._pending_scans.append((roots, mfast_root, label, table_tsv, force))
            self.status_left.setText(f"已排队扫描：{label}（等待当前扫描结束）")
            return
        # 记住这次实际扫描的 spec：重新扫描必须扫同一份（v0.18 修：
        # 取消/浏览目录后 reload 会扫错数据源）
        self._active_scan = (list(roots), mfast_root, label, table_tsv, force)
        self.status_left.setText(f"扫描中：{label} …")
        self.reload_btn.setEnabled(False)
        th = ScanThread(roots, mfast_root, self,
                        all_grades_tsv=getattr(self.cfg, "mfast_all_tsv", None),
                        table_tsv=table_tsv,
                        cache_dir=getattr(self.cfg, "cache_dir", None),
                        force=force,
                        nograde_tsv=getattr(self.cfg, "mfast_nograde_tsv", None))
        th.progress.connect(lambda n, total: self.status_left.setText(
            f"扫描中：{label} … 已收录 {n} 条 / 文件名 {total}"))
        th.ok.connect(lambda recs, stats: self._on_scanned(recs, stats, label))
        th.failed.connect(lambda msg: self.status_left.setText(f"扫描失败：{msg}"))
        th.finished.connect(self._on_scan_finished)
        th.finished.connect(th.deleteLater)
        self._scan_thread = th
        th.start()

    def _on_scan_finished(self) -> None:
        """扫描线程结束（成功 / 失败 / 被取消）：复位按钮 + 跑队列里的下一个。"""
        sender = self.sender()
        if sender is not None and sender is not self._scan_thread:
            # 旧扫描的 finished 晚到：新扫描已经接管，别把 _scan_thread 清空
            return
        self._scan_thread = None
        self.reload_btn.setEnabled(True)
        self._run_pending_scan()

    def _run_pending_scan(self) -> None:
        """跑队列里的下一个扫描请求（先进先出）。"""
        if not self._pending_scans:
            return
        pend = self._pending_scans.pop(0)
        QTimer.singleShot(0, lambda: self._scan_roots(*pend))


    def _on_scanned(self, records: list[Record], stats: dict, label: str) -> None:
        sender = self.sender()
        if sender is not None and self._scan_thread is not None and sender is not self._scan_thread:
            return
        self.reload_btn.setEnabled(True)
        # 新扫描 = 旧体检结果/线程作废；先停掉旧线程（晚到的 finished 会被 sender 守卫丢掉）
        if hasattr(self, "_stop_qc_thread"):
            self._stop_qc_thread()
        self._station_coords_cache = None
        if hasattr(self, "_cache_clear"):
            self._cache_clear()
        # 重新扫描/换口径：生产映射、体检缓存、跨血缘分组全部作废
        if hasattr(self, "_invalidate_check_context"):
            self._invalidate_check_context()
        self._qc_results = {}
        self._last_check_payload = {}
        if hasattr(self, "health_combo"):
            self.health_combo.setCurrentIndex(0)
            self.health_combo.setEnabled(False)
            self.susp_btn.setEnabled(False)
            self.next_susp_btn.setEnabled(False)
            self.health_label.setText("体检：等待后台…")
        if hasattr(self, "_decision_undo_stack"):
            self._decision_undo_stack.clear()
        self.records = sorted(records, key=lambda r: (r.station, r.event, r.period or ""))
        self.rec_by_id = {r.id: r for r in self.records}
        try:
            self.store.upsert_records(self.records)
        except Exception:  # noqa: BLE001
            LOG.exception("写入 records 表失败")
        self.reviews = self.store.get_reviews()
        self._rebuild_facets()
        self._populate_table()
        if not self.records:
            # 空目录：必须清掉 current —— 否则判定/测量会作用在上一个数据集的旧记录上
            self._clear_current(
                "该目录没有可用的三分量记录（需要同名 .e/.n/.z）。")
        # 恢复上次的工作现场；没有则自动选中第一条
        elif self.current is None:
            last = getattr(self.cfg, "last_record_id", "") or ""
            row = self._row_index.get(last)
            self.table.selectRow(row if row is not None else 0)
        self.status_left.setText(
            f"{label}：{stats.get('n_records', len(records))} 条记录 / "
            f"{stats.get('n_stations', 0)} 台 / 历史 MFAST 关联 {stats.get('n_with_mfast', 0)} 条")
        self._refresh_stats()
        if hasattr(self, "_schedule_auto_health"):
            self._schedule_auto_health()

    def _rebuild_facets(self) -> None:
        """预计算评级/无评级原因/去重组数（8341 条时每次过滤都全表扫会很卡）。"""
        grades: dict[str, int] = {}
        reasons: dict[str, int] = {}
        groups: set[tuple] = set()
        for rec in self.records:
            g = best_grade(rec)
            if g:
                grades[g] = grades.get(g, 0) + 1
            r = self._nograde_reason(rec)
            if r:
                reasons[r] = reasons.get(r, 0) + 1
            groups.add(self._group_key(rec))
        self._facet_grades = grades
        self._facet_reasons = reasons
        self._facet_group_count = len(groups)

    @staticmethod
    def _event_label(rec) -> str:
        """事件列的显示名：去掉尾部的站码（存储/关联用完整 basename）。"""
        suffix = f".{rec.station}"
        if rec.event and rec.event.endswith(suffix):
            return rec.event[: -len(suffix)]
        return rec.event

    def _populate_table(self) -> None:
        """重建整张表（模型只装可见行 ⇒ 过滤 = 重建模型，不再 setRowHidden）。"""
        self.table.blockSignals(True)
        try:
            # 行对象**只建一次**并缓存：过滤时复用（判定/标注列由 update_by_id 就地改）
            self._rows_by_id = {rec.id: self._make_row(rec) for rec in self.records}
        finally:
            self.table.blockSignals(False)
        self._apply_filter()

    def _make_row(self, rec: Record) -> TableRow:
        """把一条记录转成表格行（纯数据，不碰表格）。"""
        best = self.best_mfast(rec)
        review = self.reviews.get(rec.id)
        decision = review.decision if review else DECISION_PENDING
        health_text, health_level, health_tip = self._health_cell(rec, best)
        cells = [
            rec.station, self._event_label(rec), rec.period or "—", rec.lineage or "—",
            "" if rec.s_pick is None else f"{rec.s_pick:.2f}",
            (best.get("grade") or "—") if best else "—",
            "" if not best else f"{float(best.get('phi_deg', 0)):.1f}",
            "" if not best else f"{float(best.get('dt_s', 0)) * 1000:.0f}",
            DECISION_LABELS.get(decision, decision),
            "",
            health_text,
        ]
        nograde_code = ""
        nograde_tooltip = ""
        if not best:
            # 历史 MFAST 没出测量 ⇒ 列内给短码 + tooltip 说清原因
            info = self._nograde.get((rec.lineage or "", rec.station, rec.basename))
            if info:
                snr = info.get("max_snr")
                extra = f"（最大 SNR {snr}）" if snr else ""
                nograde_code = info.get("code", "—")
                if info.get("reason") == "snr_gate":
                    try:
                        nograde_code = f"SNR {float(snr):.1f}"
                    except (TypeError, ValueError):
                        pass
                nograde_tooltip = "无评级原因：" + info["text"] + extra
            else:
                nograde_tooltip = "历史 MFAST 无测量（未在成因表里，可能未被送测）"
        return TableRow(
            record_id=rec.id,
            cells=cells,
            decision=decision,
            nograde_code=nograde_code,
            nograde_tooltip=nograde_tooltip,
            # ⚠ 标注库存的是**规范长 id**（canonical_record_id），不是 catalog 的短 id
            has_annotation=self._anno_key(rec) in getattr(self, "_anno_ids", ()),
            health_level=health_level,
            health_tooltip=health_tip,
        )

    @staticmethod
    def best_mfast(rec: Record) -> dict | None:
        """表格 φ/δt/评级 显示的那条历史测量 —— 必须与生产表一致。

        口径统一到 `catalog.best_row()`：有生产表行就用它（下游统计用的就是它），
        否则按重选规则取最优。旧的「按评级字母排序」会在 143 条上取错行。
        """
        return best_row(rec)

    @staticmethod
    def _decision_color(decision: str) -> str:
        return {DECISION_PASS: T.OK, DECISION_FAIL: T.BAD,
                DECISION_FLAG: T.WARN,
                DECISION_CYCLE: T.BAD}.get(decision, T.FG_DIM)

    @staticmethod
    def _group_key(rec) -> tuple[str, str, str]:
        """(台站, 期, 事件) —— 三条定位血缘的同一事件属同一组；跨期不合并。"""
        if rec is None:
            return ("", "", "")
        return (rec.station, rec.period or "", rec.basename)

    def _lineage_rank(self, rec) -> tuple[int, str, str]:
        if rec is None:
            return (99, "", "")
        rank, name = lineage_rank(rec.lineage or "")
        return (rank, name, rec.id)

    def _dedupe_ids(self, ids: list[str]) -> list[str]:
        """同组只留一条（血缘优先级 real > nlloc > velest），保持原顺序。"""
        groups: dict[tuple[str, str, str], list[str]] = {}
        for rid in ids:
            groups.setdefault(self._group_key(self.rec_by_id.get(rid)), []).append(rid)
        keep: set[str] = set()
        for members in groups.values():
            best = min(members, key=lambda rid: self._lineage_rank(self.rec_by_id.get(rid)))
            keep.add(best)
        return [rid for rid in ids if rid in keep]

    def _nograde_reason(self, rec) -> str:
        """返回该记录「无评级」的原因码（'' = 有评级或未知）。"""
        if rec is None:
            return ""
        if best_grade(rec):
            return ""
        info = self._nograde.get((rec.lineage or "", rec.station, rec.basename))
        return info.get("reason", "") if info else ""

    def _nograde_ok(self, rec) -> bool:
        mode = self.nograde_combo.currentData() if hasattr(self, "nograde_combo") else "all"
        if mode in (None, "all"):
            return True
        reason = self._nograde_reason(rec)
        if mode == "graded":
            return bool(best_grade(rec))
        return reason == mode

    def _grade_ok(self, rec) -> bool:
        """按「评级」下拉框过滤记录（评级取历史 MFAST 的最好一档 A/B/C/D/N）。"""
        mode = self.grade_combo.currentData() if hasattr(self, "grade_combo") else "all"
        if mode == "all" or rec is None:
            return True
        g = best_grade(rec)
        if mode == "ab":
            return g in ("A", "B")
        if mode == "cd":
            return g in ("C", "D")
        if mode == "null":
            return g == "N"
        if mode == "nonab":
            return g in ("C", "D", "N")
        return True

    def _apply_filter(self, fallback: bool = True) -> None:
        """过滤 + 去重 + 文本匹配 ⇒ 重建模型（只装可见行）。

        ``fallback=False``：当前记录被筛掉时不要自动跳到第一行（判定流程
        会紧接着显式选“下一条”，否则会多加载一次第一行）。
        """
        text = self.filter_edit.text().strip().lower()
        ids: list[str] = []
        for rec in self.records:
            rid = rec.id
            if self._queue_only and rid not in self._queue_ids:
                continue
            if self.queue_priority_check.isChecked() and rid not in self._queue_priority_ids:
                continue
            if not self._grade_ok(rec):
                continue
            if not self._nograde_ok(rec):
                continue
            if not self._health_ok(rec):
                continue
            if not self._decision_ok(rec):
                continue
            ids.append(rid)
        if self.dedupe_check.isChecked():
            ids = self._dedupe_ids(ids)
        # SNR 隐藏放在去重之后：先按血缘选组代表（real 优先），
        # 代表被隐藏就整组隐藏；不能让 nlloc/velest 兄弟顶上来冒充 real。
        if not self._snr2_all_ok():
            ids = [rid for rid in ids if self._snr2_ok(self.rec_by_id.get(rid))]
        if self._nograde_hidden():
            ids = [rid for rid in ids if self._nograde_ok2(self.rec_by_id.get(rid))]
        if text:
            keep: list[str] = []
            for rid in ids:
                rec = self.rec_by_id.get(rid)
                if rec is None:
                    continue
                review = self.reviews.get(rid)
                hay = " ".join([rec.station, self._event_label(rec), rec.period or "", rec.lineage or "",
                                DECISION_LABELS.get(review.decision if review else DECISION_PENDING, "")]).lower()
                if text in hay:
                    keep.append(rid)
            ids = keep
        cache = getattr(self, "_rows_by_id", {})
        rows: list[TableRow] = []
        for rid in ids:
            row = cache.get(rid)
            if row is None:
                rec = self.rec_by_id.get(rid)
                if rec is None:
                    continue
                row = self._make_row(rec)
                cache[rid] = row
            q = getattr(self, "_queue_tooltip", {}).get(rid)
            if q:
                row.tooltip = q
            rows.append(row)
        self.table.set_rows(rows)
        # 模型可能按表头排序重排 ⇒ 以模型实际顺序为准
        rows = self.table.rows()
        self._row_ids = [r.record_id for r in rows]
        self._row_index = {r.record_id: i for i, r in enumerate(rows)}
        self._ensure_current_visible(fallback=fallback)
        self._refresh_stats(shown=len(rows))      # 显示条数会随过滤/去重变化
        self._event_map_sync_visible()

    def _clear_current(self, hint: str = "") -> None:
        """清掉当前记录（右栏、标注、测量结果都复位）。"""
        self._save_comment_draft()
        self.current = None
        self.current_wf = None
        self.current_s_pick = None
        self.wave_panel.clear()
        self.result_panel.clear()
        self.annotate_panel.set_context(None, None)
        self.annotate_panel.load_annotation(None)
        self.header_label.setText("（没有记录）")
        self.truth_label.setText("")
        if hint:
            self.measure_hint.setText(hint)
        self.table.clearSelection()

    def _selected_record(self) -> Record | None:
        rid = self.table.selected_record_id()
        if not rid:
            return None
        return self.rec_by_id.get(rid)

    def _on_rows_reordered(self) -> None:
        """表头排序后同步 _row_ids/_row_index，并把当前行重新选中。"""
        rows = self.table.rows()
        self._row_ids = [r.record_id for r in rows]
        self._row_index = {r.record_id: i for i, r in enumerate(rows)}
        rid = self.current.id if self.current is not None else ""
        row = self._row_index.get(rid)
        if row is not None:
            self.table.selectRow(row)

    def select_record(self, rec: Record) -> None:
        self._save_comment_draft()
        self.current = rec
        cache = getattr(self, "_cache", None)
        wf = cache.get_wf(rec.id) if cache is not None else None
        try:
            if wf is None:
                wf = load_record(rec)
                if cache is not None:
                    cache.put_wf(rec.id, wf)
        except Exception as exc:  # noqa: BLE001
            self.current_wf = None
            self.current_s_pick = None
            self._current_win = None
            self._history_record_id = None
            self.wave_panel.clear()
            self.result_panel.clear()
            self.annotate_panel.set_context(None, None)
            self.annotate_panel.load_annotation(None)
            self.header_label.setText(f"{rec.station} {rec.event} — 读取失败")
            self.truth_label.setText("")
            self.comment_edit.clear()
            self.measure_hint.setText(f"读取波形失败：{exc}")
            self.measure_btn.setEnabled(False)
            for b in (self.pass_btn, self.fail_btn, self.flag_btn, self.cycle_btn):
                b.setEnabled(False)
            return
        self.current_wf = wf
        self.measure_btn.setEnabled(True)
        for b in (self.pass_btn, self.fail_btn, self.flag_btn, self.cycle_btn):
            b.setEnabled(True)
        s_pick = rec.s_pick if rec.s_pick is not None else self._fallback_s_pick(wf)
        self.current_s_pick = s_pick
        dur = float(wf.t[-1])
        if s_pick is not None:
            default_win = (max(0.0, s_pick - self.cfg.default_window_pre),
                           min(dur, s_pick + self.cfg.default_window_post))
        else:
            default_win = (max(0.0, dur * 0.2), min(dur, dur * 0.2 + 2.5))
        self._current_win = default_win
        # 键盘连续快速切换：波形重绘与历史/自动测量一起延后 45 ms，只画最后一条
        defer = getattr(self, "_nav_from_table", False) and self._is_nav_burst()
        if s_pick is None:
            # 无 S 拾取：不允许硬凑窗，提示标注「无有效 S（排除）」
            self.measure_hint.setText(
                "⚠ 该记录没有 S 拾取（t0/t5/t6 全空）⇒ 标注模式下请选「判定 → 无有效 S（排除）」，"
                "不要硬凑窗；测量收益不可信。")
        elif not self._annotate_mode():
            self.measure_hint.setText(
                "拖动波形上的半透明窗口选窗；Space 测量；1/2/3 = 合格/不合格/待复核；←/→ 切换记录。")
        # 标注：切记录时自动载入该记录已有标注
        self._load_annotation_for_current()
        # 切记录先清掉上一条的 MFAST 自选窗
        self.wave_panel.clear_mfast_windows()
        # 历史 MFAST / 检查 / 预取：连续快速切换时由 _post_select 去抖合并
        self._post_select(rec, wf, defer=defer, s_pick=s_pick, win=default_win)

        meta = rec.meta or {}
        ms = f"{rec.station}  {self._event_label(rec)}"
        if rec.period:
            ms += f"  [{rec.period}]"
        self.header_label.setText(ms)
        info = [f"fs {wf.fs:g} Hz", f"时长 {dur:.1f} s"]
        if meta.get("dist"):
            info.append(f"dist {float(meta['dist']):.1f} km")
        if meta.get("baz"):
            info.append(f"baz {float(meta['baz']):.1f}°")
        self.header_label.setToolTip(" · ".join(info))

        truth = self.demo_truth.get(rec.basename)
        if truth:
            snr = truth.get("snr")
            snr_txt = "∞" if snr is None else f"{snr:g}"
            self.truth_label.setText(
                f"真值 φ={truth['phi_true']:.1f}°  δt={truth['dt_true'] * 1000:.0f} ms  SNR={snr_txt}")
        else:
            best = self.best_mfast(rec)
            if best:
                phi = float(best.get("phi_deg") or 0)
                dt = float(best.get("dt_s") or 0) * 1000
                self.truth_label.setText(
                    f"历史 MFAST: {best.get('grade', '')} φ={phi:.1f}° δt={dt:.0f} ms "
                    f"(n={len(rec.mfast or [])})")
            else:
                self.truth_label.setText("历史 MFAST: 无")

        # 备注回填：优先未保存草稿，其次库里的判定备注
        review = self.reviews.get(rec.id)
        draft = getattr(self, "_comment_drafts", {}).get(rec.id)
        self.comment_edit.setText(draft if draft is not None
                                  else (review.comment if review else ""))
        # 已有测量优先显示
        saved = self._latest_by_record.get(rec.id)
        if saved:
            self._show_measurements(saved)
        else:
            self.result_panel.clear()
            self._schedule_auto_measure(delay_ms=0)   # 走去抖通道：测量中也不会丢请求


    def _fallback_s_pick(self, wf) -> float | None:
        meta = wf.sac_meta or {}
        for key in ("t5", "t0", "t6"):
            v = meta.get(key)
            if v is not None and 0.02 < float(v) < float(wf.t[-1]):
                return float(v)
        return None

    def _sync_window_spins(self, win: tuple[float, float]) -> None:
        for spin, val in ((self.win_start, win[0]), (self.win_end, win[1])):
            spin.blockSignals(True)
            spin.setValue(float(val))
            spin.blockSignals(False)

    def _on_window_dragged(self, start: float, end: float) -> None:
        self._sync_window_spins((start, end))
        self._schedule_auto_measure()

    def _on_double_click_set(self, t: float, which: str) -> None:
        """双击波形设窗：左键双击挪动离点击处最近的那条边；
        Shift+双击强制设窗终点，Ctrl+双击强制设窗起点。"""
        if self.current_wf is None:
            return
        dur = float(self.current_wf.t[-1])
        t = max(0.0, min(float(t), dur))
        start, end = self.wave_panel.get_window()
        if which == "start":
            start = t
            if end <= start:
                end = min(dur, start + 0.1)
        else:
            end = t
            if end <= start:
                start = max(0.0, end - 0.1)
        self.wave_panel.set_window(start, end)
        self._sync_window_spins((start, end))
        if self._annotate_mode():
            # 标注模式：双击只改测量窗，**不**触发自动测量（标注时别让内核抢 CPU）
            self.status_left.setText(
                f"窗起点 {start:.2f} s / 终点 {end:.2f} s（双击设置，Shift=终点 Ctrl=起点）"
                "｜标注模式不自动测量")
            return
        self.status_left.setText(
            f"窗起点 {start:.2f} s / 终点 {end:.2f} s（双击设置，Shift=终点 Ctrl=起点）")
        self._schedule_auto_measure()

    def _on_spin_window(self) -> None:
        start, end = self.win_start.value(), self.win_end.value()
        self._schedule_auto_measure()
        if end <= start:
            end = start + 0.1
        self.wave_panel.set_window(start, end)

    def move_record(self, step: int, next_pending: bool = False) -> None:
        """上/下一条记录（模型里只有可见行 ⇒ 不需要再跳隐藏行）。"""
        n = len(self._row_ids)
        if not n:
            return
        row = self.table.currentRow()
        if row < 0:
            row = 0
        for _ in range(n):
            row = (row + step) % n
            if not next_pending:
                break
            rec = self.rec_by_id.get(self._row_ids[row])
            if rec is not None and rec.id not in self.reviews:
                break
        else:
            return          # 一条可见行都没有 ⇒ 不动
        self.table.selectRow(row)

    def _refresh_stats(self, shown: int | None = None) -> None:
        total = len(self.records)
        if shown is None:
            shown = self.table.rowCount()
        counts = {d: 0 for d in (DECISION_PASS, DECISION_FAIL, DECISION_FLAG,
                                 DECISION_CYCLE, DECISION_PENDING)}
        for rec in self.records:
            review = self.reviews.get(rec.id)
            counts[review.decision if review else DECISION_PENDING] += 1
        # 紧凑格式（完整版进 tooltip）：这一行原来有 160+ 字符，会把窗口最小宽度顶死
        text = f"共 {total} · 显示 {shown}"
        if self.dedupe_check.isChecked():
            text += f"（去重 {getattr(self, '_facet_group_count', 0)} 事件）"
        text += (f" · 合格 {counts[DECISION_PASS]} · 不合格 {counts[DECISION_FAIL]} · "
                 f"待复核 {counts[DECISION_FLAG]} · 未判 {counts[DECISION_PENDING]}")
        if counts[DECISION_CYCLE]:
            text += f" · 半周期 {counts[DECISION_CYCLE]}"
        gc = getattr(self, "_facet_grades", {})
        if gc:
            text += " | " + " ".join(f"{g}{n}" for g, n in sorted(gc.items()))
        if self.queue_items:
            groups = len({it.group_key for it in self.queue_items})
            text += f" | 队列 {len(self.queue_items)}/{groups}"
        hidden = self._snr2_hidden_count()
        if hidden:
            text += f" · 隐藏SNR<2 {hidden}"
        nograde_hidden = self._nograde_hidden_count()
        if nograde_hidden:
            text += f" · 隐藏无评级 {nograde_hidden}"
        done = (counts[DECISION_PASS] + counts[DECISION_FAIL] + counts[DECISION_FLAG]
                + counts[DECISION_CYCLE])
        row_ids = getattr(self, "_row_ids", None)
        if row_ids:
            done_visible = sum(1 for rid in row_ids if rid in self.reviews)
            text += f" | 已判 {done_visible}/{len(row_ids)}"
        else:
            text += f" | 已判 {done}/{total}"
        rc = getattr(self, "_facet_reasons", {})
        if rc:
            _short = {"snr_gate": "SNR", "grader_crash": "崩", "pre_reject": "拒"}
            text += " | 无评级 " + " ".join(
                f"{_short.get(k, k)}{v}" for k, v in sorted(rc.items()))
        self.stats_label.setText(text)
        self.stats_label.setToolTip(text)

    def export_view_csv(self) -> None:
        """导出**当前视图**（过滤 + 去重后可见的行）为 CSV。

        与「导出审查 CSV」的区别：那个导的是数据库里**全部**记录+判定，
        这个只导**当前看到**的那些（人眼这一轮真正要过的那批）。
        """
        default = str(Path(self.cfg.db_path).with_name("view_export.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出当前视图 CSV", default, "CSV (*.csv)")
        if not path:
            return
        cols = ["record_id", "station", "event", "period", "lineage", "s_pick",
                "mfast_grade", "mfast_phi_deg", "mfast_dt_s", "nograde_reason",
                "decision", "comment", "measure_engine", "measure_status",
                "measure_phi_deg", "measure_dt_s", "measure_window_s",
                "measure_band_hz", "measure_runtime_s"]
        n = 0
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=cols)
                writer.writeheader()
                for row in self.table.rows():
                    rid = row.record_id
                    rec = self.rec_by_id.get(rid)
                    if rec is None:
                        continue
                    review = self.reviews.get(rid)
                    best = self.best_mfast(rec)
                    meas = self._pick_active(self._latest_by_record.get(rid, []))
                    writer.writerow({
                        "record_id": rid,
                        "station": rec.station,
                        "event": rec.event,
                        "period": rec.period or "",
                        "lineage": rec.lineage or "",
                        "s_pick": "" if rec.s_pick is None else f"{rec.s_pick:.3f}",
                        "mfast_grade": (best.get("grade") or "") if best else "",
                        "mfast_phi_deg": (f"{float(best.get('phi_deg', 0)):.2f}"
                                          if best and best.get("phi_deg") is not None else ""),
                        "mfast_dt_s": (f"{float(best.get('dt_s', 0)):.4f}"
                                       if best and best.get("dt_s") is not None else ""),
                        "nograde_reason": self._nograde_reason(rec),
                        "decision": (review.decision if review else DECISION_PENDING),
                        "comment": (review.comment if review else ""),
                        "measure_engine": (meas.engine if meas else ""),
                        "measure_status": (meas.status if meas else ""),
                        "measure_phi_deg": (f"{meas.phi_deg:.2f}"
                                            if meas and meas.phi_deg is not None else ""),
                        "measure_dt_s": (f"{meas.dt_s:.4f}"
                                         if meas and meas.dt_s is not None else ""),
                        "measure_window_s": (f"{meas.window[0]:.2f},{meas.window[1]:.2f}"
                                             if meas else ""),
                        "measure_band_hz": (f"{meas.band[0]:g},{meas.band[1]:g}"
                                            if meas else ""),
                        "measure_runtime_s": (f"{meas.runtime_s:.2f}" if meas else ""),
                    })
                    n += 1
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_left.setText(f"已导出当前视图 {n} 条 → {path}")

    def export_csv(self) -> None:
        default = str(Path(self.cfg.db_path).with_name("review_export.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出审查 CSV", default, "CSV (*.csv)")
        if not path:
            return
        try:
            n = self.store.export_csv(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_left.setText(f"已导出 {n} 条记录 → {path}")
