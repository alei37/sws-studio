# 代码审查 v1.12（2026-12-13）

> 触发：用户「你再进行一轮 codereview，修复检查出来的问题」。
> 方式：三路只读审查（core 物理/数据 · web 并发/接口 · 前端状态/绘图）+ 主测复核。
> 结论先行：**修了 1 个会改科学结论的 P0（62% 记录的六联图取错滤波带）、1 个会写脏库的 P0（测量窗串档），
> 以及 12 个 P1/P2；`pytest` 168 → 174 passed。**

---

## 1. 一句话结论

| 层 | 审查前 | 当前（v1.12） |
|---|---|---|
| 六联图/λ² 面的滤波带 | **2249/3635（62%）记录取到非生产频带** | 3635/3635 与生产 `.res` 一致 |
| 六联图标题 φ/δt | `fast=—° dt=—s`（`/mfast-six.svg` 同样） | 生产值（实测 `fast=25.00° dt=0.07s`） |
| 「测量窗」与记录的一致性 | 按 → 后 60 ms 内按空格 ⇒ **A 的窗 + B 的数据 + `save:true` 写库** | 入口校验 `windowFor === currentId`，拒绝并提示 |
| 逐窗 φ / 逐窗 δt 面板 | 用**窗序号**当时间轴，**50.7% 的点画在框外** | 用窗中心时间，全部落在框内 |
| 拖测量窗（hi-DPI 屏） | dpr=2 时**完全拖不动**（CSS px 比设备 px） | dpr=1 与 dpr=2 结果逐位一致 |
| 检查页「频带」判据 | 恒显示「频带未判」（`band_ok` 永远 None） | `band_ok=True/False` |
| 导出视图 + 体检筛选 | 筛选 516 条，**导出 0 行**（还返回 200） | 导出 516 行 |
| MFAST 重算快慢波图横轴 | 从 0 起（S 拾取线在图外） | 从窗起点起（`t[0]=8.000`，S 拾取在图内） |
| `ev_solution` 短窗 | 静默截短 `tlag_max` ⇒ 边界伪解 | 直接报错（docstring 本来就是这么承诺的） |
| 历史面板「生产表口径」 | C/D/N 级候选也被标成生产、`is_production=True` | 只有生产表真行才标；否则「全评级表候选」 |

---

## 2. 已修（按严重度）

### P0 · 六联图/λ² 面取错滤波带（2249/3635 条）

- 文件：`swsstudio/web/routes/plot_routes.py:92`、`:170`；新增 `swsstudio/web/check_service.py:prod_band_ctx`
- 根因：生产表行只有 `phi_deg/dt_s/grade/snr/...`，**没有 `file`/`band`**。
  `mfast_panels.base_for_record` 拿不到这两个键就退化成 `sorted(glob("事件.*.res"))[-1]`（字典序最后一个频带）。
  生产口径通常是 `0.2-3 / 0.3-3 Hz`，而 `[-1]` 是 `0.5-5 / 4-10 Hz`。
- 后果：六联图的 λ² 面、clusters、稳定性窗全部来自**另一条滤波带**，而表头 φ/δt 用生产值 —— 图与注释互相矛盾。
- 修法：新增 `prod_band_ctx(svc, rec)`：用 `HealthService.resolve` 解出该记录真正的生产 `.res` 与频带，
  **保留原始表键**再叠加归一化键（`file`/`band`/`phi`/`dt`），两个路由（JSON 与 SVG）都改用它。
- 证据：修前 `base=...0.5-5.fb3` / 生产 `...0.2-3.fb1`；修后全量 3635 条逐条比对 **0 条不一致**。

### P0 · 测量窗串档（会把错数据写进判定库）

- 文件：`frontend/src/lib/store.ts`（`windowFor` + `runMeasure`）、`frontend/src/views/AppShell.vue:132`
- 根因：`select()` 是异步的。按 `→` 后立刻按空格时 `currentId` 已是新记录、`this.window` 还是上一条的，
  `runMeasure` 直接拿旧窗测新记录并 `save: true`。列表行上的 `@keydown.space` 还少了 `.stop`，
  会同时触发「行内选旧行」+「全局测量」。
- 修法：`window` 记归属记录 id（`windowFor`），`runMeasure` 入口校验；行内空格加 `.stop`。
- 证据：慢网络（bundle 延迟 900 ms）下按 `→` 后 120 ms 按空格 ⇒ **0 个 `/measure` 请求**（修前会发）。

### P1 · 逐窗 φ / δt 用窗序号当时间轴

- 文件：`frontend/src/components/MfastPanels.vue:130`、`:258-261`、`:278-281`
- 根因：`.clustxy` 列是 `[窗序号 i, wbeg, wend, φ, dφ, δt, dδt]`，原代码 `cxTime = (r[0]+r[1])/2`
  把序号和时间相加；画点又用 `X(r[0])`（序号），而定义域来自 `cxTime` ⇒ 两套坐标。
