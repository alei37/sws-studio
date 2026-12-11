# Web API 速查

完整 OpenAPI：服务启动后访问 `http://127.0.0.1:8765/api/docs`（或 `/api/openapi.json`）。
本文只列前端实际用到的接口与关键字段；全部路径前缀 `/api`，JSON，`camelCase`。

## 鉴权

- 仅本机：无 token。
- 局域网：所有请求带 `X-SWS-Token: <token>`（前端会把 URL 里的 `?token=` 存进 sessionStorage 后自动带上）；
  WebSocket 必须带 `?token=<token>`。

## 记录表

`POST /records/query`

```jsonc
// 请求
{"text":"", "lineage":"", "period":"", "grade":"all|ab|cd|nonab|null",
 "decision":"all|pending|pass|fail|flag|cycle", "nograde":"all|graded|snr_gate|grader_crash|pre_reject",
 "station":"", "dedupe":true, "hideSnr2":true, "hideNograde":true,
 "sort":"station|event|grade|snr|phi|dt|decision", "ascending":true,
 "offset":0, "limit":400}
// 响应
{"rows":[RecordRow], "total":2480,
 "stats":{"total":8341,"shown":2480,"groups":4214,
          "counts":{"pending":0,"pass":10,"fail":3,"flag":3,"cycle":0},
          "grades":{"A":1,"A..":0,"B..":0,"C..":0,"D..":0,"N":1000},
          "hidden":{"snr2":972,"nograde":762},"doneVisible":8}}
```

`RecordRow` 关键字段：`id / station / event / lineage / period / grade / phi / dt / snr /
maxSnr / nogradeCode / decision / comment / dist / baz / sPick`。

> ⚠ 去重口径：组键 `(station, period, basename)`，组内保留血缘优先级 `real > nlloc > velest`
> 的那一条；SNR<2 与无评级隐藏**在去重之后**执行（代表被隐藏则整组隐藏）。

## 单条记录

| 接口 | 关键字段 |
|---|---|
| `GET /records/{id}` | `record`(RecordRow) `review` `mfastRows`(历史行，生产行在前) `bestRow` `saved` |
| `GET /records/{id}/waveform?maxpts=20000` | `t/e/n/z`（归一化前原始幅值）`fullT` `sPick` `meta.size_detail` |
| `GET /records/{id}/history` | `measurements`（历史 MFAST 转 Measurement）`summary` |
| `GET /records/{id}/plotdata/{fs\|motion\|surface}` | `available` + `data`（见下） |
| `GET /records/{id}/plotfig/{fs\|motion\|surface}.svg` | SVG/PNG 导出图 |

绘图数据：

```jsonc
// fs
{"t":[…], "fast":[…], "slow":[…], "slowAligned":[…], "scale":8.73, "sPick":8.295}
// 乘回 scale 即得 core 的原始 artifacts 数组（对拍用）
// motion
{"raw":{"slow":[…],"fast":[…]}, "corrected":{"slow":[…],"fast":[…]}}
// surface
{"phi":[…], "lag":[…], "z":[[…]], "vmin":0.1, "vmax":0.9, "best":{"phi":19,"lag":0.055}}
```

## 测量

`POST /records/{id}/measure`

```jsonc
{"engine":"ev_fast", "window":[7.8,9.2], "band":[1,8], "tlagMax":0.5, "save":true}
```

慢内核（`mfast`）用 `POST /records/{id}/measure/job` → 返回 `{"job":{...}}`，结果在 `/jobs/{id}`。

## 检查 MFAST

`POST /records/{id}/check` `{"wantSurface":true,"tlagMax":0.5}`

```jsonc
{"state":"ok|no_prod|no_entry|no_data", "source":"…",
 "summary":{"n":75,"n_null":0,"phi_median":21.5,"dt_median":0.05,"prod_phi":19.0,
            "qc_level":"ok","qc_label":"稳","window_ok":true},
 "stability":{"rows":[…],"prodPhi":19,"prodDt":0.055,"fixed":{"xMin":0,"xMax":30}},
 "surface":{…}|null, "hasPanels":true}
```

## 判定

| 接口 | 说明 |
|---|---|
| `PUT /records/{id}/review` `{"decision":"pass","comment":"…"}` | decision ∈ `pending/pass/fail/flag/cycle` |
| `DELETE /records/{id}/review` | 清除 |
| `POST /records/{id}/review/undo` | 撤销上一条（走 `reviews_history`） |
| `GET /records/{id}/review/history` | 判定历史 |

## 任务

| 接口 | 说明 |
|---|---|
| `POST /scan` | `{"force":false,"dataset":"config"}` → job |
| `GET /jobs` / `GET /jobs/{id}` | 列表 / 详情（`state/progress/message/error/result`） |
| `POST /jobs/{id}/cancel` | 取消（排队中直接不发车） |
| `WS /ws/jobs` | 每次状态变化推一条 `JobJson`（前端断线自动重连） |

## 导出

| 接口 | 产物 |
|---|---|
| `GET /export/review.csv` | 判定库全量（`decision` + `review` 两套词表） |
| `POST /export/view.csv` | 当前筛选视图（同 RecordRow 列） |
| `GET /export/annotations.csv` | 标注表 |
| `POST /export/queue.tsv` | 回写核验队列 TSV（目标已存在会备份 `.bak`） |
