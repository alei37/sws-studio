"""记录表格模型（``QTableView`` + ``QAbstractTableModel``）—— 纯展示层。

为什么要换掉 ``QTableWidget``：
旧实现把**全部**记录都塞进 ``QTableWidget``，过滤靠 ``setRowHidden()`` 逐行隐藏
（几千行 × 过滤一次 = 上千次 item 操作，且隐藏行仍占内存与布局开销）。
新实现是**虚拟化**的：模型里**只装当前可见的行**，过滤 = 重建模型（``set_rows()``）。

设计边界（重要）：
- 本模块**不含任何判定/评级逻辑**，也**不 import** ``swsstudio.core.*``：
  调用方（MainWindow）把「这条记录该显示成什么样」算好，塞进 :class:`TableRow`；
- 颜色**在 ``data()`` 调用时实时从 :mod:`swsstudio.ui.theme` 读** ⇒ 切主题自动跟随，
  不必重建模型；切主题后想立刻重绘就调 :meth:`RecordTableModel.refresh`；
- 判定词表（``pass``/``fail``/``flag``/``pending``）的**显示文案**在这里复制了一份
  （见 ``_DECISION_TEXT``），因为展示层不能依赖 core；core 侧
  ``core.models.DECISION_LABELS`` 改文案时要同步这里。

MainWindow 侧用法（接线时按这个来）::

    view = RecordTableView()
    view.rowSelected.connect(self._on_row_selected)      # int 行号，-1 = 无选中
    view.set_rows([TableRow(record_id=rec.id, cells=[...10 个文本...],
                             decision=review.decision, nograde_code=code,
                             nograde_tooltip=tip, has_annotation=annotated)
                   for rec in visible_records])          # 过滤后只给可见的
    # 判定/标注变化后局部刷新（不必重建模型）：
    view.update_by_id(rec.id, decision="pass")
    view.update_by_id(rec.id, has_annotation=True)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QTableView)

from . import theme as T

#: 列顺序（11 列；最后一列「体检」= v0.16 自动体检结果）。
COLUMNS: tuple[str, ...] = ("台站", "事件", "期", "血缘", "S(s)", "MFAST",
                            "φ(°)", "δt(ms)", "判定", "标注", "体检")

#: 列数（``TableRow.cells`` 补齐/截断到这个长度）。
COLUMN_COUNT: int = len(COLUMNS)

#: 判定码 → 显示文案（镜像 core.models.DECISION_LABELS；展示层不能 import core）。
_DECISION_TEXT: dict[str, str] = {
    "pending": "待判定",
    "pass": "合格",
    "fail": "不合格",
    "flag": "待复核",
}


def _normalize_cells(cells) -> list[str]:
    """把 cells 补齐/截断到 11 列（长度不足补空串、超出截断 ⇒ 绝不 IndexError）。"""
    out: list[str] = []
    for c in (cells or ()):
        out.append("" if c is None else str(c))
    if len(out) > COLUMN_COUNT:
        return out[:COLUMN_COUNT]
    out.extend([""] * (COLUMN_COUNT - len(out)))
    return out


@dataclass
class TableRow:
    """表格里的一行（**只装显示内容**，不含业务对象）。

    - ``record_id``：记录唯一 id（catalog 的**短** id：``real|p1+2|BAS|<basename>``）；
      模型用它做 O(1) 定位（``row_of`` / ``update_by_id``）。
    - ``cells``：11 列文本，顺序见 :data:`COLUMNS`；
      不足补空串、超出截断。
    - ``decision``：``""``/``pending``/``pass``/``fail``/``flag`` —— 决定**判定列颜色**
      （pass=OK、fail=BAD、flag=WARN、其余=弱化色）与显示文案。
    - ``nograde_code``：无评级短码（如 ``"SNR<3"``/``"崩"``/``"拒"``）——
      非空时**显示在 MFAST 列**并用 WARN 色。
    - ``nograde_tooltip``：该格的 tooltip（MFAST 列）。
    - ``has_annotation``：标注列显示 ``"✓"``（用 OK 色），否则 ``"—"``。
    """

    record_id: str
    cells: list[str] = field(default_factory=list)
    decision: str = ""
    nograde_code: str = ""
    nograde_tooltip: str = ""
    has_annotation: bool = False
    tooltip: str = ""
    #: 体检级别（ok/warn/bad/no_data/no_prod），决定「体检」列颜色
    health_level: str = ""
    health_tooltip: str = ""

    def __post_init__(self) -> None:
        self.record_id = "" if self.record_id is None else str(self.record_id)
        self.cells = _normalize_cells(self.cells)
        self.decision = "" if self.decision is None else str(self.decision)
        self.nograde_code = "" if self.nograde_code is None else str(self.nograde_code)
        self.nograde_tooltip = ("" if self.nograde_tooltip is None
                                else str(self.nograde_tooltip))
        self.has_annotation = bool(self.has_annotation)


_GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 4, "—": 5, "": 6}
_DECISION_ORDER = {"pass": 0, "fail": 1, "flag": 2, "pending": 3, "": 4}
_HEALTH_ORDER = {"ok": 0, "warn": 1, "bad": 2, "no_data": 3, "no_prod": 4, "": 5}


def _num_or_none(text):
    """数值列解析：空/“—”/非数值 → None（排序时统一沉底）。"""
    try:
        return float(str(text).replace("±", " ").split()[0])
    except (TypeError, ValueError, IndexError):
        return None


class RecordTableModel(QAbstractTableModel):
    """记录表的表格模型：只装**当前可见**的行（过滤 = 重建）。"""

    #: 排序完成（调用方据此同步 _row_ids/_row_index）
    sorted = Signal()

    #: 列名（与模块级 COLUMNS 同一个元组）。
    COLUMNS: tuple[str, ...] = COLUMNS

    #: 常用列序号（调用方拼 cells 时可引用，避免魔法数字）。
    COL_STATION = 0
    COL_EVENT = 1
    COL_PERIOD = 2
    COL_LINEAGE = 3
    COL_S = 4
    COL_MFAST = 5
    COL_PHI = 6
    COL_DT = 7
    COL_DECISION = 8
    COL_ANNOTATION = 9
    COL_HEALTH = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[TableRow] = []
        self._index: dict[str, int] = {}      # record_id → 行号（O(1) 定位）
        self._sort_col = -1
        self._sort_order = Qt.AscendingOrder

    # ------------------------------------------------------------------ 装载
    def set_rows(self, rows: list[TableRow]) -> None:
        """整体替换可见行（过滤/去重后重建模型 ⇒ 不用 setRowHidden）。"""
        self.beginResetModel()
        self._rows = []
        for r in (rows or []):
            if isinstance(r, TableRow):
                self._rows.append(r)
            else:                       # 容忍裸字符串（当 record_id 用），不抛异常
                self._rows.append(TableRow(record_id=str(r), cells=[]))
        self._apply_sort()
        self._reindex()
        self.endResetModel()

    def rows(self) -> list[TableRow]:
        """当前可见的行（返回内部列表本体，便于调用方拿到同一批对象）。"""
        return self._rows

    # ------------------------------------------------------------------ 排序
    @staticmethod
    def _secondary_key(tr: TableRow):
        """并列时保持「台站 → 事件 → 期」的原顺序，最后才用 record_id 稳定。"""
        c = tr.cells
        return (c[0] if len(c) > 0 else "", c[1] if len(c) > 1 else "",
                c[2] if len(c) > 2 else "", tr.record_id)

    def _sort_key(self, tr: TableRow, col: int):
        cells = tr.cells
        text = cells[col] if col < len(cells) else ""
        if col in (self.COL_S, self.COL_PHI, self.COL_DT):
            return _num_or_none(text)
        if col == self.COL_MFAST:
            grade = tr.nograde_code or text
            return (_GRADE_ORDER.get(grade, 9), grade)
        if col == self.COL_DECISION:
            return _DECISION_ORDER.get(tr.decision or "pending", 5)
        if col == self.COL_ANNOTATION:
            return 0 if tr.has_annotation else 1
        if col == self.COL_HEALTH:
            return (_HEALTH_ORDER.get(tr.health_level, 6), text)
        return text

    def _apply_sort(self) -> None:
        if self._sort_col < 0:
            return
        rev = self._sort_order == Qt.DescendingOrder
        # 先按次级键稳定排序（事件时间顺序），再按主键排；数值空值永远沉底
        self._rows.sort(key=self._secondary_key)
        if self._sort_col in (self.COL_S, self.COL_PHI, self.COL_DT):
            filled = [tr for tr in self._rows
                      if self._sort_key(tr, self._sort_col) is not None]
            empty = [tr for tr in self._rows
                     if self._sort_key(tr, self._sort_col) is None]
            filled.sort(key=lambda tr: self._sort_key(tr, self._sort_col), reverse=rev)
            self._rows = filled + empty
        else:
            self._rows.sort(key=lambda tr: self._sort_key(tr, self._sort_col),
                            reverse=rev)

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:  # noqa: N802
        """表头点击排序：数值列按数值、评级/判定/体检按语义序。"""
        if not (0 <= int(column) < len(self.COLUMNS)):
            return
        self._sort_col = int(column)
        self._sort_order = order
        self.beginResetModel()
        self._apply_sort()
        self._reindex()
        self.endResetModel()
        self.sorted.emit()

    def _reindex(self) -> None:
        self._index = {}
        for i, tr in enumerate(self._rows):
            if tr.record_id and tr.record_id not in self._index:
                self._index[tr.record_id] = i       # 重复 id 取第一条

    # ------------------------------------------------------------------ 定位
    def row_of(self, record_id: str) -> int:
        """record_id → 行号；找不到返回 -1。"""
        return self._index.get(record_id, -1)

    def record_id(self, row: int) -> str:
        """行号 → record_id；越界返回空串。"""
        if 0 <= row < len(self._rows):
            return self._rows[row].record_id
        return ""

    # ------------------------------------------------------------------ 局部更新
    def update_row(self, row: int, **changes) -> None:
        """改一行（``decision`` / ``has_annotation`` / ``cells`` …）并发 ``dataChanged``。

        只认这几个键：``cells`` / ``record_id`` / ``decision`` / ``nograde_code`` /
        ``nograde_tooltip`` / ``has_annotation``；其余键忽略（避免误改内部状态）。
        """
        if not (0 <= row < len(self._rows)):
            return
        tr = self._rows[row]
        old_id = tr.record_id
        for key, value in changes.items():
            if key == "cells":
                tr.cells = _normalize_cells(value)
            elif key == "record_id":
                tr.record_id = "" if value is None else str(value)
            elif key == "decision":
                tr.decision = "" if value is None else str(value)
            elif key == "nograde_code":
                tr.nograde_code = "" if value is None else str(value)
            elif key == "nograde_tooltip":
                tr.nograde_tooltip = "" if value is None else str(value)
            elif key == "has_annotation":
                tr.has_annotation = bool(value)
            elif key == "tooltip":
                tr.tooltip = "" if value is None else str(value)
            elif key == "health_level":
                tr.health_level = "" if value is None else str(value)
            elif key == "health_tooltip":
                tr.health_tooltip = "" if value is None else str(value)
            elif key == "health_text":
                if len(tr.cells) < COLUMN_COUNT:
                    tr.cells.extend([""] * (COLUMN_COUNT - len(tr.cells)))
                tr.cells[self.COL_HEALTH] = "" if value is None else str(value)
        if tr.record_id != old_id:
            self._reindex()
        self._emit_row(row)

    def update_by_id(self, record_id: str, **changes) -> bool:
        """按 record_id 改一行；找不到返回 False。"""
        row = self.row_of(record_id)
        if row < 0:
            return False
        self.update_row(row, **changes)
        return True

    def _emit_row(self, row: int) -> None:
        top = self.index(row, 0)
        bottom = self.index(row, len(self.COLUMNS) - 1)
        if top.isValid() and bottom.isValid():
            self.dataChanged.emit(top, bottom)

    def refresh(self) -> None:
        """整表重绘（切主题后调一次即可让新颜色生效）。"""
        if not self._rows:
            return
        top = self.index(0, 0)
        bottom = self.index(len(self._rows) - 1, len(self.COLUMNS) - 1)
        self.dataChanged.emit(top, bottom)

    # ------------------------------------------------------------------ Qt 接口
    def rowCount(self, parent=QModelIndex()) -> int:      # noqa: N802 (Qt 命名)
        if parent is not None and parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:   # noqa: N802
        if parent is not None and parent.isValid():
            return 0
        return len(self.COLUMNS)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal and 0 <= section < len(self.COLUMNS):
            return self.COLUMNS[section]
        if orientation == Qt.Vertical:
            return ""                    # 竖头是隐藏的
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if not (0 <= row < len(self._rows)):
            return None
        tr = self._rows[row]
        col = index.column()
        if role == Qt.DisplayRole:
            return self._display(tr, col)
        if role == Qt.TextAlignmentRole:
            if col in (self.COL_DECISION, self.COL_ANNOTATION):
                return int(Qt.AlignCenter)
            return None
        if role == Qt.ForegroundRole:
            return QColor(self._foreground(tr, col))
        if role == Qt.ToolTipRole:
            return self._tooltip(tr, col)
        return None

    # ------------------------------------------------------------------ 取值
    def _display(self, tr: TableRow, col: int) -> str:
        if col == self.COL_DECISION:
            # 判定列文案由 decision 决定（decision 为空时退回 cells 里的文本）
            if tr.decision:
                return _DECISION_TEXT.get(tr.decision, tr.decision)
            return tr.cells[col] if col < len(tr.cells) else ""
        if col == self.COL_ANNOTATION:
            return "✓" if tr.has_annotation else "—"
        if col == self.COL_HEALTH:
            return tr.cells[col] if col < len(tr.cells) else "—"
        if col == self.COL_MFAST and tr.nograde_code:
            return tr.nograde_code
        return tr.cells[col] if col < len(tr.cells) else ""

    def _foreground(self, tr: TableRow, col: int) -> str:
        # 颜色**实时读 theme** ⇒ 切主题自动跟随（不需要重建模型）
        if col == self.COL_DECISION:
            return {"pass": T.OK, "fail": T.BAD, "flag": T.WARN}.get(tr.decision, T.FG_DIM)
        if col == self.COL_ANNOTATION:
            return T.OK if tr.has_annotation else T.FG_DIM
        if col == self.COL_HEALTH:
            return {"ok": T.OK, "warn": T.WARN, "bad": T.BAD,
                    "no_data": T.WARN}.get(tr.health_level, T.FG_DIM)
        if col == self.COL_MFAST and tr.nograde_code:
            return T.WARN
        return T.FG

    def _tooltip(self, tr: TableRow, col: int):
        if col == self.COL_STATION and tr.tooltip:
            return tr.tooltip
        if col == self.COL_MFAST:
            if tr.nograde_tooltip:
                return tr.nograde_tooltip
            if tr.nograde_code:
                return tr.nograde_code
        if col == self.COL_HEALTH and tr.health_tooltip:
            return tr.health_tooltip
        return None


#: 各列固定宽度（px）—— 标题 + 内容实测值，避免 ResizeToContents 逐格量宽。
_COLUMN_WIDTHS = (58, 120, 52, 56, 48, 60, 48, 58, 56, 48, 64)   # 合计 668 px


class RecordTableView(QTableView):
    """记录表视图（配好交互 + 旧 ``QTableWidget`` API 的兼容层）。

    与旧 API 的对应：

    ==========================  ==========================================
    旧（QTableWidget）          新（QTableView + 模型）
    ==========================  ==========================================
    ``table.rowCount()``        ``table.rowCount()``（本类覆写）
    ``table.item(r, c).text()`` ``table.cellText(r, c)``
    ``table.isRowHidden(r)``    ``table.isRowHidden(r)``（恒 False）
    ``table.setRowCount(...)``  ``table.set_rows([...])``
    ``itemSelectionChanged``    ``rowSelected(int)``（行号，-1 = 无选中）
    ==========================  ==========================================
    """

    #: 选中行变化（行号；-1 = 没有选中行）
    rowSelected = Signal(int)
    #: 表头排序完成（MainWindow 据此同步 _row_ids/_row_index）
    orderChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._record_model = RecordTableModel(self)
        self._record_model.sorted.connect(self.orderChanged)
        self.setModel(self._record_model)
        self.setSortingEnabled(True)
        self.horizontalHeader().setSortIndicatorShown(True)
        # Qt 默认首次排序方向是降序；显式钉成升序，保持「按台站」的直觉
        self.sortByColumn(0, Qt.AscendingOrder)
        self.verticalHeader().setVisible(False)         # 隐藏竖头
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        hdr = self.horizontalHeader()
        # ⚠ 不要用 ResizeToContents：模型 reset 后 Qt 要逐格量宽（8000 行 ⇒ 过滤一次
        # 要几百毫秒）。改用固定列宽（标题长度 + 经验值），拖分隔条仍可手动调。
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setStretchLastSection(True)
        for col, width in enumerate(_COLUMN_WIDTHS):
            self.setColumnWidth(col, width)
        self.selectionModel().selectionChanged.connect(self._on_selection_changed)

    # ------------------------------------------------------------------ 信号
    def _on_selection_changed(self, selected, deselected) -> None:
        rows = {i.row() for i in selected.indexes()}
        self.rowSelected.emit(min(rows) if rows else -1)

    # ------------------------------------------------------------------ 旧 API 兼容
    def rowCount(self) -> int:
        """模型行数（旧 QTableWidget.rowCount 同名）。"""
        return self._record_model.rowCount()

    def cellText(self, row: int, col: int) -> str:
        """单元格显示文本（旧 ``item(r, c).text()``）。"""
        text = self._record_model.index(row, col).data(Qt.DisplayRole)
        return "" if text is None else str(text)

    def currentRow(self) -> int:      # noqa: N802 (旧 API 同名)
        """当前行号（旧 ``QTableWidget.currentRow`` 同名）；没有则 -1。

        ⚠ QTableView **没有** currentRow（那是 QTableWidget 的 API），
        当前行要从 selectionModel 的 currentIndex 取。
        """
        sm = self.selectionModel()
        idx = sm.currentIndex() if sm else None
        if idx is None or not idx.isValid():
            return -1
        return idx.row()

    def isRowHidden(self, row: int) -> bool:      # noqa: N802 (旧 API 同名)
        """恒 False：模型里只有可见行，不存在隐藏行。"""
        return False

    def set_rows(self, rows: list[TableRow]) -> None:
        """替换可见行（过滤后重建模型）。"""
        self._record_model.set_rows(rows)

    def rows(self) -> list[TableRow]:
        """当前可见行（委托给模型）。"""
        return self._record_model.rows()

    # ------------------------------------------------------------------ 便捷
    def selectRow(self, row: int) -> None:  # noqa: N802
        """选中一行并滚入视野（v0.21.2：高频翻页时当前行始终可见）。"""
        super().selectRow(row)
        try:
            idx = self._record_model.index(row, 0)
            if idx.isValid():
                self.scrollTo(idx, QAbstractItemView.PositionAtCenter)
        except Exception:  # noqa: BLE001
            pass

    def update_row(self, row: int, **changes) -> None:
        self._record_model.update_row(row, **changes)

    def update_by_id(self, record_id: str, **changes) -> bool:
        return self._record_model.update_by_id(record_id, **changes)

    def refresh(self) -> None:
        """整表重绘（切主题后调）。"""
        self._record_model.refresh()

    def record_id_at(self, row: int) -> str:
        return self._record_model.record_id(row)

    def selected_record_id(self) -> str:
        """当前选中行的 record_id（没选中返回空串）。"""
        rows = self.selectionModel().selectedRows()
        if not rows:
            return ""
        return self._record_model.record_id(rows[0].row())
