"""标注模式核心层测试（v2 契约）：Annotation 往返、派生窗、追加式标注库、导出表。

对应契约：``docs/ANNOTATION_CONTRACT.md`` §2（v2 表结构）。
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from swsstudio.core.annotation import (
    CONFIDENCE_LEVELS,
    DECISION_NO_S,
    LABEL_ENERGY,
    LABEL_ONSET,
    DECISION_CLEARED,
    DECISION_NULL,
    DECISION_OK,
    DEFAULT_MARGIN_S,
    EXPORT_COLUMNS,
    LABEL_FAST_SLOW,
    LABEL_TYPES,
    LABEL_WINDOW,
    Annotation,
    AnnotationStore,
    canonical_record_id,
    infer_lineage_dir,
    infer_period,
    write_table,
)

BASENAME = "2023.334.16.24.BAS"
LINEAGE_DIR = "real_std_m95"


# ---------------------------------------------------------------- 常量
def test_label_constants_match_contract():
    assert LABEL_TYPES == ("onset_fast_slow", "energy_span", "window_best")
    assert CONFIDENCE_LEVELS == (("高", 0.9), ("中", 0.6), ("低", 0.3))
    assert DEFAULT_MARGIN_S == pytest.approx(0.10)


def test_export_columns_match_v2_table():
    assert EXPORT_COLUMNS == [
        "id", "record_id", "lineage", "period", "station", "event",
        "basename", "sac_path", "s_pick", "label_type", "t_fast", "t_slow",
        "win_start", "win_end", "decision", "confidence",
        "quality_label", "split_confidence", "annotator", "comment",
        "created_at", "updated_at",
    ]


# ---------------------------------------------------------------- 模型
def test_annotation_roundtrip_and_legacy_label():
    ann = Annotation(record_id="x", label_type="window", t_fast=8.0, t_slow=9.0)
    ann.normalize()
    assert ann.label_type == LABEL_WINDOW
    assert ann.point_a == 8.0 and ann.point_b == 9.0     # v1 兼容属性
    row = ann.to_row()
    assert set(row) == set(EXPORT_COLUMNS)


def test_derived_window_fast_slow_and_window():
    fs = Annotation(label_type=LABEL_FAST_SLOW, t_fast=9.0, t_slow=9.5)
    assert fs.derived_window(0.10) == pytest.approx((8.9, 9.6))
    win = Annotation(label_type=LABEL_WINDOW, t_fast=9.0, t_slow=9.5)
    assert win.derived_window(0.10) == pytest.approx((9.0, 9.5))


def test_derived_window_null_and_incomplete():
    null = Annotation(label_type=LABEL_FAST_SLOW, t_fast=9.0, t_slow=9.5,
                      decision=DECISION_NULL)
    assert null.derived_window() == (None, None)
    partial = Annotation(label_type=LABEL_FAST_SLOW, t_fast=9.0)
    assert partial.derived_window() == (None, None)
    bad = Annotation(label_type=LABEL_WINDOW, t_fast=9.5, t_slow=9.0)
    assert bad.derived_window() == (None, None)


def test_fill_window_clamps_and_rounds():
    ann = Annotation(t_fast=0.05, t_slow=0.30).fill_window(0.10)
    assert ann.win_start == 0.0          # max(0, -0.05)
    assert ann.win_end == pytest.approx(0.40)
    assert ann.win_start == round(ann.win_start, 3)


# ---------------------------------------------------------------- 存储
def _store(tmp_path: Path) -> AnnotationStore:
    return AnnotationStore(tmp_path / "review.sqlite")


def test_store_add_and_latest(tmp_path: Path):
    st = _store(tmp_path)
    a1 = Annotation(record_id="r1", t_fast=1.0, t_slow=1.2, note="first")
    st.add(a1)
    a2 = Annotation(record_id="r1", t_fast=2.0, t_slow=2.2, note="second")
    st.add(a2)
    assert st.count() == 2                      # 追加式：保留全部行
    latest = st.latest_for("r1")
    assert latest is not None and latest.t_fast == 2.0
    assert st.latest_for("nope") is None
    st.close()


def test_store_clear_appends_cleared_row(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="r2", t_fast=1.0, t_slow=1.1))
    st.clear("r2", annotator="ljl")
    assert st.count() == 2
    assert st.latest_for("r2") is None          # cleared 不返回
    assert "r2" not in st.latest_by_record()
    rows = st.all("r2")
    assert rows[-1].decision == DECISION_CLEARED
    st.close()


def test_store_schema_has_contract_columns(tmp_path: Path):
    st = _store(tmp_path)
    cols = [r["name"] for r in st.conn.execute("PRAGMA table_info(annotations)")]
    # 库里列名是 note，导出列名叫 comment（训练侧约定），其余一一对应
    assert cols == [("note" if c == "comment" else c) for c in EXPORT_COLUMNS]
    st.close()


def test_store_migrates_v1_table(tmp_path: Path):
    """v1（point_a/point_b/null_flag）库能自动改名留档，不崩。"""
    import sqlite3
    db = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE annotations (
        record_id TEXT PRIMARY KEY, label_type TEXT, point_a REAL, point_b REAL,
        win_start REAL, win_end REAL, null_flag INTEGER, confidence TEXT,
        note TEXT, annotator TEXT, created_at TEXT, updated_at TEXT)""")
    conn.execute("INSERT INTO annotations VALUES "
                 "('old|na|BAS|x','window',1.0,2.0,NULL,NULL,0,'high','n','ljl','','')")
    conn.commit()
    conn.close()
    st = AnnotationStore(db)
    names = {r["name"] for r in st.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "annotations_v1" in names
    assert st.count() == 0                      # 新表是空的，旧数据留在 v1 表
    st.close()


def test_canonical_record_id_and_path_inference():
    assert canonical_record_id(LINEAGE_DIR, "p1+2", "BAS", BASENAME) == \
        f"{LINEAGE_DIR}|p1+2|BAS|{BASENAME}"
    assert canonical_record_id("", "", "", "") == "single|na|na|na"
    path = f"/mnt/wdblue3t/cut_m95/{LINEAGE_DIR}/p1+2/BAS/{BASENAME}.e"
    assert infer_lineage_dir(path) == LINEAGE_DIR
    assert infer_period(path) == "p1+2"
    assert infer_lineage_dir("/tmp/foo.sac") == "single"


# ---------------------------------------------------------------- 导出
def test_export_only_latest_and_skips_cleared(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="a", t_fast=1.0, t_slow=1.1, note="v1"))
    st.add(Annotation(record_id="a", t_fast=3.0, t_slow=3.1, note="v2"))
    st.add(Annotation(record_id="b", t_fast=2.0, t_slow=2.1))
    st.clear("b")
    rows = st.export_rows()
    assert len(rows) == 1
    assert rows[0]["comment"] == "v2"
    st.close()


