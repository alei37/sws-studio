# SWS Studio

剪切波分裂（SWS）人眼筛查工作台。**v1.0 起整体改为 Web 应用**：浏览器里审阅、测量、检查 MFAST、判定、导出。

![审阅模式](docs/images/web-review.png)

## 界面尺寸 / 主题 / 可读性

窄屏（≤1180px，含 1920 屏 175% 缩放）右栏收成**可收起的侧栏**（顶栏「判定」按钮开关），
不再整块隐藏 —— 判定按钮、检查判据表、记录详情都还拿得到。用「推挤」而不是浮层：
右栏打开时中栏让出 340px，量测工具条的每个控件仍然可点。详细审计与验收数字见
[frontend audit](docs/FRONTEND_AUDIT.md)。

## 快速开始

```bash
git clone https://github.com/alei37/sws-studio.git && cd sws-studio
make install        # 建 venv + 装依赖 + 构建前端
make web            # 或：.venv/bin/python -m swsstudio web --dataset config
```

浏览器打开 `http://127.0.0.1:8765`（默认自动打开）。首次启动会在后台扫描工作区（本机约 4 s，之后走缓存 ~0.2 s）。

**需要的数据**：MFAST 跑完的目录树（`<mfast_root>/<血缘>/<台站>/<事件>.<频带>.res|.summ|.clustxy|.sf|.ss|.ssc`）
+ 对应的 cut 后 SAC 三分量 + 生产测量表 TSV（`phi_deg/dt_s/grade/...`）。
没有真实数据时可以用合成 demo：`make demo` 生成 18 条已知真值的记录。

配数据有两条路：**界面「导入」按钮**（填路径 → 预检 → 保存并扫描，推荐）或直接改
`~/.config/swsstudio/config.json`（首次启动自动生成）里这三项：

```json
{
  "data_roots": ["/path/to/cut_waveforms"],
  "mfast_root": "/path/to/mfast_out",
  "mfast_table_tsv": "/path/to/mfast_ab_measurements.tsv"
}
```

（`data_roots` 是 SAC 目录，`mfast_root` 下按 `<血缘>/<台站>/` 分层；`mfast_table_tsv` 留空则取
`<mfast_root>/mfast_ab_measurements.tsv`。）

局域网访问（XPS-8930 等常开主机）：

```bash
make web-lan        # 绑定 0.0.0.0 并自动生成访问令牌，控制台会打印带 token 的 URL
```

- 只读铁律不变：Web 端**不会写** `/mnt/wdblue3t` 下的任何数据；只写判定库（SQLite）与缓存。
- 判定库仍是 `~/.config/swsstudio/review.sqlite`，与旧桌面版**同一个库**，判定可互认。

## 界面

| 模式 | 位置 | 用途 |
|---|---|---|
| **审阅** | 顶栏「审阅」 | 波形 + 快慢波/质点运动 + 历史 MFAST + 判定 |
| **检查 MFAST** | 顶栏「检查 MFAST」 | 逐窗稳定性（固定坐标）、λ² 目标函数面、体检结论 |
| **标注** | 顶栏「标注」 | A/B 点标注（写 annotations 表） |
| **事件图** | 顶栏「事件图」/ `G` | 事件分布 + 快波方向短棒 + 台站 + 断层，可缩放平移 |

顶栏「导入」：设置 SAC / MFAST / 生产表目录。**只有 SAC 是必需的**；填完先**预检**
（后台数一遍，10–30 s），报告给出「N 条三分量 / M 台 / 缺分量几组 / 多少个 .res / 表几行」，
数字对得上再保存 —— 保存只写 `config.json`，**不碰数据目录**。

**没有 MFAST 也不影响使用**：面板里的「自动测量」用内置 fast EV（Silver & Chan）
把全库逐条测一遍（固定窗 S−0.5…S+0.9 s、1–8 Hz，实测 12 ms/条），
结果标 `mode=auto` 落库，中断后再点会跳过已测记录（断点续跑）。
顶栏在「有记录但没配 MFAST」时会亮一个「无 MFAST · 自动测量」入口。

三栏布局，一屏放下：左=筛选+记录列表，中=波形与图页，右=记录卡/历史/判定。窄屏右栏收成可收起侧栏。

![检查 MFAST](docs/images/web-check.png)

### 快捷键

