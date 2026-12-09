"""批量体检/记录跳转：把「体检结果 → 选中记录」这段从 records.py 拆出来。

records.py 已经接近 700 行结构上限；这里只放两个不碰表格模型的方法：
``qc_targets``（按范围收集生产测量）和 ``goto_record``（去重/过滤下也能跳过去）。
"""
from __future__ import annotations


class QcMixin:
    """MainWindow 的批量体检目标收集与记录跳转。"""

    def qc_targets(self, scope: str = "all") -> list[tuple]:
        """返回 ``[(Record, 生产表行), ...]``（scope = all/visible/queue）。"""
        if scope == "visible":
            recs = [self.rec_by_id[rid] for rid in self._row_ids if rid in self.rec_by_id]
        elif scope == "queue":
            qids = getattr(self, "_queue_ids", set()) or set()
            recs = [self.rec_by_id[rid] for rid in qids if rid in self.rec_by_id]
        else:
            recs = list(self.records)
        out: list[tuple] = []
        for rec in recs:
            row = self.best_mfast(rec)
            if row and row.get("source") == "prod_ab":
                out.append((rec, row))
        return out

    def _reset_filters(self, apply: bool = True) -> None:
        """一键重置左侧 6 个筛选控件（屏蔽信号，最多只触发一次 _apply_filter）。"""
        widgets = [self.filter_edit,
                   getattr(self, "grade_combo", None),
                   getattr(self, "nograde_combo", None),
                   getattr(self, "queue_priority_check", None),
                   getattr(self, "act_queue_only", None),
                   getattr(self, "decision_combo", None),
                   getattr(self, "health_combo", None)]
        widgets = [w for w in widgets if w is not None]
        for w in widgets:
            w.blockSignals(True)
        try:
            self.filter_edit.clear()
            for combo in (getattr(self, "grade_combo", None),
                          getattr(self, "nograde_combo", None),
                          getattr(self, "decision_combo", None),
                          getattr(self, "health_combo", None)):
                if combo is not None:
                    idx = combo.findData("all")
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
            if getattr(self, "queue_priority_check", None) is not None:
                self.queue_priority_check.setChecked(False)
            if getattr(self, "act_queue_only", None) is not None:
                self.act_queue_only.setChecked(False)
            self._queue_only = False
        finally:
            for w in widgets:
                w.blockSignals(False)
        if apply:
            self._apply_filter()

    def goto_record(self, record_id: str) -> bool:
        """选中一条记录；被去重/过滤藏起来时尽量找可见代表，再不行清过滤。"""
        rec = self.rec_by_id.get(record_id)
        if rec is None:
            self.status_left.setText(f"记录不在当前数据集中：{record_id}")
            return False
        if record_id in self._row_index:
            self.table.selectRow(self._row_index[record_id])
            self.table.setFocus()
            return True
        # 1) 同一组（台站×期×事件）在去重后还有一个代表可见
        key = self._group_key(rec)
        for rid in self._row_ids:
            rep = self.rec_by_id.get(rid)
            if rep is not None and self._group_key(rep) == key:
                self.table.selectRow(self._row_index[rid])
                self.table.setFocus()
                self.status_left.setText(
                    f"同组已按血缘去重，已跳到 {rep.lineage} 行（{rid}）")
                return True
        # 2) 清掉过滤，让它重新出现
        self._reset_filters(apply=False)
        self._apply_filter()
        if record_id in self._row_index:
            self.table.selectRow(self._row_index[record_id])
            self.table.setFocus()
            self.status_left.setText("已清除过滤以显示体检目标记录")
            return True
        self.status_left.setText(f"记录被当前过滤隐藏：{record_id}")
        return False

    def _stop_qc_thread(self, timeout_ms: int = 3000) -> None:
        """请求中断批量体检；不在 GUI 线程 wait（关窗时才同步等）。"""
        th = getattr(self, "_qc_thread", None)
        if th is None:
            return
        try:
            th.requestInterruption()
        except Exception:  # noqa: BLE001
            self._qc_thread = None
            return
        try:
            running = th.isRunning()
        except Exception:  # noqa: BLE001
            running = False
        if running:
            from ..threads import orphan_thread
            orphan_thread(self, th, request=False)
        self._qc_thread = None

    # ------------------------------------------------------------------
    # 体检列/过滤
    # ------------------------------------------------------------------
    def _health_cell(self, rec, best: dict | None) -> tuple[str, str, str]:
        """主表「体检」列：返回 (显示文本, 级别, tooltip)。"""
        qc = (getattr(self, "_qc_results", None) or {}).get(rec.id)
        if qc:
            label = qc.get("level_label") or {
                "ok": "稳", "warn": "可疑", "bad": "不可信",
                "no_data": "无网格", "no_prod": "无生产",
            }.get(str(qc.get("level")), str(qc.get("level") or "—"))
            lines = [f"体检：{label}"]
            reasons = qc.get("reasons") or []
            if reasons:
                lines.append("；".join(str(x) for x in reasons[:4]))
            for key, name, scale in (("phi_spread", "φ离散", 1.0),
                                     ("prod_phi_dev", "生产φ偏离", 1.0),
                                     ("dt_spread", "δt离散", 1000.0)):
                val = qc.get(key)
                if val is not None:
                    unit = "°" if scale == 1.0 else " ms"
                    lines.append(f"{name} {float(val) * scale:.1f}{unit}")
            return label, str(qc.get("level") or ""), "\n".join(lines)
        if not best or best.get("source") != "prod_ab":
            return "—", "no_prod", "不在生产表（无 A/B 生产测量）"
        return "待检", "", "后台体检尚未完成（扫描后自动运行）"

    def _health_ok(self, rec) -> bool:
        combo = getattr(self, "health_combo", None)
        mode = combo.currentData() if combo is not None else "all"
        if mode in (None, "all"):
            return True
        qc = (getattr(self, "_qc_results", None) or {}).get(rec.id)
        if not qc:
            return False
        level = str(qc.get("level") or "")
        if mode == "susp":
            return level in ("bad", "warn", "no_data")
        return level == mode

    def _refresh_health_cells(self) -> None:
        """批量体检完成后就地更新「体检」列，不重建整张表。"""
        for rid, row in getattr(self, "_rows_by_id", {}).items():
            rec = self.rec_by_id.get(rid)
            if rec is None:
                continue
            best = self.best_mfast(rec)
            text, level, tip = self._health_cell(rec, best)
            row.cells[10] = text
            row.health_level = level
            row.health_tooltip = tip
        # 不逐行 update_by_id（会触发 N 次 dataChanged）；调用方统一 refresh/过滤一次

    # ------------------------------------------------------------------
    # 一键筛可疑 / 下一条可疑（v0.16）
    # ------------------------------------------------------------------
    def _focus_suspicious(self) -> None:
        idx = self.health_combo.findData("susp") if hasattr(self, "health_combo") else -1
        if idx >= 0 and self.health_combo.currentIndex() != idx:
            self.health_combo.setCurrentIndex(idx)
        self._apply_filter()
        self.next_suspicious()

    def next_suspicious(self) -> bool:
        """在当前可见行里跳到下一条不可信/可疑/无网格（循环）。"""
        if not getattr(self, "_qc_results", None):
            self.status_left.setText("后台体检还没完成 —— 稍等再按「下一可疑」")
            return False
        rows = [rid for rid in getattr(self, "_row_ids", []) if rid in self._qc_results]
        if not rows:
            self.status_left.setText("当前过滤下没有带体检结果的记录")
            return False
        suspicious = [rid for rid in rows
                      if self._qc_results[rid].get("level") in ("bad", "warn", "no_data")]
        if not suspicious:
            self.status_left.setText("当前可见记录里没有可疑项")
            return False
        cur = self.current.id if self.current is not None else ""
        after = [rid for rid in suspicious if rid != cur]
        if cur in rows:
            pos = rows.index(cur)
            after = [rid for rid in rows[pos + 1:] if rid in suspicious] + \
                    [rid for rid in rows[:pos] if rid in suspicious]
        target = after[0] if after else suspicious[0]
        row = self._row_index.get(target)
        if row is None:
            return False
        self.table.selectRow(row)
        self.table.setFocus()
        qc = self._qc_results[target]
        self.status_left.setText(
            f"跳到可疑记录：{qc.get('level_label') or qc.get('level')} · "
            f"{qc.get('station')} {qc.get('event')} · " +
            "；".join(str(x) for x in (qc.get("reasons") or [])[:3]))
        return True
