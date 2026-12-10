"""人眼核验队列：载入 TSV、应用队列判定、导出队列结果。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
)
from pathlib import Path
from ...core.models import (
    DECISION_CYCLE,
    DECISION_FAIL,
    DECISION_FLAG,
    DECISION_PASS,
)
from ...core.queue import (
    REVIEW_BAD,
    REVIEW_OK,
    REVIEW_UNSURE,
    export_queue,
    load_queue,
    resolve_to_records,
)


class QueueMixin:
    """MainWindow 的人眼核验队列相关行为。"""

    def load_queue_tsv(self) -> None:
        """载入人眼核验优先队列 TSV，并按 record_id 对到当前扫描结果上。"""
        start = Path("/home/ljl/dsh/dsh_workflow/results/mfast_review")
        path, _ = QFileDialog.getOpenFileName(
            self, "载入核验队列 TSV", str(start), "TSV (*.tsv);;All files (*)")
        if not path:
            return
        self.apply_queue(path)

    def _resolve_queue_items(self, items: list) -> list:
        """把队列行对到**扫描到的记录 id**（核心实现见 ``core.queue.resolve_to_records``）。"""
        return resolve_to_records(items, self.records)

    def apply_queue(self, path: str) -> int:
        """载入队列 TSV 并对到当前扫描结果；返回对上的条数。"""
        try:
            items = load_queue(path)
        except Exception as exc:  # noqa: BLE001
            self._warn_box("载入失败", str(exc))
            return 0
        items = self._resolve_queue_items(items)
        self.queue_items = items
        self.queue_path = path
        self.cfg.last_queue_path = path
        self._schedule_config_save()
        self._queue_ids = {it.record_id for it in items}
        self._queue_priority_ids = {it.record_id for it in items if it.is_priority}
        # 队列文件没有 _queue 列时，这个勾选框会把全部行筛掉（显示 0 条）——直接禁用并说清楚
        if self._queue_priority_ids:
            self.queue_priority_check.setEnabled(True)
            self.queue_priority_check.setToolTip(
                f"只显示 _queue=QUEUE 的 {len(self._queue_priority_ids)} 条（优先队列）")
        else:
            if self.queue_priority_check.isChecked():
                self.queue_priority_check.setChecked(False)
            self.queue_priority_check.setEnabled(False)
            self.queue_priority_check.setToolTip(
                "这个队列文件没有 _queue 列（无优先标记），不能按优先队列筛选")
        self.act_queue_only.setEnabled(True)
        # 对上的条数
        hit = sum(1 for it in items if it.record_id in self.rec_by_id)
        # 同组（同一事件的其它血缘）信息 → tooltip 便于人眼判断「三份是否一致」
        by_id = {it.record_id: it for it in items}
        by_group: dict[tuple[str, str, str], list] = {}
        for it in items:
            by_group.setdefault(it.group_key, []).append(it)
        # 8341 行的 tooltip 存到行对象上（模型随行携带 ⇒ 不必逐行 setToolTip）
        self._queue_tooltip: dict[str, str] = {}
        try:
            for it in items:
                rid = it.record_id
                q = by_id.get(rid)
                if q is None:
                    self._queue_tooltip[rid] = ""
                    continue
                bits = []
                for key in ("phi_cluster", "dt_cluster", "mfast_phi", "mfast_dt",
                            "_flags", "_priority"):
                    if q.row.get(key):
                        bits.append(f"{key}={q.row[key]}")
                if not bits:
                    # 审核表（如 review_index.tsv）列名不同 ⇒ 退到通用字段
                    for key, label in (("grade", "评级"), ("phi_deg", "φ"), ("dt_s", "δt"),
                                       ("phi_err_deg", "φ误差"), ("dt_err_s", "δt误差"),
                                       ("snr", "SNR"), ("anginc_deg", "入射角"),
                                       ("panel_match", "拼版"), ("page", "页"),
                                       ("status", "状态"), ("seg", "段")):
                        if q.row.get(key):
                            bits.append(f"{label}={q.row[key]}")
                siblings = by_group.get(q.group_key, [])
                if len(siblings) > 1:
                    phis = [f"{s.lineage}:φ{s.row.get('phi_cluster', '') or s.row.get('phi_deg', '')}"
                            f"/dt{s.row.get('dt_cluster', '') or s.row.get('dt_s', '')}"
                            for s in siblings]
                    bits.append(f"同事件 {len(siblings)} 条血缘: " + ",".join(phis))
                self._queue_tooltip[rid] = "队列：" + "  ".join(bits)
        finally:
            pass
        self._apply_filter()
        self._refresh_stats()
        self.status_left.setText(
            f"已载入核验队列 {len(items)} 条（去重后 {len(by_group)} 个事件，"
            f"对到当前数据 {hit} 条）→ {Path(path).name}")
        if hit:
            self.act_queue_only.setChecked(True)
        return hit

    def _on_queue_only_toggled(self, checked: bool) -> None:
        self._queue_only = bool(checked)
        self._apply_filter()
        self._refresh_stats()

    def export_queue_tsv(self) -> None:
        """把 GUI 判定回写为**新** TSV（填 review 列），不覆盖原件。"""
        if not self.queue_items:
            self._info_box("没有队列", "请先「载入核验队列 TSV…」")
            return
        default = str(Path(self.queue_path).with_name(
            Path(self.queue_path).stem + ".reviewed.tsv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出核验结果 TSV", default, "TSV (*.tsv)")
        if not path:
            return
        # GUI 判定 → 队列 review 词表（与主项目一致：ok / bad / unsure）
        mapping = {DECISION_PASS: REVIEW_OK, DECISION_FAIL: REVIEW_BAD,
                   DECISION_FLAG: REVIEW_UNSURE, DECISION_CYCLE: REVIEW_BAD}
        decisions: dict[str, str] = {}
        for rid, review in self.reviews.items():
            val = mapping.get(review.decision)
            if val:
                decisions[rid] = val
        try:
            filled = export_queue(self.queue_items, path, decisions)
        except Exception as exc:  # noqa: BLE001
            self._warn_box("导出失败", str(exc))
            return
        self.status_left.setText(
            f"已导出核验结果：{len(self.queue_items)} 条（填入 review {filled} 条）→ {path}")
        self._show_apply_hint(path, filled)

    def _show_apply_hint(self, path: str, filled: int) -> None:
        """导出后给出「回填主项目 + 重算」的命令（可一键复制）。"""
        from ...config import DEFAULT_PROJECT_ROOT
        cfg = getattr(self, "cfg", None)
        root = (getattr(cfg, "project_root", None)
                or getattr(self, "PROJECT_ROOT", "") or DEFAULT_PROJECT_ROOT)
        cmd = (f"cd {root} && python3 scripts/mfast_review_apply.py "
               f"--from {path} --recompute")
        box = self._msgbox()
        box.setWindowTitle("已导出核验结果")
        box.setIcon(QMessageBox.Information)
        box.setText(f"已导出 {filled} 条判定 →\n{path}")
        box.setInformativeText(
            "下一步：把判定回填到主项目的 review 列并重算统计。\n"
            "（回填只填空位、绝不覆盖已有判定，写前自动备份 .bak）")
        box.setDetailedText(cmd)
        copy_btn = box.addButton("复制命令", QMessageBox.ActionRole)
        box.addButton("知道了", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is copy_btn:
            QApplication.clipboard().setText(cmd)
            self.status_left.setText("已复制回填命令到剪贴板")