def test_export_csv_roundtrip_utf8_sig(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="r", lineage=LINEAGE_DIR, period="p1+2",
                      station="BAS", event=BASENAME, basename=BASENAME,
                      sac_path="/x/y.e", s_pick=8.29, t_fast=8.4, t_slow=9.4,
                      confidence=0.9, note="中文备注", annotator="ljl"))
    out = tmp_path / "annotations.csv"
    n = st.export_csv(out)
    assert n == 1
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")       # utf-8-sig（Excel 友好）
    with out.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["lineage"] == LINEAGE_DIR
    assert rows[0]["period"] == "p1+2"
    assert rows[0]["comment"] == "中文备注"
    assert float(rows[0]["confidence"]) == pytest.approx(0.9)
    st.close()


def test_export_tsv_delimiter(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="r", t_fast=1.0, t_slow=1.1))
    out = tmp_path / "a.tsv"
    assert st.export_csv(out, fmt="tsv") == 1
    assert out.read_text(encoding="utf-8").splitlines()[0].count("\t") == \
        len(EXPORT_COLUMNS) - 1
    st.close()


def test_write_table_empty_rows_header_only(tmp_path: Path):
    out = tmp_path / "empty.csv"
    assert write_table([], out) == 0
    header = out.read_text(encoding="utf-8-sig").strip().split(",")
    assert header == EXPORT_COLUMNS


