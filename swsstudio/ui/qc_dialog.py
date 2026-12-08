"""批量体检对话框：一次扫全部生产测量，按可疑度排序，双击跳到记录。

设计要点
--------
* 只做「筛查台」：数据来自 :class:`core.qc.QcResult`，不在这里算指标；
* 排序默认「不可信 → 可疑 → 无网格 → 稳」，同级按 score；
* 双击发 ``recordActivated(record_id)``，主窗口负责选中/清过滤；
* 关窗/取消都会中断 QcThread；结果写回主窗口并落缓存。
"""
from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QTableView, QVBoxLayout,
)

from . import theme as T
from ..core.qc import LEVEL_LABELS, QcCache, QcResult
from .workers import QcThread

_COLS = [
    ("等级", 56), ("台站", 60), ("事件", 150), ("期", 54), ("血缘", 54),
    ("评级", 54), ("SNR", 56), ("φ°", 60), ("δt ms", 66), ("窗数", 52),
    ("φ离散", 62), ("生产偏离", 72), ("δt离散", 66), ("跨血缘", 104), ("原因", 340),
]


def _f(v, nd=1) -> str:
    try:
        if v is None:
            return "—"
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def _sort_value(row: dict, col: int):
    order = {"bad": 0, "warn": 1, "no_data": 2, "ok": 3, "no_prod": 4}
    keys = {
        0: (order.get(str(row.get("level")), 9), -float(row.get("score") or 0)),
        1: str(row.get("station") or ""),
        2: str(row.get("event") or ""),
        3: str(row.get("period") or ""),
        4: str(row.get("lineage") or ""),
        5: str(row.get("grade") or ""),
        6: float(row.get("snr") or 0),
        7: float(row.get("phi_deg") if row.get("phi_deg") is not None else 999),
        8: float(row.get("dt_s") if row.get("dt_s") is not None else 999),
        9: int(row.get("n_win") or 0),
        10: float(row.get("phi_spread") if row.get("phi_spread") is not None else 999),
        11: float(row.get("prod_phi_dev") if row.get("prod_phi_dev") is not None else 999),
        12: float(row.get("dt_spread") if row.get("dt_spread") is not None else 999),
        13: float(row.get("cross_phi") if row.get("cross_phi") is not None else -1),
        14: len(str(row.get("reasons") or "")),
    }
    return keys.get(col, "")


class QcTableModel(QAbstractTableModel):
    def __init__(self, rows: list[dict] | None = None):
        super().__init__()
        self.rows: list[dict] = list(rows or [])

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self.rows = list(rows or [])
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return _COLS[section][0]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            reasons = r.get("reasons") or []
            cross = "—"
            if r.get("cross_phi") is not None or r.get("cross_dt") is not None:
                bits = []
                if r.get("cross_phi") is not None:
                    bits.append(f"Δφ {float(r['cross_phi']):.0f}°")
                if r.get("cross_dt") is not None:
                    bits.append(f"Δδt {float(r['cross_dt']) * 1000:.0f}ms")
                cross = " · ".join(bits)
            vals = [
                r.get("level_label") or LEVEL_LABELS.get(str(r.get("level")), ""),
                r.get("station") or "", _event_label(r), r.get("period") or "—",
                r.get("lineage") or "—", r.get("grade") or "—",
                _f(r.get("snr"), 2), _f(r.get("phi_deg"), 1), _f((r.get("dt_s") or 0) * 1000, 0)
                if r.get("dt_s") is not None else "—",
                str(r.get("n_win") or "—"), _f(r.get("phi_spread"), 1),
                _f(r.get("prod_phi_dev"), 1),
                _f((r.get("dt_spread") or 0) * 1000, 0) if r.get("dt_spread") is not None else "—",
                cross, "；".join(str(x) for x in reasons[:3]),
            ]
            return vals[col] if col < len(vals) else ""
        if role == Qt.UserRole:
            return _sort_value(r, col)
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignRight | Qt.AlignVCenter) if col in (6, 7, 8, 9, 10, 11, 12) else int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and col == 0:
            return QColor({"bad": T.BAD, "warn": T.WARN, "ok": T.OK}.get(
                str(r.get("level")), T.FG_DIM))
        if role == Qt.ToolTipRole:
            lines = [f"{r.get('station')} {r.get('event')} [{r.get('lineage')}]",
                     f"生产：{r.get('grade')} φ={_f(r.get('phi_deg'), 2)}° "
                     f"δt={_f((r.get('dt_s') or 0) * 1000, 1) if r.get('dt_s') is not None else '—'} ms "
                     f"SNR={_f(r.get('snr'), 2)}",
                     f"窗数 {r.get('n_win')} · φ离散 {_f(r.get('phi_spread'), 1)}° · "
                     f"生产偏离 {_f(r.get('prod_phi_dev'), 1)}° · δt离散 "
                     f"{_f((r.get('dt_spread') or 0) * 1000, 1) if r.get('dt_spread') is not None else '—'} ms",
                     f"原因：{'；'.join(r.get('reasons') or []) or '无'}",
                     f"clustxy：{r.get('clustxy_path') or '—'}"]
            return "\n".join(lines)
        return None


