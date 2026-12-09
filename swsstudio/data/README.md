# 静态地图数据

## `faults_yn.gmt` / `fault_labels_yn.txt`

- 内容：滇西（97.55–99.50°E, 23.91–26.00°N）活动断层迹线（GMT multi-segment，`>` 分隔）
  与 6 条主干断层简称标注（DYJF 大盈江 / TCF 腾冲 / NJF 怒江 / LRF 龙陵—瑞丽 /
  WDF 畹町—安定 / LCF 龙川江）。
- 来源：主项目 `dsh_workflow/results/azimuth_geometry/map_main/faults_clipped.gmt`
  （由 `scripts/azimuth_phi_map_main_data.py:clip_faults()` 从 CN-faults 裁剪而来），
  标注位置同 `fault_labels.txt`。2026-12-09 复制，**不改内容**。
- 用途：SWS Studio 事件地图底图（`core/event_map.py`）。
- 替换：设置环境变量 `SWSSTUDIO_FAULTS` 指向新的 `.gmt`（`>` 分段格式）即可，不必改代码。

⚠ 断层数据属项目内部资料，随仓库内部使用；对外发表前按主项目口径引用 CN-faults 来源。

## `terrain_yn.nc`（30″ 兜底）

- 内容：30 弧秒地形网格（241×265），覆盖 97.4–99.4°E / 23.9–26.1°N（滇西）。
- 来源：主项目 `dsh_workflow/results/mfast_snr2/figs/_cache/relief.nc`
  （由早期的 `@earth_relief_30s` 缓存裁剪而来；2026-12-09 复制，**不改内容**）。
- ⚠ 正常情况不会用到：`terrain_path()` 优先使用主项目 3″ DEM
  `dsh_workflow/plot/data/gmt/dem/tengchong_pre2022.tif`（97–101°E / 23–27°N，90 m），
  首次打开地图时转成 `~/.cache/swsstudio/terrain/terrain_3s_yn.nc`（约 11 MB）并复用；
  这份 30″ 只在 3″ 文件缺失或转换失败时兜底。
- 用途：事件地图的极简灰度晕渲底图（`core/event_map.py::_draw_terrain`，
  先 grdsample 到 0.002° 再高斯平滑，避免 30″ 网格在局部图里露出方块）。
- 替换：设置 `SWSSTUDIO_TERRAIN` 指向任意可被 `gmt grdinfo/grdimage` 读取的网格；
  区域超出网格时自动退回无地形底图。
