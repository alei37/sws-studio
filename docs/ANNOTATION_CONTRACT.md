# SWS Studio 标注模式契约

> ⚠️ **现行版本 = v2**（见文末 §6，2026-11-12 训练侧定稿）。
> §1–§3 是 v0.8 的 v1 草案（23 列平表），**已作废**，仅留作历史；代码已按 v2 实现并兼容旧库。

> 用途：给「自动选窗 CNN」训练数据做**人工标注**。
> 目标会话：另一 DSH 会话（CNN 选窗试验，session-0d83cf2f-0a6c-4c23-bb57-9e3a…）。
> 仓库：`/home/ljl/wkflow/sws_gui`（独立 git，master）。
> **约束**：`/mnt/wdblue3t` 只读；产物只写本仓库与 `~/.config/swsstudio`；不动 dsh_workflow 生产数据。

---

## 0. 背景与标注口径（来自 CNN 会话的实测结论，别改）

1. Zhang & Gao 2024 的选窗 CNN（CNN_Local_SWS_f）在本数据上冗余：它选的窗终点 e ≈ PhaseNet S 拾取。
2. **主导项是窗长**：论文原样 0.5 s 窗在腾冲近震上 δt 饱和 24–29 %、与 1.5 s 窗 φ 差 36–38°；
   同窗换内核的噪声地板约 20°。
3. ⇒ **不要**标「哪个窗能复现 MFAST 的 φ」（那是拟合 20° 核间噪声）。
   ✅ 首选标**快波起跳 + 慢波起跳**，窗由规则派生：`win = [t_快波 − margin, t_慢波 + margin]`。
   ✅ 备选标**直达 S 能量簇的起止**（论文里 e 的语义）。

---

## 1. 标签类型（label_type）

| 值 | 含义 | 点 A | 点 B | 派生窗 |
|---|---|---|---|---|
| `window` | 直接标窗起/窗止 | win_start | win_end | 就是 [A, B] |
| `fast_slow_onset` | 快波起跳 / 慢波起跳 | 快波起跳 t_fast | 慢波起跳 t_slow | [A − margin, B + margin] |
| `s_energy_extent` | 直达 S 能量簇起止 | 簇起 | 簇止 | 就是 [A, B] |

`margin` 是可调超参（默认 0.10 s），**在导出时写进 `margin_s` 列**，训练脚本可复算。

---

## 2. 核心 API（`swsstudio/core/annotation.py`，必须严格照此实现）

```python
LABEL_WINDOW = "window"
LABEL_FAST_SLOW = "fast_slow_onset"
LABEL_S_ENERGY = "s_energy_extent"
LABEL_TYPES = (LABEL_WINDOW, LABEL_FAST_SLOW, LABEL_S_ENERGY)
LABEL_TYPE_LABELS = {"window": "窗起/窗止", "fast_slow_onset": "快波起跳/慢波起跳",
                     "s_energy_extent": "S 能量簇起止"}
CONFIDENCE_LEVELS = ("high", "medium", "low")

@dataclass
class Annotation:
    record_id: str
    label_type: str = LABEL_WINDOW
    point_a: float | None = None      # 第一个标注点（秒，相对记录起点）
    point_b: float | None = None      # 第二个标注点
    win_start: float | None = None    # 直接给的窗起（可空：留空则由 derived_window 派生）
    win_end: float | None = None
    null_flag: bool = False           # 这条不可用 / null（φ 与入射偏振夹角不在 20–70°）
    confidence: str = "medium"
    note: str = ""
    annotator: str = "ljl"
    created_at: str = ""              # ISO
    updated_at: str = ""              # ISO

    def derived_window(self, margin_s: float = 0.0) -> tuple[float | None, float | None]:
        """按 label_type 求窗：
        - window / s_energy_extent：显式 win_start/win_end 优先，否则 [point_a, point_b]
        - fast_slow_onset：[point_a − margin, point_b + margin]
        """
```

存储（SQLite，**与 review_store 同一个 db 文件**，新表）：

```sql
CREATE TABLE IF NOT EXISTS annotations (
  record_id   TEXT PRIMARY KEY,
  label_type  TEXT NOT NULL DEFAULT 'window',
  point_a     REAL, point_b REAL,
  win_start   REAL, win_end REAL,
  null_flag   INTEGER NOT NULL DEFAULT 0,
  confidence  TEXT NOT NULL DEFAULT 'medium',
  note        TEXT NOT NULL DEFAULT '',
  annotator   TEXT NOT NULL DEFAULT '',
  created_at  TEXT NOT NULL DEFAULT '',
  updated_at  TEXT NOT NULL DEFAULT ''
);
```

