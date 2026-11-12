"""标注模式核心层测试：Annotation 往返、派生窗、标注库、导出表。

对应契约：``docs/ANNOTATION_CONTRACT.md`` §2。
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from swsstudio.core.annotation import (
    CONFIDENCE_LEVELS,
    DEFAULT_MARGIN_S,
    EXPORT_COLUMNS,
    LABEL_FAST_SLOW,
    LABEL_S_ENERGY,
    LABEL_TYPES,
    LABEL_WINDOW,
    Annotation,
    AnnotationStore,
    build_rows,
    write_table,
)
from swsstudio.core.models import Record
from swsstudio.core.review_store import ReviewStore

BASENAME = "2023.334.16.24.BAS"


# ---------------------------------------------------------------- 假数据
def _fake_record(root: Path, *, lineage: str = "real", period: str = "p1+2",
                 station: str = "BAS", basename: str = BASENAME,
                 s_pick=8.0, meta=None) -> Record:
    """造一条记录（不落盘，路径只是字符串）。"""
    paths = {c: str(root / f"{basename}.{c}") for c in ("e", "n", "z")}
    return Record(
        id=f"{lineage or 'na'}|{period or 'na'}|{station}|{basename}",
        station=station, basename=basename, paths=paths,
        event=basename, lineage=lineage, period=period, s_pick=s_pick,
        meta={"delta": 0.01} if meta is None else meta,
        source=paths["e"],
    )


# ---------------------------------------------------------------- 常量
def test_label_constants_match_contract():
    assert LABEL_TYPES == ("window", "fast_slow_onset", "s_energy_extent")
    assert (LABEL_WINDOW, LABEL_FAST_SLOW, LABEL_S_ENERGY) == LABEL_TYPES
    assert CONFIDENCE_LEVELS == ("high", "medium", "low")
    assert DEFAULT_MARGIN_S == pytest.approx(0.10)


def test_export_columns_order_is_contract():
    assert EXPORT_COLUMNS == [
        "record_id", "station", "network", "period", "event_id",
        "sac_path", "comp_paths", "fs", "t_pick_abs",
        "win_start", "win_end", "window_len_s", "label_type",
        "fast_onset_s", "slow_onset_s", "margin_s", "null_flag",
        "win_start_rel", "win_end_rel",
        "annotator", "confidence", "note", "waveform_dir",
    ]


# ---------------------------------------------------------------- Annotation
def test_annotation_dataclass_roundtrip():
    ann = Annotation(
        record_id="real|p1+2|BAS|" + BASENAME,
        label_type=LABEL_FAST_SLOW,
        point_a=10.0, point_b=12.0,
        null_flag=True, confidence="high", note="波形脏",
        annotator="ljl", created_at="2026-11-12T10:00:00", updated_at="2026-11-12T10:05:00",
    )
    # 字段原样保留
    assert ann.record_id.endswith(BASENAME)
    assert ann.label_type == LABEL_FAST_SLOW
    assert (ann.point_a, ann.point_b) == (10.0, 12.0)
    assert ann.null_flag is True
    assert ann.confidence == "high" and ann.note == "波形脏"
    assert ann.annotator == "ljl"
    assert ann.created_at == "2026-11-12T10:00:00"
    assert ann.updated_at == "2026-11-12T10:05:00"

    # 默认值
    default = Annotation(record_id="x")
    assert default.label_type == LABEL_WINDOW
    assert default.point_a is None and default.point_b is None
    assert default.win_start is None and default.win_end is None
    assert default.null_flag is False
    assert default.confidence == "medium"
    assert default.note == "" and default.annotator == "ljl"
    assert default.created_at == "" and default.updated_at == ""


def test_derived_window_label_types():
    # 1) window：显式 win_start/win_end 优先，margin 不参与
    ann = Annotation(record_id="r", label_type=LABEL_WINDOW,
                     point_a=10.0, point_b=12.0, win_start=1.0, win_end=2.0)
    assert ann.derived_window(0.0) == (1.0, 2.0)
    assert ann.derived_window(0.5) == (1.0, 2.0)

    # window：没给显式窗 ⇒ 用 [point_a, point_b]
    ann2 = Annotation(record_id="r", label_type=LABEL_WINDOW, point_a=10.0, point_b=12.0)
    assert ann2.derived_window(0.0) == (10.0, 12.0)
    assert ann2.derived_window(0.3) == (10.0, 12.0)

    # 2) s_energy_extent：同 window 口径
    ann3 = Annotation(record_id="r", label_type=LABEL_S_ENERGY, point_a=3.0, point_b=6.0)
    assert ann3.derived_window(0.0) == (3.0, 6.0)
    ann3b = Annotation(record_id="r", label_type=LABEL_S_ENERGY,
                       point_a=3.0, point_b=6.0, win_start=1.5, win_end=5.5)
    assert ann3b.derived_window(0.2) == (1.5, 5.5)

    # 3) fast_slow_onset：margin 生效（A − m, B + m）
    ann4 = Annotation(record_id="r", label_type=LABEL_FAST_SLOW, point_a=10.0, point_b=12.0)
    assert ann4.derived_window(0.0) == (10.0, 12.0)
    assert ann4.derived_window(0.1) == pytest.approx((9.9, 12.1))
    assert ann4.derived_window(0.25) == pytest.approx((9.75, 12.25))

    # 缺点 ⇒ None
    ann5 = Annotation(record_id="r", label_type=LABEL_FAST_SLOW, point_a=10.0)
    assert ann5.derived_window(0.1) == (9.9, None)


# ---------------------------------------------------------------- 标注库
def test_annotation_store_crud(tmp_path: Path):
    store = AnnotationStore(tmp_path / "review.sqlite")
    assert store.count() == 0
    assert store.get("nope") is None

    ann = Annotation(record_id="real|p1+2|BAS|" + BASENAME,
                     label_type=LABEL_FAST_SLOW, point_a=10.0, point_b=12.0,
                     confidence="high", note="n1", annotator="ljl")
    saved = store.upsert(ann)
    assert saved.created_at and saved.updated_at
    assert store.count() == 1

    got = store.get(ann.record_id)
    assert got is not None
    assert got.label_type == LABEL_FAST_SLOW
    assert (got.point_a, got.point_b) == (10.0, 12.0)
    assert got.confidence == "high" and got.note == "n1"
    assert got.null_flag is False

    # 再次 upsert = 更新（created_at 保留，updated_at 刷新）
    ann.point_b = 13.5
    ann.null_flag = True
    again = store.upsert(ann)
    assert store.count() == 1
    assert again.created_at == saved.created_at
    assert again.updated_at >= saved.updated_at
    assert store.get(ann.record_id).point_b == pytest.approx(13.5)
    assert store.get(ann.record_id).null_flag is True

    # all：按 created_at 排序
    other = Annotation(record_id="real|p3+4|TCG|2023.334.16.24.TCG")
    store.upsert(other)
    all_anns = store.all()
    assert len(all_anns) == 2
    assert [a.created_at for a in all_anns] == sorted(a.created_at for a in all_anns)

    # delete
    assert store.delete(other.record_id) is True
    assert store.delete(other.record_id) is False
    assert store.count() == 1
    store.close()


def test_annotation_store_shares_db_with_review_store(tmp_path: Path):
    """同一个 db 文件：新表与既有表互不冲突。"""
    db = tmp_path / "review.sqlite"
    reviews = ReviewStore(db)
    reviews.set_review("real|p1+2|BAS|" + BASENAME, "pass", "ok", reviewer="tester")
    reviews.close()

    store = AnnotationStore(db)
    store.upsert(Annotation(record_id="real|p1+2|BAS|" + BASENAME, point_a=1.0))
    assert store.count() == 1

    # 既有表数据仍在
    reviews2 = ReviewStore(db)
    assert reviews2.get_review("real|p1+2|BAS|" + BASENAME).decision == "pass"
    reviews2.close()
    store.close()


# ---------------------------------------------------------------- build_rows
def test_build_rows_field_semantics(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, lineage="real", period="p1+2")
    ann = Annotation(record_id=rec.id, label_type=LABEL_FAST_SLOW,
                     point_a=10.0, point_b=12.0, confidence="high",
                     note="挑得不错", annotator="ljl")
    rows = build_rows({rec.id: rec}, [ann], margin_s=0.1)
    assert len(rows) == 1
    row = rows[0]

    # record_id = <lineage>|<period>|<station>|<basename>
    assert row["record_id"] == f"real|p1+2|BAS|{BASENAME}"
    assert row["station"] == "BAS"
    assert row["network"] == "YN"                       # knetwk 读不到 ⇒ YN
    assert row["period"] == "p1+2"
    assert row["event_id"] == "2023.334.16.24"         # basename 去掉 .BAS
    assert row["sac_path"] == str(root / f"{BASENAME}.e")
    assert row["comp_paths"] == ";".join(
        str(root / f"{BASENAME}.{c}") for c in ("e", "n", "z"))
    assert row["fs"] == pytest.approx(100.0)           # 1/delta
    assert row["t_pick_abs"] == pytest.approx(8.0)

    # 派生窗 + margin
    assert row["win_start"] == pytest.approx(9.9)
    assert row["win_end"] == pytest.approx(12.1)
    assert row["window_len_s"] == pytest.approx(2.2)
    assert row["label_type"] == LABEL_FAST_SLOW
    assert row["fast_onset_s"] == pytest.approx(10.0)
    assert row["slow_onset_s"] == pytest.approx(12.0)
    assert row["margin_s"] == pytest.approx(0.1)
    assert row["null_flag"] == 0
    assert row["win_start_rel"] == pytest.approx(9.9 - 8.0)
    assert row["win_end_rel"] == pytest.approx(12.1 - 8.0)
    assert row["annotator"] == "ljl"
    assert row["confidence"] == "high"
    assert row["note"] == "挑得不错"
    assert row["waveform_dir"] == str(root)


def test_build_rows_non_fast_slow_has_empty_onsets(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p5" / "BAS"
    rec = _fake_record(root, period="p5")
    ann = Annotation(record_id=rec.id, label_type=LABEL_WINDOW, point_a=10.0, point_b=12.0)
    row = build_rows({rec.id: rec}, [ann])[0]
    assert row["fast_onset_s"] == ""
    assert row["slow_onset_s"] == ""
    assert row["win_start"] == pytest.approx(10.0)
    assert row["win_end"] == pytest.approx(12.0)
    assert row["window_len_s"] == pytest.approx(2.0)


def test_build_rows_null_flag_and_missing_pick(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, s_pick=None)
    ann = Annotation(record_id=rec.id, label_type=LABEL_WINDOW,
                     point_a=10.0, point_b=12.0, null_flag=True)
    row = build_rows({rec.id: rec}, [ann])[0]
    assert row["null_flag"] == 1
    assert row["t_pick_abs"] == ""
    assert row["win_start_rel"] == ""      # 没有 t_pick ⇒ 相对量留空
    assert row["win_end_rel"] == ""


def test_build_rows_falls_back_to_path_for_lineage_period(tmp_path: Path):
    """扫子目录时 catalog 推不出 lineage/period ⇒ 从路径回退并重算 record_id。"""
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, lineage="", period="")   # rec.id = na|na|BAS|...
    assert rec.id.startswith("na|na|")
    ann = Annotation(record_id=rec.id, point_a=1.0, point_b=2.0)
    row = build_rows({rec.id: rec}, [ann])[0]
    assert row["period"] == "p1+2"
    assert row["record_id"] == f"real|p1+2|BAS|{BASENAME}"


def test_build_rows_network_from_meta(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, meta={"delta": 0.01, "knetwk": "XC"})
    row = build_rows({rec.id: rec}, [Annotation(record_id=rec.id, point_a=1.0)])[0]
    assert row["network"] == "XC"


def test_build_rows_fs_from_meta_fs_key(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, meta={"fs": 50.0})
    row = build_rows({rec.id: rec}, [Annotation(record_id=rec.id, point_a=1.0)])[0]
    assert row["fs"] == pytest.approx(50.0)


def test_build_rows_only_annotated_records(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec_a = _fake_record(root)
    rec_b = _fake_record(root, station="TCG", basename="2023.334.16.24.TCG")
    ann_a = Annotation(record_id=rec_a.id, point_a=1.0, point_b=2.0)
    rows = build_rows({rec_a.id: rec_a, rec_b.id: rec_b}, [ann_a])
    assert len(rows) == 1
    assert rows[0]["record_id"] == rec_a.id


def test_build_rows_event_id_fallback(tmp_path: Path):
    """basename 不以 .<station> 结尾 ⇒ 退回 basename。"""
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root, basename="2023.334.16.24", station="BAS")
    row = build_rows({rec.id: rec}, [Annotation(record_id=rec.id, point_a=1.0)])[0]
    assert row["event_id"] == "2023.334.16.24"


# ---------------------------------------------------------------- write_table
def test_write_table_csv_roundtrip(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root)
    ann = Annotation(record_id=rec.id, label_type=LABEL_FAST_SLOW,
                     point_a=10.0, point_b=12.0, confidence="high", note="中文备注")
    rows = build_rows({rec.id: rec}, [ann], margin_s=0.1)

    out = tmp_path / "out" / "anno.csv"
    n = write_table(rows, out, fmt="csv")
    assert n == 1
    assert out.exists()

    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")          # utf-8-sig（Excel 友好）
    with open(out, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == EXPORT_COLUMNS    # 列序
        data = list(reader)
    assert len(data) == 1
    row = data[0]
    assert row["record_id"] == f"real|p1+2|BAS|{BASENAME}"
    assert row["event_id"] == "2023.334.16.24"
    assert row["comp_paths"].count(";") == 2
    assert float(row["fs"]) == pytest.approx(100.0)
    assert float(row["win_start"]) == pytest.approx(9.9)
    assert float(row["win_end_rel"]) == pytest.approx(4.1)
    assert row["null_flag"] == "0"
    assert row["note"] == "中文备注"


def test_write_table_tsv_roundtrip(tmp_path: Path):
    root = tmp_path / "cut_m95" / "real_std_m95" / "p1+2" / "BAS"
    rec = _fake_record(root)
    ann = Annotation(record_id=rec.id, point_a=1.0, point_b=2.0, null_flag=True)
    rows = build_rows({rec.id: rec}, [ann])

    out = tmp_path / "anno.tsv"
    assert write_table(rows, out, fmt="tsv") == 1
    text = out.read_text(encoding="utf-8")
    assert text.splitlines()[0].split("\t") == EXPORT_COLUMNS
    with open(out, newline="", encoding="utf-8") as fh:
        data = list(csv.DictReader(fh, delimiter="\t"))
    assert len(data) == 1
    assert data[0]["null_flag"] == "1"
    assert data[0]["record_id"] == f"real|p1+2|BAS|{BASENAME}"


def test_write_table_empty_rows_writes_header_only(tmp_path: Path):
    out = tmp_path / "empty.csv"
    assert write_table([], out, fmt="csv") == 0
    with open(out, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == EXPORT_COLUMNS
        assert list(reader) == []


def test_write_table_rejects_unknown_format(tmp_path: Path):
    with pytest.raises(ValueError):
        write_table([], tmp_path / "x.xls", fmt="xlsx")


# ---------------------------------------------------------------- 无 Qt 依赖
def test_core_annotation_has_no_qt_dependency():
    """core 层不得 import 任何 Qt 模块（UI 会拉 Qt 进来）。"""
    src = Path(__file__).resolve().parents[1] / "swsstudio" / "core" / "annotation.py"
    text = src.read_text(encoding="utf-8")
    for bad in ("PySide6", "PyQt5", "PyQt6", "from PySide", "import PySide"):
        assert bad not in text, f"annotation.py 不该出现 Qt 依赖: {bad}"
