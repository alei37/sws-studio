# SWS Studio 架构

> 面向近源 S 波分裂的**人眼筛查工作台**：读 cut 好的三分量 SAC → 人工调窗 → 多内核测量 →
> 看波形/质点运动/目标函数 → 人工判定合格与否 → 落库、导出。
>
> 设计目标：**开放架构**（内核/数据源/视图都可加）、**可复现**（每条测量带窗、频带、内核版本）、
> **不碰原始数据**（数据目录只读，MFAST 在临时目录做真拷贝）。

⚠ **本文分两段**：§1–§8 是**现行（v1.0+ Web 版）**的设计说明；
从「## 历史记录」往后的按版本追记（v0.4–v0.18、v1.x）是**当时**的桌面版记录，保留只为追溯。

![架构](images/architecture.png)

---

## 1. 分层

v1.0 起是**浏览器 + 本机服务**的结构，原来的 PySide6 桌面端已下线（`swsstudio/app.py`
只剩一个转发到 CLI 的兼容壳）。四层，**依赖只能从上往下**：

```
┌ ④ 表现层  frontend/  (Vue3 + TS + Pinia + Vite，3372 行)
│    lib/store.ts          唯一状态机：筛选 / 当前记录 / 窗口归属 / 查询序号 / 任务
│    views/AppShell.vue    三栏外壳 + 键盘 + 4 模式（审阅/检查/标注/事件图）+ 5 图页
│    components/*.vue      6 个画布：WaveformPlot(uPlot) FsPlot MotionPlot
│                          StabilityPlot MfastPanels MapView（后五个全手绘 Canvas）
│    lib/api.ts            全部 HTTP 接口 + 类型 + WebSocket 重连
├─────────────── HTTP JSON  /  ws://…/ws/jobs（任务进度）───────────────
├ ③ 服务层  swsstudio/web/  (FastAPI，3443 行，39 个端点)
│    services.py       ★ 进程内单例：扫描 / 波形 LRU / 任务队列 / 判定单写者
│    check_service.py    检查 MFAST 流水线（qc → 判据表 → 稳定性图）
│    measure_service.py  引擎注册表 + 手动测量 + 结果落库
│    plotdata.py       ★ 唯一绘图口径（交互图与导出图共用同一份数据）
│    plotting.py         matplotlib → SVG（出版用导出）
│    filters.py          筛选 / 去重（与桌面版口径一致）
│    routes/             11 个路由模块（含 config_routes：导入数据/预检/目录浏览）
├ ② 算法层  swsstudio/core/  (6729 行，**不依赖任何 Web 框架**，可独立 pytest)
│    catalog / sacio / models      扫描、SAC 读写、三分量一致性校验
│    history / production          历史 MFAST 回放、生产表 → .res 映射（含频带）
│    stability / qc / health       逐窗稳定性、λ² 面、体检分级
│    preprocess / engines/         预处理、测量内核（EV 法 / MFAST 重算）
│    review_store / annotation     判定库、人工标注
│    queue / event_map* / mfast_panels
├ ① 数据层（**只读**）
│    cut 后 SAC 三分量 · MFAST 输出（.res/.summ/.clustxy/.sf/.ss/.ssc）· 生产表 TSV
└
```

**铁律**：`core/` 不 import `fastapi`/`pydantic`，`web/` 不写绘图细节（都进 `plotdata.py`），
前端不自己算科学量（φ/δt/稳定性一律后端给）。这样算法层能被脚本、批处理、测试直接复用。

## 2. 数据流

**启动（扫描）**

```
config.json(data_roots / mfast_root / mfast_table_tsv)
   ↑ 初次可由界面「导入」面板写入（见下）
   └─ WorkspaceService.scan()          ← 起服务后异步跑，前端 /api/scan 也能触发
        ├─ catalog.scan_workspace()    遍历 SAC 三分量 → list[Record]
        │    └─ 磁盘缓存 catalog_*.json（指纹 = 目录 mtime+size，命中就不用重扫）
        ├─ 挂历史 MFAST（.summ / tsv）  每个 Record 的 mfast 行
        ├─ review_store.upsert_records() 写 records 表（判定同时读回）
        ├─ health 快照恢复（体检结果落盘 ⇒ 重启 1 秒可用）否则后台重跑
        └─ jobs 通知前端（WebSocket）
```

**审阅一条记录**

```
前端 select(id)
  GET /api/records/{id}/bundle?pre=&span=&tab=      ← 合并请求（原来 5 个）
      ├─ 记录详情 + 历史测量
      ├─ 波形（预处理只影响画图，测量用原始数据）
      └─ 当前 tab 的绘图数据（按需，不再无脑拉 fs/motion）
  切图页 GET /api/records/{id}/plotdata/{fs|motion|surface}
  手动测量 POST /api/measure  → measure_service.run_engine() → Engine.measure()
  检查     POST /api/check    → 后台 job → run_check()（.clustxy → 稳定性 → 判据表）
  判定     POST /api/review   → review_store（单写者，同步落库）
  导出     GET /api/export/*  → CSV / SVG / 队列 TSV
```

**导入数据（界面「导入」按钮）**

```
GET  /api/config/data            读当前三项路径
POST /api/config/data/preflight  后台 job：数三分量组 / 缺分量 / .res / 表行列（10–30 s）
POST /api/config/data            预检通过后写 config.json（**只写配置**），可选触发重扫
GET  /api/fs/dirs?path=          服务端目录浏览（只列目录，不能读文件）
POST /api/measure/batch          全库批量测量（后台 job）：没有 MFAST 时用内置 EV 内核兜底
```

**只有 SAC 也能出结果**：`measure_service.batch_measure()` 逐条跑 fast EV
（固定窗 S−0.5…S+0.9 s、1–8 Hz），结果以 `mode="auto"` 落库。
实测 **12 ms/条**（8341 条约 100 s）；`skipMeasured=True` 在一条 SQL 里取出
「已有该内核 ok 结果」的记录集 ⇒ 中断后再点一次就是断点续跑。
⚠ 自动测出来的行 `mode=auto`，与人工点空格测的 `mode=manual` 区分开 —— 出处要能追溯。

预检复用 `core/catalog` 的分组口径（同目录 `e/n/z` 三件齐全才算一条），
所以「预检说 8341 条」与「扫描结果 8341 条」必然一致 —— 由 `tests/test_import_data.py` 守着。

**预览 vs 保存**（2026-12-14 用户定）：拖测量窗 / 改数字框只调
`/measure` 时带 `save:false` —— 结果照样算、图照样刷新，但**不写判定库**；
`空格` 与「测量」按钮才 `save:true`。理由：拖窗是调参过程，库里不该留一串中间窗
（此前全库 `ev_fast/manual` 攒了 1154 行，大量是调参残留）。
前端把标记透传到右栏（`lastMeasureSaved`），预览的会显示「预览 · 未存」。

**口径只有一处**：任何图（交互 Canvas 与 matplotlib 导出）都从 `web/plotdata.py` 取数组，
所以「屏幕上看到的」与「导出到论文里的」不可能不一致 —— 这正是 v1.12 修六联图取错频带（62% 记录）
之后确立的约束，由 `tests/test_plot_parity.py` 守着。

## 3. 关键约定

### 3.1 记录身份（Record.id）

```
<lineage>|<period>|<station>|<basename>
例：real|p1+2|BAS|2023.334.16.24.BAS
```

> 与 `docs/` 中 MFAST 结果读取口径一致：同一记录可能有多条历史测量，
> 按 `(lineage, station, event)` 关联，**不能按文件名前缀模糊匹配**。

### 3.2 测量对象（Measurement）