- 修法：`cxTime = (wbeg+wend)/2 - t0s`；点/误差棒/生产解标记全部用它（解的横坐标原来错用 κ=66）。
- 附带：δt 面板纵轴上限改成 `max(dt + |ddt|)`，否则误差棒画出框外串到上一格。

### P1 · 拖测量窗在 hi-DPI 屏完全失灵

- 文件：`frontend/src/components/WaveformPlot.vue:230`
- 根因：鼠标事件是 CSS px，`u.valToPos(a,'x',true)` 和 `u.bbox` 是设备 px。dpr=1 恰好相等所以看不出来。
- 修法：用不带 `can` 的 `valToPos(v,'x')` —— 实测它返回的就是「相对绘图区左缘的 CSS px」，与 `clientX` 同原点。
- 证据：dpr=1 与 dpr=2 同一手势结果逐位一致（`7.80–9.20 → 7.80–8.79`）。

### P1 · 六联页切记录不重取 / 慢响应串档

- 文件：`frontend/src/views/AppShell.vue`（`loadPanels` + watcher）
- 根因：`watch(currentId)` 只 `panelData = null` 不重取 ⇒ 停在六联页翻记录永远空态；`loadPanels` 也没有代次守卫。
- 修法：`watch([currentId, tab])` 变化即重取；回包校验 `id === store.currentId`。
- 证据：A→→B→←A 的 canvas ink 由 `95444 → 0 → 0` 变为 `95233 → 93272 → 95233`。

### P1 · `reload()` / `loadMore()` 无查询序号守卫

- 文件：`frontend/src/lib/store.ts`
- 根因：慢的旧 query 回包会覆盖新筛选结果；「加载更多」的旧第二页会被拼进新筛选列表。
- 修法：`_qseq` 单调递增，`reload` 自增、`loadMore` 快照，回包后比对。
- 证据：修前「加载更多 + 立刻改评级」最终 `rows=697`（A/B 视图应 400 首屏）；修后 400。

### P1 · `decide()` 自动前进抢当前记录

- 文件：`frontend/src/lib/store.ts:582`
- 根因：`setReview` 慢回包时用户已用 → 翻走，回包后 `nextRecord()` 从**当前**记录再前进一次。
- 修法：只有 `currentId === id`（用户还停在刚判那条）才前进，否则只 `reload()` 刷新计数。

### P1 · `ev_solution` 静默截短 `tlag_max`

- 文件：`swsstudio/core/stability.py:446`
- 根因：`maxlag = min(maxlag_req, ew.size - min_overlap)` 之后不报错（docstring 却承诺报错），
  argmin 顶到截断边界 ⇒ 检查页「目标函数」把边界伪解当最佳解画十字。
- 修法：截断即抛 `ValueError`（与 `ev_fast` 的 25% 重叠保护同口径）；检查页已 `except` 并显示 note。
- 证据：`real|CZS|2024.174.23.00.CZS`（窗 0.60 s、`tlag_max=0.5`）由「静默返回 dt=0.39 边界解」变为
  「窗太短…最多只能分辨 0.40 s」。

### P1 · 检查页「频带」恒未判

- 文件：`swsstudio/web/check_service.py:90`
- 根因：`summarize_windows` 需要 `grid_band` 才能比较频带一致性，这里没传 ⇒ `band_ok` 永远 None。
- 修法：传 `grid_band=band_from_record(entry.record)`；合并时用 `qcd["band_ok"]` 兜底。

### P1 · 导出视图丢体检过滤

- 文件：`swsstudio/web/routes/export_routes.py:54`
- 根因：`apply_filter(svc, f)` 没传 `health` ⇒ 所有记录归 `no_prod` ⇒ 带「体检=可疑」筛选导出 0 行（还返回 200）。
- 修法：`apply_filter(svc, f, health=svc.health)`。证据：516 条筛选 → 导出 516 行（原 0 行）。

### P1 · 去重发生在隐藏规则之前 ⇒ 整组事件被吞

- 文件：`swsstudio/web/filters.py`（`dedupe_ids` / `apply_filter`）
- 根因：先按血缘（real > nlloc > velest）挑一条，再按 SNR/无评级隐藏。
  若 real 那条被隐藏、同组的 nlloc/velest 本来可见，则该事件**整个消失**。
- 修法：`dedupe_ids(..., prefer=可见谓词)`：同组内先看可见性、再按血缘。全组都不可见时仍留一条（保住隐藏计数语义）。
- 证据：全库实测 **42 个事件**被这样吞掉；修复后可见 2480 → 2522。

