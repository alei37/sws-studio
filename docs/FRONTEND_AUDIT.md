# 前端审计与优化规划

> `status: current` · `updated: 2026-12-13` · `scope: sws_gui 前端（Vue 3 + uPlot）`
> 起因：用户「规划一下，优化一下前端」。

本轮先做**量过的审计**（不是凭感觉），再按 P1→P5 顺序修。所有数字都是浏览器实测，脚本见文末。

---

## 0. 现状

| 项 | 值 |
|---|---|
| 前端源码 | `frontend/src` 3146 行（`AppShell.vue` 696 / `store.ts` 692 / `MfastPanels.vue` 376 / `WaveformPlot.vue` 337 / `api.ts` 295 / `StabilityPlot.vue` 207 / `MapView.vue` 201，其余 <150） |
| 构建 | Vite + `vue-tsc`，产物进 `swsstudio/web/static`（232 KB） |
| 主题 | CSS 变量双主题（`main.css` 顶部 `:root` / `[data-theme="dark"]`），`auto` 跟随主机 |
| 图表 | uPlot（波形，3 条独立轨道）+ canvas 手绘（六联/稳定性/事件图） |
| 断点 | 1560（收起次要按钮）/ 1180（原为隐藏右栏）/ 860（隐藏左栏）/ 1320（主题文字） |

---

## 1. 审计结果（全部实测）

| # | 问题 | 实测证据 | 等级 |
|---|---|---|---|
| P1 | **≤1180px 右栏整个 `display:none`** ⇒ 判定按钮/检查判据表/记录详情全部消失，只剩键盘 1–4 盲判 | 1024×768 下 `.right` 不可见；1920 屏 175% 缩放 = 1097 CSS px 同样中招 | **P1 功能缺口** |
| P2 | `--dim` 对比度不足（11.5px 说明文字的主色） | 浅色 `#7b8a9b` 白底 **3.53:1**、深色 `#75869a` 面板 **4.45:1**，均低于 WCAG AA 小字 4.5:1 | P2 可读性 |
| P3 | 按钮点击目标偏小 | `.btn.sm` / `.seg button` 实测高 **23–24 px** | P3 可用性 |
| P4 | 布局不自适应 | 波形区 `.wf` 写死 **300 px**（2560×1440 下 plot-area 990 px）；量测工具条 1280 宽度换行成 **114 px / 3 行** | P4 布局 |
| P5 | 顶栏计数被压成省略号 | 1024 下 `.stats` 溢出 `overflow:hidden` 直接截断；`.hide-mid` 对 `.chip` **无效**（`.chip` 的 `display:inline-flex` 特异性更高且写在后面） | P5 信息层级 |

无横向滚动、无 console 报错、焦点环正常（`outline: auto 3px`）、`.kv/.rec/.chip/.mtable td` 无文字溢出。

---

## 2. 优化内容（P1→P5）

### P1 窄屏右栏 → 抽屉（不再隐藏）

- `main.css`：≤1180px 时 `.right` 改 `position: fixed; width: 344px; transform: translateX(101%)`，
  `.main.right-open .right { transform: none }`，配 `.drawer-mask`（点遮罩收起）。
- 顶栏加「判定」按钮（`.btn.drawer-btn`，**只在 ≤1180 出现**）。踩坑：基础规则必须写
  `.btn.drawer-btn { display: none }`（0-2-0）才能压过 `.btn` 的 `display:inline-flex`；
  只用 `.drawer-btn`（0-1-0）且规则写在 `.btn` 之前会失效。
- `store.ts`：`rightOpen` + `toggleRight()` / `closeRight()`。

### P2 对比度

| 变量 | 旧 | 新 | 白/面板底对比 |
|---|---|---|---|
| `--dim`（浅色） | `#7b8a9b`（3.53:1 ❌） | `#5f6f82` | **5.14:1** ✅（bg 4.75 / panel-2 4.97） |
| `--dim`（深色） | `#75869a`（4.45:1 ❌） | `#8b9cb0` | **5.91:1** ✅（bg 6.47 / panel-2 5.51） |