| 字段 | 含义 |
|---|---|
| engine / variant | 内核 id 与具体方法（如 `mfast` + `gradepick_fb`） |
| status | `ok` / `null` / `no_measure` / `error` / `timeout` |
| phi_deg / dt_s | 快轴方位（**自正北顺时针，折到 [0,180)**）/ 延迟时间（秒） |
| window / band | 测量窗（秒，相对 SAC 头段 t=0）与滤波频带 |
| quality | 自由 dict（snr、λ₂ 比、程序自报误差、MFAST grade 等） |
| artifacts | 可视化数据（time、e/n、fast/slow、e_rec/n_rec、λ² 面） |
| runtime_s / created_at | 性能与可复现性 |

约定：
- **φ 一律 mod 180**（轴向观测量），`phi_folded` 提供 ±90 折法；统计 σ 用
  「折到 ±90 的残差 SD」，禁止半圆 sin/cos 平均（见 `models.axial_std`）。
- 失败**不抛异常**：内核返回 `status="error"` 的 Measurement，UI 照常显示。
- `artifacts` 由内核产出；缺失时 UI 只清空对应视图（不崩溃）。

### 3.3 数据库（`~/.config/swsstudio/review.sqlite`）

```sql
records(record_id PK, station, event, lineage, period, basename,
        s_pick, n_mfast, meta_json, source, updated_at)
measurements(id PK, record_id, engine, variant, mode, status, phi_deg, dt_s,
             window_start, window_end, band_lo, band_hi, grade, note,
             runtime_s, quality_json, created_at)
reviews(record_id PK, decision, comment, reviewer, updated_at)
```

- `decision ∈ {pending, pass, fail, flag}`，中文显示 待判定/合格/不合格/待复核。
- `export_csv()` 输出 记录 + 判定 + 最新测量（给组会/论文附录用）。

### 3.4 核验队列（`core/queue.py`）

外部 TSV 队列（主项目 `results/mfast_review/priority_queue.tsv`）的适配层：

- `load_queue(path)` → `list[QueueItem(record_id, row)]`
  - 键 = `<lineage>|<period>|<station>|<record>`，与 `catalog` 的 `Record.id` **同一格式**
    （`_lineage`/`lineage`、`_period`/`period`、`sta`/`station`、`record`/`basename`/`event` 都认，
    缺列退化为 `na`）；
  - 实测 3125/3125 与扫描结果对上。
- `export_queue(items, out_path, decisions)` → 写一份**新** TSV，只填 `review` 列
  （`ok`/`bad`/`unsure`），原 `review` 非空的行不覆盖 ⇒ **原件永不被改**。
- 判定同时留在 SQLite；队列 TSV 是给人眼流程/下游脚本的交换格式。

## 4. 内核插件（Engine API）

```python
from swsstudio.core.engines.base import Engine, MeasureRequest
from swsstudio.core.models import Measurement

class MyEngine(Engine):
    id = "my_engine"          # 全局唯一
    name = "我的方法"
    version = "0.1"
    kind = "测量内核"
    capabilities = ("manual_window",)

    def measure(self, req: MeasureRequest) -> list[Measurement]:
        req.report(0.1, "准备")
        e, n = req.waveform.e, req.waveform.n
        ...
        return [Measurement(engine=self.id, variant="v1", mode="window",
                            status="ok", phi_deg=..., dt_s=...,
                            window=req.window, band=req.band,
                            artifacts={...} )]
```

- 注册：内置内核在 `core/engines/__init__.py` 里 `registry.register(...)`；
  外部插件通过 `discover_external()` 扫描：
  1. `$SWSSTUDIO_ENGINES_DIR/*.py`
  2. `~/.config/swsstudio/engines/*.py`
  3. 工作区 `engines/*.py`
  模块内提供 `ENGINES = [MyEngine, ...]` 即可；单插件失败只记日志，不影响启动。
- `available()` 返回 `(bool, reason)`：子进程内核要自检可执行文件。
- 取消：UI 侧 `req.cancelled` 回调；内核在耗时前后检查 `req.is_cancelled()`，
  返回 `base.cancelled_measurement(...)`（status=`no_measure`）。

### 4.1 内置内核

| id | 实现 | 说明 |
|---|---|---|
| `mfast` | MFAST 2.2 生产链（`checkspick → mfm -x 9 → mfm -r → logfiles`） | 与生产脚本同口径；`gradepick_fb` 多滤波器，输出多行 + grade。**会真拷贝 SAC 到 cache_dir 再跑**，绝不原地改输入 |
| `ev_fast` | 纯 numpy Silver & Chan (1991) 最小特征值网格 | φ 1°、δt 到 1 采样；返回 λ² 面供可视化；~0.01 s/条 |

> MFAST 的 grader 判定「no good filter found」时退出码可能非 0（脚本里最后一句
> `[ -f bestfilt3 ] && mv` 的返回码），但产物其实已经生成 —— 引擎以
> `glob(base*.fb*.e)` 产物为准，避免把成功误判成失败（详见 `mfast.py` 注释）。

## 5. 线程模型

Web 版没有 QThread，改成**单进程 + 后台线程 + 任务对象**：

- `WorkspaceService` 是进程内单例，扫描/波形 LRU/判定库都在它手里；
- 长任务（扫描、批量体检、检查 MFAST、MFAST 重算）走 `run_job(kind, fn)`：
  起一个 `threading.Thread`，进度写进 `Job`，通过 `/ws/jobs` 推给前端；
- **同名任务不并发**：`active_job(kind)` 命中就返回同一个 job（避免连点两次跑两遍）；
- 判定库是**单写者**：`_store_lock` 串行化，SQLite 用 WAL；
- 取消：`job.cancel.is_set()` 逐单元轮询，抛 `JobCancelled` 正常收尾。

> 桌面版时代的坑（「worker 线程里首次 import scipy 会 Aborted」）在 Web 版不复存在，
> 但 `core/` 顶层仍然预加载 scipy/obspy，冷启动更平稳。

## 6. 性能

| 操作 | 实测（本机，SATA 盘） |
|---|---|
| 头段扫描（3218 条 / 单血缘） | 5–10 s（16 线程并发读；顺序版 >2 min） |
| 全库扫描（8341 条 / 3 血缘） | ~27 s（冷盘；热盘更快） |
| 历史 MFAST tsv 索引（3638 键） | 0.05 s |
| EV 测量 | 0.01–0.5 s / 条 |
| MFAST 测量（生产链） | 3–10 s / 条（含拷贝与 TauP） |

> 扫描是 I/O 延迟受限：真实数据每读一个 632 B SAC 头段也要一次寻道。
> `catalog._scan` 先收集三元组，再用 `ThreadPoolExecutor(16)` 并发读头段。

## 7. 测试

```bash
make test        # 全量 pytest（176 条，含真实数据对拍，约 70 s）
make test-fast   # -m "not slow"
make lint        # vue-tsc + ruff
```

三个文件守住「口径」这件事（改任何一条都会红）：

| 文件 | 守什么 |
|---|---|
| `tests/test_parity.py` | 生产表 φ/δt/评级/SNR ↔ `best_row()` ↔ `/api/records/query`；fs 数组乘回 `scale` ↔ core artifacts（**MFAST 来源按 `.sf/.ss/.ssc` 对拍**）；检查摘要 ↔ `stability.summarize_windows()` |
| `tests/test_plot_parity.py` | 绘图的**定标与轴序**：fs 的 `scale` 只由 `\|fast\|` 决定；motion x=slow/y=fast；stability 相对生产解 fold180；λ² 面 NaN 清零 |
| `tests/test_web_api.py` | 端点契约、筛选/去重/隐藏三者的顺序、判定与撤销、导出 |

> 变异测试（注入 1 行口径错误再跑）是验证「测试真能抓住漂移」的唯一办法：
> 早期版本对 fs 分母、motion 轴序、stability 其余字段**测不出来**，才补的 `test_plot_parity.py`。

## 8. 扩展点

