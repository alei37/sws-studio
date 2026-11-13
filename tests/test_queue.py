"""核验队列（外部 TSV）载入 / 导出 / 血缘去重测试。"""
from __future__ import annotations

import csv

import pytest

from swsstudio.core.queue import dedupe_items, export_queue, load_queue

HEADER = [
    "record", "sta", "phi_cluster", "dt_cluster", "mfast_phi", "review",
    "_lineage", "_period", "_flags", "_queue",
]
ROWS = [
    ["2023.350.06.26.DSC", "DSC", "93.48", "0.6", "2.0", "", "nlloc", "p1+2", "F1;F2", "QUEUE"],
    ["2023.334.16.24.BAS", "BAS", "12.0", "0.05", "19.0", "ok", "real", "p1+2", "", ""],
]


def _write(tmp_path, rows=None, header=None):
    p = tmp_path / "queue.tsv"
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(header or HEADER)
        for r in (rows if rows is not None else ROWS):
            w.writerow(r)
    return p


def test_load_queue_maps_to_record_id(tmp_path):
    p = _write(tmp_path)
    items = load_queue(p)
    assert len(items) == 2
    assert items[0].record_id == "nlloc|p1+2|DSC|2023.350.06.26.DSC"
    assert items[1].record_id == "real|p1+2|BAS|2023.334.16.24.BAS"
    assert items[0].row["phi_cluster"] == "93.48"


def test_load_queue_without_lineage_period(tmp_path):
    header = ["record", "sta", "review"]
    p = _write(tmp_path, rows=[["a.b.c.DSC", "DSC", ""]], header=header)
    items = load_queue(p)
    assert items[0].record_id == "na|na|DSC|a.b.c.DSC"


def test_export_queue_fills_only_empty_review(tmp_path):
    p = _write(tmp_path)
    items = load_queue(p)
    out = tmp_path / "out.reviewed.tsv"
    filled = export_queue(items, out, {items[0].record_id: "ok"})
    assert filled == 1
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert rows[0]["review"] == "ok"      # 原本空 → 填入
    assert rows[1]["review"] == "ok"      # 原本已有 → 不覆盖（值恰好相同）
    assert len(rows) == 2
    # 原列全保留
    assert rows[0]["_queue"] == "QUEUE"
    assert rows[0]["_flags"] == "F1;F2"


def test_export_queue_never_overwrites_existing(tmp_path):
    header = ["record", "sta", "review"]
    p = _write(tmp_path, rows=[["a.b.c.DSC", "DSC", "bad"]], header=header)
    items = load_queue(p)
    out = tmp_path / "out.tsv"
    filled = export_queue(items, out, {items[0].record_id: "ok"})
    assert filled == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert rows[0]["review"] == "bad"


def test_export_queue_writes_new_file(tmp_path):
    p = _write(tmp_path)
    items = load_queue(p)
    out = tmp_path / "sub" / "out.tsv"
    export_queue(items, out, {})
    assert out.exists()


# ---------------------------------------------------------------- 血缘去重
TRI_ROWS = [
    # 同一事件的三条定位血缘（real 优先）+ 另一个只出现在 nlloc 的事件
    ["2023.350.06.26.DSC", "DSC", "93.48", "0.60", "2.0", "", "nlloc", "p1+2", "F1", "QUEUE"],
    ["2023.350.06.26.DSC", "DSC", "93.48", "0.60", "2.0", "", "real", "p1+2", "F1", "QUEUE"],
    ["2023.350.06.26.DSC", "DSC", "94.10", "0.62", "2.0", "", "velest", "p1+2", "F1", ""],
    ["2024.100.02.10.BAS", "BAS", "12.00", "0.05", "19.0", "", "nlloc", "p1+2", "", ""],
]


def test_dedupe_items_keeps_one_per_event(tmp_path):
    p = _write(tmp_path, rows=TRI_ROWS)
    items = load_queue(p)
    assert len(items) == 4
    kept, keep_ids = dedupe_items(items)
    assert len(kept) == 2
    # real 优先
    assert kept[0].lineage == "real"
    assert kept[1].lineage == "nlloc"
    assert keep_ids == {it.record_id for it in kept}


def test_dedupe_does_not_merge_across_period(tmp_path):
    rows = [
        ["e.b.c.DSC", "DSC", "1", "0.1", "2", "", "real", "p1+2", "", ""],
        ["e.b.c.DSC", "DSC", "1", "0.1", "2", "", "real", "p5", "", ""],
    ]
    p = _write(tmp_path, rows=rows)
    kept, _ = dedupe_items(load_queue(p))
    assert len(kept) == 2          # 跨期不合并（同址不同部署批次）


