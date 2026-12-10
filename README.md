# SWS Studio — 剪切波分裂人眼筛查工作台

> **把「切好的三分量 SAC → 调窗 → 测分裂 → 人眼判合格」变成一件不再痛苦的事。**
>
> 面向近源 S 波分裂（本项目：腾冲火山区，`dist < depth` 剪切波窗）。桌面 GUI（PySide6 + pyqtgraph），
> 核心测量默认 **MFAST 2.2 生产链**（`gradepick_fb` 多滤波器），另带一个**秒级 EV 快内核**做即时预览。
> 开放架构：测量内核、数据源、视图都可插拔。

![主界面](docs/screenshots/main.png)

| 质点运动 | 快慢波对齐 | 目标函数 |
|---|---|---|
| ![motion](docs/screenshots/tab_motion.png) | ![waves](docs/screenshots/tab_waves.png) | ![surface](docs/screenshots/tab_surface.png) |

真实数据（`real_std_m95`，3218 条记录）里选中一条历史 A 级记录重测，**与现行生产表完全一致**
（φ=19.0°、δt=55 ms、ACl，|Δφ|=0.00°、|Δδt|=0.0 ms）：

![真实数据 MFAST](docs/screenshots/real_mfast.png)

---

## 1. 功能

- **记录浏览**：扫描 cut SAC 目录，三分量齐全才收录；台站/事件/期/血缘/S 拾取/历史 MFAST 结果一屏可见；
  支持过滤（台站/事件/期/血缘/判定）。
- **波形交互**：E/N/Z 三行联动缩放与拖拽；S 拾取竖虚线；半透明测量窗可直接拖动边界；
  「显示滤波后」开关（默认开，与测量频带一致）。
- **测量内核**：
  - `MFAST 2.2 生产链`（默认）：`checkspick → mfm -x 9 → mfm -r 每个滤波器 → logfiles`，
    返回多行 A/B/C 级结果，**在缓存目录做真拷贝，绝不改原始 SAC**；
  - `快速 EV`（Silver & Chan 1991 最小特征值网格）：0.01–0.5 s/条，选中即自动跑，供即时预览；
  - 插件：`~/.config/swsstudio/engines/*.py` 或 `$SWSSTUDIO_ENGINES_DIR/*.py` 自动发现（见 `docs/PLUGIN.md`）。
- **可视化**：原始/校正后质点运动（按时间渐变）、快慢波对齐、EV 的 λ² 目标函数面 + 最佳解十字、测量结果表。
- **人工判定**：合格 / 不合格 / 待复核 + 备注，写 SQLite（`~/.config/swsstudio/review.sqlite`）；
  默认「判完自动跳下一条待判」；菜单导出审查 CSV。
- **核验队列对接**：可直接载入主项目的人眼核验优先队列 TSV
  （`results/mfast_review/review_index.tsv`，1875 行，其中 `QUEUE` 375 条），
  只看队列内记录、把队列里的 `φ_cluster / dt_cluster / mfast_phi / _flags` 写进台站名 tooltip，
  判完**另存**一份填好 `review` 列的 TSV（`ok / bad / unsure`），**不覆盖原件**。
- **血缘去重**：三条定位血缘（real / nlloc / velest）切的是同一事件的三个样本 ⇒ 8341 条记录
  其实只有 **4214 个事件**。默认每组只显示一条（优先 `real > nlloc > velest`），
  队列模式 1875 行 → **1809 条去重**；勾「只看 QUEUE 优先」→ **375 条**。
  导出时判定**按组回写**（同事件三条血缘一起写 `review`）。
- **全评级可见**：「MFAST」列读**全评级表**（A/B/C/D/N），不只 AB ⇒ 可筛「仅 C+D」做人眼核算。
- **无评级原因**：「—」不再是无解释的空白 —— 单元格直接写 `SNR<3` / `崩` / `拒`（颜色区分），
  tooltip 给原因与最大 SNR，并可按原因筛选。
- **双击设窗**：在波形上**双击**即可把窗起点/终点放到那里（`Shift` 双击=终点，`Ctrl` 双击=起点，
  无修饰=挪动离点击处最近的那条边），比拖边界精确得多。
- **设置自动保存**：频带 / tlag / 上次用的数据集 / 队列路径 / 窗的相对位置自动写进
  `~/.config/swsstudio/config.json`（菜单「文件 → 保存当前设置」可手动存一次）。
- **导出当前视图**：菜单「文件 → 导出当前视图 CSV…」只导**当前看得见**的那些行
  （含评级、无评级原因、判定、当前测量的 φ/δt/窗/频带），正好是人眼这一轮真正过的那批。
- **事件地图**（v0.20）：按 `G`/「地图」看区域图 + 局部放大：**活动断层**（DYJF/TCF/NJF/LRF/WDF/LCF）、**事件处快波方向 φ（红色粗线，轴向）**、台站、震中距、指北针、比例尺；支持另存两张 PNG。
- **交互式分析**（v0.17）：`MFAST窗` / `S窗` 一键定窗；`Space` 测量；单击「测量」表的
  任意一行，可在**历史 MFAST ↔ EV/重测**之间切换上方质点运动/快慢波/目标函数，不会被覆盖；
  「判定：未判定」+「下一条未判」/`N` 一条条走；上次用的模式会记住。
- **检查 MFAST 模式**（v0.16，一键切换）：生产解直接取**生产表**（3638 行），用 `.clustxy`
  看换窗影响，顶部给稳/可疑/不可信 + 原因。无 `.clustxy` 时明确显示「无法评估」，不拿
  EV 扫窗冒充；EV 目标函数面**切到该页才算**，不拖慢日常检查。
- **自动体检 + 主表体检列**（v0.16）：扫描完成后台自动扫 3638 条（缓存 2 s / 冷扫
  1.5–2.5 min），主表新增「体检」列（稳/可疑/不可信/无网格），一行按钮「只看可疑」+
  「下一可疑」；分级 **稳 2729 / 可疑 493 / 不可信 416**（可疑合计 909，25.0%）。
  不再需要先开对话框、选范围、点开始。菜单「文件 → MFAST 体检（批量）…」保留给
  详细表/导出/按队列范围复查。
- **EV 手动模式**（v0.14）：强制 EV 快核、拖窗即重算，用来快速看「换个窗 EV 给什么」，
  并把 EV 的 λ² 目标函数面摊在「目标函数」页上。
- **稳定性**：离屏截图自检、pytest（core/engines/GUI/queue/标注/交互/表格模型/检查模式/体检 共 290 项）、真实数据 MFAST 验收脚本。

## 2. 快速开始

### 2.1 环境

- Linux（本机 = ljl-pc，SATA 数据盘 `/mnt/wdblue3t`）
- Python ≥ 3.10（本机用 3.10.22）
- 依赖：`numpy / scipy / obspy / PySide6==6.9.2 / pyqtgraph`
- 可选：MFAST 2.2（`/home/ljl/mfast/mfast2.2/mfast/bin`）——不装也能用 EV 内核与 demo。

> **为什么 PySide6 固定 6.9.2**：6.12.0 在 Python 3.10 下 100 行以上的 QTableWidget 会在解释器退出时
> `Fatal Python error: none_dealloc` 崩溃（实测 50 行 OK、100 行必崩）。升级前先跑
> `scripts/selfcheck.py` 与 `pytest` 回归。

### 2.2 安装（本机已就绪，可跳过）