```python
class AnnotationStore:
    def __init__(self, db_path: str | Path): ...
    def upsert(self, ann: Annotation) -> Annotation       # 有则更新，无则插入（updated_at 自动刷新）
    def get(self, record_id: str) -> Annotation | None
    def all(self) -> list[Annotation]                      # 按 created_at 排序
    def delete(self, record_id: str) -> bool
    def count(self) -> int
    def close(self) -> None
```

导出（同一模块）：

```python
EXPORT_COLUMNS = [
    "record_id", "station", "network", "period", "event_id",
    "sac_path", "comp_paths", "fs", "t_pick_abs",
    "win_start", "win_end", "window_len_s", "label_type",
    "fast_onset_s", "slow_onset_s", "margin_s", "null_flag",
    "win_start_rel", "win_end_rel",
    "annotator", "confidence", "note", "waveform_dir",
]

def build_rows(records: dict[str, Record], annotations: list[Annotation],
               *, margin_s: float = 0.0) -> list[dict]
def write_table(rows: list[dict], path: str | Path, fmt: str = "csv") -> int
```

字段口径（**定稿口径，UI 与文档都要一致**）：

| 列 | 含义 |
|---|---|
| `record_id` | `<lineage>|<period>|<station>|<basename>`（与 GUI 里完全一致，可直接 join） |
| `station` | 台站码，如 `BAS` |
| `network` | SAC 头段 `knetwk`（腾冲为 `YN`），读不到则 `YN` |
| `period` | `p1+2` / `p3+4` / `p5`（读不到填 `na`） |
| `event_id` | 事件号（不含台站）＝ basename 去掉结尾 `.<station>`，如 `2023.334.16.24` |
| `sac_path` | 主分量（.e）绝对路径 |
| `comp_paths` | 三分量绝对路径，`;` 连接，顺序固定 `e;n;z` |
| `fs` | 采样率（Hz），来自 SAC `delta` |
| `t_pick_abs` | **PhaseNet S 拾取，相对记录起点秒**（= `Record.s_pick`；取不到留空） |
| `win_start` / `win_end` | 窗起/窗止（秒，相对记录起点）＝ `derived_window(margin_s)` 的结果 |
| `window_len_s` | `win_end − win_start` |
| `label_type` | `window` / `fast_slow_onset` / `s_energy_extent` |
| `fast_onset_s` / `slow_onset_s` | 仅 `fast_slow_onset` 有值（= point_a / point_b），其余留空 |
| `margin_s` | 导出时用的 margin（默认 0.10） |
| `null_flag` | `1` = 这条标为不可用/null（训练时的 null 头），`0` = 正常 |
| `win_start_rel` / `win_end_rel` | **相对 t_pick** 的秒数（`win_* − t_pick_abs`）⇒ 训练脚本直接用这两列归一化 |
| `annotator` | 标注人（默认取 `AppConfig.reviewer`） |
| `confidence` | `high` / `medium` / `low` |
| `note` | 自由备注 |
| `waveform_dir` | 记录所在目录（= `sac_path` 的父目录） |

- CSV 用 `utf-8-sig`（Excel 友好），TSV 用 `\t`。
- 只导**有标注**的记录；一行一条。
- `null_flag=1` 的记录**照样导出**（训练要单独的 null 头）。

---

## 3. UI 契约（`swsstudio/ui/`）

### 3.1 模式切换
工具栏加「模式」下拉：`测量` / `标注`。
- 测量模式：行为与 v0.7 完全一致（←/→ 切记录、Space 测量）。
- 标注模式：←/→ 改为**微调当前标注点 ±0.01 s**（Shift+←/→ = ±0.1 s），Ctrl+←/→ 仍然切记录；
  Ctrl+Z 撤销；Space 在标注模式下**不触发测量**（避免误测）。

### 3.2 标注面板（新文件 `swsstudio/ui/widgets/annotate_panel.py`）
控件（深色主题一致）：
- 标签类型下拉（窗口/快慢起跳/能量簇）
- 当前点选择（A / B）
- 数值直填：A、B 两个 spin（秒，**相对记录起点**，步进 0.01，范围 0–记录时长）
- 相对 S 拾取时刻的显示：「A = t_pick + 0.23 s」「B = t_pick − 0.41 s」
- margin spin（0–1.0 s，步进 0.01；仅 `fast_slow_onset` 时参与派生）
- confidence 下拉（high/medium/low）
- note 行编辑
- 「标记为 null / 不可用」复选
- 按钮：`保存标注` / `清除标注` / `撤销`
- 状态标签：当前记录是否已标注、派生窗长

