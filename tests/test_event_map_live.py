"""交互式事件地图：灰点集合、选中星标、筛选联动。"""
from __future__ import annotations

import numpy as np
import pytest

from swsstudio.config import DEMO_DATA_DIR
from swsstudio.core.catalog import scan_workspace


@pytest.fixture()
def demo_records():
    recs, _ = scan_workspace([str(DEMO_DATA_DIR)])
    assert recs
    return recs


def _stations(recs):
    return [(r.station, r.meta.get("stla"), r.meta.get("stlo")) for r in recs]


def test_live_map_gray_points_follow_filter(qtbot, demo_records, tmp_path):
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    dlg = LiveEventMapDialog(None, records=demo_records,
                             visible_ids=[r.id for r in demo_records[:3]],
                             current=demo_records[0], stations=_stations(demo_records),
                             cache_dir=str(tmp_path))
    qtbot.addWidget(dlg)
    dlg.show()
    # 默认画全部事件；勾选后才只看筛选
    assert dlg._event_count() == len(demo_records)
    dlg.only_filtered.setChecked(True)
    assert dlg._event_count() == 3
    dlg.set_visible_ids([r.id for r in demo_records])
    assert dlg._event_count() == len(demo_records)
    dlg.only_filtered.setChecked(False)      # 全部事件
    assert dlg._event_count() == len(demo_records)
    dlg.close()


def test_live_map_selected_star_moves(qtbot, demo_records, tmp_path):
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    dlg = LiveEventMapDialog(None, records=demo_records,
                             visible_ids=[r.id for r in demo_records],
                             current=demo_records[0], stations=_stations(demo_records),
                             cache_dir=str(tmp_path))
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.set_current(demo_records[1])
    off = dlg._sel_reg.get_offsets()
    meta = demo_records[1].meta
    assert off[0][0] == pytest.approx(float(meta["evlo"]))
    assert off[0][1] == pytest.approx(float(meta["evla"]))
    assert demo_records[1].event in dlg.windowTitle()
    dlg.close()


def test_live_map_white_background(qtbot, demo_records, tmp_path):
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    dlg = LiveEventMapDialog(None, records=demo_records,
                             visible_ids=[r.id for r in demo_records],
                             current=demo_records[0], stations=_stations(demo_records),
                             cache_dir=str(tmp_path))
    qtbot.addWidget(dlg)
    assert not hasattr(dlg, "terrain_check")     # 不再提供地形开关
    assert dlg.ax_reg.get_facecolor()[:3] == (1.0, 1.0, 1.0)
    dlg.close()


def test_live_map_event_bars_follow_phi(qtbot, demo_records, tmp_path):
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    dirs = {demo_records[0].id: (30.0, 0.05)}
    dlg = LiveEventMapDialog(None, records=demo_records,
                             visible_ids=[r.id for r in demo_records],
                             current=demo_records[0], stations=_stations(demo_records),
                             cache_dir=str(tmp_path), directions=dirs)
    qtbot.addWidget(dlg)
    seg = dlg._bars_reg.get_segments()[0]
    dx, dy = seg[1][0] - seg[0][0], seg[1][1] - seg[0][1]
    assert np.degrees(np.arctan2(dx, dy)) == pytest.approx(30.0, abs=1e-6)
    assert len(dlg._bars_reg.get_segments()) == 1
    dlg.close()


def test_live_map_selected_phi_falls_back_to_directions(qtbot, demo_records, tmp_path):
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    dirs = {demo_records[0].id: (45.0, 0.05)}
    dlg = LiveEventMapDialog(None, records=demo_records,
                             visible_ids=[r.id for r in demo_records],
                             current=demo_records[0], stations=_stations(demo_records),
                             cache_dir=str(tmp_path), directions=dirs)
    qtbot.addWidget(dlg)
    # 调用方没传 phi 时，set_current 应从 directions 回退，红线仍可见
    dlg.set_current(demo_records[0], phi=None)
    assert dlg._phi_reg.get_visible() is True
    xs, _ys = dlg._phi_reg.get_data()
    assert len(xs) == 2
    dlg.close()


def test_live_map_clears_stale_artists_on_bad_coords(qtbot, demo_records, tmp_path):
    from dataclasses import replace
    from swsstudio.ui.event_map_live import LiveEventMapDialog

    good = demo_records[0]
    bad = replace(good, id=good.id + "|bad",
                  meta=dict(good.meta, evla=-12345.0, evlo=-12345.0))
    dlg = LiveEventMapDialog(None, records=demo_records + [bad],
                             visible_ids=None, current=good,
                             stations=_stations(demo_records),
                             cache_dir=str(tmp_path),
                             phi=30.0)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.set_current(bad)
    assert len(dlg._cur_sta_reg.get_offsets()) == 0
    assert len(dlg._line_reg.get_data()[0]) == 0
    assert dlg._phi_reg.get_visible() is False
    assert dlg._phi_halo_reg.get_visible() is False
    dlg.close()
