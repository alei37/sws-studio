"""事件位置图：坐标解析/事件时间/GMT 出图（GMT 缺失则 skip）。"""
from __future__ import annotations

from datetime import datetime

import pytest

from swsstudio.core.event_map import (MapError, event_time, find_gmt,
                                      render_event_map)
from swsstudio.core.models import Record


def _rec(**meta):
    base = dict(stla=25.118, stlo=99.1466, evla=24.969, evlo=99.2046,
                evdp=22.0, mag=1.6, dist=17.5, baz=160.5)
    base.update(meta)
    return Record(id="real|p1+2|BAS|2023.334.16.24.BAS", station="BAS",
                  basename="2023.334.16.24.BAS", paths={},
                  event="2023.334.16.24.BAS", lineage="real", period="p1+2",
                  meta=base)


@pytest.mark.slow
def test_event_time_from_filename():
    assert event_time(_rec()) == datetime(2023, 11, 30, 16, 24)
    assert event_time(Record(id="x", station="X", basename="x", paths={},
                             event="bad")) is None


@pytest.mark.slow
def test_missing_coordinates_raise():
    with pytest.raises(MapError, match="事件坐标"):
        render_event_map(_rec(evla=-12345, evlo=-12345), "/tmp/sws_map_test")
    with pytest.raises(MapError, match="台站坐标"):
        render_event_map(_rec(stla=-12345, stlo=-12345), "/tmp/sws_map_test")


@pytest.mark.skipif(find_gmt() is None, reason="本机没有 GMT")
@pytest.mark.slow
def test_render_event_map(tmp_path):
    res = render_event_map(_rec(), tmp_path,
                           all_stations=[("BAS", 25.118, 99.1466),
                                         ("TNC", 25.03, 98.6)])
    assert res.regional.is_file() and res.regional.stat().st_size > 2000
    assert res.local.is_file() and res.local.stat().st_size > 2000
    assert res.info["dist_km"] == pytest.approx(17.5)


@pytest.mark.slow
def test_faults_data_packaged():
    from swsstudio.core.event_map import DEFAULT_FAULTS, faults_path
    assert faults_path() is not None or DEFAULT_FAULTS.is_file() is False
    if DEFAULT_FAULTS.is_file():
        head = DEFAULT_FAULTS.read_text(encoding="utf-8")[:1]
        assert head == ">"
        assert DEFAULT_FAULTS.stat().st_size > 50_000


@pytest.mark.skipif(find_gmt() is None, reason="本机没有 GMT")
@pytest.mark.slow
def test_render_with_fast_direction(tmp_path):
    res = render_event_map(_rec(), tmp_path, all_stations=[("BAS", 25.118, 99.1466)],
                           phi_deg=19.0, dt_s=0.055)
    assert res.info["phi_deg"] == 19.0 and res.info["dt_s"] == pytest.approx(0.055)
    assert res.info["faults"] is True
    # 方向不同 ⇒ 缓存文件必须不同（不能复用旧图）
    other = render_event_map(_rec(), tmp_path, all_stations=[("BAS", 25.118, 99.1466)],
                             phi_deg=80.0, dt_s=0.055)
    assert other.regional.name != res.regional.name


@pytest.mark.slow
def test_fit_region_clips_to_grid():
    from swsstudio.core.event_map import _fit_region
    box = (97.0, 100.5, 23.5, 26.5)          # 比网格大
    limit = (97.4, 99.4, 23.9, 26.1)          # 30″ 地形覆盖
    out = _fit_region(box, limit)
    assert out is not None
    x0, x1, y0, y1 = out
    assert limit[0] <= x0 < x1 <= limit[1] + 1e-9
    assert limit[2] <= y0 < y1 <= limit[3] + 1e-9
    # 完全不相交 ⇒ None（调用方退回无地形底图）
    assert _fit_region((80.0, 81.0, 10.0, 11.0), limit) is None


@pytest.mark.skipif(find_gmt() is None, reason="本机没有 GMT")
@pytest.mark.slow
def test_terrain_flag_and_fallback(tmp_path, monkeypatch):
    from swsstudio.core.event_map import terrain_path
    res = render_event_map(_rec(), tmp_path / "a",
                           all_stations=[("BAS", 25.118, 99.1466)])
    assert isinstance(res.info.get("terrain"), bool)
    if terrain_path() is not None:
        assert res.info["terrain"] is True
        # 地形缓存键：关掉地形后会重新出图（不同 tag）
        monkeypatch.setenv("SWSSTUDIO_TERRAIN", "off")
        res2 = render_event_map(_rec(), tmp_path / "b",
                                all_stations=[("BAS", 25.118, 99.1466)])
        assert res2.info["terrain"] is False
        assert res2.regional.name != res.regional.name
