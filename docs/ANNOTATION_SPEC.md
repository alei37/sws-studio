# 标注模式使用与字段说明（v2）

> SWS Studio v0.9：给「选窗模型」造训练数据的**人工两点标注**。
> 面向对象：训练侧会话（session-0d83cf2f…）。
> 契约原文：[ANNOTATION_CONTRACT.md](ANNOTATION_CONTRACT.md) §6（v2，覆盖旧的 23 列草案）。

---

## 1. 为什么标「起跳」而不是标「能复现 MFAST φ 的窗」

- 同一段波形、同一个窗，只换测量内核（SC91 vs MFAST），φ 就差 **20°（中位）**
  ⇒ 「哪个窗能复现 MFAST 的 φ」这个标签的噪声比要训的模型目标量还大，不能标。
- 人眼能稳定判断的是**快波起跳**与**慢波起跳**（水平分量上看得见），窗由规则派生。

---

## 2. 三种标签类型（`label_type`）

| 值 | 含义 | 存点 | 派生窗 |
|---|---|---|---|
| `onset_fast_slow`（默认） | 快波起跳 / 慢波起跳 | `t_fast` / `t_slow` | `[t_fast − margin, t_slow + margin]` |
| `energy_span` | 直达 S 能量簇起止 | `t_fast` / `t_slow` | `[t_fast, t_slow]`（不加 margin） |
| `window_best` | 看不出分裂、只标一个最佳窗 | 直接 `win_start` / `win_end` | `[t_fast, t_slow]` |

`margin` 默认 **0.10 s**（面板可改）；保存时把算出的窗写进 `win_start/win_end`，
原始起跳保留在 `t_fast/t_slow` ⇒ 训练侧换 margin 可用起跳重算，不必重新标注。

---

## 3. 操作

1. 启动：`./run.sh --dataset config`（真实数据，扫描 `/mnt/wdblue3t/cut_m95`，8341 条）。
2. 工具栏「模式」切到 **标注**（测量模式一切照旧：`←/→` 切记录、`Space` 测量）。
3. 左侧表选一条记录 ⇒ 波形区加载（默认窗 = S 拾取前后）。
4. 「标签类型」选 `快波起跳/慢波起跳`。
5. **单击**波形 = 设当前点（面板里 A/B 切换）；`Shift+单击` 强制设 B；`Ctrl+单击` 强制设 A；
   **`f` 键**在快/慢波（A/B）之间切换当前待标点。
6. 微调：`←/→` = 当前点 **±0.01 s**（`Shift` ±0.1 s）；`Ctrl+←/→` 切记录；`Ctrl+Z` 撤销。
7. 数值直填：面板里 `A (s)` / `B (s)`（**秒，相对文件起点**）；下方显示「A = t_pick + 0.23 s」。
8. `保存标注`（`Ctrl+S`）写入 SQLite 的 `annotations` 表（与判定同一个库）。
9. 「判定」下拉：`可用` / `不可用（null）` / `存疑` / `无有效 S（排除）`
   ⇒ 导出 `decision = ok / null / unsure / no_s`；`null`、`no_s` 行**照样导出**（训练侧单独分桶）。
   记录若没有 S 拾取（t0/t5/t6 全空），界面会提示——**不要硬凑窗**，直接选 `no_s`。
9b. 「记录级质量」下拉（未判 / good / weak / null / unusable）+ 「分裂置信度」1–5 —— 只看波形判，
   与点标注独立；只标质量也能保存导出。
10. 菜单「文件 → 导出标注 CSV…（全部）」或「（当前目录）」。

> 单条 SAC：菜单「文件 → 打开单条 SAC…」，选任一分量即可直接标注
> （`record_id = single|<期次>|<台站>|<basename>`）。

---

## 4. 导出字段（= `annotations` 表 23 列，定稿）

一行 = 一条记录的**最新**标注（取 `ORDER BY updated_at DESC, id DESC` 的第一条；
`decision='cleared'` 的行不导出）。
CSV `utf-8-sig`（Excel 友好），TSV 用 `\t`（**utf-8 无 BOM**）。