| 键 | 作用 |
|---|---|
| `1` `2` `3` `4` | 合格 / 不合格 / 待复核 / 半周期 |
| `←` `→` | 上一条 / 下一条 |
| `N` | 下一条未判 |
| `空格` | 用当前窗测量**并保存**（拖窗只预览，不落库） |
| `Ctrl+1..5` | 快慢波 / 质点运动 / 目标函数 / 稳定性 / MFAST 六联 |
| `G` / `M` / `R` | 事件图 / 检查模式 / 重查 |
| `?` | 帮助 |

波形上直接**拖拽测量窗**（拖边调边界、拖中间整体平移），**松手就测但只预览**——
拖窗是调参过程，判定库里不留中间态；认可这个窗再按 `空格` 或点「测量」才写库。
（数字框里改窗同理：回车 = 预览并失焦，空格 = 保存。右栏「本次测量」会给预览打「预览 · 未存」标记。）

## 图页

| 图 | 口径 | 实现 |
|---|---|---|
| 快慢波 | fast / slow 原始与校正后。**MFAST 来源的测量直接读它自己的 `.sf/.ss/.ssc`**（与 `plot_fs` 同源，跨度也按 MFAST 的）；EV 手动测量才用本地重算，图右上角标注数据源 | 前端 Canvas |
| 质点运动 | fast–slow 平面，原始 / 校正后 | 前端 Canvas |
| 目标函数 λ² 面 | EV 内核 surface，φ 0–180°，δt 0–tlag | 前端 Canvas |
| 稳定性 | φ 相对生产解偏离 + δt，**坐标固定** 0–30 s / ±90° / 0–1 s | 前端 Canvas |
| MFAST 六联 | fs / error / wind / clusters / raw / rt（读 MFAST 数值文件，不贴 EPS） | 前端 Canvas |
| 导出图 | 同一份绘图数据 → matplotlib SVG | 后端 `plotting.py` |

交互图与导出图**共用同一份数据**（`swsstudio/web/plotdata.py`），口径只有一处。

![快慢波](docs/images/web-fs.png)
![MFAST 六联](docs/images/web-panels.png)

## 架构

```
frontend/  (Vue3 + TS + Vite，手写 CSS)
  views/AppShell.vue  三栏外壳 + 键盘 + 顶栏统计
  components/         WaveformPlot(uPlot) FsPlot MotionPlot StabilityPlot
                      MfastPanels MapView (Canvas)
  lib/api.ts          全部 HTTP 接口 + 类型
  lib/store.ts        Pinia 状态（筛选/当前记录/测量/检查/任务）
        │  /api/* JSON + ws://…/ws/jobs（任务进度）
        ▼
swsstudio/web/  (FastAPI)
  app.py        应用与 CLI（token / 静态前端 / WebSocket）
  routes/       workspace records plotdata plotfig measure check review map export
  services.py   单例服务：扫描 / 波形缓存 / 判定库 / 任务（单写者）
  filters.py    筛选与去重（照搬桌面版口径）
  check_service.py  检查 MFAST 流水线
  plotdata.py   绘图数据（唯一口径）
  plotting.py   matplotlib → SVG（导出）
        │
        ▼
swsstudio/core/   ← 算法层，v1.0 未改动
  catalog · sacio · history · stability · ev_fast · mfast · review_store
  queue · event_map · event_map_live · qc · health · annotation · mfast_panels
```

## 开发

```bash
make install     # pip install -e .[dev] + 构建前端
make dev         # 前端热更新（vite，/api 代理到 :8765，需另开 make web）
make build       # 构建前端到 swsstudio/web/static/
make test        # 全量 pytest（含真实数据对拍）
```

后端改动**必须**跑 `make test`。口径由三个文件共同守住（缺一不可）：

| 文件 | 守什么 |
|---|---|
| `tests/test_parity.py` | 生产表的 φ / δt / 评级 / SNR / φ 误差 ↔ `best_row()` ↔ `/api/records/query`；fs 数组乘回 `scale` ↔ core artifacts；检查摘要 ↔ `stability.summarize_windows()` |
| `tests/test_plot_parity.py` | 绘图的**定标与轴序**：fs 的 `scale` 只能由 `\|fast\|` 决定、三条曲线共用分母；motion x=slow/y=fast；stability 相对生产解 fold180；λ² 面 NaN 清零 |
| `tests/test_web_api.py` | 端点契约、筛选、判定/撤销、导出 |