```bash
cd /home/ljl/wkflow/sws_gui
# 方式 A：本机（继承 swsbench 的 obspy/numpy/scipy）
/home/ljl/miniforge3/envs/swsbench/bin/python -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt

# 方式 B：干净环境
python3.10 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2.3 运行

```bash
./run.sh                  # 默认打开 demo（18 条合成记录，带已知真值）
./run.sh --dataset config # 打开 AppConfig 里的真实数据目录（8 341 条）
make run / make run-real  # 同上
```

真实数据默认路径（可在 `~/.config/swsstudio/config.json` 改）：

- 波形：`/mnt/wdblue3t/cut_m95`（3 血缘 × 5 期，共 8 341 条；`cut_m95` 下是
  `real_std_m95 / velest_std_m95 / nlloc_std_m95`，每期一个 `p1+2 / p3+4 / p5` 目录）
  ⚠ **不要把 `/mnt/wdblue3t/mfast_in` 也当波形根**：那是送进 MFAST 的**拷贝**
  （MFAST 会原地改写），扫它会让每条记录出现两遍。
- 历史 MFAST：`/mnt/wdblue3t/mfast_in`（读 `mfast_ab_measurements.tsv`，没有时扫 `*.summ`）
  —— 只作历史结果对照，不作波形来源。
- 扫描耗时：热缓存 1–2 s；冷盘 10–30 s（16 线程并发读 632 B 头段）。

## 3. 界面速查

```
┌─ 工具栏1：数据▾ | 重新扫描 | 内核▾ | 频带▾ | tlag max | 模式▾（测量/标注） | ☑选中即自动 EV
├─ 工具栏2：窗起 窗止 | ☑显示滤波后 | [测量 Space] | [合格1][不合格2][待复核3] | 备注 | ☑判定后跳下一条待判
├─ 左：记录表（台站/事件/期/血缘/S/MFAST/φ/δt/判定/**标注**）+ 过滤框
│     + ☑血缘去重（同事件只留一条）  ☐只看 QUEUE 优先  + 评级▾ + 无评级原因▾ + 统计
└─ 右：标题（台站 事件 期）+ 历史/真值标签
     ├ 波形区：E / N / Z 三行联动，S 拾取虚线，半透明测量窗可拖（**双击可直接设窗**）
     └ 结果页签：质点运动 | 快慢波 | 目标函数 | 测量
```

- **测量窗**：在波形上拖动半透明窗口（也可直接改工具栏两个时间框）；
  默认 `S 拾取 −0.5 s ~ +2.0 s`。测量**始终**用滤波后数据。
  **双击波形**即可设窗：无修饰=挪动离点击处最近的那条边、`Shift`=窗终点、`Ctrl`=窗起点。
- **四个页签**：质点运动（原始 vs 校正后，直线 = 分裂清楚）、快慢波（快/慢/延迟对齐）、
  目标函数（λ² 面 + 十字 = 最优解）、测量（历史逐次测量结果表）。
- **判定**：`1/2/3` 或按钮，写入 `~/.config/swsstudio/review.sqlite`；
  默认判完自动跳到**下一条未判定**的记录。菜单「文件 → 导出审查 CSV」导出。
- **血缘去重（默认开）**：同一个事件在 real / nlloc / velest **三条定位血缘**下各切了一份波形，
  扫描出来 8341 条其实只有 **4214 个事件**。勾上后每组只显示一条（优先 `real > nlloc > velest`），
  避免同一事件看三遍；取消勾选可看到全部血缘。

### 3.1 核验队列模式（对接主项目的优先队列）

主项目已有「人眼核验优先队列」`results/mfast_review/priority_queue.tsv`
（3638 行 = 每条生产测量一行，含 `phi_deg / dt_s / grade / review` 等列；
`_queue=QUEUE` 的 **1710 条**（去重后 375 个事件）是优先核验对象）。本 GUI 能直接把它变成一条流水线：

1. 菜单「**文件 → 载入核验队列 TSV…**」→ 选 `priority_queue.tsv`
   （实测 **3638/3638** 全部对到扫描出的记录，键 = `<lineage>|<period>|<台站>|<basename>`）；
2. 自动勾上「**只看队列中的记录**」⇒ 表里只剩队列条目；
   鼠标悬到台站名上，tooltip 显示队列里的 `phi_cluster / dt_cluster / mfast_phi / _flags / _priority`，
   以及**同事件其它血缘的 φ/δt**（便于判断三份是否一致）；
3. 逐条看波形 → `Space` 测量 → `1/2/3` 判定；
4. 菜单「**文件 → 导出核验结果 TSV…**」→ 另存 `priority_queue.reviewed.tsv`，
   `review` 列填 `ok` / `bad` / `unsure`（**原件 review 列非空的行不会被覆盖**）。

判定同时留在 SQLite 里（可在 GUI 内继续复查），TSV 是给下游脚本用的。

**去重后的队列（推荐直接载入）**：主项目已用 `scripts/make_dedup_queue.py`
把 3638 行按 `(台站, 期, 事件)` 去重成每事件一行：

| 文件 | 行数 | 说明 |
|---|---|---|
| `results/mfast_review/priority_queue_dedup.tsv` | **1875** | 全部队列事件，每事件一条（保留 `real` 血缘） |
| `results/mfast_review/priority_queue_dedup_QUEUE.tsv` | **375** | 其中 `_queue=QUEUE` 的优先事件 |

⇒ 人眼真正要看的是 **375 个事件**（不是 1710 行）。
新列 `_n_lineages / _lineages_all / _lineage_kept / _phi_cluster_spread / _dt_cluster_spread /
_snr_spread` 记录了同事件各血缘的离散度（角度按轴向折叠 mod 180）。
GUI 里勾「**只看 QUEUE 优先**」即只显示这 375 条；导出时判定会**按组回写**
（同事件的三条血缘一起写 `review`）。


### 3.11 v0.12.0：一次 code review 修了什么（2026-11-13）

四路只读审查（数学/口径、数据/性能、UI、标注/队列）共提 50+ 条，按严重度分诊后全部处理：

| 主题 | 关键修复 | 影响的正确性问题 |
|---|---|---|
| **数值口径** | 引擎与 UI 共用 `mfast_row_rank`（AB **同级** → SNR 最大 → \|Dfast\| 最小）；MFAST 的 `Measurement.window` 改成**它自己的自选窗**；artifacts 只挂本行那条窗 | 面板数字与生产表 `mfast_ab_measurements.tsv` **4837/4837 条逐位一致**（此前 136 条不一致） |
| **EV 快核护栏** | 最小重叠样点（≥25 % 且 ≥20 点）；窗太短**报错**而不是顶到 tlag_max；子窗 maxlag 按子窗重算（原来越界 IndexError）；带通失败**抛错**（原来在未滤波数据上照出结果） | 避免「假分裂」与「静默降级」两类假数 |
| **线程与生命周期** | 关窗先中断并等待两个 QThread；MeasureThread 接上 `threading.Event`（`req.is_cancelled()` 真能停 900 s 的 MFAST） | 关窗 SIGABRT（退出码 134）已消除 |
| **交互** | 快捷键挪进 app 级事件过滤器（输入框焦点时放行）；隐藏行不再被选中；标注列用长 id；标注模式双击不再多落点；撤销比对全字段；margin 由已存窗反推回填 | 「备注框里打字触发判定」「点一下跳到看不见的行」「撤销不回滚」三类误操作 |
| **存储与队列** | 判定加**稳定键**（台站+记录基名）+ `stale` 标记 + `reviews_history` 归档（换数据根不丢判定）；队列导出列集=源表头、同路径保护、覆盖前 `.bak`；`_parse_summ` 修好（原来 100 % 失败 ⇒ 历史 MFAST 全显示为无） | 判定的持久性 + 历史 MFAST 能正确挂上 |

> 审查报告原文存档：`/home/ljl/dsh/dsh_workflow/.tmp/sws_compare/eng/sws_gui_review_2026-11-13.md`

### 3.12 v0.13.0：结构拆分 + 表格虚拟化 + SAC 自洽检查（2026-11-14）

v0.12 的 code review 留了三件事，这版做完：

| 事项 | 做法 | 效果 |
|---|---|---|
| **主窗口太大** | `main_window.py` 2347 行 → **647 行**；按职责拆成 6 个 mixin（`records` 642 / `annotate` 401 / `measure` 329 / `keys` 192 / `queue` 164 / `settings` 60），纯搬移不改行为 | 改一个功能不用再翻 2000 行；每个 mixin ≤700 行 |
| **表格未虚拟化** | `QTableWidget` → `QTableView + QAbstractTableModel`（新文件 `swsstudio/ui/record_table.py`）：模型**只装可见行**，过滤 = 重建模型（不再 `setRowHidden`）；行对象缓存复用；列宽固定（`ResizeToContents` 会逐格量宽 ⇒ 8000 行时过滤要几百毫秒） | 填充 2.92 s → **1.3–1.7 s**；过滤 61–90 ms → **46–63 ms**；行定位 O(1)、不再有「看不见的行」 |
| **SAC 文件可能截断** | 扫描时用 `fstat`（**零额外 I/O**）核 `.e` 分量的 `632 + 4×npts`；加载记录时逐分量核 `.e/.n/.z`，不符直接报错「SAC 文件被截断」；`scan_workspace` 返回 `size_mismatch` | 上游截断的文件不再被当成正常数据读进来（本批 8341 条实测 0 个不符） |

顺带修的：

- `QTableView` 没有 `currentRow()`（那是 `QTableWidget` 的 API）⇒ 视图补了兼容方法；
- 测试里所有 `QMessageBox` 静态方法被 fixture 屏蔽成 no-op —— 以前一处导出异常会弹出**模态**框，
  让整套 pytest 卡住（实测挂过一次，14 小时）；
- `tests/` 新增：`test_record_table.py`（29）、`test_sac_integrity.py`（6）、`test_mixins.py`（12）。

### 3.13 v0.14.0：检查 MFAST 模式 + EV 手动模式（2026-11-16）

> ⚠ v0.15 起生产口径已切回 **snrmax=3**，检查页数字取 3638 行生产表；本节保留 v0.14 的历史说明。

工具栏「模式」下拉现在有四项：

| 模式 | 干什么 | 关键页面 |
|---|---|---|
| 测量 | 原行为：双击设窗、Space 跑内核、1/2/3 判定 | 质点运动 / 快慢波 / 目标函数 / 测量 |
| 标注 | 给「选窗模型」造训练数据（点标注 + 记录级质量标签） | 标注面板 |
| **检查 MFAST** | 读盘上生产结果（**不重跑**）+ 逐窗真值表 ⇒ 看稳定性与目标函数 | **稳定性**（新页签）+ 目标函数 |
| **EV 手动** | 强制 EV 快核，拖窗即重算 | 目标函数（EV 的 λ² 面） |

**「检查 MFAST」模式怎么用**

1. 模式切到「检查 MFAST」⇒ 右侧出现第 5 个页签「稳定性」，并自动算当前记录。
2. 「稳定性」页：
   - 上图 = φ 随**窗起点**的散布（每个点 = MFAST 扫过的一个候选窗）；
   - 下图 = δt 随**窗终点**的散布；
   - 红色虚线 = 生产解（MFAST 自己挑的那一窗）；
   - 下方文字给出：窗数 / null 数、φ 圆中位与离散（中位 & 两两最大差）、δt 中位与离散、
     **生产解偏离圆中位多少度**、数据来源。
3. 「目标函数」页：λ² 归一化面（MFAST 那一窗 + MFAST 那个频带上算的），
   白十字 = EV 在该窗的最优解、红圈 = MFAST 生产解 ⇒ 两个解差多少一眼可见；
   文字里还有面锐度（有无竞争极小 ⇒ 解是否唯一）。

判读要点（腾冲这批数据的经验）：
- **φ 离散小 + 生产解偏离小** ⇒ 这个事件的测量窗选得稳，φ 可信；
- **φ 离散大（几十度）** ⇒ 换窗结果就变 ⇒ 这条要么重挑窗，要么直接剔除；
- **面锐度里出现竞争极小** ⇒ λ² 面有两个谷 ⇒ 解不唯一 ⇒ δt 不可信。

**数据来源**：v0.14 当时用 `/mnt/wdblue3t/mfast_in_snrmax2/<血缘>/<STA>/`
（v0.14 当时是 snr2 目录；v0.16 起只读 `mfast_in`，13 863 个；snr2 代码/路径已删除）。
没有 `.clustxy` 的记录在 v0.15 会明确报「无法评估窗稳定性」，不再自动用 EV 扫窗兜底。

**实测例子**（`real|p1+2|BAS|2023.334.16.24.BAS`，v0.15 现行生产解 φ=19.0° δt=55 ms）：

```
[realcheck] 检查模式: 检查完成：snr3 现行 · 稳 · φ离散 8.5° · 生产偏离 2.5° · δt离散 5 ms · 窗 75（null 0）
[realcheck] 检查用的生产解: φ=+19.0° dt=0.055s  窗 75 个（null 0）
[realcheck] 检查解 vs 历史值: |dphi|=0.00°  |ddt|=0.0 ms
```

⇒ 检查模式用的生产解与生产表 `mfast_ab_measurements.tsv` **逐位一致**；
生产窗 7.995–9.479 s / 2–3 Hz，φ 离散 8.5°、生产偏离 2.5° ⇒ 这一条的窗选得稳。

### 3.14 v0.15.0：snr3 口径 + 批量体检（2026-12-08）

> v0.16 已**彻底移除 snr2 切换**：只读 `mfast_in/mfast_ab_measurements.tsv`（3638 行）+
> `mfast_in`（13 863 个 `.clustxy`）；旧配置首次启动把仍指向 snr2 的字段重置并备份
> `config.json.bak_snr2_YYYYMMDD`。没有「口径」菜单了。

检查页/表格/体检一律以**生产表那一行**为准，不再用重选规则二次挑行。

**批量体检怎么用**

1. 菜单「文件 → **MFAST 体检（批量）…**」（或检查模式右栏）。
2. 选范围：全部生产测量 / 当前可见（含过滤、去重、队列）/ 仅已载入队列；点「开始体检」。
3. 结果表默认按「不可信 → 可疑 → 无网格 → 稳」排，同级按 score；可勾「只看可疑」、
   搜索台站/事件；双击任意行跳到该记录，右侧检查页给同一套结论与原因。
4. 结果写 `~/.cache/swsstudio/qc_v1_gui_<表指纹>.json`；二次打开秒开，表变了自动失效。
   可选「导出 CSV…」。

**体检指标/阈值**（`swsstudio/core/qc.py` 的 `QcThresholds`）：

| 指标 | 可疑 | 不可信 |
|---|---|---|
| φ 离散（圆中位残差中位） | >10° | >15° |
| 生产 φ 偏离圆中位 | >10° | >20° |
| δt 离散（MAD） | >20 ms | >50 ms |
| 生产 δt 偏离中位 | >20 ms | >50 ms |
| 偏离生产 φ >30° 的窗占比 | >40% | >60% |
| 偏离生产 φ >60°（正交）窗占比 | >30% | — |
| 跨血缘 Δφ / Δδt | >20° / >0.15 s | — |
| 网格里找不到生产值 / 生产窗与网格不一致 | — | 不可信 |
| 无 `.clustxy` | 无网格（不猜） | — |

**实测（2026-12-08，3638 条，snr3）**：

| 等级 | 条数 | 占比 |
|---|---|---|
| 稳 | 2729 | 75.0% |
| 可疑 | 493 | 13.6% |
| 不可信 | 416 | 11.4% |
| 可疑合计 | 909 | 25.0% |

冷扫 77 s / 缓存 2 s；主要红旗 = δt 离散 >50 ms、>30° 窗占比、正交窗、生产 φ 偏离。
锚点 `BAS 2023.334.16.24`：稳（φ 离散 8.5°、生产偏离 2.5°、δt 离散 5 ms）。

| 批量体检 | 检查页（生产窗星标 + 结论） |
|---|---|
| ![qc_batch](docs/screenshots/qc_batch.png) | ![real_check](docs/screenshots/real_check.png) |

### 3.15 v0.16.0：减操作（自动体检 + 体检列）（2026-12-08）

目标：检查 MFAST 结果时不再「开模式 → 开批量对话框 → 选范围 → 开始 → 回来筛」。

| 变化 | 操作成本 |
|---|---|
| 真实数据扫描后进入上次用的模式（v0.17 起分析默认测量；检查模式记住） | 省 1 次下拉 |
| 扫描完成后**自动后台体检**全部生产测量；进度显示在筛选栏「体检：n/N」 | 省「打开对话框 + 选范围 + 开始」 |
| 主表新增 **「体检」列**（稳/可疑/不可信/无网格，颜色区分；tooltip 给原因） | 不用逐条点开 |
| **「只看可疑」**一键筛选 + **「下一可疑」**按钮 | 省逐个找 |
| 检查页**自动停在「稳定性」页**；EV 目标函数面只在切到该页时才算 | 省一次点击 + 少等 |
| 体检结果缓存；表/`.clustxy` 变了自动失效 | 二次打开 2 s |
| snr2 口径代码/菜单/配置彻底删除（数据文件不动） | 少一套口径歧义 |

实测（8341 条 cut / 3638 条生产测量，冷缓存）：自动体检约 2–3 min（三血缘）；
命中缓存后 2 s。锚点 `BAS 2023.334.16.24` 仍为 19.0°/55 ms、稳。

![主表体检列 + 只看可疑](docs/screenshots/main_check.png)

### 3.16 v0.17.0：交互式分析工作流（2026-12-09）

目标：把它从「审核工具」进一步做成顺手的交互分析台；检查模式仍保留。

| 变化 | 为什么 |
|---|---|
| **测量行可点**：单击「测量」表任一行，右侧图/波形切到该条测量 | 历史 MFAST 与 EV/重测同屏对比，按同一窗逐条看，不再只能看“自动挑的那条” |
| **刚测完的结果优先显示** | 按 `Space`/`Ctrl+M` 后立即看到新结果，而不是又被历史生产行顶掉 |
| **`MFAST窗` 一键对窗** | 直接在生产表自选窗上跑 EV/复测，省去手拖对窗 |
| **`S窗` 一键回默认** | 手拖跑偏后一键回到 S 前后窗 |
| **判定筛选 + `下一条未判`（`N`）** | 按“未判定”过滤，一条条过，判完自动消失 |
| **模式记忆** | 上次用测量/检查/标注/EV，下次启动回到同一模式（默认测量=分析） |
| **`?` / F1 帮助** | 快捷键 + 五步工作流 + 扩展约定，不用翻 README |
| 期次列加宽 | `p1+2`/`p3+4` 不再显示成 `p...` |

实测：波形加载中位 ~12–15 ms/条；测量行切换即时；后台自动体检不抢当前记录
（只有检查模式才自动跳到可疑）。

![交互式分析：MFAST窗 + 测量行切换](docs/screenshots/main_measure.png)

### 3.17 v0.18.0：当前事件地图（2026-12-09）

检查一条记录时最常问「这个地震在哪」，现在直接按 **G**（或右栏「地图」按钮）：

| 内容 | 说明 |
|---|---|
| 区域图 | 以事件–台站中点为中心 ±1.2°，含国界/海岸/河流；灰三角=当前数据里的台站 |
| 局部图 | 自动按两点跨度放大，画事件—台站连线、震中距；比例尺 5 km |
| 信息 | 事件时间（文件时基）、M、深度、震中/台站坐标、震中距、反方位角 |
| 保存 | 「保存两张图…」另存 PNG；地图按坐标缓存，二次打开即时 |
| 依赖 | 只调 GMT 6.7 可执行文件（`SWSSTUDIO_GMT` 可覆盖），不引入 pygmt/cartopy |

![事件位置图](docs/screenshots/event_map.png)

### 3.18 v0.19.0：开检前代码审查与修复（2026-12-09）

三路只读审查（核心/UI/数据就绪）后修掉 3 个会改结论的 P0 与 7 个 P1，详见
[docs/CODE_REVIEW_v0.18.md](docs/CODE_REVIEW_v0.18.md)。

| 修复 | 影响 |
|---|---|
| 生产记录 → 频带/`.clustxy` 用 Dφ/Dδt/λmax 校验 | 原先 **333–339 行落到别的滤波带**（例 `BAS 2024.295`：错带把“可疑”显示成“稳”）；现在 3638/3638 正确 |
| 批量体检也取生产窗/频带 | `window_ok` 不再恒为 None，“窗与网格不一致”能触发 |
| 无生产窗不再回退当前窗算 λ² 面 | 不再把别的窗冒充生产窗对比 |
| 判定筛选 + 自动跳下一条 | 修“每判一条漏看一条” |
| 生产 δt 偏离取绝对值、null 窗/Dδt 参与分级 | 负向偏离不再漏判 |
| 三分量时间/事件一致性校验 | `nlloc XDJ 2023.334`（`.e` 与 `.n/.z` 差 26 s）会直接报错，不再静默拼波形 |
| 检查线程不再 3 s 阻塞、旧结果有守卫、`deleteLater` | 切记录不再卡 3 s、不泄线程 |
| 退出检查模式清 λ² 面；EV 模式不再删历史行 | 测量模式的目标函数页恢复可用 |
| 备注草稿、分范围体检合并、目录取消/重扫、QcDialog 跳转 | 不再丢草稿/丢结果/扫错源 |

修后全量体检（3638 条）：**稳 2695 / 可疑 509 / 不可信 434（可疑合计 943，25.9%）**；
锚点 `BAS 2023.334.16.24` 仍 19.0°/55 ms、稳。

### 3.19 v0.20.0：事件地图 v2（断层 + 快波方向）（2026-12-09）

| 新增 | 说明 |
|---|---|
| **活动断层** | 滇西 6429 个断层线段（CN-faults 裁剪），灰线 + 6 条主干断层名（DYJF 大盈江 / TCF 腾冲 / NJF 怒江 / LRF 龙陵—瑞丽 / WDF 畹町—安定 / LCF 龙川江）；数据打包在 `swsstudio/data/`，可用 `SWSSTUDIO_FAULTS` 覆盖 |
| **事件处快波方向** | 红色粗线穿过事件、按 φ 轴向（自正北，±90° 等价）；图内标注 `phi`、`dt`、深度、震中距 |
| **可读性** | 指北针（该 GMT 版本 -Sv 矢量有 bug，改用 Python 算几何）、图内信息框、断层名防裁切、字号放大 |
| **缓存** | 键加入 φ/δt —— 同事件重测后不会复用旧方向图 |

![事件位置图（断层 + 快波方向）](docs/screenshots/event_map.png)

### 3.20 v0.21.0：事件地图视觉重构（2026-12-09）

| 改动 | 做法 |
|---|---|
| **极简灰度地形** | 优先用主项目已下载的 **3″ DEM**（`plot/data/gmt/dem/tengchong_pre2022.tif`，97–101E/23–27N，45 MB，免重新下载）：首次转成研究区 NC 缓存（11 MB），`grdcut` 图幅 → `grdfilter -Fg0.8` → `grdgradient -A315 -Ne0.55`（NW 光照）→ 浅灰 CPT + 62/72 % 透明；找不到 3″ 时退回打包的 30″ 网格（自动加密到 0.002°） |
| **区域—局部联动框** | Regional 图上用白色描边 + 深红虚线画出 Local 的经纬度范围 |
| **清理标注** | 去掉 Regional 左上参数框；Local 只留 `phi` / `dt` 两行，半透明白底、窄边距 |
| **图层层级** | 河流 `0.14p` 淡蓝 @55 透明；国界浅灰虚线；断层深灰实线 `0.55p`；断层名改**白色 halo**（不再用白矩形底） |
| **前景符号** | 事件星/台站三角加黑描边；快波红线加白色外描边；事件与台站名带 halo |
| **标注避让** | Local 的 `18.8 km` 沿测线法向偏移 + 半透明白底；Regional 的 EVENT 标签按边距自动选边 |
| **比例尺/指北针** | 自绘比例尺（半透明白底 + 黑白双段 + 0/km）；指北针线宽 0.8p、字号 7.5p；统一 Helvetica 字号层级 |

> 地形来源：3″ DEM 是主项目 2026-12-06 为预 2022 图下载的，**不用再下一遍**；
> 首次打开地图时转成 `~/.cache/swsstudio/terrain/terrain_3s_yn.nc`（约 11 MB），之后秒开。
> 换数据：`SWSSTUDIO_TERRAIN=/path/to/dem.tif`；关闭：`SWSSTUDIO_TERRAIN=off`。

### 3.21 v0.22.0：流畅度与人眼筛查（2026-12-09）

- **SAC 单次读取**：标准 float32 SAC 一次 `read_bytes()` 完成尺寸校验 + 头段 + 波形，
  不再「先 `read_header_fast` 再 `obspy.read`」开两次盘；非标准格式仍回退 obspy。
- **记录缓存 + 邻近预取**：40 条 LRU（波形/滤波后波形/历史 `.res`），选中后后台静默预取
  `i+1/i+2/i-1`；连续快速 `←/→` 时波形重绘与历史/自动测量合并到 45 ms 后只跑最后一条。
- **体检不再信号风暴**：批量体检完成只就地改 `TableRow` 并整表 `refresh()` 一次
  （未开体检筛选时）；`goto_record` 清 6 个筛选控件时统一屏蔽信号，只 `_apply_filter()` 一次。
- **线程不阻塞**：切记录/重扫只 `requestInterruption()`，运行中的检查/体检线程挂孤儿表，
  结束自动移除；只有关窗才同步等待。地图渲染移到后台线程，先弹「渲染中…」占位窗。
- **SQLite**：`journal_mode=WAL` + `synchronous=NORMAL`；判定迁移改为一次性读表 + 批量 UPDATE。
- **绘图**：波形曲线 `clipToView` + `autoDownsample`；切换测量不再先 `clear_plots()`；
  质点运动颜色用 256 级 LUT（不再逐点建 QColor）。
- **顺手度**：`Ctrl+Z` 撤销上一次判定；备注框 `Esc/Enter` 交回表格、`Ctrl+1/2/3` 带备注提交；
  标注模式单击 0 ms 响应；表头点击排序（数值列按数值）+ 选中行自动滚入视野；
  记住左右分栏宽度与上次记录。

### 3.22 v0.22.1：6 处修复与 3 项收口（2026-12-09）

- 修复 `_stop_qc_thread` 相对导入（`..threads`），体检运行中重扫不再 `ModuleNotFoundError`。
- 切记录只重绘一次波形；历史 MFAST 存在时不再被自动 EV 顶掉；删除被 MRO 遮蔽的旧 `_on_selection`。
- 检查线程先停旧线程再判断孤儿表，必要时用独立 `HealthService`，避免共享缓存竞态。
- 失败/空测量显式清空快慢波曲线；表格数值列排序空值恒沉底，并列时按「台站→事件→期」。
- `Ctrl+Z` 改为有界撤销栈（50 条），支持连续撤销，且不把下一条备注误存成草稿。
- EV 扫描支持取消回调；手动拖窗/切记录时直接打断旧 EV 线程并丢弃晚到结果。
- 左侧筛选栏新增「重置」按钮（`_reset_filters`，统一屏蔽信号后只刷新一次）。

### 3.23 v0.22.2：边界收口（2026-12-09）

- `run_measure` 先校验记录/内核再决定是否打断旧线程；只打断正在跑的 EV 快核，
  MFAST 子进程永不被自动预览打断；早退不会把按钮卡在「测量中…」。
- GMT 子进程 stdout/stderr 改为临时文件（不再 PIPE + poll），大输出不会写满管道死锁；
  取消/30 s 超时逻辑保留。
- 删除 `annotate.py` / `records.py` 里未使用的 `QTableWidgetItem`。
- 记住主表排序列与方向（`sort_column` / `sort_ascending`），启动恢复，非法列号回退 0 列升序。
- 切到无内存测量的记录时，从 SQLite 恢复最近一次测量摘要（无 artifacts），
  自动 EV 预览与历史 MFAST `.res` 回放不受影响。

### 3.24 v0.22.3：极限提速（2026-12-09）

- Butterworth SOS 系数 `lru_cache(64)`（按 band/fs/order 取整），不再每条记录重复 `zpk2sos`。
- 预取线程可带 `band`，顺手把滤波后波形写进 `RecordCache.filtered`；主线程切过去 0 ms 命中。
- `WaveformPanel`：三幅图 `disableAutoRange()`、曲线 `antialias=False`、更新包在
  `setUpdatesEnabled(False)` 里，且先 `setXRange` 再 `setData`，避免 `clipToView` 按旧轴白算。
- `ResultPanel` 按 Tab 懒渲染：`_active_measurement` + `_dirty_tabs`，只画当前可见页；
  失败/空测量仍立即清曲线。
- 历史 MFAST：目录 `*.res` 列表按目录 mtime 缓存、解析结果按 (path,event,mtime,size) 缓存、
  构建好的 Measurement 按记录缓存；`find_rows` 不再每次 `glob`。
- 切回本会话已测过、且带 `fast` 波形的记录时，不再重复触发自动 EV。
- 无 GMT 环境优先报「事件/台站坐标缺失」，而不是「找不到 GMT」。

### 3.25 v0.22.4：两处三行小修（2026-12-09）

- 切主题不再崩：`LinearRegionItem` 没有 `setPen`，改为遍历 `reg.lines` 改画笔。
- `_history_built` 改为有界 LRU（64），`_cache_clear()` 一并清空，长时间连续浏览不涨内存。

### 3.26 v0.24.0：交互式事件位置图（2026-12-09）

![事件位置图（全部事件灰点）](docs/images/event_map_all.png)

- 事件地图改为 **matplotlib 客户端绘制**：底图（30″ 灰度地形）由 GMT 只渲染一次并缓存，
  断层/台站/事件/快波方向都是 artist。
- 灰点 = 当前筛选内所有事件；红星 = 当前事件；蓝三角 = 当前台站；红虚线框 = 局部放大范围。
- 切记录时只更新红星、连线、局部范围和文字，**不再起 GMT 子进程**；筛选变化只更新灰点。
- 对话框可勾选「只显示当前筛选结果」或看全部事件；可保存当前图。
- 旧的 GMT 单张出图（`render_event_map`）保留给测试/出版图，GUI 不再调用。

### 3.27 v0.24.1：地图默认不画地形（2026-12-09）

- 30″ 地形在 1240×760 画布上放大后偏糊，默认改为留白 + 浅灰经纬网格；
  需要地形时勾选「显示地形」（缓存复用，切换仍然只更新 artist）。
- 打开地图 ~0.15 s，切事件 ~44 ms。

### 3.28 v0.24.2：事件图默认画全部事件（2026-12-09）

- 「只显示当前筛选结果」默认**不勾**：打开地图就把当前数据集**全部记录**画成灰点，
  红星才是当前事件；想看筛选结果时再勾。
- 全部 8000+ 事件时点自动缩小（6 px、alpha 0.32），避免糊成一团。
- 本机实测：全量 8341 条打开约 0.2 s，切事件约 42 ms。

### 3.29 v0.24.3：事件图固定白底（2026-12-09）

- 彻底去掉地形：白底 + 浅灰网格，只保留断层/台站/事件/快波方向。
- 事件图不再依赖 GMT，打开不受地形渲染影响。

### 3.30 v0.25.0：事件改成快波方向短棒（2026-12-10）

- 有 φ 的记录画成**轴向短棒**（区域图约 0.03°、局部图约 0.011°，约 3 km / 1 km）；
  没有 φ 的记录仍画小灰点，保证全部事件都在图上。
- 当前事件额外用红色粗线表示 φ，红星标位置。
- φ 来源：`best_mfast` 任一最近测量（生产 AB 优先，C/D 的 `.res` 也会画）。

![主界面](docs/images/gui_main.png)

### 3.31 v0.25.1：选中事件 φ 更醒目（2026-12-10）

- 当前事件的快波方向改为**白色描边 + 红色粗线**，不再被灰棒/红星淹没。
- `set_current` 没拿到 phi 时从 `directions` 回退；`_current_phi_dt` 再退回当前显示测量。
- 无 φ 的事件保持只有红星（没有可画的方向）。

### 3.32 v0.26.0：新增「半周期跳跃」判定（2026-12-10）

- 判定栏新增第 4 档 **半周期跳跃**（波峰与波谷对齐 ⇒ 差半个周期）；
- 按钮「半周期 (4)」、快捷键 `4` / `Ctrl+4`（带备注提交），筛选栏可单独筛；
- 统计条单独计数；队列导出映射为 `bad`；自动跳下一条把它当不合格类处理。

### 3.33 v0.27.0：启动扫描加持久缓存（2026-12-10）

- 扫描结果按「数据根目录 + 目录 mtime 指纹」缓存到 `cfg.cache_dir/catalog_*.json`；
  第二次启动直接读缓存，不再逐条 open 8341 个 SAC 头段。
- 本机实测全量数据：首次扫描 1.3 s，缓存命中 **0.21 s**（含重挂生产表）；冷盘首次仍取决于磁盘寻道。
- 「重新扫描」按钮（reload）强制重读头段并重建缓存；文件增删/改名会让指纹失效自动重扫。
- 只缓存记录元数据（头段/路径），不缓存波形；生产表每次启动仍重新关联。

### 3.34 v0.28.0：历史快慢波先按 .res 带通（2026-12-10）

- 回放历史 MFAST 时，快/慢波不再直接拿原始波形旋转；先按该行 `band_lo–band_hi`
  做 Butterworth 带通（与 MFAST 自己画图时的输入一致），高频毛刺/“太尖锐”消失。
- 原始波形仍保存在 `e_raw/n_raw/z_raw`（质点运动“校正前”页不受影响）。
- 带通失败自动退回原始，不让展示挡住审核。

![历史快慢波（原始，未带通）](docs/images/fs_history_raw.png)
![历史快慢波（按 .res 带通后）](docs/images/fs_history_bandpassed.png)

### 3.35 v0.29.0：快慢波/质点运动对齐 MFAST 出图（2026-12-10）

对照 MFAST 2.2 的 `plot_fs.gmt` / `plot_raw.gmt` / `plot_rt.gmt` 改的：

- **快慢波**：fast 实线、slow 蓝虚线、slow(δt 校正) 浅蓝实线；纵轴用**共同比例因子**
  缩到 ±1（MFAST 的 `.sf/.ss` 就是相对振幅），快慢振幅比保留；窗口内有 S 拾取时画竖虚线。
- **质点运动**：改为 **fast–slow 平面**（x=slow rel. amp., y=fast rel. amp.），与 MFAST `pm/pmc`
  一致；校正前是椭圆/环，校正后应接近直线。
- 历史回放仍按 `.res` 频带带通，和 MFAST 画图输入一致。

![快慢波（MFAST 风格）](docs/images/fs_mfast_style.png)
![质点运动 fast–slow](docs/images/motion_fastslow.png)

### 3.36 v0.30.0：默认隐藏 MFAST 最大 SNR<2 的记录（2026-12-10）

- 左栏新增「隐藏 SNR<2」，**默认勾选**，只影响显示，**不删任何 SAC 文件**。
- 判定依据：有历史测量取所有滤波带最大 SNR；没有测量（MFAST 闸门拒绝）取
  `nograde_diagnosis.tsv` 的 `max_snr`；两者都未知的不隐藏。
- 全量 `cut_m95` 实测：8341 条里隐藏 **1891 条**；勾着去重后显示 3265 个事件。
- 取消勾选立即恢复全部记录；配置项 `hide_snr_below2`。

![默认隐藏 SNR<2（统计条显示隐藏数）](docs/images/gui_snr2_hidden.png)

### 3.37 v0.31.0：快慢波改成 MFAST 上下两幅 + 对齐正确性回归（2026-12-10）

- 「快慢波」页改成 MFAST `plot_fs` 的上下布局：**上=原始（未校正）、下=校正后**，
  共用时间轴；两幅都用同一比例因子归一化到 ±1，零线加粗。
- fast 白实线、slow 蓝虚线；校正后 slow(δt) 浅蓝实线，和 fast 重合即为对齐正确。
- 质点运动标题改为 `setTitle`（不再把 x 轴刻度挤到顶部）；标题「原始/校正后 fast–slow」。
- 历史回放加 **线性去趋势**（对应 MFAST `zdetrend`）；tlag 若出现负值按 90° 模糊翻转。
- 新增回归：用合成 fast/slow 波验证 `_align` 的 φ 旋转方向 + δt 平移方向，
  要求旋转后 fast 与真值相关 >0.999、校正后 slow 与真值相关 >0.995。

![快慢波（上原始 / 下校正）](docs/images/fs_mfast_style.png)
![质点运动 fast–slow](docs/images/motion_fastslow.png)

### 3.38 v0.32.0：代码审查后的正确性/性能修复（2026-12-10）

这轮对核心层和 UI 层做了逐行审查，修的高价值问题：

- **判定 stale 永不复活**：重扫后记录重新出现时，`reviews.stale` 现在会清零；
  rekey 同时迁移 `measurements` / `reviews_history`（原来只搬 reviews，撤销历史丢失）。
- **扫描线程晚到 finished 竞态**：旧线程的 finished 不再清空新扫描的 `_scan_thread`；
  扫描取消异常不再被 `scan_workspace` 吞掉（取消能立即结束）。
- **隐藏 SNR<2 口径**：先按血缘去重选代表，再判断是否隐藏；进度分母改成
  `已判 done/可见行数`，不再用包含隐藏/去重行的总数。
- **判定筛选下双加载**：`_apply_filter(fallback=False)`，判完直接选下一条，
  不再先闪回第一行再跳。
- **测量内存**：`_latest_by_record` 改成有界 LRU（160 条）并在重扫时清空；
  读波形失败时「4 半周期」按钮也会正确禁用。
- **快慢波清空/主题**：`clear_plots` 清 S 线（上下两幅），`restyle` 包含上幅；
  MFAST 重测的 artifacts 补 `s_pick`，S 线不会永远不显示。
- **事件图**：记录坐标缺失时清掉上一条的台站/连线/φ 残留，不再“旧事件贴在新记录上”。
- **标注模式**不再后台跑 EV 测量（省 CPU）。
- **原生 SAC reader** 的 `knetwk` 偏移修正（600 是 kcmpnm，608 才是 knetwk）。
- 缓存写入改唯一临时文件 + `os.replace`，扫描期间数据变动则不写缓存。

### 3.39 v0.32.1：状态条写清「δt / 耗时」，δt 顶到 tlag_max 会警告（2026-12-10）

- `当前显示：… · δt=500 ms · 0.01 s` 里的 `0.01 s` 原来是**测量耗时**，没标签容易误解；
  现在显示 `耗时 0.01 s`。
- EV 的 δt 若 ≥ 0.999×tlag_max（默认 0.5 s），quality 写 `dt_at_maxlag=1`，状态条追加
  `δt 顶到 tlag_max ⚠`：这是搜索边界，多半是伪分裂，不能当真值用。
- 「δt=500 ms」本身是延迟时间；顶到上限时请缩短 tlag max 或换窗/换 MFAST 重测。

### 3.40 v0.33.0：修正快慢波“峰对谷”——慢轴符号与 MFAST 对齐（2026-12-10）

对着 MFAST 的 `.sf/.ss/.ssc` 逐点比对后找到根因：

- MFAST 的慢轴是 **φ−90°（顺时针）**：`slow = N·sinφ − E·cosφ`；
  我们原来用 `E·cosφ − N·sinφ`（φ+90°），两者形状相同但**整体反号**；
- 于是 `slow(t+δt)` 与 fast **反相** ⇒ 校正后图上“波峰对波谷”，看起来像半周期跳跃；
- 而 `.res` 的 φ/δt 本身是对的（`.sf` 与我们的 fast 相关 0.9999）。

修复：`_align` 的慢轴改用 MFAST 口径，并按“校正后与 fast 正相关”自动选慢轴符号
（φ±90° 是轴向自由度，不同解可能落在两支之一）；实测 `slow` 与 MFAST `.ss`
相关 0.9999、`slow(δt)` 与 `.ssc` 相关 0.9995。

同时把历史快慢波的 x 轴改成**绝对时间**（8.0–9.5 s，与 MFAST 一致），
S 拾取竖线终于能落在图内。

![快慢波：校正后峰对峰](docs/images/fs_mfast_style.png)

### 3.41 v0.33.1：用真实 MFAST 输出守住慢轴符号（2026-12-10）

- 新增 `tests/test_mfast_convention.py`：直接读 MFAST 写的 `.sf/.ss/.ssc`，
  断言 `fast~.sf`、`slow~.ss`、`slow(δt)~.ssc` 相关都 >0.99。
  本机没有该数据时 skip；这是防“合成波按自己错误符号构造、测试假通过”的信任补丁。

### 3.42 v0.34.0：默认隐藏所有「无评级」记录（2026-12-10）

- 之前「隐藏 SNR<2」只藏 max SNR<2 的记录；表里仍有 **739 条 2≤SNR<3** 的
  SNR 闸门记录，列里只显示通用「SNR」短码，看起来像“SNR<2 没去掉”。
- 现在 `视图 → 隐藏无评级记录（SNR 闸门等）` **默认勾选**：SNR 闸门 / grader 崩溃 /
  前置拒收（共 3296 条记录）都不进表；取消勾选立即恢复。只影响显示，不删 SAC。
- 无评级短码改成显示实际值（如 `SNR 2.4`），不再只有一个 `SNR` 让人误判。
- 全量实测：8341 条 → 显示 **2480 个去重事件**（A/B/C/D/N 都有），
  统计条写「隐藏SNR<2 1861 · 隐藏无评级 3296」。

## 4. 交互（实际快捷键）

| 键 | 动作 |
|---|---|
| `Space` | 用工具栏选中的内核测量当前窗 |
| `1` / `P` | 合格 |
| `2` / `F` | 不合格 |
| `3` / `U` | 待复核 |
| `4` | 半周期跳跃（波峰与波谷对齐） |
| `←` / `→` | 上一条 / 下一条 |
| `W` | 聚焦测量窗（缩放到窗内） |
| `R` | 重置波形缩放 |
| `Ctrl+S` | （标注模式）保存当前标注 |
| `Ctrl+Z` | （标注模式）撤销上一次标注改动（焦点在文本框时是文本框撤销） |
| 单击波形 | （标注模式）设当前点；`Shift+单击`=B、`Ctrl+单击`=A |
| `←`/`→`（标注） | 微调当前点 ±0.01 s；`Shift` ±0.1 s；`Ctrl` 仍是切记录 |

典型流程：选记录（自动 EV 预览）→ 拖窗 → `Space`（MFAST）→ 看三个页签 → `1/2/3/4` 判定 →
自动跳下一条。一条 10–30 秒。

## 5. 口径与可信度

- **φ**：快轴方位，自正北顺时针。
  - **MFAST 保留原生有符号值（−90…+90）** —— 与生产表 `mfast_ab_measurements.tsv` 的
    `phi_deg` 逐位一致（例：`real BAS 2023.334.16.24.BAS` 是 **−7.0°**）。审核时面板数字可以
    直接和表/论文表格对。
  - EV 快核输出 `[0,180)`（自有约定）。两者相差 180° 是同一个轴（`φ` 与 `φ+180` 等价），
    跨程序/跨统计比较时统一折到 `[0,180)`。
- **测量状态**：`ok / null / no_measure / error / timeout`；MFAST 的 `N` 开头 grade = `null`。
- **MFAST grade**：A/B/C/D/N（来自生产链 grader；A>B>C>D，N=null）。
- **已验证**：
  - EV 内核在合成数据上 φ 中位误差 1.3°、δt 中位误差 1 ms（`tests/test_engines.py`）；
  - GUI 内 MFAST 生产链在真实记录上与历史 tsv 逐字段一致（`scripts/realcheck.py`，φ 差 0.00°、δt 差 0 ms）；
  - demo 记录 EV 恢复 φ=92.5°/δt=350 ms，与真值一致（`scripts/selfcheck.py`）。
- **历史 MFAST 关联**按 `(lineage, station, event)`——`event` 是完整 basename（如 `2023.334.16.24.BAS`），
  不是去掉站码的短名。

### 5.1 生产口径（snrmax=3）与「数字能不能直接对表」

2026-11-16 起，主项目 MFAST 生产口径是 **`snrmax=3`**（MFAST 安装包默认），
生产表 **3638 行**。v0.16 起 GUI 只读这个口径（snr2 已删除）：

| 环节 | 具体做法 | 位置 |
|---|---|---|
| 生产表 | `mfast_in/mfast_ab_measurements.tsv`（3638 行） | `/mnt/wdblue3t/mfast_in/` |
| 生产记录映射 | `results/mfast_review/master_index.tsv` 逐条 → 带频带的 record | `/home/ljl/dsh/dsh_workflow/results/mfast_review/` |
| 逐窗表 | `<record>.clustxy`（13 863 个，71–80 窗/条） | `/mnt/wdblue3t/mfast_in/<血缘>/<STA>/` |
| 全评级 / 无评级 | `mfast_all_grades.tsv`（5045 行）/ `nograde_diagnosis.tsv` | `results/mfast_quality/` |

检查/体检链路：`best_row(rec)` 取生产表那一行 → `ProductionMap` 定位 record/频带/生产窗
（优先 `master_index`，缺失时按 `.res` 的 φ/δt/Dφ/Dδt 反查）→ 读 `.clustxy` 逐窗表。
**不再用重选规则二次挑行**；面板、表格、检查页、体检都显示同一条生产测量。

**锚点记录验收**（`scripts/realcheck.py` 每次跑）：
`real|p1+2|BAS|2023.334.16.24.BAS` → **ACl φ=19.0° δt=55 ms**、生产窗 7.995–9.479 s / 2–3 Hz、
SNR 3.215、lambdamax 23.58；`.clustxy` 同窗 Dφ=24.75°、Dδt=78.75 ms，与生产表**逐位相同**。
MFAST 重跑也复现 19.0°/55 ms（`|Δφ|=0.00°`、`|Δδt|=0.0 ms`）。

> v0.14 及以前的面板数字是 snr2 的 **−7.0°/45 ms**；v0.16 只认 **19.0°/55 ms**
> （`docs/screenshots/real_check.png` 已重出）。

## 6. 架构与扩展

```
swsstudio/
├── config.py            AppConfig：数据根、MFAST/TAUP/SAC 路径、默认窗/频带、主题
├── app.py / __main__.py 入口（--dataset/--screenshot/--quit-after）
├── core/                无 Qt 依赖
│   ├── models.py        Record / Waveform / Measurement / Review，φ 折法与统计
│   ├── sacio.py         SAC 头段原生读（632 B）+ obspy 主路径 + 写盘
│   ├── catalog.py       目录扫描（并发读头段）、历史 MFAST 关联
│   ├── preprocess.py    滤波/窗/SNR/直线度
│   ├── review_store.py  SQLite：records / measurements / reviews + CSV 导出
│   ├── queue.py         核验队列 TSV 载入 / 回写（不覆盖原件）
│   └── engines/         base + registry + ev_fast + mfast
├── ui/                  PySide6 + pyqtgraph
│   ├── main_window.py   主窗（表格/工具栏/快捷键/线程调度）
│   ├── workers.py       MeasureThread / ScanThread
│   ├── theme.py         主题（浅色默认 + 深色）+ QSS/palette
│   └── widgets/         waveform_panel / result_panel
└── tools/make_demo.py   合成 demo 数据（已知 φ/δt，含 manifest.json）
```

- 详细设计：`docs/ARCHITECTURE.md`
- 交互规范：`docs/UX_SPEC.md`
- 插件写法：`docs/PLUGIN.md`（最小示例见 `examples/engines/example_engine.py`）
- 后续规划：`docs/ROADMAP.md`

## 7. 自检与测试

```bash
.venv/bin/python -m pytest -q                 # 245 passed
.venv/bin/python scripts/selfcheck.py         # 离屏截图 + 自动 EV 冒烟（docs/screenshots/）
.venv/bin/python scripts/realcheck.py         # 真实数据 GUI 内 MFAST 验收（与历史 tsv 对比）
.venv/bin/python scripts/scan_bench.py --with-gui-index   # 真实目录扫描性能（含 MFAST 索引）
.venv/bin/python scripts/queue_check.py       # 核验队列与扫描记录的对齐率
```

实测：全库 8341 条记录热缓存 1–2 s / 冷盘 ~27 s；历史 MFAST tsv 索引 3638 键 0.05 s；
MFAST 3–10 s/条；EV 0.01–0.5 s/条。

### 8.1 修复记录

| 版本 | 问题 | 修法 |
|---|---|---|
| v0.10.1 | **右侧面板往左拖被卡住**（右栏最小宽度 ~489 px） | 右栏里长文字标签的 `minimumSizeHint` 把面板顶宽：`header/truth`、操作提示、结果页提示改 `ElideLabel`（最小宽度 0，超宽由 QLabel 裁剪）；标注面板下拉改短文案 + `AdjustToMinimumContentsLengthWithIcon`；A/B 与质量/置信度改各占一行；面板 `minimumSizeHint` 下限 220 px。右栏现在能拖到 ~150 px（测量模式）/ ~236 px（标注模式） |

## 8. 已知限制

- **显示与测量口径**：波形页可切「显示滤波后」；测量始终使用滤波后数据。质点运动按当前测量 φ/δt
  旋转+时移，**假设单层水平各向异性**——真实多层/倾斜情形下「校正后应为直线」只是近似。
- **MFAST 慢**：3–10 s/条（含拷贝与 TauP），批量筛查建议先用 EV 预览、只对候选记录跑 MFAST。
- ~~**表格未虚拟化**~~：v0.13 已换成 `QTableView + QAbstractTableModel`（模型只装可见行），
  实测 8341 行：填充 1.3–1.7 s、过滤 46–63 ms、去重切换 0.28 s；列宽固定（不再逐格量宽）。
- **去重会隐藏血缘副本**：默认只显示 `real` 血缘那条；要比较三份血缘请取消「血缘去重」勾选
  （或用队列 tooltip 里的「同事件 N 条血缘」对照）。
- **MFAST 的 grader 退出码**不可靠（「no good filter found」但产物已生成）——引擎以 `*.fb*.e` 产物为准。
- 数据目录**只读**：程序不会写 `/mnt/wdblue3t`；MFAST 在 `~/.cache/swsstudio/` 做真拷贝。
- ⚠ **PySide6 6.9.2 的 `QComboBox.findData` 对模块级常量 tuple 会返回 -1**（字面量 tuple 正常）
  ⇒ 频带下拉一律用「遍历 `itemData` 比对」的下标法，别用 `findData((lo, hi))`（已在代码里标注）。
- 已在 X11/离屏（offscreen）验证；Wayland 与高 DPI 缩放未系统测试。
- ⚠ **EV 快核对窗长敏感**：窗太短（重叠样点不足 25 % 或 < 20 点）会**直接报错**而不是给一个
  假 δt；MFAST 不受影响（它自己搜窗，与我们传的窗无关）。
- ⚠ **带通失败不再静默降级**：频带非法或数据太短时测量会变成 error（原来会在未滤波数据上出结果）。

### 3.2 评级筛选与人眼核算 C/D（v0.6）

「MFAST」列现在读**全评级表** `results/mfast_quality/mfast_all_grades.tsv`（由
`dsh_workflow/scripts/mfast_all_grades_tsv.py` 从 MFAST **主 summ** 生成，含 A/B/C/D/N），
不再只有 AB 级：

| 评级下拉 | 含义 | 全库（去重后可见） |
|---|---|---|
| 评级：全部 | 不筛 | 4214 |
| 评级：仅 A+B | 主口径 | 1920 |
| **评级：仅 C+D（待人眼核算）** | **有分裂解但质量不合格** | **225** |
| 评级：仅 N（null 测量） | φ 与入射偏振夹角不在 20–70°，平面上无可观测分裂 | 473 |
| 评级：非 AB（C/D/N） | 需要人眼看的那批 | 698 |

评级串读法：`ACl` = A 级 + cluster grade；`N` 前缀 = **null 测量**（统计时必须剔除）。

### 3.3 「MFAST」列显示「—」是什么意思（无评级成因）

历史 MFAST 没出测量的记录，该列**直接写短码**并染色（`SNR<3` 橙 / `崩` 红 / `拒` 灰），
**鼠标悬停**看 tooltip 给出逐条成因与最大 SNR
（数据源：主项目 `results/mfast_quality/nograde_diagnosis.tsv`）：

| 单元格短码 / tooltip 里的原因 | 条数 | 机制 |
|---|---|---|
| `SNR<3`（SNR 闸门） | 3245 | 所有候选滤波带 SNR < 3 ⇒ MFAST 打印 `no good filter found` ⇒ 连 `.fb` 都没有 |
| `崩`（测量阶段崩溃） | 21 | `zgrade_mfm.f:44` 越界（真 bug，可打补丁捡回） |
| `拒`（前置检查拒绝） | 30 | `.reject`（多为缺 Z 分量） |

左侧「无评级原因▾」下拉可**只看**某一类（SNR 闸门 / 测量崩溃 / 前置拒绝 / 有评级）。

⇒ 「—」**不是 GUI 漏读**，是 MFAST 当时确实没测出来（详见 `docs/stage/4_mfast.md`
「2026-11-12：「没有评级」是怎么来的」节）。

### 3.4 v0.7 新增的三件事（双击设窗 / 设置自动保存 / 导出当前视图）

| 功能 | 怎么用 | 说明 |
|---|---|---|
| **双击设窗** | 在波形区**双击** | 无修饰=挪离点击处最近的那条边；`Shift`+双击=窗终点；`Ctrl`+双击=窗起点。改完立即重测 |
| **设置自动保存** | 改频带 / tlag / 切数据集 / 载入队列即自动保存 | 写 `~/.config/swsstudio/config.json`；菜单「文件 → 保存当前设置」手动存一次；关窗时也存一次 |
| **导出当前视图** | 菜单「文件 → 导出当前视图 CSV…」 | **只导当前看得见的行**（过滤+去重之后），列含：record_id / 台站 / 事件 / 期 / 血缘 / S 拾取 / 历史评级与 φ,δt / 无评级原因 / 判定 / 备注 / 当前测量的内核,状态,φ,δt,窗,频带,耗时 |

⚠ 自检脚本用**临时数据库**时，配置文件会写到临时目录旁边，**不会**覆盖你的
`~/.config/swsstudio/config.json`（v0.7 修掉的坑，见 §8.2）。

### 3.5 标注模式（v0.9，给「选窗模型」造训练数据）

工具栏1 的「**模式**」下拉切到「**标注**」，右侧波形区下方出现标注面板。
用途：把「测量窗应该取在哪」的人工判断导出成表，供外部训练/统计。

- **三种标注口径**（面板「标签类型」）：
  - `快波起跳/慢波起跳`（默认，首选）：标**快波起跳 A** 与**慢波起跳 B**（= `t_fast` / `t_slow`），
    派生窗 = `[A − margin, B + margin]`（margin 默认 0.10 s，可改）；
  - `直达 S 能量簇起止`（`energy_span`）：标 S 能量包起止，派生窗 = `[A, B]`（不加 margin）；
  - `窗起/窗止`（`window_best`）：看不出分裂、只标一个最佳窗，派生窗 = `[A, B]`。
  ⇒ **不要**以「能复现 MFAST 的 φ」为目标调窗（同窗换内核 φ 就差 20° 中位，标签噪声比目标量还大）。
- **点击标点**：单击波形设**当前点**（面板「当前点 A/B」切换）；`Shift+单击` 强制设 B，
  `Ctrl+单击` 强制设 A；**`f` 键在快/慢波之间切换当前待标点**。
  `←/→` 微调当前点 ±0.01 s，`Shift+←/→` ±0.1 s，`Ctrl+←/→` 照旧切记录。
  数值也能直接在 `A (s)` / `B (s)` 里键入（**秒，相对文件起点**，与工具栏窗 spin 同口径）。
- **保存**：`保存标注`（`Ctrl+S`）写入同一个 SQLite 的 `annotations` 表。
  该表是**追加式**：同一记录改标/清除都写新行、保留全部历史，训练取 `updated_at` 最新一条。
  `撤销`（`Ctrl+Z`）回退上一次改动；`清除标注` 追加一条 `decision='cleared'`（不导出）。
- **记录级质量**：面板「记录级质量」下拉 `good` / `weak` / `null` / `unusable` +
  「分裂置信度」1–5；只判质量不标点也能保存导出（每条记录一行）。
  判据见 [docs/ANNOTATION_SPEC.md](docs/ANNOTATION_SPEC.md) §4。
- **质量标记**：面板「判定」下拉 `可用` / `不可用（null）` / `存疑` / `无有效 S（排除）`
  ⇒ 对应 `ok/null/unsure/no_s`；`null`、`no_s` 行**照样导出**（训练侧单独分桶），
  且都不派生窗。记录没有 S 拾取时界面会提示，别硬凑窗。
- **导出**：菜单「**文件 → 导出标注 CSV…（全部）**」或「**（当前目录）**」，
  一行一条记录、23 列（表头 = 表列名；含 `record_id_short` 短 id 便于 join），字段与口径见
  [docs/ANNOTATION_CONTRACT.md](docs/ANNOTATION_CONTRACT.md) §6，
  给训练脚本的用法见 [docs/ANNOTATION_SPEC.md](docs/ANNOTATION_SPEC.md)。
- **单条 SAC**：菜单「文件 → 打开单条 SAC…」可直接标一个不在扫描目录里的记录
  （`record_id` 用 `single|<期次>|<台站>|<basename>`）。
- ⚠ **扫描总根**（`/mnt/wdblue3t/cut_m95`）才能得到带长血缘目录的 `record_id`
  （`real_std_m95|p1+2|<台站>|<basename>`）；扫子目录时 GUI 内是 `na|na|…`。
- ⚠ **历史 MFAST 有两套值**：生产 AB 表 `mfast_ab_measurements.tsv` 与
  全评级表 `mfast_all_grades.tsv` 对同一记录可能给出不同 φ
  （实测 3859 条双来源记录中 **15.4 % 差 >10°**、p90 23°、最大 90°；
  例：`real|p1+2|BAS|2023.334.16.24.BAS` 为 −7.0° vs +19.0°）。
  标题里的「历史 MFAST」取评级最高的那条，**不是唯一真值**；`scripts/realcheck.py`
  改成了「本次测量是否复现**任意一条**历史值」的判据。

### 3.6 核对 MFAST 到底测了哪一段（橙色虚线带）

工具栏的「窗」**不约束 MFAST**——MFAST 只拿 S 拾取，然后**自己**搜窗（实测传 1.3–2.5 s
不同窗，φ/δt 完全一样）。它真正用的窗写在 `*.res` 里（`wbeg/wend`）：
中位 **S−1.10 … S+0.61 s（长 1.63 s）**，p10–p90 起点 −1.10…−0.50、终点 +0.38…+1.13。

GUI 跑完 MFAST 后会把**每个滤波带的自选窗**画成**橙色虚线带**（波形顶部有说明），
底部提示条同时给出「带号 + 窗区间 + φ/δt」。核对方式：

1. 橙色带里的快慢波分离是否真的看得清（看不清 ⇒ 该测量不可信，标 `null`/`unusable`）；
2. 多个滤波带（`.fb1/.fb2/.fb3`）的带位置/φ 是否一致（差很多 ⇒ 对该记录存疑）；
3. 「快慢波」页签里 fast/slow 在窗内的对齐情况，以及「质点运动」校正后是否趋近直线。

⚠ 历史 MFAST（来自 tsv）没有窗信息 ⇒ 不画带；只有**本机跑过**的测量才有。

### 3.7 显示的到底是 EV 还是 MFAST？

**默认看到的是 EV 快核（预览）**，不是 MFAST。原因：选中记录会自动跑一次 EV（约 0.01 s）
供快速预览；MFAST 一条要 3–10 s，不适合每次切换都跑。

怎么分辨：
- 右侧页签上方那行「当前显示：…」——`EV 快核（预览）` 或 `MFAST 生产链 · gradepick_fb · 评级 ACl`；
- 底部状态栏「完成：…」也带内核名；
- 记录表 `φ/δt` 两列是**历史 MFAST**（tsv），不是当前这次测量；
- 「测量」页签逐行列出每次测量（内核 / 口径 / 状态 / φ / δt / 评级 / 耗时）。

要 MFAST 结果：按 **`Ctrl+M`**（或选内核→「测量」/Space），约 3–10 s/条，完成后显示来源会切成
`MFAST 生产链`，波形上同时出现它的自选窗（见 §3.6）。
⚠ EV 与 MFAST **不可互相当真值**：同一条记录实测 φ 差可达 90°/180°（窗与滤波带不同、SC91 单窗 vs
多带聚类），EV 只用来快速判断「这段波形有没有分裂」。

### 3.8 审核 MFAST 结果（不用重跑）

生产跑过的记录，MFAST 的窗、滤波带、φ、δt、评级都留在
`/mnt/wdblue3t/mfast_in/<血缘>/<STA>/*.res` 里。GUI 选中记录时会**直接把这些读出来**画在界面上：

- 波形上橙色虚线带 = MFAST 当时用的窗；
- 页签上方「当前显示：MFAST 生产链 · 历史 .res · 评级 ACl · φ=19.0° · δt=55 ms」；
- 「测量」页签逐带列出（可有多条滤波带，A 级排最前）；
- 质点运动 / 快慢波用它的 φ/δt 现算（纯线性代数，**不跑程序**，每条 2–4 ms）。

⇒ 审核是**瞬时**的，可以连续刷记录。要验证可重复性/换参数，按 `Ctrl+M` 用当前窗重跑一次
（3–10 s），结果会作为新的一行并列显示。

有历史结果时**不会**再自动跑 EV 预览（否则会把 MFAST 结果顶掉）；想看 EV 就手动测量时选 EV。

### 3.9 主题（浅色默认 / 深色可选）

默认**浅色（白底）**；菜单「**视图 → 主题 → 浅色（白底）/ 深色**」即时切换（不用重启），
设置写进 `~/.config/swsstudio/config.json` 的 `theme`，下次启动沿用。
pyqtgraph 画布（波形 / 质点运动 / 快慢波 / 目标函数）会跟着重上色；
若你在 `config.json` 里手动改 `theme`，坏值会回落到浅色。

### 3.10 拿本工具**审批** MFAST 结果（与主项目核验表对接）

主项目已经备好人眼核验材料（`/home/ljl/dsh/dsh_workflow/results/mfast_review/`：
逐条表 `master_index.tsv` 3638 条、去重表 `review_index.tsv` 1875 条、645 页画廊 PNG）。
本工具可以把「看图打勾」换成「**看波形 + 实时复算 + 判定**」，流程如下：

| 步骤 | 操作 | 结果 |
|---|---|---|
| 1 | 菜单「文件 → **载入核验队列 TSV…**」选 `results/mfast_review/review_index.tsv` | 1875 条全部对到当前扫描记录（实测 1875/1875；去重 1809 条），自动只显示队列内记录 |
| 2 | 逐条看：波形（可双击设窗）、橙色带 = MFAST 自选窗、页签顶部「当前显示：MFAST 生产链 · 历史 .res · 评级 XCl · φ=… · δt=…」 | 不用重跑 MFAST，2–4 ms 出结果 |
| 3 | `1`=合格 / `2`=不合格 / `3`=待复核（自动跳下一条待判） | 判定写进 `~/.config/swsstudio/review.sqlite` |
| 4 | 菜单「文件 → **导出核验结果 TSV…**」 | 另存 `<名字>.reviewed.tsv`（**原件不动**），`review` 列填 `ok` / `bad` / `unsure`；导出后会弹出**回填命令**（可一键复制） |
| 5 | 在主项目跑回填 + 重算（命令见弹窗） | `results/mfast_review/*.tsv` 的 `review` 列被填上（**只填空位、绝不覆盖已有判定**，写前自动 `.bak` 备份），并重算 φ 场统计 |

第 5 步的命令（= 弹窗里那一行）：

```bash
cd /home/ljl/dsh/dsh_workflow && python3 scripts/mfast_review_apply.py \
    --from <你导出的>.reviewed.tsv --recompute
```


> **队列文件有两种，用途不同**：
> `priority_queue.tsv`（3638 条逐条，带 `_queue` 优先标记与 `phi_cluster` 聚类值）
> 与 `review_index.tsv`（1875 条去重，**没有 `_period` 列**、列名是 `grade/phi_deg/page/…`）。
> GUI 两者都能载入：缺期次时按 **(血缘, 台站, 事件)** 反查（实测 1875/1875 全对上），
> tooltip 也自动切到审核表的列名。自检：`make queue-check`（默认检查这两张表）。

⚠ 三条口径：

- **待复核（`unsure`）不算「已认可」**：主项目 `mfast_review_recompute.py` 已改成四桶
  （`ok` / `bad` / `unsure` / 未看），组内优先级 `BAD > OK > UNSURE > 未看`；
  `unsure` 保留在统计里但单独计数（旧版逻辑会把任何非空非 BAD 的值当 OK）。
- 同一事件的**不同定位血缘**是三个样本（波形字节不同、S 拾取差 ~36 ms），GUI 判定**按组一起写**，
  但**只有一条真值**（即你看到的那条波形）⇒ 判坏请在**你确认的那条**上打标，其余自动跟随。
- 画廊 PNG 与本工具是**两套材料**：画廊每页 8 条（快/慢波小图），本工具给的是**完整三分量波形 +
  可交互窗 + 实时复算**。两者可以混用，但 `review` 列只有一份。

### 8.1 修复记录（用户实测反馈）

| 版本 | 症状 | 根因 | 修法 |
|---|---|---|---|
| **v0.12.0** | **① 关窗直接崩（SIGABRT / 退出码 134）**；② 备注框里按空格/1 会被当成「测量 / 判合格」；③ 波形页「标注」列永远显示「—」；④ ←/→ 会跳到被过滤隐藏的行；⑤ 标注模式下双击会同时改窗 + 跑 EV + 多落一个标注点；⑥ 改了质量后 Ctrl+Z 撤销不生效；⑦ EV 在短窗上可能给出「δt 顶到 tlag_max」的假分裂；⑧ 带通失败时仍照样出结果；⑨ 面板 φ/δt 与生产表在 136/4837 条上对不上；⑩ 换数据根后旧判定静默消失 | 四路独立 code review（数学/口径、数据/性能、UI、标注/队列）共 50+ 条 | ① 关窗先 `requestInterruption`+`wait` 两个线程（线程 run 里查中断）；② 快捷键全部挪进 app 级事件过滤器，输入框/spin 焦点时放行；③ 标注列改用长 id（`_anno_key`）；④ ←/→ 跳过隐藏行、无可见行时清空当前；⑤ 标注模式双击只改窗、不自动测量，单/双击用 200 ms 延迟区分；⑥ 撤销比对全字段；⑦ EV 强制保留最小重叠样点，不够就报错并给 `underdetermined` 标志；⑧ 带通失败**抛错**不再静默降级；⑨ 排序统一用生产重选规则（AB 同级 → SNR → \|Dfast\|），全库 4837 条与生产表逐位一致；⑩ 判定加稳定键 + stale 标记 + 归档表（换根不丢、不删） |
| v0.11.7 | 审核面板的 φ/δt 与主项目生产表对不上（同一个轴差 180°）；同一记录重跑后只剩 −8.0°，生产表那条 −7.0° 没了 | ① `_parse_res`/`_to_measurements` 把 φ 折了 180；② `_run_chain` 重新 `AppConfig.load()` 读用户 config.json，snrmax=2 的 shim 不保证生效；③ `_merge_rows` 按 `(engine,variant,mode,grade)` 逐行合并，两条同为 ACl 的行互相覆盖 | ① φ 保留 MFAST 原生有符号（与生产表逐位一致）；② 环境改用引擎自身 config（含 `mfast_config_shim`）；③ 合并改为**按批次替换**（新批次有成功行才清旧批次同槽位） |
| v0.2 | `--dataset config` 仍是 demo 数据 | `MainWindow.__init__` 写死 `load_dataset("demo")` | 构造参数 `dataset=`，app.py 传入 |
| v0.2 | 真实目录 16682 条、每条重复两遍 | 默认数据根含 `mfast_in`（MFAST 改写过的拷贝） | 数据根只留 `cut_m95` |
| v0.2 | selfcheck 报「demo 记录数: 0」 | 扫描线程未完成就打印行数 | 先等 `current is not None` |
| **v0.5.1** | 去重后统计条仍写「共 8341 条」，被误判为没去重 | 统计条只报总数 | 统计条改为「共 N 条 · 显示 M 条（血缘去重后 G 个事件）」，过滤/去重后实时刷新 |
| **v0.5** | **「快慢波 / 质点运动 / 目标函数」三页全空** | 测量进行中换记录时 `run_measure()` 直接丢弃请求，新记录永远没有测量；MFAST 失败还会覆盖掉之前成功的 EV 结果 | 忙时置 `_auto_pending`，线程结束由 `_maybe_auto_measure()` 补测；测量按 `(engine,variant,mode,grade)` 合并保留；页签加空白原因提示 |
| **v0.7.1** | 过滤/去重后右侧面板仍停在**已被隐藏**的记录上（标题里的「历史 MFAST」与表格可见行的评级对不上） | 过滤只改行的隐藏状态，没有同步当前选择 | 新增 `_ensure_current_visible()`：当前行被隐藏时自动切到第一条可见记录 |
| **v0.11.5** | ① 空目录扫描后 `current` 仍指向旧数据集的记录（判定/测量会写错行）；② 窗起止 spin 里按 ←/→ 会切记录；③ `load_dataset(kind)` 忽略参数、总按下拉框扫；④ 队列无 `_queue` 列时「只看 QUEUE 优先」把表筛成 0 条；⑤ 保存设置时把当前窗写进默认窗（pre/post 写反 ⇒ pre 恒 0，用户配置被改成 0.0）；⑥ 8341 行下过滤框每字符 130–250 ms 卡顿 | ① 空结果清空 current/面板并提示；② 事件过滤器在输入框/spin 里放行方向键；③ `load_dataset` 按参数分派；④ 无优先标记时禁用该勾选并说明；⑤ 不再自动收集窗（改成菜单「把当前窗设为默认窗」显式动作），并修正 pre 方向（`s_pick − s0`）；⑥ 过滤去抖 180 ms + 预计算评级/原因/组数缓存 ⇒ 35–47 ms |
| **v0.11.2** | 整个窗口「左右拉不动」，只能维持在 ~1250 px 宽；统计条一行 160+ 字符 | ① 统计条/状态栏是普通 `QLabel`，`minimumSizeHint` = 整行文字宽；② 两行工具栏的下拉框按最长条目撑最小宽（169/164/163 px），合计把窗口最小宽度顶到 1245 px | 统计条/状态栏改 `ElideLabel`（最小宽 0，全文进 tooltip）+ 统计文案压缩成紧凑格式（`无评级 SNR2272 崩16 拒30`）+ 下拉 `AdjustToMinimumContentsLength` 收窄 + 按钮文案缩短 ⇒ **窗口最小宽度 1245 → 974 px**，并有回归测试守护 |
| **v0.10.1** | 右侧面板往左拖到一半就卡住，拉不窄 | 三个原因叠加：① 标题/真值/提示都是普通 QLabel，`minimumSizeHint` = 整行文字宽；② 可换行标签在窄宽下「换行更多 → 需要更多高度 → Qt 反加宽」，形成反馈环；③ 标注面板的「记录级质量」下拉项带整句判据，把 `QComboBox` 最小宽撑到 300+ px | 新增 `ElideLabel`（最小宽 0、不改写文本、完整文字进 tooltip）+ 下拉收短文案 + 面板行重排 + `splitter` 拉伸因子；右栏现在可压到 150 px（测量）/ 236 px（标注），并有回归测试守护 |
| **v0.7** | 自检脚本跑完后，用户的 `~/.config/swsstudio/config.json` 被写成临时路径（db_path 指向 `/tmp/...`、data_roots 变成单条 lineage） | `AppConfig.save()` 永远写默认路径 | 配置文件**跟数据库同目录**（`AppConfig.config_path`），临时库 ⇒ 临时配置；已恢复被覆盖的用户配置 |

**怎么判断自己是否中招**：状态栏若停在上一条记录的进度（如「快速 EV: 完成 (95%)」）而右侧三页空白，
就是该 bug（v0.4 及以前）。v0.5 起会在状态栏提示「（…的测量已完成，正在补测当前记录）」并自动补测。

## 9. 数据安全

- 原始 SAC：只读打开；所有测量在内存/缓存目录进行；MFAST 输入为真拷贝（`shutil.copy2`）。
- 评审库：`~/.config/swsstudio/review.sqlite`（可配置）；`docs/` 与 `demo_data/` 进 git，
  `docs/screenshots/` 为自检产物（可复现，故提交）。
- 本工具不替代生产管线：**默认 MFAST 口径 = 生产 `gradepick_fb`**，结果仅供人工筛查与复核。

## 10. 引用

- Silver, P.G. & Chan, W.W. (1991). Shear wave splitting and subcontinental mantle deformation. *JGR*.
- Savage, M.K., Wessel, A., Teanby, N.A. & Hurst, A.W. (2010). Automatic measurement of shear wave
  splitting and applications to time varying anisotropy at Mt. Ruapehu volcano, New Zealand. *JGR* 115(B12), B12321, doi:10.1029/2010JB007722.
- 本项目测量口径与背景：`/home/ljl/dsh/dsh_workflow/docs/stage/4_mfast.md`、
  `docs/stage/azimuth_sws_cross_benchmark.md`（6 程序对比）。

## 11. 与另一套工作台的关系（`apps/sws_split_gui`）

`/home/ljl/dsh/dsh_workflow/apps/sws_split_gui/`（PyQt5，随 dsh_workflow 仓库）是**更早**的
人眼复核工作台：纯 SC91 + 多窗聚类、δ 方位角校正联动、`review TSV` 回写（另存 `*.reviewed.tsv`）。
本项目（SWS Studio）是重写的版本，差异：

| | SWS Studio（本项目） | `apps/sws_split_gui` |
|---|---|---|
| 测量内核 | **MFAST 生产链**（gradepick_fb）+ EV 快核 | 纯 SC91 + 多窗聚类（无 MFAST） |
| 判定存储 | SQLite（`~/.config/swsstudio/review.sqlite`） | TSV 索引表（另存，不覆盖原件） |
| 方位角 δ | 不做 | 读 `results/azimuth_correction`，φ_corr=(φ+δ) mod 180 |
| 依赖 | 独立 venv（PySide6 6.9.2） | 用系统 python3 + PyQt5，零新依赖 |
| 仓库 | `/home/ljl/wkflow/sws_gui`（独立 git） | dsh_workflow 内 |

两套**互不覆盖**、结论口径不同（MFAST 口径 vs 纯 SC91 口径）。生产结论以 MFAST 口径为准，
`apps/sws_split_gui` 适合做 δ 校正后的快速复核。

---

**版本**：v0.34.0（2026-12-10）· 作者：ljl + DSH agent · 许可：私有项目（内部使用，见 [LICENSE](LICENSE)）

数据来源与第三方许可见 [NOTICE.md](NOTICE.md)。
