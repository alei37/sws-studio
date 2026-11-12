"""核验队列（外部 TSV）载入 / 导出测试。"""
from __future__ import annotations

import csv

from swsstudio.core.queue import export_queue, load_queue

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