⚠ 变异测试（注入 1 行口径错误再跑）是验证「测试真能抓住漂移」的唯一办法：早期版本对
fs 分母、motion 轴序、stability 其余字段**测不出来**，已由 `test_plot_parity.py` 补上。

## 界面细节

- **深浅主题跟随主机**：默认 `auto`，直接读系统的 `prefers-color-scheme`，系统切深浅色时页面**实时跟着变**
  （不刷新）。右上角主题按钮在三态间轮转：`跟随主机 → 浅色 → 深色`（或按 `T`），选择记在
  `localStorage`，手动选过之后就不再跟着系统走，点回「跟随」即恢复。
- 首帧前由 `index.html` 的内联脚本定主题（不是等 Vue 启动），刷新不会闪白。
- 快捷键：`←/→` 切记录 · `空格` 测量 · `1–4` 判定 · `T` 主题 · `Ctrl+1…5` 切图页 · `G` 事件图。

### 波形显示（预处理）

波形面板分 **E / N / Z 三条独立轨道**（各自归一化、共享时间轴与测量窗），
**只画 S 拾取附近 20 s**（工具栏「跨度」可切 S ±3/±5/±10/±15/±30 s），
默认预处理是**自适应 2–20 Hz**（去均值 + 分块去线性趋势 + 带通）。

> 为什么分轨道（2026-12-12 用户反馈「画到一个框里面重叠不好看」）：三分量叠在同一个
> 坐标系里靠 ±1.15 偏移错开，相邻道的波峰会互相压住，"哪条是 E" 只能靠猜。

为什么这么定（2026-12-12 用户反馈"0.02–20 Hz 不管用" + 实测定参）：

| 显示方式 | S 窗 SNR（40 条记录中位数） |
|---|---|
| 整条 100 s 记录 + 原始 | 0.8 |
| 整条记录 + 带通 0.02–20 Hz | 2.3 |
| **S 附近 20 s + 自适应 2–20 Hz** | **13.1** |
| S 附近 20 s + 带通 1–8 Hz | 11.2 |

- 生产记录常是 100 s 长、S 窗只占 2 s；且主能量可能在几十秒周期（实测 BAS 2023.334 有
  60 s 周期、幅值 234 的成分）⇒ 整条一起画时纵轴被它撑爆，S 波压成直线。
- 0.02 Hz 的下限挡不住 5–20 s 周期的背景（那才是压 S 的元凶）；看 S 波有用的是 **2–20 Hz**。

工具栏「滤波」下拉还能切：`自适应（推荐）/ 原始 / 去均值 / 去均值+去线性趋势 /
带通 0.02–20 Hz / 带通 0.1–20 Hz / 带通 1–8 Hz / 带通 2–20 Hz`，写进配置文件（`view_preprocess`）。
若测量窗被拖到显示范围外，波形上方会提示「窗不在显示范围」（测量仍按那个窗算）。

- **只影响画图**：测量、检查、MFAST 生产表口径一律用原始数据；图右上角会写明当前模式。
- 纵轴按**当前测量窗内**的幅度归一化（不是整条记录），换窗后自动重算，所以滤波后的小幅度信号也看得清。
- 为什么要做：原始波形里 DPZ 速度记录常带几 unit 的直流台阶与强长周期趋势，
  会把一条道顶到画布外、把另两条压成直线（实测 N 道削顶）。
- ⚠ 带通是零相位 `sosfiltfilt`，但**对常数/线性项只衰减不消除** ⇒ 带通后还要分块（20 s）去趋势，
  否则会残留 ~2.4 的直流台阶（已由 `tests/test_web_api.py::test_waveform_preprocess_modes` 守住）。

### 重启后 0.5 秒可用（体检结果落盘）

批量体检（3635 条）要 1~2 分钟。结果现在写进 `~/.cache/swsstudio/health_snapshot.json`，
重启后扫描时直接恢复 ⇒ **1 秒内**「体检=稳/可疑」筛选、每行体检徽标、顶栏体检计数全部就位。

安全约定：快照里的记录 id **必须都还在**本次扫描结果里才复用（换数据集/换路径会自动丢弃重跑），
不会出现"徽标对错行"。

### 性能：切一条记录只发 1 个请求

`GET /api/records/{id}/bundle?pre=&span=&tab=` 一次拿齐「记录详情 + 波形 + 历史测量
(+ 当前标签页需要的绘图数据)」。之前是 5 个独立请求（record / waveform / history /
plotdata/fs / plotdata/motion），其中 fs、motion 两张图在检查模式下**根本不显示却照拉**。