| 想加什么 | 改哪里 |
|---|---|
| 新测量方法 | 写一个 `Engine` 子类，放进 `core/engines/` 或外部插件目录 |
| 新数据源（SEED/其它目录结构） | `catalog.py` 增加 `_iter_triplets` 变体或前置转换 |
| 新可视化视图 | `plotdata.py` 加一个 `*_payload()` + `routes/plot_routes.py` 加分支 + `frontend/src/components/` 加画布 + `store.ts` 的 `Tab` 加一项 |
| 新判定字段/标签 | `models.Review` + `review_store.py` 迁移 + `store.ts` + `AppShell.vue` 右栏 |
| 外部人眼核验队列 | `core/queue.py`（键格式须与 `Record.id` 一致）|
| 批量处理/出报告 | 直接 import `core.*`（无 Qt 依赖），或写 `scripts/` |

---

## 历史记录（按版本追记，**描述的是当时的状态**，不是现行口径）

> v0.4 – v1.12 的逐版记录。桌面版（≤v0.18）已被 v1.0 的 Web 版取代，
> 下面出现的 `main_window.py` / `workers.py` / `QThread` / `pytest-qt` 均已不存在。

### 3.5 血缘去重（v0.4）

* 分组键 `(台站, 期, 事件)`；**跨期不合并**（同址不同部署批次的定向可能不同）。
* 保留优先级 `real > nlloc > velest`（`core/queue.py::LINEAGE_PRIORITY`）。
* `core/queue.py::dedupe_items(items)` → `(kept, keep_ids)`；主窗按组取一条，其余行隐藏。
* `core/queue.py::export_queue(..., group_fill=True)`：判定按组回写到同组其它血缘行。
* 实测：扫描 8341 条记录 → 4214 个事件；队列 3125 行 → 1396 个事件；
  `_queue=QUEUE` 625 行 → **293 个事件**（真正要人眼看的量）。
* 主项目侧对应脚本 `scripts/make_dedup_queue.py`（生成 `priority_queue_dedup*.tsv`）。

### 3.6 测量补测与合并（v0.5）

```
用户操作 ──► run_measure()  ──► MeasureThread(QThread) ──► ok/failed
                │ 忙                                    │
                └─► _auto_pending = True                 └─► _on_measure_finished()
                                                            └─► _maybe_auto_measure()
                                                                 └─► QTimer.singleShot(0, _auto_measure)
```

* `run_measure()` 在线程运行期间**不丢请求**：置 `_auto_pending=True` 并在状态栏说明。
* `_maybe_auto_measure()` 只在「有待补测请求」或「当前记录还没有任何测量条目」时触发一次，
  避免失败记录被无限重测。
* `_merge_rows(record_id, rows)`：按 `(engine, variant, mode, grade)` 合并新旧测量并按 `created_at` 排序；
  `_pick_active(rows)` 选绘图对象（优先有 `fast`/`slow` 分量的最新测量）。

### 3.7 v0.7：设置持久化、导出当前视图、双击设窗

**设置持久化**：`AppConfig` 增加

- `last_dataset`（"demo" / "config"）：`--dataset` 不指定时用它（`MainWindow.__init__(dataset=None)`）；
- `last_queue_path`：下次载入队列的默认目录；
- `config_path` 属性：**配置文件与数据库同目录**。
  理由：自检脚本用临时 DB，若配置永远写默认路径，会把用户的 `~/.config/swsstudio/config.json`
  覆盖成临时路径（v0.7 实测踩到，已修）。`AppConfig.load(path)` 也会把路径记下来。

**导出当前视图**：`MainWindow.export_view_csv()` 遍历表格行、跳过 `isRowHidden` 的行，
用 `self._row_ids` 取记录、`self.reviews` 取判定、`self._pick_active(self._latest_by_record[rid])`
取当前测量 ⇒ 导出的是「这一轮真正要看的那批」，而不是数据库全量。

**双击设窗**：`WaveformPanel` 监听 `self.glw.scene().sigMouseClicked`（PySide6 0.14 的
`GraphicsScene.sigMouseClicked = Signal(object)`，`MouseClickEvent` 提供 `.double()/.modifiers()/.button()/.scenePos()`），
用 `p.vb.mapSceneToView(pos).x()` 把场景坐标换成时间；命中判定用 `p.vb.sceneBoundingRect().contains(pos)`。
信号 `doubleClickSet(float, str)`（时间, "start"/"end"）→ 主窗 `_on_double_click_set` 改窗 + 重测。

**PySide6 6.9.2 坑**：`QComboBox.findData((lo, hi))` 对**模块级常量 tuple** 返回 -1
（字面量 tuple 正常）⇒ 频带下拉改用「遍历 `itemData` 比对」的下标法。

### 3.8 标注模式（v0.9，契约 v2）

- **核心层** `core/annotation.py`（独立于 Qt）：`Annotation` dataclass（20 字段：record_id / lineage /
  period / station / event / basename / sac_path / s_pick / label_type / t_fast / t_slow /
  win_start / win_end / decision / confidence / annotator / note / created_at / updated_at，
  另带 v1 兼容属性 `point_a/point_b/null_flag`）+ `normalize() / derived_window(margin) /
  fill_window(margin) / to_row()`；`AnnotationStore`（同库 `annotations` 表，**追加式**
  `add/clear/get/all/latest_for/latest_by_record/count`，v1 库自动 `RENAME TO annotations_v1` 留档）；
  `write_table(rows, path, fmt)`（csv 用 utf-8-sig / tsv）+ `EXPORT_COLUMNS`（23 列，含派生的 `record_id_short`）
  + `canonical_record_id / infer_lineage_dir / infer_period`（从 SAC 路径重建长血缘 id）。
  口径见 [ANNOTATION_CONTRACT.md](ANNOTATION_CONTRACT.md) §6。
- **UI 层**：`ui/widgets/annotate_panel.py`（纯展示 + 信号 `draftChanged / willChange /
  saveRequested / clearRequested / undoRequested`）；`WaveformPanel` 增 `clickedAt(float)`、
  `set_annotation/clear_annotation/get_annotation`、`_scene_time(ev)`；
  `MainWindow` 增 `mode_combo`、`anno_store`、`_anno_undo`、`_install_key_filter`（app 级
  `eventFilter`，因为 `QShortcut` 区分不出修饰键）、`_on_wave_clicked`、`_nudge_current_point`、
  `_on_f_key`（标注模式切快/慢波点、测量模式=不合格）、`_anno_key(rec)`（从 SAC 路径推出
  `<lineage>_std_m95|<period>|<台站>|<basename>` 长 key，所有查询/写入统一用它）、
  `_fill_annotation_record`、`_save_annotation/_clear_annotation/_undo_annotation`、
  `load_single_sac/open_single_sac`、`export_annotation_rows/export_annotation_table/
  export_annotation_dir`（全部/当前目录两个菜单项）。
- **数据流**：波形点击 → 面板点值 → `current_annotation()`（顺带 `fill_window(margin)`）→
  SQLite 追加一行 → 导出器 `store.export_csv` 直接写 23 列表头（一行=一条记录最新标注，
  `cleared` 跳过）。`record_id` 由 `_anno_key` 按 SAC 路径重建，与导出列一致、可与扫描记录 join。
- **默认窗口径**：`config.AppConfig.default_window_pre/post = 0.5 / 0.9`（共 1.4 s）。
  依据 2026-11-12 窗长正交试验：窗长是**主导误差项**（0.5 s vs 1.5 s 的 |Δφ| 中位 44°，噪声地板 20°），
  最优固定窗 1.25 s；MFAST 自己探索的窗几何是 S−1.1 … S+0.69（中位长 1.64 s）。改这两个值会同时影响
  测量与标注默认窗，改完请跑 `scripts/realcheck.py`。
- **记录级质量**（v2.2）：`quality_label`（good/weak/null/unusable）+ `split_confidence`（1–5）
  两列，与点标注独立；导出列名 `quality_label/split_confidence/comment`（库里是 `note`）。
