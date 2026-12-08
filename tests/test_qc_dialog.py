"""批量体检对话框：模型/排序/过滤/双击信号的离屏测试。"""
from __future__ import annotations

from PySide6.QtCore import Qt

from swsstudio.ui.qc_dialog import QcDialog, QcTableModel, _QcProxy


def _result(rid, station, level="ok", score=0.0, **kw):
    base = {
        "record_id": rid, "lineage": "real", "station": station,
        "event": f"2025.001.00.00.{station}", "period": "p1+2", "grade": "ACl",
        "snr": 4.0, "phi_deg": 10.0, "dt_s": 0.05, "n_win": 75,
        "phi_spread": 3.0, "prod_phi_dev": 2.0, "dt_spread": 0.005,
        "level": level, "level_label": {"ok": "稳", "warn": "可疑", "bad": "不可信"}.get(level, level),
        "reasons": ["x"] if level != "ok" else [], "score": score,
    }
    base.update(kw)
    return base


def test_model_columns_and_sort_values(qtbot):
    rows = [_result("a", "BAS", "bad", 1.5), _result("b", "BLZ", "warn", 0.6)]
    model = QcTableModel(rows)
    assert model.rowCount() == 2
    assert model.columnCount() == 15
    assert model.data(model.index(0, 0), Qt.DisplayRole) == "不可信"
    assert model.data(model.index(0, 0), Qt.ToolTipRole)
    low = model.data(model.index(0, 0), Qt.UserRole)
    high = model.data(model.index(1, 0), Qt.UserRole)
    assert low < high                        # bad 排在 warn 前


def test_proxy_filters(qtbot):
    model = QcTableModel([_result("a", "BAS", "bad", 1.5),
                          _result("b", "BLZ", "ok", 0.0),
                          _result("c", "CZS", "warn", 0.4)])
    proxy = _QcProxy()
    proxy.setSourceModel(model)
    proxy.set_filters(only_susp=True)
    assert proxy.rowCount() == 2
    proxy.set_filters(search="CZS")
    assert proxy.rowCount() == 1
    assert proxy.mapToSource(proxy.index(0, 0)).row() == 2


def test_dialog_set_results_and_double_click(qtbot, win):
    d = QcDialog(win)
    qtbot.addWidget(d)
    d._set_results({r["record_id"]: r for r in
                    [_result("a", "BAS", "bad", 1.5), _result("b", "BLZ")]},
                   {"total": 2, "counts": {"total": 2, "bad": 1, "warn": 0,
                                           "ok": 1, "no_data": 0, "suspicious": 1}},
                   note="测试")
    assert d.model.rowCount() == 2
    assert "不可信 1" in d.summary_label.text()
    with qtbot.waitSignal(d.recordActivated, timeout=1000) as sig:
        d._on_double_click(d.proxy.index(0, 0))
    assert sig.args[0] == "a"


def test_dialog_empty_scope_does_not_start(qtbot, win):
    d = QcDialog(win)
    qtbot.addWidget(d)
    # demo 数据没有生产表 ⇒ 当前范围 0 条，不应创建线程
    d.scope.setCurrentIndex(d.scope.findData("all"))
    d.start()
    assert d._thread is None
    assert "没有可体检" in d.summary_label.text()
