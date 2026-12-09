# Third-party data and attribution

## Active faults (`swsstudio/data/faults_yn.gmt`)

- Clipped from the China active-fault database (CN-faults; Deng Qidong et al., 2002,
  *Active tectonics of China*) via the author's workflow repository
  (`dsh_workflow/results/azimuth_geometry/map_main/faults_clipped.gmt`).
- Covers 97.55–99.50°E, 23.91–26.00°N; 6 major faults are labelled
  (DYJF, TCF, NJF, LRF, WDF, LCF).
- Internal research use. Cite the CN-faults source in any publication that
  reproduces this map.

## Terrain

- Preferred grid: 3 arc-second DEM at
  `dsh_workflow/plot/data/gmt/dem/tengchong_pre2022.tif` (97–101°E, 23–27°N),
  **not** redistributed here; the app converts and caches it locally on first use.
- Fallback grid `swsstudio/data/terrain_yn.nc`: 30 arc-second relief derived from
  the GMT `@earth_relief_30s` cache (SRTM15+/ETOPO source), cropped to
  97.4–99.4°E, 23.9–26.1°N.

## Software

- MFAST 2.2 (c) the MFAST authors; invoked as an external binary, not bundled.
- PySide6 / pyqtgraph / ObsPy / NumPy / SciPy under their respective licenses.
- GMT 6.7 under the GMT license; invoked as an external executable.