### P3 点击目标

`.btn.sm` 与 `.seg button` 统一 `min-height: 28px`（padding 同步 4px 9px / 5px 12px），实测判定按钮高 **28 px**。

### P4 布局自适应

- 波形区 `.wf { height: clamp(232px, 33vh, 396px) }` —— 小屏不挤工具条、大屏不浪费垂直空间。
  实测 1024→253px、1280→264、1440→297、1920→356、2560→396。
- 量测工具条按「标签+控件」包成 `.field`（`inline-flex; flex:none`）⇒ 换行时整组一起换；
  输入框 74→66 / 58→52px、跨度选项 `S ±10 s（20 s）` → `S±10s`（完整说明移到 `title`）、
  滤波选项文案压缩（`自适应（推荐）` → `自适应`，详情进 `hint`+`title`，后端 `VIEW_MODES` 新增 `hint` 字段）。
  实测 1280 宽度工具条 **114px → 78px**（3 行 → 2 行），≥1920 为单行 42px。

### P5 顶栏计数分级

`.chip` 分三层，并用 `.stats .chip.xxx`（0-3-0）提特异性压过 `.chip` 的 `display`：

| 层 | 收起断点 | 收起的 chip |
|---|---|---|
| `.mid` | ≤1560 | 显示 / 半周期 / 体检 |
| `.lo` | ≤1180 | 待复核（保留 共 / 已判 / 合格 / 不合格） |

另：≤1180 收起副标题 `.brand span` 与 `导出视图`/`导出核验`（`.hide-sm`）。实测再无截断：

| 宽度 | 可见 chip 数 | 需要/可用 |
|---|---|---|
| 1024 / 1140 | 4 | 289 / 289 |
| 1280 | 5 | 358 / 358 |
| ≥1920 | 8 | 无溢出 |

---

## 3. 验收（五档实测）

| 宽度 | 抽屉按钮 | 工具条高 | 波形高 | chips | 横向滚动 | JS 报错 |
|---|---|---|---|---|---|---|
| 1024×768 | 有 | 78 | 253 | 4 | 无 | 0 |
| 1280×800 | — | 78 | 264 | 5 | 无 | 0 |
| 1440×900 | — | 78 | 297 | 5 | 无 | 0 |
| 1920×1080 | — | 42 | 356 | 8 | 无 | 0 |
| 2560×1440 | — | 42 | 396 | 8 | 无 | 0 |

1024 抽屉实测：点「判定」→ 面板滑入（左边界 680，右侧露出 344px），判定按钮高 28px；
点遮罩 → 面板移出（`translateX(101%)`）。

`pytest` 168 passed；`vue-tsc` 0 错误。

---

## 4. 后续可选（未做）

1. **中栏宽度 ≤900px 时工具条仍两行** —— 可把「跨度/滤波」收进一个齿轮弹层，再省 36px。
2. **左栏在 ≤1180 仍占 236px** —— 可做同样的抽屉，把中栏让给波形。
3. **表格/列表虚拟滚动** —— 目前一次最多 400 行，够用；若放到 2000+ 再考虑。
4. **键盘焦点可见性** —— 已有 `outline`，但列表项未做 roving tabindex。

---

## 5. 复现脚本

- `/tmp/audit_ui.mjs` —— 按钮尺寸 / 文字溢出 / 对比度 / 焦点环 / 三栏宽度
- `/tmp/audit3.mjs`、`/tmp/audit_final.mjs` —— 五档响应式（1024/1280/1440/1920/2560）+ 抽屉交互，截图 `/tmp/shots/final-<w>.png`、`final-1024-drawer.png`
- `/tmp/header_probe.mjs` —— 顶栏 chip 截断判定（`scrollWidth > clientWidth`）
- `/tmp/bar_probe.mjs` —— 工具条每行元素宽度明细
- `/tmp/contrast_check.mjs` —— 双主题计算色取值

浏览器：`/usr/bin/google-chrome` + playwright（`/home/ljl/.npm-global/lib/node_modules/playwright`）。