def _event_label(r: dict) -> str:
    ev = str(r.get("event") or "")
    sta = str(r.get("station") or "")
    suffix = f".{sta}"
    return ev[: -len(suffix)] if ev.endswith(suffix) else ev


class _QcProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.search = ""
        self.only_susp = False

    def set_filters(self, *, search: str = "", only_susp: bool = False) -> None:
        self.search = (search or "").strip().lower()
        self.only_susp = bool(only_susp)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent) -> bool:  # noqa: N802
        model = self.sourceModel()
        if not isinstance(model, QcTableModel) or source_row >= len(model.rows):
            return False
        r = model.rows[source_row]
        if self.only_susp and str(r.get("level")) not in ("bad", "warn", "no_data"):
            return False
        if self.search:
            hay = " ".join(str(r.get(k) or "") for k in ("station", "event", "lineage", "grade"))
            if self.search not in hay.lower():
                return False
        return True

    def lessThan(self, left, right) -> bool:  # noqa: N802
        lv = self.sourceModel().data(left, Qt.UserRole)
        rv = self.sourceModel().data(right, Qt.UserRole)
        try:
            return lv < rv
        except TypeError:
            return str(lv) < str(rv)


class QcDialog(QDialog):
    """批量体检窗口（非模态；主窗口复用单例）。"""

    recordActivated = Signal(str)
    resultsReady = Signal(dict, dict)

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self._thread: QcThread | None = None
        self.results: dict[str, dict] = {}
        self.summary: dict = {}
        self.setWindowTitle("MFAST 体检 — 批量筛查生产测量")
        self.resize(1400, 760)
        self.setModal(False)

        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("范围"))
        self.scope = QComboBox()
        self.scope.addItem("全部生产测量", "all")
        self.scope.addItem("当前可见（含过滤/去重/队列）", "visible")
        self.scope.addItem("仅已载入队列", "queue")
        self.scope.currentIndexChanged.connect(self._refresh_scope_label)
        bar.addWidget(self.scope)
        self.scope_label = QLabel("")
        self.scope_label.setObjectName("dim")
        bar.addWidget(self.scope_label)
        bar.addStretch(1)
        self.start_btn = QPushButton("开始体检")
        self.start_btn.clicked.connect(self.start)
        bar.addWidget(self.start_btn)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        bar.addWidget(self.cancel_btn)
        root.addLayout(bar)

        bar2 = QHBoxLayout()
        self.only_susp = QCheckBox("只看可疑")
        self.only_susp.toggled.connect(self._apply_filters)
        bar2.addWidget(self.only_susp)
        bar2.addWidget(QLabel("搜索"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("台站 / 事件 / 血缘 / 评级")
        self.search.textChanged.connect(self._apply_filters)
        bar2.addWidget(self.search, 1)
        self.export_btn = QPushButton("导出 CSV…")
        self.export_btn.clicked.connect(self.export_csv)
        bar2.addWidget(self.export_btn)
        root.addLayout(bar2)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        root.addWidget(self.progress)
        self.summary_label = QLabel("还没有体检结果。点「开始体检」扫当前范围。")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        self.model = QcTableModel()
        self.proxy = _QcProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, (_, w) in enumerate(_COLS):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(self._on_double_click)
        root.addWidget(self.table, 1)

        foot = QHBoxLayout()
        self.foot_label = QLabel("")
        self.foot_label.setObjectName("dim")
        foot.addWidget(self.foot_label, 1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        foot.addWidget(close_btn)
        root.addLayout(foot)

        self._load_cached()
        self._refresh_scope_label()

    # ------------------------------------------------------------------
    def _load_cached(self) -> None:
        """打开时若主窗口已有结果，或盘上有同口径缓存，先摆出来。"""
        existing = getattr(self.mw, "_qc_results", None) or {}
        if existing:
            self.results = dict(existing)
            self.summary = getattr(self.mw, "_qc_summary", None) or {}
            self._set_results(self.results, self.summary, note="上次批量结果")
            return
        try:
            cache = QcCache(self.mw.cfg)
            raw = cache.load()
        except Exception:  # noqa: BLE001
            raw = {}
        if raw:
            out = {}
            for rid, data in raw.items():
                try:
                    out[rid] = QcResult.from_dict(data).to_dict()
                except TypeError:
                    continue
            if out:
                self.results = out
                self._set_results(out, {"total": len(out), "counts": {}},
                                  note="来自体检缓存")

    def _refresh_scope_label(self) -> None:
        scope = self.scope.currentData()
        try:
            n = len(self.mw.qc_targets(scope))
        except Exception:  # noqa: BLE001
            n = 0
        self.scope_label.setText(f"可选 {n} 条")
        if scope == "queue":
            self.scope.setEnabled(bool(getattr(self.mw, "_queue_ids", None)))
        self.start_btn.setEnabled(self._thread is None and n > 0)
        if n == 0 and self._thread is None:
            self.summary_label.setText("当前范围没有可体检的生产测量。")

    def _apply_filters(self) -> None:
        self.proxy.set_filters(search=self.search.text(), only_susp=self.only_susp.isChecked())
        self.foot_label.setText(f"显示 {self.proxy.rowCount()} / {len(self.results)} 条")

    def _set_results(self, results: dict[str, dict], summary: dict, note: str = "") -> None:
        self.results = dict(results or {})
        self.summary = summary or {}
        rows = sorted(self.results.values(),
                      key=lambda r: ({"bad": 0, "warn": 1, "no_data": 2, "ok": 3, "no_prod": 4}.get(
                          str(r.get("level")), 9), -float(r.get("score") or 0)))
        self.model.set_rows(rows)
        counts = self.summary.get("counts") or {}
        total = counts.get("total") or len(rows)
        if counts:
            text = (f"{note + '：' if note else ''}{total} 条 — "
                    f"不可信 {counts.get('bad', 0)} · 可疑 {counts.get('warn', 0)} · "
                    f"无网格 {counts.get('no_data', 0)} · 稳 {counts.get('ok', 0)}"
                    f"（可疑合计 {counts.get('suspicious', 0)}）")
            if self.summary.get("elapsed_s") is not None:
                text += f" · 用时 {self.summary['elapsed_s']} s"
            self.summary_label.setText(text)
        else:
            self.summary_label.setText(f"{note + '：' if note else ''}共 {len(rows)} 条")
        self._apply_filters()

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        auto = getattr(self.mw, "_qc_thread", None)
        if auto is not None and auto.isRunning():
            self.summary_label.setText("后台自动体检正在进行 —— 完成后这里会直接显示结果。")
            return
        scope = self.scope.currentData()
        try:
            targets = self.mw.qc_targets(scope)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "体检失败", str(exc))
            return
        if not targets:
            self.summary_label.setText("当前范围没有可体检的生产测量。")
            return
        self.results = {}
        self.model.set_rows([])
        self.progress.setValue(0)
        self.summary_label.setText(f"开始体检 {len(targets)} 条…")
        self.start_btn.setEnabled(False)
        self.scope.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        th = QcThread(targets, self.mw._mfast_group_rows(), self.mw.cfg, parent=self)
        th.progress.connect(self._on_progress)
        th.finished.connect(self._on_finished)
        th.failed.connect(self._on_failed)
        th.finished.connect(th.deleteLater)
        self._thread = th
        th.start()

    def cancel(self) -> None:
        th = self._thread
        if th is not None and th.isRunning():
            th.requestInterruption()
            self.summary_label.setText("正在取消…（已完成的结果会保留）")

    def _on_progress(self, done: int, total: int, msg: str) -> None:
        pct = int(100 * done / total) if total else 0
        self.progress.setValue(pct)
        self.progress.setFormat(f"{msg}  %p%")

    def _on_finished(self, results: dict, summary: dict) -> None:
        self._thread = None
        self.cancel_btn.setEnabled(False)
        self.scope.setEnabled(True)
        self.start_btn.setEnabled(True)
        self.progress.setValue(100 if not summary.get("canceled") else self.progress.value())
        note = "已取消（部分结果）" if summary.get("canceled") else "体检完成"
        c = summary.get("counts") or {}
        if c:
            self.summary_label.setText(
                f"{note}：{c.get('total', len(results))} 条 — 不可信 {c.get('bad', 0)} · "
                f"可疑 {c.get('warn', 0)} · 无网格 {c.get('no_data', 0)} · 稳 {c.get('ok', 0)}"
                f"（可疑合计 {c.get('suspicious', 0)}）"
                f" · 用时 {summary.get('elapsed_s', 0)} s · 缓存命中 {summary.get('cache_hits', 0)}")
        self._set_results(results, summary, note=note)
        self.resultsReady.emit(results, summary)
        self._refresh_scope_label()

    def _on_failed(self, message: str) -> None:
        self._thread = None
        self.cancel_btn.setEnabled(False)
        self.scope.setEnabled(True)
        self.start_btn.setEnabled(True)
        self.summary_label.setText("体检失败。")
        QMessageBox.warning(self, "体检失败", message.splitlines()[0])

    # ------------------------------------------------------------------
    def _on_double_click(self, index) -> None:
        src = self.proxy.mapToSource(index)
        if not src.isValid() or src.row() >= len(self.model.rows):
            return
        rid = str(self.model.rows[src.row()].get("record_id") or "")
        if not rid:
            return
        self.recordActivated.emit(rid)
        try:
            self.mw.raise_()
            self.mw.activateWindow()
        except Exception:  # noqa: BLE001
            pass

    def export_csv(self) -> None:
        if not self.results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出体检结果", str(Path.home() / "qc_health.csv"),
            "CSV (*.csv)")
        if not path:
            return
        fields = ["level_label", "station", "event", "period", "lineage", "grade",
                  "snr", "phi_deg", "dt_s", "phi_err_deg", "dt_err_s", "record",
                  "band_lo", "band_hi", "wbeg", "wend", "n_win", "phi_spread",
                  "prod_phi_dev", "dt_spread", "prod_dt_dev", "frac_phi_off30",
                  "frac_phi_ortho", "cross_phi", "cross_dt", "grid_has_prod",
                  "window_ok", "score", "reasons", "clustxy_path"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(fields)
            for r in sorted(self.results.values(), key=lambda x: (
                    {"bad": 0, "warn": 1, "no_data": 2, "ok": 3}.get(str(x.get("level")), 9),
                    -float(x.get("score") or 0))):
                row = dict(r)
                row["level_label"] = r.get("level_label") or LEVEL_LABELS.get(str(r.get("level")), "")
                row["reasons"] = "；".join(r.get("reasons") or [])
                w.writerow([row.get(k, "") if row.get(k) is not None else "" for k in fields])
        self.foot_label.setText(f"已导出 {path}")

    def closeEvent(self, event) -> None:  # noqa: N802
        th = self._thread
        if th is not None:
            try:
                th.requestInterruption()
                th.wait(3000)
            except RuntimeError:
                pass
            self._thread = None
        super().closeEvent(event)