### P1 · 历史面板把 C/D/N 候选标成「生产表口径」

- 文件：`swsstudio/core/history.py`（新增 `_prod_src_ok`，`build_measurements` / `summarize`）
- 根因：`catalog.best_row` 在没有生产行时会回退全评级表，`_is_prod_row` 只比 φ/δt/Dφ/Dδt/λmax ⇒ 回退行也被标成生产。
- 修法：只有 `source == "prod_ab"`（或没有 `source` 的旧调用）才算生产；否则标「全评级表候选」。
  跨血缘回退（实测 124 条）在 note 里写明「来源血缘 X（本记录是 Y）」。
- 证据：`nlloc|p1+2|BAS|2023.334.16.24.BAS`（全评级表 CCl）由 `is_production: True` 变为 `False`。

### P1 · MFAST 重算快慢波图横轴从 0 起

- 文件：`swsstudio/core/engines/mfast.py:319`
- 根因：数组从 `i0` 切、`t` 却从 `wf.t0` 起 ⇒ 整条轴左移 `wbeg`，S 拾取线跑到图外。
  （`history.py` 与 `ev_fast.py` 都是对的，只有这里漏了 `i0`。）
- 修法：`t = wf.t0 + (i0 + np.arange(i1 - i0)) / wf.fs`。证据：`t[0]` 由 `0.000` 变 `8.000`。

### P2

| # | 问题 | 修法 |
|---|---|---|
| 1 | 截断/损坏 SAC 在 `/history`、`/plotdata/*` 直接 500（`/waveform` 已是 422） | 统一转 422 / 返回 None |
| 2 | `/api/export/queue.tsv` 遇非 UTF-8 文件抛 `UnicodeDecodeError`（不在 `OSError` 里）→ 500 | 捕获 `UnicodeDecodeError/ValueError/csv.Error` → 400 |
| 3 | 拼错的 `/api/*` 被 SPA 兜底成 200 HTML | 兜底里 `path.startswith("api/")` → 404 JSON |
| 4 | MFAST 原地重跑后六联图仍命中旧 LRU | `scan()` 里调 `mfast_panels.clear_cache()` |
| 5 | `self.jobs` 只增不删（health job 的 result 是 3635 条深拷贝 ≈3.6 MB） | `_trim_jobs()` 保留最近 24 个 |
| 6 | 体检快照只查「快照 ⊆ 当前」，新增记录永远没体检 | 快照加指纹（记录 id 集 + 生产表 stat），双向校验 |
| 7 | 无评级原因表只在构造时读一次 | 每轮扫描重读 |
| 8 | 批量体检单条异常只 `LOG.debug` ⇒「体检失败」被当成「无生产测量」 | 改 `LOG.warning` + 显式 `level="error"` |
| 9 | 地图拖出画布松手后 `panning` 卡死（此后不按键也会拖动） | Pointer Events + pointer capture + window 级 up |
| 10 | 点「目标函数」偷偷把模式切成「检查 MFAST」，之后每切记录都被拉回稳定性 | `setTab` 不再改 `mode`；`select()` 不再按 mode 改写 tab |
| 11 | `clearCurrent()` 只清一半，右栏仍挂着上一条的「本次测量」 | 全字段清空 |
| 12 | `undo()` 先弹栈再请求，失败后无法重试；导出失败无提示 | 成功后弹栈 + try/catch 提示 |

### P3

- 波形覆盖层的线宽/字号/手柄没乘 `devicePixelRatio`（hi-DPI 下只有一半大）→ 全部 ×(u.pxRatio)。
- 图页标签 `white-space: nowrap` + 横向滚动（中栏变窄时不再把「质点运动」拆两行）。
- `auto_band` 的 `hint` 写「按显示跨度自适应」，实际与跨度无关 → 改成真实行为。
- 导出 SVG 把 token 拼进 URL（进浏览器历史/Referer）→ 改 cookie + header，URL 不再带 token。
- 注释与后端口径不符：`phi_spread` 是「到圆中位的残差中位」，不是「两两最大差的一半」。

---

## 3. 未修（确认存在，但需要你定口径）