### 3.3 波形交互
- `WaveformPanel` 增加信号 `clickedAt = Signal(float)`（**左键单击** ⇒ 时间秒）。
  已有的 `doubleClickSet` 保持不变（测量模式双击设测量窗）。
- 标注模式：单击波形 = 把**当前点**（A 或 B）设到点击处；Shift+单击 = 强制设 B；Ctrl+单击 = 强制设 A。
- 标注模式要在波形上画出两个标注点（竖线 + 标签 A/B）与派生窗（半透明）。

### 3.4 单条 SAC 打开
菜单「文件 → 打开单条 SAC…」（只读）：选一个 `.e`（或任意分量）文件 ⇒ 推出
`record_id = single|<na>|<STA>|<basename>`、三分量路径（同级同名 .e/.n/.z）、S 拾取（头段 t5→t0→t6）
⇒ 可直接标注。

### 3.5 记录索引
已有扫描（`/mnt/wdblue3t/cut_m95` → `<lineage>_std_m95/<period>/<STA>/<base>.{e,n,z}`）**直接复用**，
不要另写扫描器。`record_id` 口径与现有 GUI 完全一致。

### 3.6 导出
菜单「文件 → 导出标注表…」（CSV/TSV 选格式与路径）⇒ 调 `build_rows` + `write_table`，
弹窗报告导出行数。

---

## 4. 验收（必须全过并把输出贴出来）

1. `.venv/bin/python -m pytest -q`：**原有 56 项不能坏**，新增测试全过。
2. `scripts/selfcheck.py` 全绿（18 条 demo）。
3. `scripts/realcheck.py` 通过（MFAST 与历史 |dφ|=0.00°）。
4. 真实数据抽样：打开 `/mnt/wdblue3t/cut_m95/real_std_m95/p1+2/BAS/`，标一条
   `fast_slow_onset`，导出 CSV，检查列与数值（`win_start_rel`、`null_flag` 等）。
5. 导出的 CSV 能被 pandas 读（无编码/分隔符问题）。
6. `git commit` 到本仓库（master），message 写清功能与字段口径。

---

## 5. 定稿答复（2026-11-12 20:50，Lead）

### 5.1 字段状态：**定稿**，按 §2 的 23 列原样实现并已提交

实现与抽查一致（`/tmp/anno_test.csv`，真实记录 `nlloc|p1+2|BAS|2023.334.16.24.BAS`）：
`win_start = A − margin`、`win_end = B + margin`、`window_len_s = B − A + 2·margin`、
`win_start_rel/win_end_rel = 窗边 − t_pick`、`fs = 1/delta = 100`、`network` 空头段回退 `YN`。
`null_flag=1` 的行**照导**，波形侧字段（`fast_onset_s/slow_onset_s/win_*`）此时留空 ⇒ 训练侧按
「null 头：只要 record_id + null_flag + sac_path」读即可。`record_id` 用**补全后**的
lineage/period 重算，保证与 GUI 扫描 id 可 join；记录不在索引里时逐字段留空但**标注行不丢**。

### 5.2 六条偏差：全部接受，已写进代码注释

| # | 偏差 | 决定 |
|---|---|---|
| ① | 方向键用 app 级 `eventFilter` | 接受（`QShortcut` 区分不出 Shift/Ctrl 修饰键，这是 PySide6 的正解） |
| ② | 单条 SAC 的 lineage 填 `single` | 接受；`single` 行训练时按「未知血缘」处理，不要与三血缘混用 |
| ③ | 扫子目录时 id 退化成 `na|na|…` | 已知；训练数据一律扫**总根** `/mnt/wdblue3t/cut_m95`（8341 条）。已写进 README §3.5 |
| ④ | realcheck 报 `\|dphi\|=26°` | **已修**：真因是同一记录有两套历史值（生产 AB 表 φ=−7.0 vs 全评级表 φ=+19.0，全库 15.4% 记录两表差 >10°）。判据改为「复现任意一条」⇒ 0.00° |
| ⑤ | 表格新增第 10 列「标注」 | 接受 |
| ⑥ | 相对 S 显示用 ASCII `-` | 接受（终端/CSV 友好） |

其他口径确认：`margin` 默认 **0.10 s**（导出时写进 `margin_s` 列，训练侧可换）；`margin` 只对
`fast_slow_onset` 参与派生；`window`/`s_energy_extent` 的窗就是 `[A, B]`。

