# SWS Studio Web 架构（v1.0）

> 状态：现行（`updated: 2026-12-11`，`scope: web v1.0`）

## 1. 分层铁律

```
浏览器 (Vue3) ──HTTP/JSON──▶ FastAPI 路由 ──▶ core 算法
                     │
                     └─ws://…/ws/jobs（任务进度）
```

1. **算法只在 `swsstudio/core/`**。`web/` 里禁止重写物理/口径逻辑，只允许：
   取数组、选行、降采样、转 JSON、排版。
2. **绘图数据单一口径**：`web/plotdata.py` 输出数组，前端 Canvas 与后端 matplotlib
   共用（导出、打印）。两边不一致即 bug（`tests/test_web_plots.py` 守）。
3. **筛选/去重口径**照搬旧桌面版 `ui/mixins/records.py`，实现集中在
   `web/filters.py`；顺序：评级 → 无评级 → 判定 → 体检 → **血缘去重** →
   SNR<2 → 无评级隐藏 → 文本 → 排序。
4. **判定库**仍是 `core.review_store.ReviewStore(db)`（SQLite，schema 未变），
   Web 与历史数据完全兼容。

## 2. 目录

| 路径 | 职责 |
|---|---|
| `web/app.py` | FastAPI 组装、token 中间件、GZip、`/ws/jobs`、静态 SPA、`run_server()` |
| `web/services.py` | `WorkspaceService`：扫描（后台 job）、波形 LRU、测量缓存、判定库、任务队列（**全局单写者锁**）、结果 JSON 清洗 |
| `web/filters.py` | `FilterSpec` + `apply_filter()`（纯函数，无 IO） |
| `web/check_service.py` | 检查 MFAST：生产解 → `.clustxy` → 逐窗摘要 → 体检 → （可选）λ² 面 |
| `web/measure_service.py` | 历史 MFAST 回放、内核测量、`engine_listing()` |
| `web/plotdata.py` | 快慢波 / 质点运动 / λ² 面 / 稳定性 / 地图 → 前端数据 |
| `web/plotting.py` | matplotlib(Agg) → SVG/PNG（导出与打印） |
| `web/serialize.py` | core 对象 → JSON（唯一出口，带 NaN 清洗） |
| `web/routes/*` | 8 个路由模块，全部挂 `/api` 前缀 |
| `frontend/` | Vue3 + TS + Vite；构建产物进 `swsstudio/web/static/` |

## 3. 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/workspace` | 数据集、根目录、默认参数、记录数 |
| POST | `/api/scan` | 起后台扫描（返回 job） |
| POST | `/api/records/query` | 筛选 + 去重 + 排序 + 分页 + 统计 |
| GET | `/api/records/{id}` | 记录详情（含历史 MFAST 行、已存测量） |
| GET | `/api/records/{id}/waveform` | 三分量（服务端降采样，`maxpts`） |
| GET | `/api/records/{id}/history` | 历史 MFAST 回放（读 `.res`） |
| GET | `/api/records/{id}/plotdata/{fs\|motion\|surface}` | 绘图数组 |
| GET | `/api/records/{id}/plotfig/{which}.svg` | 导出图（同数据） |
| POST | `/api/records/{id}/measure` | 同步测量（EV 等快内核） |
| POST | `/api/records/{id}/measure/job` | 后台测量（MFAST 慢内核） |
| POST | `/api/records/{id}/check` | 检查 MFAST（稳定性 + 体检） |
| PUT/DELETE | `/api/records/{id}/review` | 写 / 清判定 |
| POST | `/api/records/{id}/review/undo` | 撤销上一条判定 |
| GET/POST | `/api/records/{id}/annotation` | 标注读写 |
| POST | `/api/map` | 事件图数据 |
| POST | `/api/health/batch` | 批量体检（后台 job） |
| GET | `/api/export/{review,annotations}.csv` | 导出核验表 / 标注表 |
| POST | `/api/export/view.csv` | 导出当前筛选视图 |
| WS | `/ws/jobs` | 任务进度（scan / measure / check / health） |
| GET | `/api/records/{id}/bundle` | 切记录用的合并请求：详情 + 波形 + 历史（+ `tab=` 指定的绘图数据） |
| GET | `/api/docs` | OpenAPI（交互式） |

## 4. 并发与安全

- 扫描 / 检查 / 体检 / 测量都是**后台 job**：`Job` 状态机 `queued→running→done|failed|cancelled`，
  进度经 WebSocket 推送；**同时刻只跑一个写盘型任务**（全局 `_write_lock`）。
- 结果在 job 结束前统一经 `_jsonable()` 清洗（numpy 标量、Path、dataclass）—— 否则 FastAPI 序列化 500。
- 默认只绑 `127.0.0.1`；`--lan` 强制生成 token，HTTP 走 `X-SWS-Token` 头或 `?token=`，
  WebSocket 走 `?token=`（未通过时 accept 后 close 4401）。
- 数据目录**只读**：Web 端不写 `/mnt/wdblue3t`；写操作仅限 SQLite 判定库与 `~/.cache/swsstudio`。

## 5. 性能（本机实测）

| 操作 | 耗时 |
|---|---|
| 扫描 8341 条（冷，含目录 stat） | 1.5–9 s（视 cache 新旧与磁盘缓存） |
| 扫描（同一批再扫一次） | ~0.5 s |
| 记录查询（400 行 + 全量统计） | ~70 ms |
| **切一条记录（合并请求）** | **~33 ms（原来是 135 ms / 5 个请求）** |
| 波形 6000 点 | ~36 ms |
| 历史 MFAST 回放 | ~7 ms |
| 检查 MFAST（不含 λ² 面） | ~77 ms |
| 检查 MFAST（含 λ² 面） | ~82 ms（80×61 网格） |

> 注：以上为 2026-12-11 在 ljl-pc 上 `TestClient` 实测（非线上 HTTP）。冷扫耗时主要花在
> 目录遍历与 `.summ` 解析，缓存只省解析、不省 stat ⇒ 「缓存命中更快」的说法不成立。

## 6. 口径对拍（最重要）

`tests/test_parity.py` + `tests/test_plot_parity.py` 抽样真实生产表断言：

1. 生产表 `phi_deg/dt_s/grade/snr/phi_err_deg` ↔ `catalog.best_row()` ↔ `/api/records/query`；
2. `/api/records/{id}/plotdata/fs` 的数组 × `scale` == `history.build_measurements` 的 artifacts（相对误差 ~1e-6）；
3. `/api/records/{id}/check` 的 `summary.n / n_null / phi_median / dt_median` ↔ `stability.summarize_windows()`；
4. 绘图数据的**定标与轴序**：`fs` 的 `scale` 只能由 `|fast|` 决定、三条曲线共用分母；
   `motion` 的 x=slow / y=fast；`stability` 的 φ 相对生产解 fold180；`surface` 的 NaN 清零。

> 变异测试（注入 1 行口径错误再跑）已验证：φ/δt/评级/fs 曲线/fold180 能被抓到；
> 早期版本抓不到 fs 分母、motion 轴序、stability 其余字段 ⇒ 已由 `test_plot_parity.py` 补上。

改任何涉及数字的代码前先看这个测试。
