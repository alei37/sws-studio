"""``swsstudio/ui/record_table.py`` 的单元测试（模型 + 视图）。

覆盖：
- ``TableRow.cells`` 的补齐/截断（长度不对也不能 IndexError）；
- 模型的行列数、各列显示文本；
- ``data()`` 的 DisplayRole / TextAlignmentRole / ForegroundRole / ToolTipRole；
- ``update_row`` / ``update_by_id`` 后的单元格变化；
- ``row_of`` 找不到返回 -1；
- View 的 ``rowCount`` / ``cellText`` / ``isRowHidden`` / 选中信号；
- 切主题后颜色跟随（改 theme 颜色 → ``refresh()`` → ForegroundRole 跟着变）。
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from swsstudio.ui import theme
from swsstudio.ui.record_table import (COLUMNS, RecordTableModel,
                                        RecordTableView, TableRow)


def _row(record_id: str = "real|p1+2|BAS|2023.334.16.24.BAS", **kw) -> TableRow:
    """造一行完整的 11 列记录。"""
    cells = ["BAS", "2023.334.16.24", "p1+2", "real", "12.34", "A", "8.5", "120",
             "待判定", "—", "稳"]
    return TableRow(record_id=record_id, cells=cells, health_level="ok", **kw)


# --------------------------------------------------------------------- TableRow
def test_table_row_pads_short_cells():
    tr = TableRow(record_id="x", cells=["BAS", "evt"])
    assert len(tr.cells) == len(COLUMNS)
    assert tr.cells[0] == "BAS" and tr.cells[1] == "evt"
    assert all(c == "" for c in tr.cells[2:])


def test_table_row_truncates_long_cells():
    tr = TableRow(record_id="x", cells=[f"c{i}" for i in range(15)])
    assert len(tr.cells) == len(COLUMNS)
    assert tr.cells[0] == "c0" and tr.cells[-1] == "c10"


def test_table_row_none_cells_become_empty_string():
    tr = TableRow(record_id="x", cells=["BAS", None, 3])
    assert tr.cells[0] == "BAS" and tr.cells[1] == "" and tr.cells[2] == "3"


# ------------------------------------------------------------------- 模型基础
def test_set_rows_counts_and_text():
    m = RecordTableModel()
    m.set_rows([_row("rid-1"), _row("rid-2")])
    assert m.rowCount() == 2
    assert m.columnCount() == len(COLUMNS) == 11
    assert m.index(0, 0).data(Qt.DisplayRole) == "BAS"
    assert m.index(0, 4).data(Qt.DisplayRole) == "12.34"
    assert m.index(0, 5).data(Qt.DisplayRole) == "A"
    assert m.index(0, 6).data(Qt.DisplayRole) == "8.5"
    assert m.index(0, 7).data(Qt.DisplayRole) == "120"
    assert m.record_id(1) == "rid-2"
    assert m.rows()[0].record_id == "rid-1"


def test_set_rows_empty_resets_model():
    m = RecordTableModel()
    m.set_rows([_row()])
    assert m.rowCount() == 1
    m.set_rows([])
    assert m.rowCount() == 0
    assert m.index(0, 0).data(Qt.DisplayRole) is None


def test_header_data_is_column_names():
    m = RecordTableModel()
    assert m.headerData(0, Qt.Horizontal, Qt.DisplayRole) == "台站"
    assert m.headerData(9, Qt.Horizontal, Qt.DisplayRole) == "标注"
    assert m.headerData(10, Qt.Horizontal, Qt.DisplayRole) == "体检"
    assert m.headerData(0, Qt.Vertical, Qt.DisplayRole) == ""


# ------------------------------------------------------------------- data() 各角色
def test_display_role_decision_and_annotation_columns():
    m = RecordTableModel()
    m.set_rows([_row(decision="pass", has_annotation=True)])
    assert m.index(0, 8).data(Qt.DisplayRole) == "合格"
    assert m.index(0, 9).data(Qt.DisplayRole) == "✓"
    m.update_by_id("real|p1+2|BAS|2023.334.16.24.BAS", has_annotation=False)
    assert m.index(0, 9).data(Qt.DisplayRole) == "—"


def test_display_role_nograde_code_overrides_mfast_cell():
    m = RecordTableModel()
    m.set_rows([_row(nograde_code="SNR<3", nograde_tooltip="无评级原因：SNR 闸")])
    assert m.index(0, 5).data(Qt.DisplayRole) == "SNR<3"


def test_text_alignment_role_centers_decision_and_annotation():
    m = RecordTableModel()
    m.set_rows([_row()])
    assert m.index(0, 8).data(Qt.TextAlignmentRole) == int(Qt.AlignCenter)
    assert m.index(0, 9).data(Qt.TextAlignmentRole) == int(Qt.AlignCenter)
    assert m.index(0, 0).data(Qt.TextAlignmentRole) is None


@pytest.mark.parametrize("decision,color_name", [
    ("pass", "OK"), ("fail", "BAD"), ("flag", "WARN"), ("pending", "FG_DIM"),
    ("", "FG_DIM"),
])
def test_foreground_role_decision_colors(decision, color_name):
    m = RecordTableModel()
    m.set_rows([_row(decision=decision)])
    got = m.index(0, 8).data(Qt.ForegroundRole)
    assert got.name().lower() == getattr(theme, color_name).lower()


def test_foreground_role_nograde_warn_annotation_ok_and_plain_fg():
    m = RecordTableModel()
    m.set_rows([_row(nograde_code="崩", has_annotation=True)])
    assert m.index(0, 5).data(Qt.ForegroundRole).name().lower() == theme.WARN.lower()
    assert m.index(0, 9).data(Qt.ForegroundRole).name().lower() == theme.OK.lower()
    assert m.index(0, 0).data(Qt.ForegroundRole).name().lower() == theme.FG.lower()


def test_tooltip_role_only_on_mfast_cell():
    m = RecordTableModel()
    m.set_rows([_row(nograde_code="拒", nograde_tooltip="无评级原因：前置拒绝")])
    assert m.index(0, 5).data(Qt.ToolTipRole) == "无评级原因：前置拒绝"
    assert m.index(0, 0).data(Qt.ToolTipRole) is None


# ------------------------------------------------------------------- 更新
def test_update_row_changes_decision_text_and_color():
    m = RecordTableModel()
    m.set_rows([_row(decision="pending")])
    m.update_row(0, decision="fail")
    assert m.index(0, 8).data(Qt.DisplayRole) == "不合格"
    assert m.index(0, 8).data(Qt.ForegroundRole).name().lower() == theme.BAD.lower()


def test_update_row_replaces_cells():
    m = RecordTableModel()
    m.set_rows([_row()])
    m.update_row(0, cells=["XXX", "evt2"])
    assert m.index(0, 0).data(Qt.DisplayRole) == "XXX"
    assert m.index(0, 1).data(Qt.DisplayRole) == "evt2"
    assert m.index(0, 2).data(Qt.DisplayRole) == ""      # 补空串


def test_update_row_out_of_range_is_noop():
    m = RecordTableModel()
    m.set_rows([_row()])
    m.update_row(9, decision="fail")                    # 不抛异常
    assert m.index(0, 8).data(Qt.DisplayRole) == "待判定"


def test_update_by_id_finds_and_updates():
    m = RecordTableModel()
    m.set_rows([_row("rid-1"), _row("rid-2")])
    assert m.update_by_id("rid-2", decision="pass") is True
    assert m.index(1, 8).data(Qt.DisplayRole) == "合格"
    assert m.update_by_id("nope", decision="pass") is False


def test_row_of_missing_returns_minus_one():
    m = RecordTableModel()
    m.set_rows([_row("rid-1")])
    assert m.row_of("rid-1") == 0
    assert m.row_of("missing") == -1
    assert m.record_id(5) == ""


def test_update_row_emits_data_changed(qtbot):
    m = RecordTableModel()
    m.set_rows([_row()])
    with qtbot.waitSignal(m.dataChanged, timeout=1000):
        m.update_row(0, decision="pass")
    with qtbot.waitSignal(m.dataChanged, timeout=1000):
        m.update_by_id("real|p1+2|BAS|2023.334.16.24.BAS", has_annotation=True)


def test_set_rows_emits_model_reset(qtbot):
    m = RecordTableModel()
    m.set_rows([_row()])
    with qtbot.waitSignal(m.modelReset, timeout=1000):
        m.set_rows([_row("rid-2")])
    assert m.rowCount() == 1


# ------------------------------------------------------------------- 主题跟随
def test_colors_follow_theme_after_refresh(monkeypatch):
    m = RecordTableModel()
    m.set_rows([_row(decision="pass", nograde_code="SNR<3")])
    before = m.index(0, 8).data(Qt.ForegroundRole).name()
    monkeypatch.setattr(theme, "OK", "#010203")
    monkeypatch.setattr(theme, "WARN", "#040506")
    m.refresh()                       # 切主题后强制重绘
    assert m.index(0, 8).data(Qt.ForegroundRole).name() == "#010203"
    assert m.index(0, 5).data(Qt.ForegroundRole).name() == "#040506"
    assert m.index(0, 8).data(Qt.ForegroundRole).name() != before


# ------------------------------------------------------------------- 视图
def test_view_rowcount_celltext_and_never_hidden(qtbot):
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("rid-1"), _row("rid-2")])
    assert view.rowCount() == 2
    assert view.cellText(0, 0) == "BAS"
    assert view.cellText(0, 4) == "12.34"
    assert view.cellText(1, 1) == "2023.334.16.24"
    assert view.cellText(99, 0) == ""
    assert view.isRowHidden(0) is False
    assert view.isRowHidden(1) is False


def test_view_set_rows_replaces_content(qtbot):
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("rid-1"), _row("rid-2")])
    view.set_rows([_row("rid-3")])
    assert view.rowCount() == 1
    assert view.record_id_at(0) == "rid-3"


def test_view_emits_row_selected(qtbot):
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("rid-1"), _row("rid-2")])
    with qtbot.waitSignal(view.rowSelected, timeout=1000) as blocker:
        view.selectRow(1)
    assert blocker.args == [1]
    assert view.selected_record_id() == "rid-2"


def test_view_update_by_id_refreshes_cell(qtbot):
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("rid-1")])
    assert view.update_by_id("rid-1", decision="pass") is True
    assert view.cellText(0, 8) == "合格"
    assert view.update_by_id("missing", decision="pass") is False


def test_view_never_hides_rows_after_filter(qtbot):
    """虚拟化：过滤 = 重建模型，模型里没有隐藏行。"""
    view = RecordTableView()
    qtbot.addWidget(view)
    view.set_rows([_row("rid-1"), _row("rid-2"), _row("rid-3")])
    view.set_rows([_row("rid-2")])          # 过滤后只剩一行
    assert view.rowCount() == 1
    assert all(not view.isRowHidden(r) for r in range(view.rowCount()))