def test_export_queue_fills_group_siblings(tmp_path):
    """判定一条 ⇒ 同事件的三条血缘一起写 review。"""
    p = _write(tmp_path, rows=TRI_ROWS)
    items = load_queue(p)
    keeper = next(it for it in items if it.lineage == "real")
    out = tmp_path / "out.tsv"
    filled = export_queue(items, out, {keeper.record_id: "ok"})
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    same_event = [r for r in rows if r["record"] == "2023.350.06.26.DSC"]
    assert len(same_event) == 3
    assert {r["review"] for r in same_event} == {"ok"}
    assert filled == 3
    # 另一个事件没有被牵连
    other = [r for r in rows if r["record"] == "2024.100.02.10.BAS"][0]
    assert other["review"] == ""


def test_export_queue_group_fill_can_be_disabled(tmp_path):
    p = _write(tmp_path, rows=TRI_ROWS)
    items = load_queue(p)
    keeper = next(it for it in items if it.lineage == "real")
    out = tmp_path / "out.tsv"
    filled = export_queue(items, out, {keeper.record_id: "ok"}, group_fill=False)
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert filled == 1
    assert rows[0]["review"] == ""   # nlloc 那行没被填


def test_export_review_column_uses_ok_bad_unsure(tmp_path):
    """GUI 判定 → 导出 TSV 的 review 列（ok/bad/unsure，小写，主项目认）。"""
    import csv

    from swsstudio.core.queue import REVIEW_BAD, REVIEW_OK, REVIEW_UNSURE, export_queue, load_queue

    src = tmp_path / "q.tsv"
    src.write_text(
        "lineage\tstation\tevent\trecord\treview\n"
        "real\tBAS\t2023.334.16.24.BAS\t2023.334.16.24.BAS.2-3.fb1\t\n"
        "real\tLUS\t2023.340.10.10.LUS\t2023.340.10.10.LUS.2-3.fb1\t\n"
        "real\tWAD\t2024.001.01.01.WAD\t2024.001.01.01.WAD.2-3.fb1\t\n",
        encoding="utf-8")
    items = load_queue(src)
    out = tmp_path / "out.tsv"
    filled = export_queue(items, out, {
        items[0].record_id: REVIEW_OK,
        items[1].record_id: REVIEW_BAD,
        items[2].record_id: REVIEW_UNSURE,
    })
    assert filled == 3
    rows = list(csv.DictReader(out.open(encoding="utf-8"), delimiter="\t"))
    assert [r["review"] for r in rows] == ["ok", "bad", "unsure"]
    # 原件不被改动
    assert "review" in src.read_text(encoding="utf-8")


def test_apply_hint_command_points_to_main_project(monkeypatch, tmp_path):
    """导出后弹出的回填命令必须指向主项目的 apply 脚本。"""
    from PySide6.QtWidgets import QMessageBox

    import swsstudio.ui.main_window as mw

    seen = {}

    class _Box:
        Information = "info"
        ActionRole = "action"
        AcceptRole = "accept"

        def __init__(self, *a, **k):
            seen["msg"] = self

        def setWindowTitle(self, *a): pass
        def setIcon(self, *a): pass
        def setText(self, *a): pass
        def setInformativeText(self, *a): pass
        def setDetailedText(self, t): seen["cmd"] = t
        def addButton(self, *a): return QMessageBox.StandardButton.Ok
        def exec(self): return QMessageBox.StandardButton.Ok
        def clickedButton(self): return None

    monkeypatch.setattr(mw, "QMessageBox", _Box)
    win = mw.MainWindow.__new__(mw.MainWindow)
    win._show_apply_hint("/tmp/x.reviewed.tsv", 3)
    cmd = seen["cmd"]
    assert "scripts/mfast_review_apply.py" in cmd
    assert "/home/ljl/dsh/dsh_workflow" in cmd
    assert "--from /tmp/x.reviewed.tsv" in cmd


