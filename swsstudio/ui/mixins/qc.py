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
        self.filter_edit.clear()
        for combo in (getattr(self, "grade_combo", None), getattr(self, "nograde_combo", None)):
            if combo is not None:
                idx = combo.findData("all")
                if idx >= 0:
                    combo.setCurrentIndex(idx)
        if getattr(self, "queue_priority_check", None) is not None:
            self.queue_priority_check.setChecked(False)
        if getattr(self, "_queue_only", False):
            self.act_queue_only.setChecked(False)
        self._apply_filter()
        if record_id in self._row_index:
            self.table.selectRow(self._row_index[record_id])
            self.table.setFocus()
            self.status_left.setText("已清除过滤以显示体检目标记录")
            return True
        self.status_left.setText(f"记录被当前过滤隐藏：{record_id}")
        return False
