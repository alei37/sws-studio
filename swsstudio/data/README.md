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