- **测试**：`tests/test_annotation.py`（26）+ `tests/test_annotate_gui.py`（27）⇒ 全套 209 项。

### 3.9 主题（v0.11）

- `swsstudio/ui/theme.py`：`DARK` / `LIGHT` 两套色板（键名一致：`BG0..BG3` / `FG` / `FG_DIM` /
  `ACCENT` / `OK` / `BAD` / `WARN` / `GRID` / `COLOR_E|N|Z|FAST|SLOW` …），
  `_QSS_TEMPLATE.format_map(colors)` 生成 QSS；`apply_theme(app, mode)` 做三件事：
  ① `set_current(mode)` 就地更新模块级颜色常量（供**新建**控件使用）；
  ② `app.setPalette(palette(mode))`；③ `app.setStyleSheet(QSS)`。
- pyqtgraph 不受 QSS 管辖 ⇒ 两个面板各自 `restyle()`：重设 `GraphicsLayoutWidget` 背景、
  坐标轴 pen/textPen、曲线 pen、区域 brush/pen、提示标签样式。**新增 pyqtgraph 元素时
  必须同时在 `restyle()` 里上色**，否则切主题后该元素保持建时的颜色。
- `MainWindow.set_theme(mode)`：应用 + 写 `cfg.theme` + `_save_config()` + 勾选菜单项 +
  `restyle_theme()`。`AppConfig.theme` 默认 `"light"`，`app.py` 启动时按配置应用。

### 3.10 MFAST 自选窗（v0.11.1）

MFAST **不使用**我们传给 `MeasureRequest.window` 的窗（引擎只把 S 拾取写进 SAC 的 `t5/t0`），
它自己按 `mfast_mfm -x 9 -f` 选滤波带、再在带内搜窗。为了能核对「它到底测了哪一段」：

- `core/engines/mfast.py::_parse_res(workdir, base)` 解析 `*.res`（每次测量一行）：
  `wbeg`(15) / `wend`(16) / `snr`(19) / `tlag`(20) / `fast`(22) / `grade`(30) /
  `filt_lo`(31) / `filt_HI`(32) / `ttime`(39，S 拾取)；
- `_to_measurements()` 把结果写进 `Measurement.artifacts["mfast_windows"]`
  （每个滤波带一条：`wbeg/wend/band_lo/band_hi/phi/dt_s/grade`）；
- `WaveformPanel.set_mfast_windows()` 画成橙色虚线 `LinearRegionItem`（E 分量），
  `MainWindow._show_mfast_windows()` 负责喂数据并在提示条写「带号 + 窗 + φ/δt」；
  切记录时 `clear_mfast_windows()`。
- 历史 tsv（`mfast_ab_measurements.tsv` / `mfast_all_grades.tsv`）没有窗信息 ⇒ 不画。

### 3.11 历史 MFAST 回放（v0.11.4）

- `core/history.py`（不依赖 Qt）：`find_rows(mfast_root, lineage, station, event)` 在
  `<root>/<血缘>/<STA>/<event>*.res` 里解析 40 列记录（`wbeg=15 wend=16 snr=19 tlag=20
  fast=22 Dfast=23 grade=30 band_lo=31 band_hi=32 ttime=39`），本血缘找不到时回退扫
  real/nlloc/velest；`build_measurements(wf, rows)` 用 `_align` 现算 artifacts 并写
  `mfast_windows`，产出 `Measurement(engine="mfast", variant="历史 .res", mode="history")`。
- UI：`MainWindow._show_history_mfast(rec, wf)` 在 `select_record()` 里调用，
  写入 `_latest_by_record` 头部并置 `_history_record_id`；`_auto_measure()` 见到它就不跑 EV。
- 性能：解析 + 生成 artifacts ≈ 2–4 ms/条（`.res` 已在页缓存时）。

### 3.12 审批闭环：GUI ⇄ 主项目（v0.11.6）

- GUI 侧：`core/queue.py::export_queue()` 导出**新** TSV（`review` 列填 `ok`/`bad`/`unsure`，
  原件非空不覆盖，同事件多血缘按组一起写）；`MainWindow.export_queue_tsv()` 结束后调用
  `_show_apply_hint()` 弹回填命令（类常量 `PROJECT_ROOT` 指向主项目根）。
- 主项目侧：`scripts/mfast_review_apply.py`（新建）读 GUI 导出的 TSV → 按 (台站, 事件) 归并
  （`BAD > UNSURE > OK`）→ 回填 `results/mfast_review/{master_index,review_index}.tsv` 的
  `review` 列（**只填空位**，写前 `.bak` 备份）→ 可选 `--recompute` 调
  `scripts/mfast_review_recompute.py` 重算统计。脚本自带 `--selftest`（合成数据自检，
  不碰真实文件）。
- 口径修正：`mfast_review_recompute.py` 原来把「任何非空且非 BAD 的值」当 OK ⇒ GUI 的
  `unsure` 会被误计成「已认可」。现改为四桶 `ok/bad/unsure/unrev`，组内优先级
  `BAD > OK > UNSURE > 未看`，并新增 `looked_fraction`。

### 3.13 生产口径统一（v0.11.7）：φ 有符号 + snrmax=2 shim

三处改动，目标是「GUI 里的 MFAST 数字 = 生产表里的数字」：

1. **φ 不折 180**：`MFASTEngine._parse_res()` / `_to_measurements()` 保留 MFAST 原生有符号值
   （生产表 `mfast_ab_measurements.tsv` 就是这个口径，如 `−7.0`）。`_align()` 对 `φ` 与 `φ+180`
   等价（实测快慢波分解的 rectilinearity 都是 0.9859），所以显示改有符号**不影响**分解与画图。
2. **tlag 负值归一**：`(φ, δt<0)` 与 `(φ+90, |δt|)` 是同一个解，引擎里统一成后者
   （实测生产重选的 4837 行 tlag 全 ≥0，这条只是兜底）。
3. **`_run_chain()` 用引擎自己的 config 构造环境**（`AppConfig.mfast_env()`），而不是重新
   `AppConfig.load()` 读用户 config.json ⇒ UI 传入的 `mfast_config_shim`（snrmax=2 的宏目录）
   一定生效；只有完全没有 `mfast_bin` 时才回落到全局配置。

顺带修掉一个会「吃掉好结果」的 UI bug：`_merge_rows()` 原来按
`(engine, variant, mode, grade)` 逐行合并，而 MFAST 一条记录会出**两条同评级**的行（如两条 ACl），
后一条会把前一条覆盖（实测丢了 φ=−7.0°、只剩 −8.0°）⇒ 改为**按批次替换**：
新批次含成功行时清掉旧批次 `(engine, variant, mode)` 的全部行，新批次全失败则保留旧行。

验收：`scripts/realcheck.py` 在锚点记录上要求「本次重跑」复现生产表
（**ACl、φ=−7.0°、δt=0.045 s、1–5 Hz、8.00–8.93 s**；注意它现在会跳过 `mode="history"` 的历史回放行，
否则等于拿历史跟历史比）。

### 3.14 code review 后的加固（v0.12.0）

**判定的持久性（`core/review_store.py`）**——原先判定只绑 `record_id`
（`<lineage>|<period>|<station>|<stem>`），而 `record_id` 里的血缘/期次段**会随扫描范围变**
（扫子目录时是 `na|na|…`）⇒ 换个数据根，旧的合格/不合格判定就「消失」了。
现在：

- `records.stable_key` / `reviews.stable_key` = `stable_key(station, basename)`（台站 + 记录基名，**与扫描范围无关**）；
- 每次 `upsert_records()` 会把同一 `stable_key` 的旧判定**迁到**新 `record_id`（不覆盖已有判定）；
- 本次没出现的记录/判定标 `stale=1`（**不删**，只是「这次没扫到」）；
- 每次改判定先写 `reviews_history`（追加式）⇒ 可以回滚/追溯，`review_history(record_id)` 可查。

