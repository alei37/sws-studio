"""SAC 字节数自洽性检查（v0.13 新增）。

背景：上游 prework 截断过的 SAC **头段说 npts、文件却更短** ⇒ 按头段读会越界，
轻则读到垃圾、重则静默少数据（库里 5 期就有一个 11.8 h 的截断文件）。
AGENTS.md 的硬规则「新数据到手先做完整性与一致性检查」里就有这一项。

本测试覆盖：
- `read_header_fast` 从已打开句柄 fstat 拿到真实字节数（零额外 I/O）；
- `load_record` 遇到截断文件**直接报错**（不给半个波形）；
- `scan_workspace` 把尺寸不符的记录数报进 `stats["size_mismatch"]`。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from swsstudio.core.catalog import scan_workspace
from swsstudio.core.models import Record
from swsstudio.core.sacio import (
    check_file_size,
    load_record,
    read_header_fast,
    write_sac,
)

STEM = "2023.334.16.24.TST"


def _make_trip(root: Path, npts: int = 200) -> dict[str, str]:
    """在 root 下写一个三分量记录，返回 {分量: 路径}。"""
    root.mkdir(parents=True, exist_ok=True)
    t = np.arange(npts) / 100.0
    paths = {}
    for comp, phase in (("e", 0.0), ("n", 1.0), ("z", 2.0)):
        p = root / f"{STEM}.{comp}"
        write_sac(p, np.sin(2 * np.pi * 3 * t) + phase, 100.0,
                  header={"stla": 25.0, "stlo": 98.0, "evla": 25.1, "evlo": 98.1})
        paths[comp] = str(p)
    return paths


def test_read_header_fast_reports_file_size(tmp_path):
    paths = _make_trip(tmp_path)
    hdr = read_header_fast(Path(paths["e"]))
    actual = Path(paths["e"]).stat().st_size
    assert hdr["file_size"] == actual
    ok, got, expect = check_file_size(Path(paths["e"]), int(hdr["npts"]))
    assert ok and got == expect == 632 + 4 * int(hdr["npts"])


@pytest.mark.parametrize("comp", ["e", "n", "z"])
def test_load_record_raises_on_truncated_file(tmp_path, comp):
    paths = _make_trip(tmp_path)
    # 砍掉 100 字节 ⇒ 头段仍说 npts，文件却更短（上游截断的典型症状）
    p = Path(paths[comp])
    data = p.read_bytes()
    p.write_bytes(data[:-100])

    rec = Record(id=f"na|na|TST|{STEM}", station="TST", basename=STEM,
                 paths=paths, event=STEM)
    with pytest.raises(ValueError, match="截断"):
        load_record(rec)


def test_scan_workspace_reports_size_mismatch(tmp_path):
    """扫描期只核 .e 分量（.n/.z 不打开 ⇒ 不额外 stat，避免机械盘慢 48 s）。

    .n/.z 的截断在**加载记录**时才会被发现（load_record 逐分量核）。
    """
    paths = _make_trip(tmp_path)
    p = Path(paths["e"])
    p.write_bytes(p.read_bytes()[:-64])

    records, stats = scan_workspace([tmp_path])
    assert stats["n_records"] == 1
    assert stats["size_mismatch"] == 1
    assert records[0].meta["size_ok"] is False
    assert records[0].meta["file_size"] == Path(paths["e"]).stat().st_size


def test_scan_workspace_ok_when_sizes_consistent(tmp_path):
    _make_trip(tmp_path)
    records, stats = scan_workspace([tmp_path])
    assert stats["n_records"] == 1
    assert stats["size_mismatch"] == 0
    assert records[0].meta["size_ok"] is True