| 列 | 含义 |
|---|---|
| `id` | 自增主键（追加式，仅用于排序/排查） |
| `record_id` | **规范 id**：`<lineage>|<period>|<station>|<basename>`，lineage 带 `_std_m95`（如 `real_std_m95|p1+2|BAS|2023.334.16.24.BAS`） |
| `record_id_short` | **短 id**（血缘段剥掉 `_std_m95`，如 `real|p1+2|BAS|2023.334.16.24.BAS`）—— 与 `reviews`/`measurements` 表的 id 同一口径，**两边 join 用它**；纯导出派生列，库里不存 |
| `lineage` | 长血缘目录名（`real_std_m95` / `nlloc_std_m95` / `velest_std_m95` / `single`） |
| `period` | `p1+2` / `p3+4` / `p5`（读不到填 `na`） |
| `station` | 台站码，如 `BAS` |
| `event` | 事件号（含台站后缀），如 `2023.334.16.24.BAS` |
| `basename` | SAC 基名（= `event`） |
| `sac_path` | 主分量（`.e`）绝对路径 |
| `s_pick` | PhaseNet S 拾取，**相对文件起点秒** |
| `label_type` | `onset_fast_slow` / `energy_span` / `window_best` |
| `t_fast` | 快波起跳 / 能量簇起 / 窗起（秒，相对文件起点） |
| `t_slow` | 慢波起跳 / 能量簇止 / 窗止（秒） |
| `win_start` / `win_end` | 派生窗（保存时按当时的 margin 算好，秒，相对文件起点） |
| `decision` | `ok` / `null` / `unsure` / `no_s`（`cleared` 不导出；`no_s` = 无有效 S、窗为空） |
| `confidence` | 点级置信度，实数：高 0.9 / 中 0.6 / 低 0.3 |
| `quality_label` | **记录级质量**：`good` / `weak` / `null` / `unusable` / 空（未判） |
| `split_confidence` | **记录级**分裂置信度，1–5 整数，可空 |
| `annotator` | 标注人（默认 `AppConfig.reviewer` = `ljl`） |
| `comment` | 自由文字（库里列名是 `note`，导出列名按训练侧约定叫 `comment`） |
| `created_at` / `updated_at` | ISO 时间戳 |

### 记录级质量标签（`quality_label`）判定口径 —— 不同人标才对得齐

| 值 | 判据 |
|---|---|
| `good` | 水平两道能清楚看到**快波与慢波两个分离的到时**，0.5–2 s 窗内容得下 |
| `weak` | 勉强看出两个波；或慢波很弱、埋在噪声里 |
| `null` | **只有一组到时，看不出分裂**（看波形，不是 MFAST 评级里的 `N` 前缀） |
| `unusable` | 记录本身不可用：削顶、缺分量、S 不在窗内、事件错、噪声淹没 |

`split_confidence`：1–5 整数，表示「这条记录能测出可靠分裂」的主观把握（5 最高）；留空=未判。
记录级标签与起跳点标注**独立**：可以只标质量不标点（此时 `t_fast`/`win_start` 为空），
导出仍是**每条记录一行**（取 `ORDER BY updated_at DESC, id DESC` 的第一条）。

> **默认测量窗 = S−0.5 … S+0.9（1.4 s）**。不要用文献里的 0.5 s 窗：本数据上 0.5 s 窗 δt 饱和 24–29 %、
> φ 与 1.5 s 窗差 36–38°；最优固定窗是 1.25 s，MFAST 自己选的窗几何是 S−1.1 … S+0.69（中位长 1.64 s）。
>
> 训练侧注意：**所有时间都是相对文件起点**（不是相对 `s_pick`）。
> 归一化请自己减：`win_start_rel = win_start − s_pick`、`win_end_rel = win_end − s_pick`
> （即你要求的输入 `[s_pick − 2.0, s_pick + 3.0]` 的坐标系）。

### 训练脚本最小用法

```python
import pandas as pd

df = pd.read_csv("annotations.csv", encoding="utf-8-sig")
df = df[df.decision != "cleared"]                 # 导出已过滤，双保险

# 训练锚点用「实际拾取 s_pick」（不要用 iasp91 理论 S：实测与拾取差 >2 s 占 16.5%）
win = df[df.label_type == "onset_fast_slow"]
x0 = win.win_start - win.s_pick                   # 相对 S 的窗起（秒）
x1 = win.win_end - win.s_pick
# 换 margin：用 t_fast/t_slow 重算
x0b = win.t_fast - 0.15 - win.s_pick
x1b = win.t_slow + 0.15 - win.s_pick

nulls = df[df.decision == "null"]                 # null 头单独一批
```

切训练/验证**按事件（`event` 或 `basename`）分组**，不要按记录 —— 同事件不同台波形高度相似。

与 `reviews` / `measurements` 表 join 时用 **`record_id_short`**（短 id）——
`record_id` 是带 `_std_m95` 的规范 id，两边口径不同。

---

## 5. 与测量/判定的关系

- 标注（`annotations`）：**训练标签**，追加式 —— 同一记录可有多行历史，
  取 `ORDER BY updated_at DESC, id DESC` 的第一条（`updated_at` 只到秒，同秒多条靠 `id` 兜底）。
- 测量（`measurements`）：引擎测量结果（每测一次一行），与标注**互不干扰**；
  标注**不写** `measurements` 表。
- 判定（`reviews`）：人眼筛查结论（合格/不合格/待复核），与标注独立。
- 三者同一个 SQLite：`~/.config/swsstudio/review.sqlite`。

---

## 6. 已知限制

- 扫描子目录（如 `.../p1+2/BAS`）时 GUI 的 `record_id` 会退化成 `na|na|…`；
  **导出时按 SAC 路径重建**，所以导出仍是带 `_std_m95` 的正确 id —— 但训练数据建议扫**总根**。
- 旧库（v1，23 列平表）打开时会自动改名为 `annotations_v1` 留档，新表从空开始。
- 本工具的定位：**评测集 / 质量分级 / 与 `.clustxy` 对照**；不要指望靠它把 φ 精度再抬一档
  （项目已判「学习式选窗」no-go）。
