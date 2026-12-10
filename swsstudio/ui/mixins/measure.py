"""测量链：频带/内核选择、自动测量与后台线程、测量结果合并、判定写库。"""
from __future__ import annotations

from . import (LOG, MODE_ANNOTATE, MODE_CHECK, MODE_EV, MODE_MEASURE)
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMessageBox
from ...core.engines import (
    all_engines,
    get_engine,
)
from ...core.engines.base import MeasureRequest
from ...core.history import build_measurements as build_history
from ...core.history import find_rows as find_history_rows
from ...core.history import summarize as summarize_history
from ...core.models import (
    DECISION_CYCLE,
    DECISION_FAIL,
    DECISION_LABELS,
    DECISION_PASS,
    DECISION_PENDING,
    Measurement,
    Record,
    mfast_row_rank,
)
from ..workers import MeasureThread


class MeasureMixin:
    """MainWindow 的测量与判定相关行为。"""

    def _current_band(self) -> tuple[float, float]:
        data = self.band_combo.currentData()
        return tuple(data) if data else (1.0, 8.0)

    def _on_band_changed(self) -> None:
        self._schedule_config_save()
        if self.current is not None:
            self._redraw_waveforms()
            self._schedule_auto_measure()

    def _refresh_engines(self) -> None:
        self.engine_combo.clear()
        infos = all_engines()
        for info in infos:
            label = f"{info['name']}"
            if not info["available"]:
                label += "（不可用）"
            self.engine_combo.addItem(label, info["id"])
            if not info["available"]:
                idx = self.engine_combo.count() - 1
                self.engine_combo.model().item(idx).setEnabled(False)
        # 默认：MFAST 可用则 MFAST，否则 EV
        default = "mfast" if any(i["id"] == "mfast" and i["available"] for i in infos) else "ev_fast"
        idx = self.engine_combo.findData(default)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        self._update_engine_status()

    def _current_engine_id(self) -> str:
        return self.engine_combo.currentData() or "ev_fast"

    def _update_engine_status(self) -> None:
        parts = []
        for info in all_engines():
            mark = "✓" if info["available"] else "✗"
            parts.append(f"{mark} {info['id']}")
        self.status_right.setText("内核: " + "  ".join(parts))

    def _schedule_auto_measure(self, delay_ms: int = 350) -> None:
        """窗/频带变化后去抖触发自动 EV 预览；测量进行中则记下待补测。"""
        if not self.auto_ev_check.isChecked() or self.current is None:
            return
        if self._measure_thread is not None and self._measure_thread.isRunning():
            self._auto_pending = True      # 结束后按新记录/新窗补测
            return
        if getattr(self, "_auto_timer", None) is not None:
            self._auto_timer.start(max(0, int(delay_ms)))

    def toggle_auto_preview(self) -> None:
        if not self.auto_ev_check.isChecked() and getattr(self, "_auto_timer", None):
            self._auto_timer.stop()

    def _show_history_mfast(self, rec: Record, wf) -> int:
        """把盘上 ``.res`` 里的历史 MFAST 结果直接摆到界面上（不重跑）。

        返回摆出来的条数（0 = 没有历史结果，退回自动 EV 预览）。
        """
        self._history_record_id = None
        if getattr(self, "_mode", MODE_MEASURE) == MODE_EV:
            # EV 手动模式：完全用 EV，不摆 MFAST 历史结果
            return 0
        root = getattr(self.cfg, "mfast_root", None)
        if not root:
            return 0
        try:
            cache = getattr(self, "_cache", None)
            key = (str(root), rec.lineage, rec.station, rec.event)
            rows = cache.get_history(key) if cache is not None else None
            if rows is None:
                rows = find_history_rows(root, rec.lineage, rec.station, rec.event)
                if cache is not None:
                    cache.put_history(key, rows)
            if not rows:
                return 0
            built = getattr(self, "_history_built", None)
            if built is None:
                from ..record_cache import _Lru
                built = self._history_built = _Lru(64)   # 有界：连续浏览数千条也不涨内存
            hist = built.get(rec.id)
            if hist is None:
                hist = build_history(wf, rows, prod_row=self.best_mfast(rec),
                                     s_pick=rec.s_pick)
                built.put(rec.id, hist)
        except Exception:  # noqa: BLE001 — 历史结果读失败不该挡住看图
            LOG.exception("读取历史 MFAST 结果失败：%s", rec.event)
            return 0
        if not hist:
            return 0
        base = [m for m in self._latest_by_record.get(rec.id, []) if m.mode != "history"]
        self._remember_measurements(rec.id, hist + base)
        self._history_record_id = rec.id
        self._show_measurements(self._latest_by_record[rec.id])
        self.status_left.setText(summarize_history(rows, prod_row=self.best_mfast(rec)))
        self.measure_hint.setText(
            "已显示历史 MFAST 结果（生产表口径，读自盘上结果、未重跑）："
            "橙色虚线带 = MFAST 自选窗；Ctrl+M 可用当前窗重算一次作对照。")
        return len(hist)

    # ------------------------------------------------------------------
    # 窗预设（v0.17）：一键对到 MFAST 生产窗 / 回到默认 S 窗
    # ------------------------------------------------------------------
    def _set_measure_window(self, start: float, end: float, why: str) -> None:
        self.wave_panel.set_window(start, end)
        self._sync_window_spins((start, end))
        self.wave_panel.focus_window()
        self.status_left.setText(f"{why}：{start:.2f}–{end:.2f} s")
        self._schedule_auto_measure()

    def use_mfast_window(self) -> None:
        """把窗对到生产表那条 MFAST 的自选窗（同窗对比 EV / 手动复测）。"""
        rec = self.current
        if rec is None:
            return
        row = self.best_mfast(rec)
        if not row or row.get("source") != "prod_ab":
            self.status_left.setText("该记录没有生产表测量，无法取 MFAST 自选窗")
            return
        try:
            entry = self._health_service().resolve(rec, row, with_window=True)
        except Exception as exc:  # noqa: BLE001
            self.status_left.setText(f"读 MFAST 窗失败：{exc}")
            return
        if entry is None or entry.wbeg is None or entry.wend is None:
            self.status_left.setText("找不到这条生产测量的 .res 窗")
            return
        band = entry.band
        extra = f"（{band[0]:g}–{band[1]:g} Hz）" if band else ""
        # 允许这个窗上自动跑 EV 预览（历史 MFAST 仍在测量表里，不会被覆盖）
        self._history_record_id = None
        self._set_measure_window(float(entry.wbeg), float(entry.wend),
                                 f"MFAST 生产窗{extra}")

    def use_s_window(self) -> None:
        """回到默认 S 窗（S 前 default_window_pre / 后 default_window_post）。"""
        if self.current is None or self.current_wf is None:
            return
        s_pick = getattr(self, "current_s_pick", None)
        if s_pick is None:
            self.status_left.setText("该记录没有 S 拾取，无法用 S 窗")
            return
        dur = float(self.current_wf.t[-1])
        start = max(0.0, float(s_pick) - self.cfg.default_window_pre)
        end = min(dur, float(s_pick) + self.cfg.default_window_post)
        self._set_measure_window(start, end, "默认 S 窗")

    def _auto_measure(self, force: bool = False) -> None:
        """选中记录/换频带后自动跑一次**快速 EV**，让用户立刻看到波形与质点运动。

        注意：这里与工具栏选中的内核无关——MFAST 可能几秒/条，不适合每次选中都跑；
        MFAST 只在用户按「测量」时执行。
        """
        if self.current is None or self.current_wf is None:
            return
        if not self.auto_ev_check.isChecked():
            return
        # 检查 MFAST 模式：不自动跑 EV（要看的是生产解 + 窗口稳定性 + 目标函数）
        if getattr(self, "_mode", MODE_MEASURE) in (MODE_CHECK, MODE_ANNOTATE):
            return
        # 已经有历史 MFAST 结果时不自动跑 EV —— 否则「快速预览」会把 MFAST 结果顶掉，
        # 审核时反而看不到真结果（要 EV 预览就手动按「测量」并选 EV）
        if self._history_record_id == self.current.id:
            return
        self.run_measure(engine_id="ev_fast")

    def run_measure(self, engine_id: str | None = None) -> None:
        engine_id = engine_id or self._current_engine_id()
        # 先把记录/内核校验做完，再决定是否打断旧线程 ——
        # 否则旧线程被置空后早退，measure_btn 会永久停在「测量中…」
        rec = self.current
        wf = self.current_wf
        if rec is None or wf is None:
            self.status_left.setText("先选择一条记录")
            return
        try:
            engine = get_engine(engine_id, config=self.cfg)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "内核不可用", f"{engine_id}: {exc}")
            return
        if engine is None:
            QMessageBox.warning(self, "内核不可用", f"未知内核: {engine_id}")
            return
        ok, why = engine.available()
        if not ok:
            QMessageBox.warning(self, "内核不可用", f"{engine.name}: {why}")
            return
        th_old = self._measure_thread
        if th_old is not None and th_old.isRunning():
            cur = getattr(getattr(th_old, "engine", None), "id", "")
            if cur == "ev_fast":
                # 只打断秒级 EV 快核；正在跑的 MFAST 子进程绝不能被自动预览打断
                from ..threads import orphan_thread
                orphan_thread(self, th_old)
                self._measure_thread = None
            else:
                self.status_left.setText("上一次测量还在运行…（结束后自动补测当前记录）")
                self._auto_pending = True      # 别把这次请求丢掉 —— 结束后补测
                return
        start, end = self.wave_panel.get_window()
        req = MeasureRequest(
            waveform=wf, window=(start, end), band=self._current_band(),
            tlag_max=float(self.tlag_spin.value()),
            options={"s_pick": getattr(self, "current_s_pick", None),
                     "station": rec.station, "event": rec.event},
        )
        self.measure_btn.setEnabled(False)
        self.measure_btn.setText("测量中…")
        self.status_left.setText(f"{engine.name} 测量中（窗 {start:.2f}–{end:.2f} s）…")
        th = MeasureThread(engine, req, rec.id, self)
        th.progress.connect(lambda msg, frac: self.status_left.setText(
            f"{engine.name}: {msg} ({frac * 100:.0f}%)"))
        th.ok.connect(self._on_measure_ok)
        th.failed.connect(self._on_measure_failed)
        th.finished.connect(self._on_measure_finished)
        th.finished.connect(th.deleteLater)
        self._measure_thread = th
        th.start()

    def _on_measure_finished(self) -> None:
        if self.sender() is not None and self.sender() is not self._measure_thread:
            return
        self._measure_thread = None
        self.measure_btn.setEnabled(True)
        self.measure_btn.setText("测量")
        self._maybe_auto_measure()

    def _maybe_auto_measure(self) -> None:
        """测量线程结束后补测。

        两种被丢掉的请求在这里补回来：
        1) 测量进行中换了记录 → 新记录一条测量都没有（右侧页签全空）；
        2) 测量进行中改了窗 → 显示的是旧窗的快/慢波。
        """
        pending = self._auto_pending
        self._auto_pending = False
        if self.current is None or self.current_wf is None:
            return
        if not self.auto_ev_check.isChecked():
            return
        if not pending and self.current.id in self._latest_by_record:
            return
        QTimer.singleShot(0, self._auto_measure)

    def _on_measure_failed(self, record_id: str, msg: str) -> None:
        if self.sender() is not None and self.sender() is not self._measure_thread:
            return
        self.status_left.setText(f"测量失败：{msg.splitlines()[0]}")
        self.measure_hint.setText(f"测量失败：{msg.splitlines()[0]}")

    @staticmethod
    def _describe_measurement(m) -> str:
        parts = [f"{m.engine} {m.variant or m.mode}"]
        if m.phi_deg is not None:
            parts.append(f"φ={m.phi_deg:.1f}°")
        if m.dt_s is not None:
            parts.append(f"δt={m.dt_s * 1000:.0f} ms")
        if m.grade:
            parts.append(f"{m.grade}")
        return "当前显示：" + " · ".join(parts)

    # ------------------------------------------------------------------
    # 判定筛选 / 下一条未判（v0.17）
    # ------------------------------------------------------------------
    def _snr2_ok(self, rec) -> bool:
        """隐藏 MFAST 最大 SNR<2 的记录（只影响显示；未知 SNR 不隐藏）。"""
        chk = getattr(self, "hide_snr2_check", None)
        if chk is None or not chk.isChecked():
            return True
        try:
            s = rec.meta.get("max_snr") if rec is not None else None
        except AttributeError:
            return True
        if s is None:
            return True
        try:
            return float(s) >= 2.0
        except (TypeError, ValueError):
            return True

    def _nograde_hidden(self) -> bool:
        act = getattr(self, "act_hide_nograde", None)
        return act is not None and act.isChecked()

    def _nograde_ok2(self, rec) -> bool:
        """隐藏所有「无评级」记录（没有可用 MFAST 测量）。"""
        if not self._nograde_hidden() or rec is None:
            return True
        return not self._nograde_reason(rec)

    def _nograde_hidden_count(self) -> int:
        if not self._nograde_hidden():
            return 0
        return sum(1 for rec in self.records if self._nograde_reason(rec))

    def _snr2_all_ok(self) -> bool:
        chk = getattr(self, "hide_snr2_check", None)
        return chk is None or not chk.isChecked()

    def _snr2_hidden_count(self) -> int:
        chk = getattr(self, "hide_snr2_check", None)
        if chk is None or not chk.isChecked():
            return 0
        n = 0
        for rec in self.records:
            try:
                s = rec.meta.get("max_snr")
            except AttributeError:
                continue
            if s is None:
                continue
            try:
                n += 1 if float(s) < 2.0 else 0
            except (TypeError, ValueError):
                pass
        return n

    def _decision_ok(self, rec) -> bool:
        combo = getattr(self, "decision_combo", None)
        mode = combo.currentData() if combo is not None else "all"
        if mode in (None, "all"):
            return True
        review = self.reviews.get(rec.id)
        decision = review.decision if review else DECISION_PENDING
        return decision == mode

    def next_unjudged(self) -> bool:
        """跳到当前可见记录里下一条未判定的（循环；快捷键 N）。"""
        rows = [rid for rid in getattr(self, "_row_ids", [])
                if rid not in self.reviews]
        # 现有判定但仍是 pending 的也算未判
        rows += [rid for rid in getattr(self, "_row_ids", [])
                 if rid in self.reviews
                 and getattr(self.reviews[rid], "decision", "") == DECISION_PENDING
                 and rid not in rows]
        if not rows:
            self.status_left.setText("当前可见记录已全部判定")
            return False
        cur = self.current.id if self.current is not None else ""
        idx = rows.index(cur) if cur in rows else -1
        target = rows[(idx + 1) % len(rows)]
        row = self._row_index.get(target)
        if row is None:
            return False
        self.table.selectRow(row)
        self.table.setFocus()
        self.status_left.setText(f"下一条未判：{self.rec_by_id[target].station} "
                                 f"{self._event_label(self.rec_by_id[target])}")
        return True

    def _on_measure_ok(self, record_id: str, rows: list) -> None:
        if self.sender() is not None and self.sender() is not self._measure_thread:
            return
        rec = self.rec_by_id.get(record_id)
        try:
            self.store.add_measurements(record_id, rows)
        except Exception:  # noqa: BLE001
            LOG.exception("测量入库失败")
        merged = self._merge_rows(record_id, rows)
        if rec is None or self.current is None or rec.id != self.current.id:
            self.status_left.setText(
                f"（{rec.station if rec else record_id} 的测量已完成，正在补测当前记录）")
            return
        # 刚测完的这一批优先显示（历史生产表行不会被抢掉；用户可再点表格切换）
        active_new = self._pick_active(rows)
        self._show_measurements(merged, active=active_new)
        # 刚跑过测量 ⇒ 用户已离开“只看历史”状态；拖窗自动 EV 恢复
        self._history_record_id = None
        ok_rows = [m for m in merged if m.is_ok and m.phi_deg is not None]
        if ok_rows:
            m = active_new or ok_rows[-1]
            self.status_left.setText(
                f"完成：{m.engine} {m.variant or m.mode}  φ={m.phi_deg:.1f}°  "
                f"δt={m.dt_s * 1000:.0f} ms  (耗时 {m.runtime_s:.2f} s)")
        else:
            self.status_left.setText(f"完成：{rows[0].status} — {rows[0].note[:120]}")

    def _remember_measurements(self, record_id: str, rows: list) -> None:
        """内存里只保留最近 N 条记录的测量（带 artifacts 数组，无界会吃内存）。"""
        self._latest_by_record[record_id] = rows
        order = getattr(self, "_latest_order", None)
        if order is None:
            order = self._latest_order = []
        if record_id in order:
            order.remove(record_id)
        order.append(record_id)
        cap = int(getattr(self, "_latest_cap", 160))
        while len(order) > cap:
            old = order.pop(0)
            self._latest_by_record.pop(old, None)

    def _restore_measurements(self, record_id: str) -> list:
        """从 SQLite 恢复最近一次测量摘要（无波形 artifacts），供「测量」页显示。"""
        store = getattr(self, "store", None)
        if store is None or not hasattr(store, "latest_measurements"):
            return []
        try:
            rows = store.latest_measurements(record_id, limit=12)
        except Exception:  # noqa: BLE001
            return []
        out = []
        for d in reversed(rows):
            win = (d.get("window_pre"), d.get("window_post"))
            band = (d.get("band_lo"), d.get("band_hi"))
            out.append(Measurement(
                engine=d.get("engine") or "", variant=d.get("variant") or "",
                mode=d.get("mode") or "manual", status=d.get("status") or "ok",
                phi_deg=d.get("phi_deg"), dt_s=d.get("dt_s"),
                window=win if all(v is not None for v in win) else (0.0, 0.0),
                band=band if all(v is not None for v in band) else (0.0, 0.0),
                quality=d.get("quality") or {}, grade=d.get("grade") or "",
                note=d.get("note") or "", runtime_s=d.get("runtime_s") or 0.0,
                created_at=d.get("created_at") or ""))
        if out:
            self._remember_measurements(record_id, out)
        return out

    def _merge_rows(self, record_id: str, rows: list) -> list:
        """同一记录的多内核测量合并保留。

        规则（v0.11.7 修）：**按「测量批次」整批替换**，而不是按单行 key 替换。
        MFAST 一条记录会出多行（多滤波带），其中可能两条同评级（如两条 ACl）——
        旧实现用 (engine, variant, mode, grade) 做 key，后一行会把前一行吃掉，
        实测丢了 ACl φ=−7.0°（生产表那条），只剩 −8.0°。
        ⇒ 新批次若含成功行，清掉旧批次里同 (engine, variant, mode) 的所有行；
          新批次全失败时保留旧行（MFAST 失败不至于把之前成功的 EV 结果冲掉）。
        """
        old = list(self._latest_by_record.get(record_id, []))
        batch = {(m.engine, m.variant or "", m.mode or "") for m in rows}
        if any(m.is_ok for m in rows):
            kept = [m for m in old
                    if (m.engine, m.variant or "", m.mode or "") not in batch]
        else:
            kept = old
        out = sorted(kept + list(rows), key=lambda m: (m.created_at or ""))
        self._remember_measurements(record_id, out)
        return out

    _GRADE_ORDER_UI = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}

    def _pick_active(self, rows: list):
        """挑一条来画图／报数：**生产表那一行优先**；其余按 A/B → SNR 最大 → |Dfast| 最小。

        v0.15 起 ``build_measurements(..., prod_row=...)`` 会给生产行打
        ``is_production``；这里把它排在最前，面板/快慢波/自选窗与表格显示同一条。
        没打标的旧路径仍按生产重选规则兜底（避免历史结果全空）。
        """
        if not rows:
            return None

        def rank(m):
            q = m.quality or {}
            # ⚠ 历史 .res 行的 quality 里可能没有 dfast_deg ⇒ 回退用 dphi（老口径）
            raw_d = q.get("dfast_deg")
            if raw_d is None:
                raw_d = q.get("dphi")
            try:
                dfast = float(raw_d) if raw_d is not None else None
            except (TypeError, ValueError):
                dfast = None
            # 用 core 的共享排序键（生产重选规则：A/B 同级 → SNR 最大 → |Dfast| 最小）
            # ⚠ 缺 |Dfast| 时当成"最差"（999°），core 的默认值 0 会被当成"最好"
            is_ab, snr, neg_dfast = mfast_row_rank({
                "grade": m.grade or "",
                "snr": q.get("snr"),
                "dfast_deg": 999.0 if dfast is None else abs(dfast),
            })
            has_fs = 1 if (m.artifacts or {}).get("fast") is not None else 0
            is_prod = 1 if q.get("is_production") else 0
            return (is_prod, is_ab, snr, neg_dfast, has_fs, m.created_at or "")

        return max(rows, key=rank)

    def _show_measurements(self, rows: list, active=None) -> None:
        self.result_panel.set_measurements(rows)
        active = active if active is not None else self._pick_active(rows)
        self.result_panel.set_active(active, record_id=self.current.id if self.current else None)
        self._show_mfast_windows(active)

    def _on_measurement_activated(self, m) -> None:
        """用户单击测量行：只切换显示，不重跑、不改历史。"""
        if m is None:
            return
        self.result_panel.set_active(m, record_id=self.current.id if self.current else None)
        self._show_mfast_windows(m)
        # 当前看的是历史 MFAST ⇒ 拖窗不自动跑 EV（避免顶掉历史）；
        # 切到 EV/重测 ⇒ 放开自动预览，交互拖窗就能继续比。
        is_hist = (getattr(m, "mode", "") == "history"
                   or bool((m.quality or {}).get("is_production")))
        self._history_record_id = self.current.id if (is_hist and self.current) else None
        self.status_left.setText(self._describe_measurement(m))

    def _show_mfast_windows(self, meas) -> None:
        """把 MFAST 自选窗画到波形上（历史 tsv 没有窗信息 ⇒ 清空）。"""
        wins = []
        if meas is not None and getattr(meas, "artifacts", None):
            wins = meas.artifacts.get("mfast_windows") or []
        # 画的是**当前选中那条**测量的 MFAST 自选窗（不是"第一条带窗的"）
        if not wins:
            self.wave_panel.clear_mfast_windows()
            if meas is not None:
                self.measure_hint.setText(
                    "当前测量没有 MFAST 自选窗（EV/失败测量）；橙色窗已清除。")
            return
        self.wave_panel.set_mfast_windows(wins)
        if wins:
            # 同一个「窗」提示要和面板显示的那条测量一致：按窗位置挑最接近的那条
            win = getattr(meas, "window", None) or (None, None)
            w = wins[0]
            if win[0] is not None:
                w = min(wins, key=lambda x: abs(float(x["wbeg"]) - float(win[0]))
                        + abs(float(x["wend"]) - float(win[1])))
            band = f"{w.get('band_lo'):g}–{w.get('band_hi'):g} Hz" if w.get("band_lo") else "?"
            self.measure_hint.setText(
                f"MFAST 自选窗（{band}）：{w['wbeg']:.2f}–{w['wend']:.2f} s"
                f"（φ={w.get('phi', float('nan')):.1f}° δt={w.get('dt_s', 0) * 1000:.0f} ms）"
                f"；共 {len(wins)} 个滤波带（默认显示生产表那一行）")

    def _save_comment_draft(self) -> None:
        """切换记录前把没保存的备注按 record_id 存起来（v0.18）。

        旧实现换记录直接改用库里的 comment ⇒ 正在输入的草稿被静默清空。
        """
        if getattr(self, "_suppress_comment_draft", False):
            return                          # 撤销判定切回记录时：不把下一条的备注存成草稿
        old = getattr(self, "current", None)
        if old is None or not hasattr(self, "comment_edit"):
            return
        review = self.reviews.get(old.id)
        stored = (review.comment if review else "") or ""
        text = self.comment_edit.text()
        drafts = getattr(self, "_comment_drafts", None)
        if drafts is None:
            drafts = self._comment_drafts = {}
        if text.strip() and text != stored:
            drafts[old.id] = text
        elif old.id in drafts and text == "":
            drafts.pop(old.id, None)

    def set_decision(self, decision: str) -> None:
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录")
            return
        if self.current_wf is None:
            self.status_left.setText("当前记录没有可读波形，不能判定")
            return
        try:
            review = self.store.set_review(rec.id, decision,
                                           comment=self.comment_edit.text().strip(),
                                           reviewer=self.cfg.reviewer)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.reviews[rec.id] = review
        stack = getattr(self, "_decision_undo_stack", None)
        if stack is None:
            stack = self._decision_undo_stack = []
        stack.append(rec.id)
        del stack[:-50]                     # 有界：只留最近 50 条

        drafts = getattr(self, "_comment_drafts", None)
        if drafts:
            drafts.pop(rec.id, None)     # 已随判定写库，草稿作废
        self._update_row_decision(rec.id)
        self._refresh_stats()
        filter_active = (hasattr(self, "decision_combo")
                         and self.decision_combo.currentData() not in (None, "all"))
        next_id = None
        if filter_active:
            rows = list(self._row_ids)
            if rows:
                pos = rows.index(rec.id) if rec.id in rows else -1
                next_id = rows[(pos + 1) % len(rows)]
            self._apply_filter(fallback=False)   # 刚判的那条移出列表；别先跳第一行
            # _ensure_current_visible 会退回第一条；这里显式选原来的“下一条”
            if next_id in getattr(self, "_row_index", {}):
                self.table.selectRow(self._row_index[next_id])
        self.status_left.setText(f"{rec.station} {rec.event} → {DECISION_LABELS.get(decision, decision)}")
        # ⚠ 筛选刚重建过模型时不能再 move_record，否则会越过已经选中的下一条
        #（v0.18 修：正式审阅时每判一条漏看一条）。
        if (not filter_active and self.auto_next_check.isChecked()
                and decision in (DECISION_PASS, DECISION_FAIL, DECISION_CYCLE)):
            self.move_record(1, next_pending=True)

    def undo_decision(self) -> None:
        """Ctrl+Z：撤销上一条人工判定（标注模式走标注自己的撤销）。"""
        if self._annotate_mode():
            self._undo_annotation()
            return
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录")
            return
        # 撤销栈：优先弹最近判定过、且仍有判定的记录（支持连续 Ctrl+Z）
        stack = getattr(self, "_decision_undo_stack", None)
        if stack is None:
            stack = self._decision_undo_stack = []
        target = None
        while stack:
            rid = stack.pop()
            if self.reviews.get(rid):
                target = rid
                break
        if target is None:
            if self.reviews.get(rec.id):
                target = rec.id
            else:
                self.status_left.setText("没有可撤销的判定（当前记录尚未判定）")
                return
        rec = self.rec_by_id.get(target) or rec
        try:
            prev = self.store.undo_review(target)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "撤销失败", str(exc))
            return
        if prev is None:
            self.status_left.setText("没有可撤销的判定（当前记录尚未判定）")
            return
        if prev.decision == "pending":
            self.reviews.pop(target, None)
        else:
            self.reviews[target] = prev
        drafts = getattr(self, "_comment_drafts", None)
        if drafts:
            drafts.pop(target, None)
        self._update_row_decision(target)
        self._refresh_stats()
        # ⚠ 先切回被撤销记录，再改备注框：否则会被 _save_comment_draft()
        #   存成「下一条记录」的草稿
        self._suppress_comment_draft = True
        try:
            self.goto_record(target)
        finally:
            self._suppress_comment_draft = False
        if prev.decision == "pending":
            self.comment_edit.clear()
            self.status_left.setText(f"{rec.station} {rec.event} → 已撤销判定（回到未判）")
        else:
            self.comment_edit.setText(prev.comment)
            self.status_left.setText(
                f"{rec.station} {rec.event} → 已撤销到 "
                f"{DECISION_LABELS.get(prev.decision, prev.decision)}")

    def _update_row_decision(self, record_id: str) -> None:
        """判定变化 ⇒ 只更新那一行（模型局部更新，不重建整表）。"""
        review = self.reviews.get(record_id)
        decision = review.decision if review else DECISION_PENDING
        self.table.update_by_id(record_id, decision=decision)