def test_write_table_ignores_unknown_keys(tmp_path: Path):
    out = tmp_path / "x.csv"
    write_table([{"record_id": "r", "unknown": 1}], out)
    with out.open(encoding="utf-8-sig", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert row["record_id"] == "r"
    assert "unknown" not in row


# ---------------------------------------------------------------- 依赖边界
def test_core_annotation_has_no_qt_dependency():
    src = Path(__file__).resolve().parents[1] / "swsstudio" / "core" / "annotation.py"
    text = src.read_text(encoding="utf-8")
    assert "PySide6" not in text and "pyqtgraph" not in text


def test_review_store_shares_db_file(tmp_path: Path):
    from swsstudio.core.review_store import ReviewStore
    db = tmp_path / "review.sqlite"
    anno = AnnotationStore(db)
    anno.add(Annotation(record_id="r", t_fast=1.0, t_slow=1.1))
    review = ReviewStore(str(db))
    assert review.stats()["records"] == 0        # 同一文件、互不干扰
    assert anno.count() == 1
    review.close()
    anno.close()


def test_annotation_decision_default_ok():
    ann = Annotation(record_id="r")
    assert ann.decision == DECISION_OK
    assert ann.null_flag is False


# ---------------------------------------------------------------- 三者标签类型（v2.1）
def test_energy_span_is_a_to_b_without_margin():
    ann = Annotation(label_type=LABEL_ENERGY, t_fast=9.0, t_slow=9.6)
    assert ann.derived_window(0.10) == pytest.approx((9.0, 9.6))
    ann.fill_window(0.10)
    assert ann.win_start == pytest.approx(9.0) and ann.win_end == pytest.approx(9.6)


def test_legacy_label_names_normalize():
    for old, new in (("window", LABEL_WINDOW),
                     ("s_energy_extent", LABEL_ENERGY),
                     ("fast_slow_onset", LABEL_ONSET)):
        assert Annotation(label_type=old).normalize().label_type == new


def test_decision_no_s_exported_without_window():
    st = AnnotationStore
    ann = Annotation(record_id="r", label_type=LABEL_ONSET,
                     decision=DECISION_NO_S, note="t0/t5/t6 全空")
    ann.fill_window(0.10)
    assert ann.win_start is None and ann.win_end is None
    row = ann.to_row()
    assert row["decision"] == "no_s" and row["win_start"] is None


# ---------------------------------------------------------------- 记录级质量标签（第 4 条需求）
def test_quality_constants():
    from swsstudio.core.annotation import QUALITY_VALUES, QUALITY_LABELS
    assert QUALITY_VALUES == ("good", "weak", "null", "unusable")
    assert len(QUALITY_LABELS) == 4


def test_quality_roundtrip_and_export_names(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="q1", quality_label="good", split_confidence=4,
                      note="两道能看清"))
    st.add(Annotation(record_id="q2", quality_label="unusable", split_confidence=None))
    rows = {r["record_id"]: r for r in st.export_rows()}
    assert rows["q1"]["quality_label"] == "good"
    assert rows["q1"]["split_confidence"] == 4
    assert rows["q1"]["comment"] == "两道能看清"      # note ↔ comment 映射
    assert rows["q2"]["quality_label"] == "unusable"
    assert rows["q2"]["split_confidence"] is None
    # 重新读回
    again = st.latest_for("q1")
    assert again.quality_label == "good" and again.split_confidence == 4
    st.close()


def test_quality_normalize_rejects_bad_values():
    ann = Annotation(record_id="r", quality_label="excellent", split_confidence=9).normalize()
    assert ann.quality_label == "" and ann.split_confidence is None
    ann2 = Annotation(record_id="r", quality_label="weak", split_confidence=3.4).normalize()
    assert ann2.quality_label == "weak" and ann2.split_confidence == 3


def test_quality_only_annotation_needs_no_points(tmp_path: Path):
    st = _store(tmp_path)
    st.add(Annotation(record_id="q", quality_label="null").fill_window())
    row = st.export_rows()[0]
    assert row["t_fast"] is None and row["win_start"] is None
    assert row["quality_label"] == "null"
    st.close()
