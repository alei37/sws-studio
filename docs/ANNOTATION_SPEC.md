# 标注模式（CNN 选窗标注）使用与字段说明

> SWS Studio v0.8 新增「标注模式」：给自动选窗 CNN 训练数据做**人工两点标注**。
> 面向对象：CNN 选窗试验会话（腾冲近震，Zhang & Gao 2024 的网络在本数据上冗余 ⇒ 自己标、自己训）。
> 契约原文：[ANNOTATION_CONTRACT.md](ANNOTATION_CONTRACT.md)。

---

## 1. 为什么标这个

实测结论（CNN 会话提供）：

- Zhang & Gao 2024 的 `CNN_Local_SWS_f` 选的窗终点 e ≈ PhaseNet S 拾取 ⇒ 对本数据**冗余**；
- 论文原样 0.5 s 窗：δt 饱和 24–29 %、与 1.5 s 窗 φ 差 36–38°，而同窗换内核的噪声地板只有 20°
  ⇒ **主导项是窗长**；
- 所以不要标「哪个窗能复现 MFAST 的 φ」（那是拟合 20° 的核间噪声，标签噪声比模型噪声还大）。

**标注口径（首选）**：标**快波起跳 + 慢波起跳**（人在水平道上看得见），
窗由规则派生：`win = [t_快波 − margin, t_慢波 + margin]`，margin 可调（默认 0.10 s）。

**备选口径**：标**直达 S 能量簇的起止**（论文里 e 的语义：e ≈ 直达 S 结束时刻）。

---

## 2. 三种标签类型

| label_type | 含义 | 点 A | 点 B | 派生窗 |
|---|---|---|---|---|
| `window` | 直接标窗起/窗止 | win_start | win_end | [A, B] |
| `fast_slow_onset` | 快波起跳 / 慢波起跳 | t_fast | t_slow | [A − margin, B + margin] |
| `s_energy_extent` | 直达 S 能量簇起止 | 簇起 | 簇止 | [A, B] |

`margin` 在导出时写进 `margin_s` 列 ⇒ 训练脚本可按自己的 margin 重算窗，不必重新标注。

---

## 3. 操作

1. 启动：`./run.sh --dataset config`（真实数据，扫描 `/mnt/wdblue3t/cut_m95`）。
2. 工具栏「模式」切到 **标注**（测量模式一切照旧：←/→ 切记录、Space 测量）。
3. 左侧表选一条记录 ⇒ 波形区加载。
4. 「标签类型」选 `快波起跳/慢波起跳`。
5. **单击**波形 = 设当前点（面板里切 A/B）；Shift+单击强制设 B；Ctrl+单击强制设 A。
6. 微调：←/→ = 当前点 **±0.01 s**（Shift ±0.1 s）；Ctrl+←/→ 切记录；**Ctrl+Z 撤销**。
7. 数值直填：面板里 A/B 两个输入框（秒，**相对记录起点**）；下方显示「A = t_pick + 0.23 s」。
8. 「保存标注」写入评审库（SQLite，与判定同一个库）。
9. 「标记为 null / 不可用」勾上 ⇒ 导出时 `null_flag=1`（训练时的 null 头）。
10. 菜单「文件 → 导出标注表…」（CSV/TSV）。

> 单条 SAC：菜单「文件 → 打开单条 SAC…」，选任一分量文件即可直接标注。

---

## 4. 导出字段（**定稿口径，训练脚本按此写**）

一行一条记录，只含有标注的记录；`null_flag=1` 的**照样导出**。

| 列 | 含义 |
|---|---|
| `record_id` | `<lineage>|<period>|<station>|<basename>`（lineage/period 从路径回退补全，与 GUI 内 id 可能不同） |
| `station` | 台站码，如 `BAS` |
| `network` | SAC `knetwk`；本批头段为空 ⇒ 固定 `YN` |
| `period` | `p1+2` / `p3+4` / `p5` |
| `event_id` | 事件号（不含台站），如 `2023.334.16.24` |
| `sac_path` | 主分量（`.e`）绝对路径 |
| `comp_paths` | 三分量绝对路径，`;` 连接，顺序 `e;n;z` |
| `fs` | 采样率（Hz），由 SAC `delta` 取倒数 |
| `t_pick_abs` | PhaseNet S 拾取，**相对记录起点秒** |
| `win_start` / `win_end` | 窗起/窗止（秒，相对记录起点）＝ 派生结果 |
| `window_len_s` | `win_end − win_start` |
| `label_type` | `window` / `fast_slow_onset` / `s_energy_extent` |
| `fast_onset_s` / `slow_onset_s` | 仅 `fast_slow_onset` 有值（原始标注点） |
| `margin_s` | 导出时用的 margin（默认 0.10） |
| `null_flag` | `1` = 标为不可用/null（训练 null 头），`0` = 正常 |
| `win_start_rel` / `win_end_rel` | **相对 t_pick** 的秒（`win_* − t_pick_abs`）⇒ 训练直接用这两列归一化 |
| `annotator` | 标注人（默认 `AppConfig.reviewer`） |
| `confidence` | `high` / `medium` / `low` |
| `note` | 自由备注 |
| `waveform_dir` | 记录所在目录（`sac_path` 父目录） |

CSV 为 `utf-8-sig`（Excel 友好），TSV 为 `\t` 分隔。

### 训练脚本最小用法

```python
import pandas as pd
df = pd.read_csv("annotations.csv", encoding="utf-8-sig")
df = df[df.null_flag == 0]          # 正常样本
# 归一化到 S 拾取
df["x0"] = df.win_start_rel         # 相对 t_pick 的窗起（秒）
df["x1"] = df.win_end_rel
# null 头单独一张表
df_null = pd.read_csv("annotations.csv", encoding="utf-8-sig").query("null_flag == 1")
```

---

## 5. 与测量/判定的关系

- 标注（annotation）：**训练标签**，一条记录可有多个版本？—— 不行，**一条记录只有一份当前标注**
  （`annotations` 表以 `record_id` 为主键，保存即覆盖；要保留历史请在导出前另存）。
- 判定（review，合格/不合格/待复核）：**人眼筛查结论**，与标注独立。
- 两者都在同一个 SQLite 库（`~/.config/swsstudio/review.sqlite`），互不覆盖。