def test_resolve_to_records_matches_review_index_without_period():
    """主项目 review_index.tsv 没有 _period 列 ⇒ 必须按 (血缘,台,事件) 反查。"""
    from types import SimpleNamespace

    from swsstudio.core.queue import resolve_to_records

    recs = [
        SimpleNamespace(id="real|p1+2|BAS|2023.334.16.24.BAS", lineage="real",
                        station="BAS", basename="2023.334.16.24.BAS", period="p1+2"),
        SimpleNamespace(id="nlloc|p1+2|BAS|2023.334.16.24.BAS", lineage="nlloc",
                        station="BAS", basename="2023.334.16.24.BAS", period="p1+2"),
    ]
    # 直接构造 QueueItem（不依赖文件）
    from swsstudio.core.queue import QueueItem
    it = QueueItem(record_id="real|na|BAS|2023.334.16.24.BAS",
                   row={"lineage": "real", "station": "BAS",
                        "event": "2023.334.16.24.BAS",
                        "record": "2023.334.16.24.BAS.1-5.fb3"})
    out = resolve_to_records([it], recs)
    assert out[0].record_id == "real|p1+2|BAS|2023.334.16.24.BAS"
    assert out[0].period == "p1+2"          # 期次被反查写回
    assert out[0].group_key == ("p1+2", "BAS", "2023.334.16.24.BAS")


# ---------------------------------------------------------------- v0.12.0：导出安全
def test_resolve_to_records_keeps_private_keys_out_of_row():
    """反查出来的期次/血缘放属性，**不塞进 row**（否则会被写进导出表）。"""
    from types import SimpleNamespace

    from swsstudio.core.queue import QueueItem, resolve_to_records

    rec = SimpleNamespace(id="real|p1+2|BAS|2023.334.16.24.BAS", lineage="real",
                          station="BAS", basename="2023.334.16.24.BAS",
                          period="p1+2")
    it = QueueItem(record_id="real|na|BAS|2023.334.16.24.BAS",
                   row={"lineage": "real", "station": "BAS",
                        "event": "2023.334.16.24.BAS",
                        "record": "2023.334.16.24.BAS"})
    resolve_to_records([it], [rec])
    assert it.resolved_period == "p1+2"
    assert it.resolved_lineage == "real"
    assert not [k for k in it.row if k.startswith("_")]      # row 里没有私有键


def test_export_queue_column_set_matches_source(tmp_path):
    """反查过之后导出，列集必须与源 TSV 完全一致（不多不少）。"""
    from types import SimpleNamespace

    from swsstudio.core.queue import resolve_to_records

    p = _write(tmp_path)
    src_header = p.read_text(encoding="utf-8").splitlines()[0].split("\t")
    items = load_queue(p)
    rec = SimpleNamespace(id="nlloc|p1+2|DSC|2023.350.06.26.DSC", lineage="nlloc",
                          station="DSC", basename="2023.350.06.26.DSC",
                          period="p1+2")
    resolve_to_records(items, [rec])
    out = tmp_path / "out.tsv"
    export_queue(items, out, {items[0].record_id: "ok"})
    out_header = out.read_text(encoding="utf-8").splitlines()[0].split("\t")
    assert out_header == src_header


def test_export_queue_does_not_touch_source_file(tmp_path):
    """导出后源文件字节不变（原件是人工判定的唯一来源）。"""
    p = _write(tmp_path)
    before = p.read_bytes()
    items = load_queue(p)
    export_queue(items, tmp_path / "out.tsv", {items[0].record_id: "ok"})
    assert p.read_bytes() == before


def test_export_queue_tsv_has_no_bom(tmp_path):
    """队列导出是 TSV ⇒ utf-8 无 BOM（主项目脚本按 utf-8 直接读）。"""
    p = _write(tmp_path)
    items = load_queue(p)
    out = tmp_path / "out.tsv"
    export_queue(items, out, {items[0].record_id: "ok"})
    assert not out.read_bytes().startswith(b"\xef\xbb\xbf")


def test_export_queue_rejects_same_path(tmp_path):
    """目标 == 载入来源 ⇒ 拒绝原地覆盖（原件不能被改写）。"""
    p = _write(tmp_path)
    items = load_queue(p)
    before = p.read_bytes()
    with pytest.raises(ValueError):
        export_queue(items, p, {items[0].record_id: "ok"})
    assert p.read_bytes() == before


def test_export_queue_backs_up_existing_target(tmp_path):
    """目标已存在 ⇒ 先备份成 .bak 再写（与主项目 mfast_review_apply.py 一致）。"""
    p = _write(tmp_path)
    items = load_queue(p)
    out = tmp_path / "out.tsv"
    out.write_text("旧内容\n", encoding="utf-8")
    export_queue(items, out, {items[0].record_id: "ok"})
    bak = tmp_path / "out.tsv.bak"
    assert bak.exists()
    assert bak.read_text(encoding="utf-8") == "旧内容\n"
