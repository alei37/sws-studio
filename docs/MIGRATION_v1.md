# 桌面版 → Web 版迁移说明（v0.35.2 → v1.0）

> 状态：历史记录（`updated: 2026-12-11`，`scope: 迁移`）

## 一句话

前端整体重写为浏览器应用，**算法层 `swsstudio/core/` 的口径一行没改**；只有两处非算法改动：

* `core/review_store.py`（+30 行）：SQLite 连接加 `check_same_thread` 参数 + 实例锁 `RLock`
  （Web 版扫描线程与请求线程会并发写同一连接，不加锁实测能搅乱事务）、
  `add_measurements(skip_history=, skip_existing=)` 写入开关；
* `core/mfast_panels.py`（+139 行，新文件）：从 `ui/` 迁入的 MFAST 原生诊断文件读取器
  （六联图用），已去掉 matplotlib 依赖。

⇒ 审查时仍需盯这两个文件的口径影响，**别因为这句话跳过**。判定库与数据目录完全兼容。
桌面端（PySide6）已下线，回退点 `git tag v0.35.2-pre-web`。

## 对照表

| 桌面版（v0.35.2） | Web 版（v1.0） |
|---|---|
| `python -m swsstudio.app` 打开 Qt 窗口 | `swsstudio web` 打开浏览器 `http://127.0.0.1:8765` |
| 三栏 QSplitter | CSS Grid 三栏（自适应折叠） |
| QTableWidget 记录表 | 左栏虚拟列表（400 行分页拉取） |
| pyqtgraph 波形 + 拖窗 | uPlot + Canvas 覆盖层拖窗（松手才测量） |
| pyqtgraph 快慢波/质点运动 | Canvas 自绘（同一份 `plotdata`） |
| StabilityPanel（固定坐标） | `StabilityPlot.vue`（同样固定 0–30 s / ±90° / 0–1 s） |
| MFAST 六联（v0.37 曾试 EP/自绘） | `MfastPanels.vue` 自绘（fs/error/wind/clusters/raw/rt） |
| 事件图 LiveEventMapDialog | 「事件图」模式（Canvas，离线无瓦片，滚轮缩放/拖动/点击选中） |
| 判定按钮 1–4 | 同左，键位不变 |
| 导出 CSV | 顶栏「导出视图 / 导出核验」+ `/api/export/*` |
| 词表/QSS 主题 | CSS 变量，浅色/深色两套，`☾/☀` 切换 |

## 不变的东西（对外承诺）

1. **数据目录只读**：`/mnt/wdblue3t` 下没有任何写操作。
2. **判定库**：`~/.config/swsstudio/review.sqlite`，schema 与词表（`pending/pass/fail/flag/cycle`）不变。
3. **筛选/去重口径**：血缘优先级、SNR<2 隐藏、无评级隐藏、统计分母——全部照搬。
4. **绘图口径**：MFAST 慢轴符号（φ−90° 约定）、绝对时间轴、稳定性固定坐标。
5. **内核插件**：`docs/PLUGIN.md` 的 `Engine.measure(MeasureRequest)` 契约不变；
   取消/进度用 `threading.Event` + 回调实现。

## 已删除

- `swsstudio/ui/`（PySide6，全部）、`apps/sws_split_gui/`（更旧的 PyQt5 版）
- 依赖 `PySide6`、`pyqtgraph`、`pytest-qt`
- GUI 专属测试 15 个文件；其覆盖面改由 `tests/test_web_api.py`（接口契约）、
  `tests/test_parity.py`（口径对拍）、`tests/test_web_plots.py`（出图）承担。

## 新增

- `swsstudio/web/`（FastAPI，8 个路由模块 + 服务层）
- `frontend/`（Vue3 + TS + Vite；构建产物 `swsstudio/web/static/`）
- `swsstudio/core/event_map_live.py`（从 ui 迁到 core：纯数据函数）
- `swsstudio/core/mfast_panels.py`（六联图数值读取，v0.37 误删后恢复）
- `scripts/build_web.sh`、`Makefile`、`deploy/sws-studio-web.service`

## 迁移清单（换机器时）

```bash
git clone …/sws-studio.git && cd sws_gui
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
bash scripts/build_web.sh          # 或直接用仓库里已提交的 static/
cp ~/.config/swsstudio/review.sqlite  # 判定库（可选，直接拷过来即可）
make web
```

## 回退到桌面版

```bash
git checkout v0.35.2-pre-web
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # 重新装 PySide6
python -m swsstudio.app
```
