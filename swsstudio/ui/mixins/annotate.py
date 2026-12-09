"""标注模式：模式切换、标注点/撤销/保存/清除、打开单条 SAC、导出标注表。"""
from __future__ import annotations

from . import (CTRL_MOD, LOG, MODE_ANNOTATE, MODE_MEASURE, SHIFT_MOD, _ANNO_COALESCE_TAGS)
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
    QTableWidgetItem,
)
from pathlib import Path
from ...core.annotation import (
    canonical_record_id,
    infer_lineage_dir,
    infer_period,
    write_table,
)
from ...core.models import Record
from ...core.sacio import (
    guess_s_pick,
    read_header_fast,
)


class AnnotateMixin:
    """MainWindow 的标注模式相关行为。"""

    def _annotate_mode(self) -> bool:
        return self._mode == MODE_ANNOTATE

    def _on_mode_changed(self, idx: int) -> None:
        mode = self.mode_combo.itemData(idx) or MODE_MEASURE
        self._mode = mode
        # 记住模式：下次启动回到用户上次的工作方式（v0.17）
        if getattr(self, "cfg", None) is not None:
            self.cfg.last_mode = mode
            if hasattr(self, "_schedule_config_save"):
                self._schedule_config_save()
        anno = mode == MODE_ANNOTATE
        self.wave_panel.set_instant_click(anno)
        self.annotate_panel.setVisible(anno)
        self.result_panel.setVisible(not anno)
        if anno:
            self._load_annotation_for_current()
            self.measure_hint.setText(
                "标注模式：单击波形设当前点（A/B）；Shift+单击强制 B，Ctrl+单击强制 A；"
                "←/→ 微调 ±0.01 s（Shift ±0.1 s）；Ctrl+←/→ 切记录；Ctrl+Z 撤销。")
        else:
            self.wave_panel.clear_annotation()
            self.measure_hint.setText(
                "拖动波形上的半透明窗口选窗；Space 测量；1/2/3 = 合格/不合格/待复核；←/→ 切换记录。")
        # 其它模式（检查 MFAST / EV 手动）的处理交给 check mixin
        self._on_mode_switched(mode)

    def _on_wave_clicked(self, t: float) -> None:
        """标注模式：左键单击把当前点设到点击处；Shift=强制 B，Ctrl=强制 A。"""
        if not self._annotate_mode():
            return
        if self.current_wf is None:
            return
        dur = float(self.current_wf.t[-1])
        t = max(0.0, min(float(t), dur))
        mods = self.wave_panel.last_click_modifiers
        if mods & SHIFT_MOD:
            which = "B"
        elif mods & CTRL_MOD:
            which = "A"
        else:
            which = self.annotate_panel.current_point()
        self.annotate_panel.set_point(which, t)
        self.status_left.setText(f"标注点 {which} = {t:.2f} s（相对记录起点）")

    def _nudge_current_point(self, delta: float) -> None:
        """微调当前标注点 ±delta 秒。"""
        if not self._annotate_mode() or self.current is None:
            return
        which = self.annotate_panel.current_point()
        self.annotate_panel.nudge(which, delta)
        val = self.annotate_panel.point(which)
        self.status_left.setText(
            f"标注点 {which} → {val:.2f} s（相对记录起点）" if val is not None else "标注点未设置")

    def _on_anno_draft_changed(self) -> None:
        self._update_annotation_graphics()

    def _update_annotation_graphics(self) -> None:
        if not self._annotate_mode():
            self.wave_panel.clear_annotation()
            return
        panel = self.annotate_panel
        self.wave_panel.set_annotation(panel.point("A"), panel.point("B"),
                                       panel.derived_window())

    def _load_annotation_for_current(self) -> None:
        """切记录时自动载入该记录已有标注。"""
        rec = self.current
        ann = (self.anno_store.latest_for(self._anno_key(rec))
               if rec is not None else None)
        dur = None
        if self.current_wf is not None:
            try:
                dur = float(self.current_wf.t[-1])
            except Exception:  # noqa: BLE001
                dur = None
        self.annotate_panel.set_context(dur, self.current_s_pick)
        self.annotate_panel.load_annotation(ann)

    def _on_anno_will_change(self, tag: str) -> None:
        self._push_undo(tag)

    def _push_undo(self, tag: str) -> None:
        rec = self.current
        if rec is None:
            return
        # ⚠ 撤销栈的键与标注库一致（长血缘 record_id），别用 catalog 的短 id
        key = self._anno_key(rec)
        stack = self._anno_undo.setdefault(key, [])
        if stack and stack[-1]["tag"] == tag and tag in _ANNO_COALESCE_TAGS:
            return           # 同类连续改动合并成一步（保留最早的快照）
        stack.append({
            "tag": tag,
            "draft": self.annotate_panel.snapshot(),
            "stored": self.anno_store.latest_for(key),
        })
        if len(stack) > 200:
            stack.pop(0)

    @staticmethod
    def _same_annotation(a, b) -> bool:
        """两条标注是否**完全**一样（排除时间戳/id）。

        ⚠ 必须全字段比：只比一部分的话，改了「记录级质量 / 拆分置信度 / 派生窗」
        之后按 Ctrl+Z，库不会回滚 ⇒ 面板草稿和库里对不上。
        """
        if a is None or b is None:
            return a is None and b is None

        def _f(v):
            return None if v is None else round(float(v), 6)

        return (a.label_type == b.label_type
                and _f(a.t_fast) == _f(b.t_fast)
                and _f(a.t_slow) == _f(b.t_slow)
                and _f(a.win_start) == _f(b.win_start)
                and _f(a.win_end) == _f(b.win_end)
                and a.decision == b.decision
                and _f(a.confidence) == _f(b.confidence)
                and (a.quality_label or "") == (b.quality_label or "")
                and _f(a.split_confidence) == _f(b.split_confidence)
                and (a.note or "") == (b.note or "")
                and bool(a.null_flag) == bool(b.null_flag))

    def _save_annotation(self) -> None:
        rec = self.current
        if rec is None:
            self.status_left.setText("先选一条记录再保存标注")
            return
        self._push_undo("save")
        ann = self.annotate_panel.current_annotation(rec.id, annotator=self.cfg.reviewer)
        self._fill_annotation_record(ann, rec)
        try:
            self.anno_store.add(ann)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存标注失败", str(exc))
            return
        key = self._anno_key(rec)
        self._anno_ids.add(key)
        self.annotate_panel.mark_saved(True)
        self._update_row_annotation(rec)
        win = ("" if ann.win_start is None
               else f" · 派生窗 {ann.win_start:.2f}–{ann.win_end:.2f} s")
        quality = f" · 质量 {ann.quality_label}" if ann.quality_label else ""
        self.status_left.setText(
            f"已保存标注 {ann.record_id} · {ann.label_type}{win}{quality} · "
            f"标注人 {ann.annotator}")

    def _anno_key(self, rec) -> str:
        """标注行与查询用的 ``record_id``（长血缘目录名，如 ``real_std_m95|p1+2|BAS|…``）。"""
        sac = ""
        paths = getattr(rec, "paths", None) or {}
        for comp in ("e", "n", "z"):
            raw = paths.get(comp) or paths.get(comp.upper())
            if raw:
                sac = str(raw)
                break
        base = getattr(rec, "basename", "") or getattr(rec, "event", "") or ""
        lineage = (infer_lineage_dir(sac) if sac
                   else (getattr(rec, "lineage", "") or "single"))
        period = ((infer_period(sac) if sac else "")
                  or getattr(rec, "period", "") or "")
        return canonical_record_id(lineage, period,
                                   getattr(rec, "station", "") or "", base)

    def _fill_annotation_record(self, ann, rec) -> None:
        """把记录侧字段（血缘/期次/台站/事件/SAC 路径/S 拾取）补进标注行。

        时间一律相对文件起点；lineage 用**长目录名**（``real_std_m95``），
        扫子目录时也能填，不再出现 ``na|na|...``。
        """
        sac = ""
        paths = getattr(rec, "paths", None) or {}
        for comp in ("e", "n", "z"):
            raw = paths.get(comp) or paths.get(comp.upper())
            if raw:
                sac = str(raw)
                break
        base = getattr(rec, "basename", "") or getattr(rec, "event", "") or ""
        station = getattr(rec, "station", "") or ""
        lineage = infer_lineage_dir(sac) if sac else "single"
        period = infer_period(sac) if sac else ""
        if not period:
            period = getattr(rec, "period", "") or ""
        ann.sac_path = sac
        ann.lineage = lineage
        ann.period = period or "na"
        ann.station = station
        ann.basename = base
        ann.event = getattr(rec, "event", "") or base
        ann.s_pick = (None if getattr(rec, "s_pick", None) is None
                      else float(rec.s_pick))
        ann.record_id = canonical_record_id(lineage, period, station, base)

    def _clear_annotation(self) -> None:
        rec = self.current
        if rec is None:
            return
        self._push_undo("clear")
        try:
            self.anno_store.clear(self._anno_key(rec), annotator=self.cfg.reviewer)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "清除标注失败", str(exc))
            return
        self._anno_ids.discard(self._anno_key(rec))
        self.annotate_panel.load_annotation(None)
        self._update_row_annotation(rec)
        self.status_left.setText(f"已清除标注 {rec.id}")

    def _undo_annotation(self) -> None:
        rec = self.current
        if rec is None:
            return
        stack = self._anno_undo.get(self._anno_key(rec)) or []
        if not stack:
            self.status_left.setText("没有可撤销的标注操作")
            return
        snap = stack.pop()
        stored = snap.get("stored")
        key = self._anno_key(rec)
        cur = self.anno_store.latest_for(key)
        if not self._same_annotation(stored, cur):
            try:
                if stored is None:
                    self.anno_store.clear(key, annotator=self.cfg.reviewer)
                else:
                    stored.id = None
                    stored.updated_at = ""
                    self.anno_store.add(stored)
            except Exception:  # noqa: BLE001
                LOG.exception("撤销标注（回滚库）失败")
        if stored is None:
            self._anno_ids.discard(key)
        else:
            self._anno_ids.add(key)
        self.annotate_panel.restore(snap.get("draft") or {})
        self.annotate_panel.mark_saved(stored is not None)
        self._update_row_annotation(rec)
        self.status_left.setText("已撤销一步标注操作")

    def _update_row_annotation(self, rec) -> None:
        """刷新该记录行「标注」列的 ✓/—（键用长血缘 record_id，行用短 id 定位）。"""
        record_id = rec.id
        row = getattr(self, "_row_index", {}).get(record_id)
        if row is None:
            # 兜底：行索引还没建（单条 SAC 直接插入时）⇒ 线性找一次
            for i, rid in enumerate(getattr(self, "_row_ids", []) or []):
                if rid == record_id:
                    row = i
                    break
        if row is None:
            return
        self.table.update_by_id(
            record_id, has_annotation=self._anno_key(rec) in self._anno_ids)

    def open_single_sac(self) -> None:
        """菜单：打开单条 SAC（只读）。"""
        roots = list(getattr(self.cfg, "data_roots", []) or [])
        start = str(roots[0]) if roots else "/mnt/wdblue3t/cut_m95"
        path, _ = QFileDialog.getOpenFileName(
            self, "打开单条 SAC", start, "SAC (*.e *.n *.z);;All files (*)")
        if not path:
            return
        rec = self.load_single_sac(path)
        if rec is not None:
            self.status_left.setText(f"已打开单条 SAC：{rec.id}")

    def load_single_sac(self, path: str | Path) -> Record | None:
        """把单条 SAC 变成一条 Record 塞进 rec_by_id / 表格（只读）。

        record_id = single|<na>|<STA>|<basename>
        同级同名 .e/.n/.z 一起挂上；S 拾取取头段 t5 → t0 → t6。
        """
        p = Path(path)
        if not p.exists():
            self.status_left.setText(f"文件不存在：{p}")
            return None
        base = p.with_suffix("") if p.suffix.lower() in (".e", ".n", ".z") else p
        paths: dict[str, Path] = {}
        for c in ("e", "n", "z"):
            cand = base.with_suffix("." + c)
            if cand.exists():
                paths[c] = cand
        if not paths:
            paths = {p.suffix.lower().lstrip(".") or "e": p}
        hdr: dict = {}
        try:
            hdr = read_header_fast(next(iter(paths.values())))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("读 SAC 头段失败 %s: %s", p, exc)
        parts = base.name.split(".")
        if len(parts) >= 2:
            station = parts[-1]
            event = ".".join(parts[:-1])
        else:
            station = (str(hdr.get("kstnm") or "na")).strip() or "na"
            event = base.name
        s_pick = None
        try:
            s_pick = guess_s_pick(hdr)
        except Exception:  # noqa: BLE001
            s_pick = None
        meta = {k: hdr.get(k) for k in ("delta", "npts", "b", "e", "t0", "t5", "t6",
                                        "stla", "stlo", "stel", "knetwk", "kstnm")
                if hdr.get(k) is not None}
        rec = Record(
            id=f"single|na|{station}|{base.name}",
            station=station,
            basename=base.name,
            paths=paths,
            event=event,
            lineage="single",
            period="na",
            s_pick=s_pick,
            meta=meta,
            source=str(p),
        )
        if rec.id not in self.rec_by_id:
            self.rec_by_id[rec.id] = rec
            self.records.append(rec)
            self._apply_filter()
        self._select_record_by_id(rec.id)
        return rec

    def _select_record_by_id(self, record_id: str) -> None:
        try:
            row = self._row_index.get(record_id, -1)
            if row < 0:
                return
        except ValueError:
            return
        self.table.selectRow(row)
        rec = self.rec_by_id.get(record_id)
        if rec is not None and rec is not self.current:
            self.select_record(rec)

    def export_annotation_table(self, scoped: bool = False) -> None:
        """菜单：导出标注表（CSV / TSV）；``scoped=True`` 只导当前记录所在目录。"""
        name = "annotations_dir.csv" if scoped else "annotations.csv"
        default = str(Path(self.cfg.db_path).with_name(name))
        path, filt = QFileDialog.getSaveFileName(
            self, "导出标注表", default, "CSV (*.csv);;TSV (*.tsv)")
        if not path:
            return
        low = (filt or "").lower()
        fmt = "tsv" if (".tsv" in low or path.lower().endswith(".tsv")) else "csv"
        try:
            if scoped:
                n = self.export_annotation_dir(path, fmt=fmt)
            else:
                n = self.export_annotation_rows(path, fmt=fmt)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        QMessageBox.information(self, "导出完成", f"已导出 {n} 条标注 → {path}")

    def export_annotation_dir(self, path: str | Path, fmt: str = "csv") -> int:
        """只导「当前记录所在目录」下的标注（同台站 × 同血缘 × 同期次）。"""
        rec = self.current
        if rec is None:
            return 0
        sac = ""
        for comp, raw in (getattr(rec, "paths", None) or {}).items():
            if comp.lower() == "e" and raw:
                sac = str(raw)
                break
        if not sac:
            return 0
        prefix = str(Path(sac).parent)
        # ⚠ 别用 startswith：/…/BAS 会把 /…/BAS-2 也算进来 ⇒ 改成「父目录相等」
        rows = [r for r in self.anno_store.export_rows()
                if str(Path(str(r.get("sac_path") or "")).parent) == prefix]
        return write_table(rows, path, fmt=fmt)

    def export_annotation_rows(self, path: str | Path, fmt: str = "csv",
                               record_id: str | None = None) -> int:
        """导出标注表（无弹窗核心实现）；返回写出的行数。

        表头 = ``annotations`` 表列（v2 契约 §2），只导未清除的最新标注。
        """
        return self.anno_store.export_csv(path, record_id=record_id, fmt=fmt)