**引擎护栏（`core/engines/ev_fast.py`、`core/preprocess.py`）**

- EV 的 `maxlag` 被「最小重叠样点」约束（≥ 窗长 25 % 且 ≥ 20 点）⇒ δt 不会被顶到 `tlag_max`
  形成**伪分裂**；不够时直接 `ValueError`（宁可报错也不给假数），并在 `quality` 里给
  `underdetermined=1.0` / `tlag_max_effective_s`。
- `preprocess_components()` 的带通失败**抛 ValueError**（原来 `except: pass` 会在**未滤波**数据上出结果）；
  `butter_bandpass()` 在数据长度 ≤ `sosfiltfilt` 的 `padlen` 时抛错（原来静默返回未滤波数据）。
- `window_indices_clipped()` 显式告诉调用方「窗被夹过」（历史 `.res` 的 wbeg/wend 可能超出本地记录）。

**排序口径统一（`core/models.py::mfast_row_rank`）**

生产重选规则是 **AB 同级** → SNR 最大 → |Dfast| 最小（`scripts/mfast_snr_reselect.py` 的 `pick()`）。
原先引擎按评级字母序（A<B<C<D）、UI 的 `_pick_active` 又有另一套 ⇒ 同一记录既有多条 A/B 时，
面板显示的可能**不是生产表那条**。现在引擎、目录索引、UI 三处共用同一个 `mfast_row_rank`
⇒ 全库 4837 条与生产表逐位一致。

**MFAST 的窗语义（v0.12.0）**

`Measurement.window` 现在写 **MFAST 自己的自选窗**（`.summ`/`.res` 的 `wbeg/wend`），
artifacts 只挂**本行**那条窗（另存 `all_mfast_windows` 供对照）——原来写的是我们请求的窗，
UI 还会从全部滤波带里挑一条显示 ⇒ 提示条上的 φ/δt 可能是**另一个滤波带**的。

## 3.15 v0.13：主窗口拆分 + 表格模型 + SAC 自洽检查（2026-11-14）

### 3.15.1 主窗口 = 6 个 mixin

```
MainWindow(RecordsMixin, MeasureMixin, AnnotateMixin, QueueMixin, SettingsMixin, KeysMixin, QMainWindow)
```

| mixin | 行数 | 负责 |
|---|---|---|
| `mixins/records.py` | 642 | 扫描/加载/过滤/去重/选中/波形重绘/导出当前视图 |
| `mixins/annotate.py` | 401 | 标注模式：点标注/撤销/保存/导出/单条 SAC |
| `mixins/measure.py` | 329 | 频带/内核/自动测量/测量线程/人工判定 |
| `mixins/keys.py` | 192 | app 级事件过滤器 + 按键分发 |
| `mixins/queue.py` | 164 | 核验队列载入/应用/导出 |
| `mixins/settings.py` | 60 | 配置读写/主题切换 |
| `main_window.py` | 647 | `__init__` + 三个 `_build_*` + 菜单 + `closeEvent` |

共享常量（`LOG`、`MODE_MEASURE/ANNOTATE`、`SHIFT_MOD/CTRL_MOD`）放 `mixins/__init__.py` ——
mixin **不反向 import main_window**（否则循环依赖）。

### 3.15.2 表格：QTableView + QAbstractTableModel

`swsstudio/ui/record_table.py`（382 行）：

- `TableRow`：一行数据（`record_id` / `cells[10]` / `decision` / `nograde_code` /
  `nograde_tooltip` / `has_annotation` / `tooltip`）。
- `RecordTableModel`：模型**只装当前可见行** ⇒ 过滤 = `set_rows()` 重建（不再 `setRowHidden`）；
  `row_of` / `update_by_id` O(1) 定位；颜色实时读 theme（切主题不用重建模型）。
- `RecordTableView`：`QTableView` + 旧 API 兼容层（`rowCount` / `cellText` / `currentRow` /
  `isRowHidden`(恒 False) / `rowSelected(int)` 信号）。

行对象在 `_populate_table` 里**只建一次并缓存**（`_rows_by_id`），过滤时复用；
判定/标注列的变化用 `update_by_id` 就地改 ⇒ 缓存不会过期。

⚠ 列宽用**固定值**（`_COLUMN_WIDTHS`）：`ResizeToContents` 在 8000 行时每次模型 reset 都要
逐格量宽（实测过滤一次几百毫秒）。

### 3.15.3 SAC 自洽检查（632 + 4×npts）

- `core/sacio.py::read_header_fast()` 从**已打开的句柄** `os.fstat(fh.fileno()).st_size` 取真实
  字节数（**零额外 I/O**）写进 `hdr["file_size"]`。
- `core/catalog.py::_scan()` 用它核 `.e` 分量；不符 ⇒ `LOG.warning` + `meta["size_ok"]=False` +
  `stats["size_mismatch"]`。
- `core/sacio.py::load_record()` **先核尺寸再读数据**：`.e/.n/.z` 任一被截断 ⇒
  `ValueError("SAC 文件被截断 …")`（`.n/.z` 不在扫描期核 ⇒ 加载时才报，省掉 2 万次 stat）。

### 3.16 v0.14：检查 MFAST 模式 + EV 手动模式

**新模块** `core/stability.py`（**纯计算、无 Qt**）：

| 函数 | 作用 |
|---|---|
| `read_clustxy(path)` | 读 MFAST 的 `.clustxy`（逐窗 φ/δt 真值表，7 列） |
| `find_clustxy(root, lineage, station, event, band)` | 按频带（±10 % 容差）在 `<root>/<血缘>/<STA>/` 里找 `.clustxy`，多个候选取 mtime 最新 |
| `circ_median_deg / circ_spread_deg / circ_max_pairwise_deg` | 模 180 的圆统计（**不能用算术平均**） |
| `summarize_windows(rows, prod_phi, prod_dt)` | 稳定性汇总（n / n_null / φ 与 δt 的中位·离散·两两最大差 / 生产解偏离） |
| `ev_solution(wf, window, band, tlag_max)` | 在指定窗+频带上跑 Silver & Chan 解，返回 λ² 面与最优解 |
| `surface_sharpness(surface)` | 面锐度：竞争极小个数、次极小/极小、平坦区占比、φ 向曲率 |
| `sweep_windows(wf, base_window, band, tlag_max)` | EV 扰动扫窗（`.clustxy` 缺失时的兜底） |

**新 mixin** `ui/mixins/check.py`（`CheckMixin`）：

- `_check_mode()` / `_ev_manual_mode()`：模式判定；
- `_on_mode_switched(mode)`：模式切换钩子（由 `annotate.py` 的 `_on_mode_changed` 末尾调用）——
  EV 手动 ⇒ 强制 `ev_fast` + 摘掉历史 MFAST 测量；检查 ⇒ 显示稳定性页签并触发计算；
- `_schedule_check()` / `_run_check()` / `_on_check_ok()` / `_on_check_failed()`：
  去抖 120 ms → `workers.CheckThread`（`work(report)` 可调用对象**在主线程构造**，
  避免 worker 里首次 import 撞 importlib 锁）→ 回填「稳定性」页签与「目标函数」页。

**数据流（检查模式）**

```
盘上生产结果 ── history.find_rows(resel_root 优先) ── 生产解(φ/δt/窗/频带)
                    │
盘上 .clustxy  ── stability.find_clustxy ── 75 窗真值表 ── summarize_windows ── 稳定性页签
                    │                                            │
                    └── stability.ev_solution(生产窗+生产频带) ──┴── 目标函数面 + 锐度 ── 目标函数页签
```

配置项：`mfast_clustxy_root`（默认 `/mnt/wdblue3t/mfast_in_snrmax2`）。