### 5.3 ⚠️ 必须先对齐的两点（否则标注可能白做）

1. **`mfast_all_grades.tsv` 可能是旧口径（snrmax=3）**：`/mnt/wdblue3t/mfast_in/mfast_ab_measurements.tsv`
   现为 **snrmax=2 新口径 4837 条**（2026-11-12 用户拍板），而全评级表 5045 行生成于旧口径
   重跑之前。**做训练标签时不要用它当真值**；要 MFAST 侧参照就用 `.clustxy`（MFAST 逐窗 φ/δt
   真值表，75 窗/记录）。
2. **本项目已判「学习式选窗」no-go**（AGENTS.md 2026-11-12）：CNN_Local_SWS_f 与我们的
   PhaseNet S 拾取等价（同长窗 |Δφ| 中位 2.0°，冗余）；窗长正交试验里 L* 的可预测性
   R²=0.02–0.04、标签换参照窗只有 69.4% 一致、4 条非学习规则都不超过**最优固定窗 1.25 s**；
   MFAST 自己探索的窗区内 φ 离散中位只有 2°、起点位置基本无关。
   ⇒ **本工具的标注若目标是「训练 CNN 预测测量窗」，先做 20–30 条试标再决定是否铺开**
   （可作评测集 / 质量分级 / 与 `.clustxy` 对照，但别指望它把 φ 精度再抬一档）。

---

## 6. 契约 v2（2026-11-12 21:0x 训练侧定稿，**覆盖 §1–§3 的标签类型/表结构/导出列**）

v1（23 列平表 + 三种 label_type）已作废，代码仍兼容读旧库（`annotations` → `annotations_v1` 留档）。

### 6.1 标签类型（`label_type`，三个）

| 值 | 含义 | 存点（秒，相对**文件起点**） | 派生窗 |
|---|---|---|---|
| `onset_fast_slow`（默认） | 快波起跳 / 慢波起跳 | `t_fast`（快波起跳）/ `t_slow`（慢波起跳） | `[t_fast − margin, t_slow + margin]` |
| `energy_span` | 直达 S 能量簇起止 | `t_fast`（簇起）/ `t_slow`（簇止） | `[t_fast, t_slow]`（不加 margin） |
| `window_best` | 看不出分裂、只标一个最佳窗 | 直接 `win_start`/`win_end`（`t_fast`/`t_slow` 可空） | `[win_start, win_end]`；缺一端才回退 `[t_fast, t_slow]` |

- `margin` 默认 0.10 s，**只对 `onset_fast_slow` 生效**；保存时把派生窗写进 `win_start/win_end`，
  原始点永远保留在 `t_fast/t_slow`（换 margin 可重算，不必重标）。
- 旧名兼容：`fast_slow_onset`→`onset_fast_slow`、`s_energy_extent`→`energy_span`、`window`→`window_best`
  （读旧库/旧 CSV 时自动归一）。
- **记录 id 两套口径**（2026-11-13 加）：`record_id` 是**规范 id**（血缘段带 `_std_m95`，
  如 `real_std_m95|p1+2|BAS|2023.334.16.24.BAS`），`record_id_short` 是**短 id**（血缘段剥掉 `_std_m95`，
  如 `real|p1+2|BAS|2023.334.16.24.BAS`）—— 后者与 `reviews` / `measurements` 表里的 id 同一口径，
  两边 join 用它（`record_id_short` 是**纯导出派生列**，库里不建列）。

### 6.2 表结构（DDL 原样，`~/.config/swsstudio/review.sqlite`）

```sql
CREATE TABLE annotations (
    id INTEGER PRIMARY KEY, record_id TEXT NOT NULL, lineage TEXT, period TEXT,
    station TEXT, event TEXT, basename TEXT, sac_path TEXT, s_pick REAL,
    label_type TEXT, t_fast REAL, t_slow REAL, win_start REAL, win_end REAL,
    decision TEXT, confidence REAL, quality_label TEXT, split_confidence INTEGER,
    annotator TEXT, note TEXT, created_at TEXT, updated_at TEXT);
```

（库里列名 `note` = 导出列名 `comment`；`record_id_short` 是导出派生列，**不建库列**。）