| 项 | 现状 | 为什么不擅自改 |
|---|---|---|
| `_is_null_window` 的判据在真实 MFAST 网格上不可达（`Dφ≥90°` / `δt≤0` 从没出现，实测 21,712 行 0 命中） | `null_frac` 恒 0，「有效窗 <10」退化成「窗数 <10」 | 改它等于改体检分级口径（会动 `null_frac_warn/bad` 两个阈值），要先跟你确认 |
| 圆中位与主项目 `mfast_grid_spread.py` 参数不同（0.5° vs 1° 网格、hill-climb 起点不同） | 同一 `.clustxy` 两边 `phi_median` 差 >1° 的占 36/400（最大 5.5°） | 属于跨项目口径统一，动它会让历史数字不可比；建议单独一次「统一实现 + 重跑」 |
| 扫描到 0 条（盘未挂载）仍 `done` 且把全库判定标 stale | 界面像「记录/判定全没了」 | 改成报错会影响「故意扫空目录」的用法，需你确认语义 |
| 读侧不加锁（`records`/`rec_by_id`/`health` 分步替换） | 竞态窗口毫秒级 | 正确修法是整个 state 改成不可变快照对象，改动面较大，建议单独一轮 |
| `AnnotationStore` 惰性创建无锁、`reset_services` 不关它 | 首访并发时可能多一个连接且泄漏 | 同上，属于资源管理重构 |

---

## 4. 验收

- `pytest`：**174 passed**（新增 6 条回归：去重可见性、导出体检、未知 API 404、历史生产标注、`ev_solution` 短窗、六联频带）。
- `vue-tsc`：0 错误。
- 全量数据复核（3635 条生产记录）：六联 base 与生产 `.res` **0 条不一致**。
- 浏览器实测：hi-DPI 拖窗两档一致；六联页翻记录不空态、不串档；测量窗守卫 0 误发；
  `band_ok=True`；导出 516 行；`/api/no-such` → 404。

## 5. 复现脚本

- `/tmp/verify_review.mjs`（六联重取 + 测量守卫）、`/tmp/verify2.mjs`（慢网络串档）
- `/tmp/drag_test2.mjs`、`/tmp/dpr_test2.mjs`（拖窗，dpr=1/2）
- `/tmp/shot_panels.mjs`、`/tmp/final_shots.mjs`（截图 `docs/images/review-panels.png`、`docs/images/review-check.png`）

## 6. 截图

![六联图（修后）](images/review-panels.png)

> 表头 `fast=19° dt=0.055s` = 生产值；λ² 面/逐窗 φ/δt/clusters 全部来自**生产那条 .res**
> （`2-3.fb1`）。逐窗面板的点与误差棒都在框内，蓝色方块 = 生产解位置。

![检查 MFAST（修后）](images/review-check.png)

> 判据表「窗口 / 频带正常」现在两项都是 ✓（修前「频带」恒为「未判」）。


---

## 7. 追补：快慢波为什么「比 MFAST 差」（2026-12-13 用户提问）

用户问：「你画的校正后的快慢波比 mfast 的差，为什么？是因为只画了窗口内吗？」

**两处都命中了，而且还有第三处更关键。** 实测（`real|p1+2|BAS|2023.334.16.24.BAS`）：

| 项 | MFAST 的 `.sf/.ss/.ssc` | 我们原来的重算 |
|---|---|---|
| 时间跨度 | 7.995–10.114 s（**2.12 s**） | 7.995–9.479 s（测量窗 **1.48 s**） |
| 数据来源 | MFAST 内部滤波 + 800 Hz 变采样 | raw SAC → 自己的 butter 带通 → 旋转 |
| 与 MFAST `.sf` 的相关 | —（自身） | 零 lag **0.09**，最佳 lag −390 ms 时也只有 **0.47** |
| 快/慢对齐质量 | corr(`.sf`, `.ssc`) = **0.925** | corr(fast, slowAligned) ≈ 0.09 |
| 平移方式 | 整条 23.3 s 记录先平移再截窗 | 只在窗内 `np.interp` ⇒ 末端被夹平 |
| 归一化 | 三条各自归一化（`.sf`/`.ss` 峰值都 1.000） | 只除 `max|fast|` ⇒ 慢波可到 3.6 倍 |

**结论：不是画法问题，是数据源问题。** 我们自己重算的波形和 MFAST 实际用的
（它的 `.fb1` 内部滤波结果）本来就是两条不同的曲线，只画窗内又进一步放大了差异。

改法：MFAST 来源的测量（历史/生产）直接显示 MFAST 自己的 `.sf/.ss/.ssc`
（与「MFAST 六联」第一行同源），界面标注 `数据源：MFAST 原始输出 .sf/.ss/.ssc`；
EV 手动测量仍用本地重算（标注 `本地重算`），因为那是我们自己的引擎。

![快慢波改用 MFAST 原始输出（A 级记录）](images/fs-mfast-source.png)

> 跨度 7.995–10.114 s；灰底 = 测量窗；校正后两峰对齐（corr 0.925）。

![N 级记录：校正后对不齐就是它被判 N 的原因](images/fs-mfast-source-N.png)

> 同一条 N 级记录，用 MFAST 自己的曲线看：校正后慢波与快波**根本对不上**，
> 这正是 MFAST 判 N（无解）的依据 —— 以前显示的是我们重算的版本，反而看不出来。