⚠ **口径**：生产解用**有符号 φ**（与生产表 `mfast_ab_measurements.tsv` 逐位一致，如 −7.0），
但 λ² 面的 φ 网格是 `[0,180)` ⇒ 画生产解标记时折到 `phi % 180`。

### 3.17 v0.15：生产表锚定 + 批量体检

**口径**：v0.16 只保留 snr3（`mfast_in/mfast_ab_measurements.tsv`，3638 行）；snr2 的
菜单/预设/代码路径已删除。`AppConfig.migrate_legacy()` 把旧配置里仍指向 snr2 的字段
重置为 snr3，写 `config.json.bak_snr2_YYYYMMDD`（数据文件不动）。

**新模块 `core/production.py`**（纯计算、只读）：

| 成员 | 作用 |
|---|---|
| `ProductionEntry` | 生产表一行 → `record / band / wbeg / wend / clustxy_path / res_path / source` |
| `ProductionMap.resolve(rec, table_row, with_window=False)` | 单条解析：master_index 快路径（校验键/φ/δt/`.clustxy` 存在，坏条目回退）→ `.res` 反查（φ/δt/Dφ/Dδt 四元组） |
| `ProductionMap.prepare_all` | 批量解析 + 进度/取消 + 缓存（`production_map_v1_*.json`） |

`.res` 文件名带月份（`<record>.11月.res`），**record 只能从行首列取**；`.clustxy` 文件名无月份。

**新模块 `core/qc.py`**（纯计算）：

- `summarize_windows` 新增 `frac_phi_off15/off30/ortho`、`frac_ddt_unc`、`grid_has_prod`、
  `prod_wbeg/prod_wend/prod_band`；
- `classify()` → `ok/warn/bad/no_data/no_prod` + 中文 reasons + 连续 score；
- `analyze_target(rec, table_row, entry, cross, grid_rows=None)` → `QcResult`；
- `cross_max(group)`：同 (station, period, event) 生产行两两最大 Δφ/Δδt；
- `QcCache`：`~/.cache/swsstudio/qc_v1_<namespace>_<tablehash>.json`，条目带
  `.clustxy` mtime/size，表/阈值/文件变化自动失效；GUI 与 CLI 命名空间隔离。

**UI**：

- `ui/workers.py::QcThread`：批量体检线程（progress/finished/failed + 中断）；
- `ui/qc_dialog.py::QcDialog`：范围（全部/当前可见/队列）、进度/取消、默认按
  等级+score 排序、只看可疑/搜索、双击 `recordActivated` 跳记录、可选 CSV；
- `ui/mixins/qc.py::QcMixin`：`qc_targets(scope)` / `goto_record(id)`（去重/过滤下找代表）；
- 检查页 `_run_check` 改为 `best_row → ProductionMap → .clustxy → analyze_target`；
  `_apply_check_state` 明确 `no_prod/no_entry/no_data`，不再 EV 扫窗兜底；
- 稳定性页改为 **φ − 生产 φ** 相对轴（±90°），生产窗星标 + 结论条；两幅图最小高度 280 px；
- `build_measurements(..., prod_row=...)` 把生产行标 `is_production` 并排最前。

**数据流**

```
mfast_ab_measurements.tsv
   │ best_row(rec)
   ├─→ ProductionMap ── master_index / .res ──→ record, band, wbeg/wend
   │                                               │
   │                                               └─ <record>.clustxy ─→ summarize_windows
   │                                                                          │
   └─ (station, period, event) 分组 → cross_max ──────────────────────────────┤
                                                                              ▼
                                                                         classify()
                                                                              │
                                                    QcDialog 表 / 检查页结论条
```

**服务层**：新增 `core/health.py::HealthService`，检查页与批量线程共用
`resolve/analyze/batch`；缓存只写 `~/.cache/swsstudio/`，数据文件只读。

**v0.16 减操作**：扫描后自动后台体检；主表第 11 列「体检」+ `只看可疑/下一可疑`；
检查页自动停在稳定性页；EV 面只在切到目标函数页时算。**v0.17** 起默认测量模式
（分析为主）并记住上次模式；检查模式才自动跳可疑。

### 3.18 v0.17：交互式分析工作流

- **测量行切换**：`ResultPanel.measurementActivated` + `table.cellClicked`；主窗
  `_on_measurement_activated` 只 `set_active`，不重跑、不改历史。`_on_measure_ok` 把刚测完的
  批次作为 `active` 传入 `_show_measurements`，所以 EV 结果不会被历史生产行顶掉。
- **窗预设**：`use_mfast_window()` 用 `HealthService.resolve(..., with_window=True)` 取生产窗；
  `use_s_window()` 用 `current_s_pick ± cfg.default_window_pre/post`；两者都 `focus_window()`。
- **判定导航**：主表 `decision_combo`（全部/未判定/合格/不合格/待复核）+ `next_unjudged()`/`N`；
  只是 UI 过滤，不改 `review` 数据。
- **模式记忆**：`AppConfig.last_mode`，`_on_mode_changed` 写入；`_apply_start_mode()` 恢复。
- **帮助**：`ui/help_dialog.py`（`?` / F1），内容是快捷键 + 五步工作流 + 扩展约定。
- **隐藏页签修复**：`set_stability_visible(False)` 时若当前页就是稳定性，自动切回第 0 页；
  Qt 隐藏当前 tab 不会自动换页，否则测量模式会显示一个没有页签的稳定性画布。

### 3.19 v0.18：当前事件地图

- `core/event_map.py`：从 `Record.meta` 的 `EVLA/EVLO/EVDP/STLA/STLO/mag` 取坐标；`event_time()`
  解析文件名时基；`render_event_map()` 调 GMT 6.7 生成 regional/local 两张 PNG，缓存
  `cache_dir/maps/<station>_<hash>_*.png`；无坐标/GMT 缺失抛 `MapError`，不改数据。
- `ui/mixins/map.py`：`_station_coords()` 从当前 records 收台站坐标；`show_event_map()` 生成并弹窗。
- `ui/event_map.py`：双图 + 信息 + 「保存两张图…」；强引用避免局部 QDialog 被回收。
- 入口：右栏「地图」按钮、菜单「视图 → 当前事件地图 (G)」、快捷键 `G`。
- 注意：事件时刻是**文件名时基**（2023+ p5 伪 UTC），不是真 UTC；图上标注「文件时基」。

### 3.20 v0.19：开检前审查修复

- `core/production.py`：`_entry_from_master` 现在用 `.res` 行做 φ/δt/Dφ/Dδt/λmax 五列校验，
  不通过就回退 `_entry_from_res`；`.res` 查找改为**只扫本站目录** `glob(event.*.res)`
  （旧的全球索引冷调用 3.66 s）。`_make_cache_path` fingerprint 加入 master_index /
  mfast_root / clustxy_root；`MAP_VERSION=2`。
- `core/history.py`：`_is_prod_row` 加 Dφ/Dδt/λmax；`summarize(rows, prod_row=...)` 优先生产行。
- `core/qc.py`：`prod_dt_dev` 用绝对值；新增 `null_frac`/`min_valid_warn`/`frac_ddt_unc`
  （阈值按 3638 条 p98/p99 标定）与 `band_ok`；无生产窗/频带直接判 bad；`QC_VERSION=4`。
- `core/health.py`：批量 `with_window=True`；缓存 key 带跨血缘、命中即返回（不再只改 cross 字段）。
- `core/sacio.py`：`_check_component_consistency()` 校验三分量绝对起点、`b`、EVLA/EVLO/EVDP、
  STLA/STLO；不一致抛错（cut 同名覆盖）。
- `ui/mixins/check.py`：线程 wait 800 ms + 孤儿表；`finished→deleteLater`；sender 守卫；
  退出检查模式清 λ² 面；EV 模式只在显示层过滤历史行。
- `ui/mixins/measure.py`：判定筛选后显式选中“原下一条”；备注草稿按 record_id 保存。
- `ui/main_window.py`：体检完成不自动切筛选/抢记录；分范围体检结果合并；`_active_scan` 记忆；
  `_orphan_threads` 参与关窗清理。