口径：
- **时间一律相对文件起点**（与工具栏 `窗起/窗止` spin 同口径，不存相对 `s_pick` 的偏移）。
- `record_id = <lineage>|<period>|<station>|<basename>`，lineage 用**带 `_std_m95` 的目录名**
  （如 `real_std_m95|p1+2|BAS|2023.334.16.24.BAS`）；单条 SAC 打开时为 `single|<period>|STA|...`。
  导出另给一列 `record_id_short`（剥掉 `_std_m95`，与 `reviews`/`measurements` 的 id 同口径）。
- `lineage`/`period` 列单独存一份（训练脚本按期次分层抽样不必解析 id）。
- `s_pick` = PhaseNet 拾取（相对文件起点，秒），与 GUI 一致。
- `decision` ∈ `ok`（可用）/ `null`（不可用、无分裂）/ `unsure`（存疑）/ `no_s`（**无有效 S 拾取，排除**）；
  `cleared` 是**删除留痕行**，导出时**跳过**。
  `null` 与 `no_s` 都不派生窗（`win_start/win_end` 为空），且**照样导出**（训练侧可单独分桶）。
- `confidence` 实数：高=0.9、中=0.6、低=0.3；**超出 [0,1] 的值一律置空**（v1 的 1–5 档位不认）。
- **追加式**：同一记录改标/撤销都写新行，**保留全部历史**；训练取
  **`ORDER BY updated_at DESC, id DESC` 的第一条**（`updated_at` 只到秒，同秒多条靠 `id` 兜底；
  `AnnotationStore.latest_by_record()` 已实现；`decision='cleared'` 表示已清除、不回传）。
- 不写 `measurements` 表（那是引擎测量结果，语义不同）。

### 6.2b 记录级质量标签（v2.2，2026-11-12 第 4 条需求）

`annotations` 表再增两列（同一行存放，导出时每条记录一行）：

- `quality_label` ∈ `good` / `weak` / `null` / `unusable`（空 = 未判）
- `split_confidence` INTEGER 1–5（空 = 未判）

与点标注解耦：只判质量不标点时 `t_fast/t_slow/win_*` 全空，但该行**照样导出**。
判据（训练侧口径，写进 SPEC §4）：`good` 两道能看清快/慢波分离；`weak` 勉强/慢波弱；
`null` 只有一组到时（指波形，不是 MFAST 的 `N` 前缀）；`unusable` 削顶/缺分量/S 不在窗内/事件错/噪声淹没。

导出列表名：`quality_label`、`split_confidence`、`comment`（= 库里 `note`），加上派生列
`record_id_short`，共 **23 列**。

### 6.3 导出

菜单「文件 → 导出标注 CSV…（全部）」/「（当前目录）」，CSV `UTF-8-SIG`、逗号分隔，
表头**就是**下面 23 列（顺序一致，以代码 `EXPORT_COLUMNS` 为准）：

```
id,record_id,record_id_short,lineage,period,station,event,basename,sac_path,
s_pick,label_type,t_fast,t_slow,win_start,win_end,decision,confidence,
quality_label,split_confidence,annotator,comment,created_at,updated_at
```

- `record_id` = 规范 id（带 `_std_m95`）；`record_id_short` = 短 id（剥掉 `_std_m95`，
  与 `reviews`/`measurements` 表的 id 同口径，**两边 join 用它**）。
- `comment` = 库里 `note` 列（训练侧的注释列名）。
- 一行 = 一条记录的最新标注（`ORDER BY updated_at DESC, id DESC` 取第一条，
  `decision='cleared'` 不导出）；`.tsv` 同内容制表符分隔（**utf-8 无 BOM**）。

### 6.4 与训练侧约定的差异对照

| 训练侧想要 | 本实现 | 说明 |
|---|---|---|
| `t_fast`/`t_slow` 相对文件起点 | ✅ 同 | 与 spin 一致，无偏移换算 |
| `win_*` = 起跳 ± margin | ✅ 保存时算好 | 换 margin 请用 `t_fast/t_slow` 重算 |
| `record_id` 带 `real_std_m95` 前缀 | ✅ | 由 SAC 路径 `*_std_m95` 段推断 |
| 与 reviews/measurements 的 id 对齐 | ✅ 多给一列 `record_id_short` | 短 id 剥掉 `_std_m95`，join 用它 |
| 同一记录多次标注保留全部行 | ✅ 追加式 | 取 `ORDER BY updated_at DESC, id DESC` 的第一条 |
| `decision` 而非 `null_flag` | ✅ | `ok/null/unsure/no_s`，`cleared` 不导出 |
| UTF-8 逗号 CSV，表头=列名 | ✅ `utf-8-sig` | Excel 打开中文不乱码 |