实测：切一条记录的中位延迟 **135 ms → 33 ms**，请求数 **5 → 1**（连切 5 条 = 5 个请求）。
绘图数据改为**按标签页懒加载**（`store.ensurePlot(tab)`），已加载过的不重复请求。

### 标注（人眼质量标签）

顶栏「标注」模式右侧有标注面板：**分裂质量**（好 / 弱 / 无分裂 / 不可用）、
**置信度 1–5**、备注，保存进 `annotations` 表（**追加式**，不覆盖历史，与判定共用同一个 db）。

> v1.10 之前「标注」只有个按钮，后端接口和 API 客户端都在、**没有 UI** —— 点下去什么也不发生。

### 检查 MFAST（右栏判据表 + 稳定性图直方图）

「检查 MFAST」模式下面是**直接用来决定留不留**的判据表，不只是"稳/可疑"一个标签：

| 行 | 含义 | 超限标红 |
|---|---|---|
| 窗间 φ 离散 | 各窗 φ 到**圆中位的残差中位**（`phi_spread`，不是两两最大差），另附「>15° 占多少」 | >15° |
| φ 最大成对差 | `phi_max_pair` | >90° |
| δt 偏离生产 / 窗间离散 | `prod_dt_dev` / `dt_spread` | >0.1 s |
| 正交窗占比 | `frac_phi_ortho`（快慢轴可能选反） | >20% |
| 生产解在网格内 | `grid_has_prod`；False 通常意味着半周期/出界 | 否即红 |
| 窗口 / 频带正常 | `window_ok` / `band_ok` | 异常标橙 |
| 体检评分 | `qc_score` | — |

底部给一句话提示（`qc_reasons` 或"过半窗口偏离 >15°"这类）。

稳定性图右侧加了**同 y 轴的横向直方图**（窗数分布），并把 ±15°（绿）/ ±30°（橙）画成参考线 ——
一眼看出有多少窗支持生产解；x 轴仍是固定 0–30 s（跨记录可比）。

### 左栏（逐条过记录）

| 功能 | 说明 |
|---|---|
| 体检徽标 | 每行显示「稳 / 可疑 / 不可信 / 无网格」（扫描后自动体检的结果，刷新页面会自动取回） |
| 排序 | 台站 / 事件 / 评级 / SNR / φ / δt / 判定，点 `↑↓` 换升降序（后端排序，2480 条也只要 ~70 ms） |
| 位置指示 | `第 N / M 条` + `已加载 x`；列表一次取 400 条，「加载更多」续取，走到已加载末尾按 `→` 会自动续加载而不是绕回开头 |
| 即时搜索 | 输入即筛（350 ms 防抖），不用按回车 |
| 列表跟随 | 切记录 / 改排序 / 改筛选后，当前行自动滚进视口 |
| 键盘可达 | 列表行可 Tab 聚焦，回车/空格选中 |

> 判定后顶栏计数（合格/不合格/待复核/半周期/已判）会**立即**跟着变；保存失败则回滚到判定前的值。

## 与旧桌面版（v0.35.2）的关系

- 桌面端（PySide6）在 v1.0 **下线**，代码已移除；需要回退：`git checkout v0.35.2-pre-web`。
- `core/` **算法口径零改动**（仅 `review_store.py` 加锁/写开关、`mfast_panels.py` 从 ui 迁入）；
  数字口径经 `tests/test_parity.py` + `tests/test_plot_parity.py` 对拍验证。
- 旧 GUI 专属测试已删除，其覆盖面由 `tests/test_web_api.py`（接口契约）与
  `tests/test_parity.py`（口径对拍）接手。

## 部署（常开主机）

```bash
mkdir -p ~/.config/systemd/user
cp deploy/sws-studio-web.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now sws-studio-web
journalctl --user -u sws-studio-web -f     # 里面会打印带 token 的访问地址
```

## 已知限制

- λ² 目标函数面按需算（切到「目标函数」页才计算），单条 1–3 s。
- 前端单页应用按 1600 px 设计；<1180 px 折叠右栏，<860 px 折叠左栏（平板可用，手机不保证）。
- 测量内核里 MFAST 每次要起子进程（数秒），界面走后台任务，不阻塞浏览。