### 3.21 v0.20：事件地图 v2（断层 + 快波方向）

- `swsstudio/data/faults_yn.gmt` + `fault_labels_yn.txt`：CN-faults 裁剪到 97.55–99.50/23.91–26.00，
  来自主项目 `results/azimuth_geometry/map_main/`；`faults_path()` 支持 `SWSSTUDIO_FAULTS` 覆盖。
- `core/event_map.py::render_event_map(..., phi_deg, dt_s)`：在**事件位置**画轴向快波线
  （`_fast_bar()` 按 km→经纬度换算端点；项目内已确认 GMT 6.7 的 `-Sv` 会退化成短线，不用它），
  区域图半长 15 km、局部图 1.6 km；断层画两层（区域图带名、局部图不带名）。
- 图内信息用 `gmt legend`（单框，ASCII；GMT 默认 ISO-8859-1，不能写中文/φ）。
- 指北针 `_north_arrow()` 用线段 + 三角面绘制（不用 `-Sv`）。
- 缓存键 = 坐标 + 台站集合 + φ/δt；换测量后重新出图。
- `ui/mixins/map.py`：从 `best_mfast(rec)` 取 **生产表行**的 φ/δt 传入；状态栏同时显示 φ。

### 3.22 v0.21：事件地图视觉重构

- `core/event_map.py` 新增 `terrain_path()` / `STYLE_VERSION` / `DEFAULT_TERRAIN`
  （`swsstudio/data/terrain_yn.nc`，30″ 网格，97.4–99.4/23.9–26.1）；`SWSSTUDIO_TERRAIN`
  可换格子，`off/none/0` 关闭地形。
- `_grid_box()`（`gmt grdinfo -C`，列序 `<file> xmin xmax ymin ymax ...`）→ `_fit_region()`
  把地图范围收进格子覆盖；完全不相交时无地形底图。
- `_draw_terrain()`：`grdsample -I0.002` → `grdfilter -Fg1.5 -D2` → `grdgradient -A315 -Ne0.55`
  → `grdimage -Clight.cpt -I... -t62`（局部图 70）。
- `_base()` 拆成「地形/底色 → 海岸线层 → 图框/网格/标题」，图框画在底图之后、符号之前。
- `_coast_lines()`：海岸 0.22p 灰、国界 0.30p 灰虚线、河流 0.14p 淡蓝@55。
- `_zoom_box()`：Regional 上白描边 2.2p + 深红 0.9p 虚线框。
- `_scale()` 改为自绘（半透明白底 + 黑白双段 + 0/km），区域图放左上（`where="TL"`）、局部图底部居中。
- `_halo_text()`：先画大 1.6p 的白字再画正文（事件/台站/断层名）；`_draw_faults` 标签也用 halo。
- `_info_box()` 只在局部图用：`-F+gwhite@35+p0.4p,#b8b8b8+c0.05c`，两行 `phi`/`dt`。
- 缓存键加 `s{STYLE_VERSION}`，改样式不用手删缓存。

### 3.23 v0.21.1：地形换用主项目 3″ DEM

- `PROJECT_TERRAIN = /home/ljl/dsh/dsh_workflow/plot/data/gmt/dem/tengchong_pre2022.tif`
  （97–101E / 23–27N，3″/90 m，45 MB；主项目 2026-12-06 为预 2022 图下载）。
- `terrain_path()` 顺序：`SWSSTUDIO_TERRAIN` → 3″ TIFF → 仓内 30″ `terrain_yn.nc`；`off` 关闭。
- `_terrain_grid()`：GMT 的 `grdcut` 对 TIFF 只能写图片（会掉成 0–255），所以先 `grdconvert`
  成临时 NC，再 `grdcut` 到 `STUDY_BOX`（97.3–99.7/23.7–26.2），缓存
  `~/.cache/swsstudio/terrain/terrain_3s_yn.nc`（11 MB，按源 mtime 失效）；失败退回 30″。
- `_draw_terrain()`：`grdcut` 图幅 → 按源步长自适应：3″ 用 `-Fg0.8`，6″ 用 `-Fg1.0`，
  30″ 才 `grdsample -I0.002` + `-Fg1.5`；再 `grdgradient -A315 -Ne0.55`、
  `grdimage -Clight.cpt -I... -nb -t62`（局部 72）。
- `STYLE_VERSION=3`；`STUDY_BOX` 把区域图限制在研究区，不再跑到 100°E 以东。

### 3.24 v0.22.0：流畅度/顺手度（P0–P2）

- `core/sacio.py`：`_NativeUnsupported`、`_parse_native(raw, path)`、`_read_native_full(path)`
  （一次 `read_bytes`，`632+4×npts` 校验，截断抛错）；`read_sac(prefer_native=True)`；
  `load_record` 逐分量原生优先，非标准才回退「`read_header_fast` + `check_file_size` + obspy」。
- `ui/record_cache.py`：`RecordCache`（wf/filtered/history，cap=40，`RLock`）。
- `ui/prefetch.py`：`PrefetchThread(cache, records, mfast_root)`，逐条查中断；父对象 = QApplication。
- `ui/mixins/nav.py`：`NavMixin._init_nav/_on_selection/_is_nav_burst/_post_select/_run_post_select/
  _start_prefetch/_stop_prefetch/_cache_clear`；`select_record` 仍是同步入口。
- `ui/mixins/render.py`：`RenderMixin._redraw_waveforms`（从 records.py 拆出，滤波缓存）。
- `ui/threads.py`：`orphan_thread()` / `running_orphans()`；check/qc 线程非阻塞停止。
- `core/review_store.py`：WAL + 批量 `_rekey_reviews`；`undo_review()`。
- `ui/workers.py::MapThread`；`ui/event_map.py` 占位窗 + `set_result/set_error`。
- `ui/record_table.py`：`sort()`（数值/语义序）、`orderChanged`、`selectRow()` 自动 `scrollTo`。
- 配置新增 `project_root` / `last_record_id` / `splitter_sizes`。

### 3.25 v0.22.1：修复与收口

- `ui/mixins/lifecycle.py`：`_stop_threads` 从 main_window 拆出（控制主窗口行数）。
- `ui/mixins/nav.py`：`_run_post_select` 是**唯一**波形重绘点；历史 MFAST 返回 >0 时不触发自动 EV。
- `ui/mixins/check.py`：`_stop_check_thread()` 先于 `running_orphans()`，旧线程进孤儿表后新检查用
  `_health_service(fresh=True)`，不共享可变缓存。
- `ui/mixins/measure.py`：`_decision_undo_stack`（≤50）支持连续 Ctrl+Z；撤销时先 `goto_record`
  再写备注框，并用 `_suppress_comment_draft` 阻止把下一条备注存成草稿。
- `ui/record_table.py`：数值列空值恒沉底（升降序都一样）；并列按 `(station,event,period,id)`；
  删除模型里误粘贴的 `selectRow`。
- `core/engines/ev_fast.py`：`_scan_phi_lag(..., is_cancelled=)` 每 10 lag 查一次，取消即返回。
- `ui/mixins/measure.py::run_measure`：旧线程是 EV 时直接 orphan + 重开；三个回调加 sender 守卫。
- `ui/mixins/qc.py`：`_reset_filters(apply=True)` 统一重置 6 个筛选控件；左侧新增「重置」按钮。

### 3.26 v0.22.2：边界收口

- `ui/mixins/measure.py::run_measure`：记录/`get_engine`/`available()` 校验前置；只有
  `th_old.engine.id == "ev_fast"` 才 orphan，MFAST 在跑时新请求走 `_auto_pending`。
- `core/event_map.py::_run`：`stdout/stderr` 用 `tempfile.TemporaryFile`，50 ms 取消轮询 +
  30 s 超时不变；避免大输出写满 PIPE 导致子进程阻塞。
- `config.AppConfig`：`sort_column` / `sort_ascending`；`settings._collect_settings` 保存，
  `main_window` 建表后 `sortByColumn` 恢复（0–10 之外回退 0 升序）。
- `ui/mixins/measure.py::_restore_measurements`：从 `ReviewStore.latest_measurements`
  还原摘要 `Measurement`（artifacts 为空），`nav._run_post_select` 在无历史时先内存、
  再 SQLite、最后空态，并照常排队自动 EV。

### 3.27 v0.22.3：极限提速

- `core/preprocess.py`：`_butter_sos(f_lo,f_hi,fs,order)` `lru_cache(64)`；`butter_bandpass`
  用 `round(fmin,4), round(fmax,4), round(fs,2)` 作键。
- `ui/prefetch.py`：`PrefetchThread(..., band=)`，取到 wf 后补 `cache.put_filtered((id,band,True))`。
- `ui/widgets/waveform_panel.py`：`disableAutoRange`、`antialias=False`、
  `setUpdatesEnabled(False)` 包裹、先 `setXRange` 再 `setData`；MFAST 窗用
  `_mfast_pool` 复用 `LinearRegionItem`。
- `ui/widgets/result_panel.py`：`_active_measurement` / `_dirty_tabs` / `_render_tab`，
  当前 Tab 立即渲染，其余切页再算。
- `core/history.py`：`_listing(dir,mtime)` + `_parsed_cached(path,event,mtime,size)`；
  `find_rows` 先按台站列目录再按 event 前缀筛，不再 `glob`。
- `ui/mixins/nav.py`：无历史时若 `saved` 已有 `artifacts["fast"]` 则跳过自动 EV。
- `core/event_map.py`：`_event_info(rec)` 先于 `find_gmt()`。

### 3.28 v0.22.4：小修

- `WaveformPanel.restyle()`：`_mfast_pool` 的 `LinearRegionItem` 用 `reg.lines` 逐条 `setPen`。
- `MeasureMixin._history_built` 改用 `_Lru(64)`；`NavMixin._cache_clear()` 同时 `clear()`。

### 3.29 v0.24.0：交互式事件图

- `core/event_map_live.py`：`map_bounds` / `local_bounds` / `terrain_png`（30″ NetCDF 底图，
  按 源mtime+范围+宽度 缓存）/ `fault_segments` / `event_points`。
- `ui/event_map_live.py`：`LiveEventMapDialog`；matplotlib FigureCanvas + 两个 axes；
  `set_current()` 只改 `_sel_*`/连线/局部 xlim/信息，`set_visible_ids()` 只改灰点。
- `ui/mixins/map.py`：`show_event_map` 直接建交互窗；`_event_map_follow`（切记录）与
  `_event_map_sync_visible`（筛选）由 `nav._run_post_select` / `records._apply_filter` 调用。
- `core/event_map.py::render_event_map`（GMT）保留，仅测试/出版图使用。

### 3.30 v0.24.1：事件图默认留白

- `LiveEventMapDialog`：`terrain_check` 默认关；`_apply_terrain()` 按需增删 `imshow` 底图；
  默认浅色网格 + 断层/台站/事件。打开不再等 GMT。

### 3.32 v0.25.1：选中 φ 显示

- `LiveEventMapDialog` 增 `_phi_halo_reg/_loc`，`set_current` 的 phi 缺失时从
  `self._directions[rec.id]` 回退。
- `MapMixin._current_phi_dt`：生产行 → 任意 `best_mfast` φ → 当前显示测量 φ。

### 3.33 v0.26.0：半周期跳跃判定

- `core/models.py`：`DECISION_CYCLE = "cycle"`，标签「半周期跳跃」，进入 `DECISIONS`。
- UI：按钮「4 半周期」、快捷键 `4` / `Ctrl+4`、筛选项「判定：半周期跳跃」；
  统计条单独计数；队列导出映射 `REVIEW_BAD`；自动跳下一条同不合格类。

### 3.34 v0.27.0：目录扫描持久缓存

- `core/catalog.py`：`_dir_fingerprint`（所有目录 mtime）、`_catalog_cache_path`、
  `_load_catalog_cache` / `_save_catalog_cache`；`scan_workspace(..., cache_dir=, use_cache=)`。
  缓存 v1 只存 Record 元数据；指纹不匹配/损坏自动回退全扫。
- `ui/workers.ScanThread(cache_dir=, force=)`；`records._scan_roots(..., force=)`；
  `reload_dataset` 强制 `force=True`（重读头段并重建缓存）。

### 3.35 v0.28.0：历史快慢波带通

- `core/history.build_measurements`：窗口去均值后按行内 `band_lo/band_hi` 调
  `butter_bandpass` 再 `_align`；`e_raw/n_raw/z_raw` 保持原始。

### 3.36 v0.30.0：max_snr 注释与显示过滤

- `catalog.annotate_max_snr(records, nograde_tsv)`：测量行取 max SNR，无测量取
  nograde_diagnosis.tsv；写 `Record.meta["max_snr"]`；缓存命中后也会重算。
- `ScanThread(..., nograde_tsv=)`；GUI 复选框 `hide_snr2_check` + `_snr2_ok`，
  默认值 `cfg.hide_snr_below2=True`。

### 3.37 v0.31.0：快慢波两幅布局与对齐校验

- `result_panel`：`p_fs_raw`（原始）+ `p_fs`（校正后），x 轴 link；两幅共用比例因子。
- `MotionPlot` 用 `setTitle`，隐藏 top/right 轴。
- `history.build_measurements`：带通后 `scipy.signal.detrend`；负 tlag 按 90° 翻转。
- 测试 `test_align_direction_and_shift_recover_known_fast_wave`：φ=30°、δt=60 ms
  合成波，fast r>0.999、slow_aligned r>0.995。

### 3.38 v0.32.0：代码审查修复

- `review_store`：upsert 后 `reviews.stale=0`；`_backfill_review_stable_keys`；
  rekey 同时搬 measurements/reviews_history。
- `catalog`：缓存写唯一 tmp + os.replace；fingerprint 扫描前后比较，变动不写；
  `ScanCancelled` 从 core 抛出并向上传播。
- `records/nav`：`_ensure_current_visible(fallback=)` 移到 NavMixin；`_apply_filter(fallback=)`；
  `_on_scan_finished/_on_scanned` 加 sender 守卫。
- `measure`：`_latest_by_record` 有界（160）+ `_remember_measurements`；`_snr2_all_ok`；
  标注模式不自动 EV；MFAST artifacts 补 s_pick；MFAST 窗清空时重置 hint。
- `result_panel`：clear 清 S 线；restyle 含 p_fs_raw。
- `event_map_live._clear_current_artists`；`map` 空 `_row_ids` 不再退化成全部。
- `sacio` kcmpnm/knetwk 偏移修正。

### 3.40 v0.33.0：慢轴符号修正

- MFAST `zrotate2d` 的慢轴 = φ−90°：`slow = N sinφ − E cosφ`；旧实现用 φ+90°，
  形状相同但反号 ⇒ `slow(t+δt)` 与 fast 反相（峰对谷）。
- `ev_fast._align`（history/stability 共用）：慢轴改 MFAST 口径，并按校正后
  `dot(fast, slow_adv)` 自动翻转慢轴符号（φ±90° 轴向自由度）。
- `history.build_measurements`：t 改绝对时间 `wf.t0 + (i0+arange)/fs`，S 线可见。
- 验证：对 MFAST `.ss/.ssc` 相关 0.9999/0.9995；合成波反相输入也强制峰对峰。

### 3.41 v0.33.1：MFAST 输出对拍测试

- `tests/test_mfast_convention.py`：真实 `.sf/.ss/.ssc` 与 `_align` 对拍，
  防慢轴符号回归；无数据时 skip。
