/** 后端 API 封装（单一出口；所有请求都带 token / 统一错误处理）。 */

export type Decision = 'pending' | 'pass' | 'fail' | 'flag' | 'cycle'

export interface RecordRow {
  id: string
  station: string
  event: string
  basename: string
  lineage: string
  period: string
  sPick: number | null
  grade: string
  phi: number | null
  dt: number | null
  snr: number | null
  bandLo: number | null
  bandHi: number | null
  wbeg: number | null
  wend: number | null
  source: string
  nMfast: number
  maxSnr: number | null
  nogradeReason: string
  nogradeCode: string
  nogradeText: string
  decision: Decision
  decisionLabel: string
  comment: string
  reviewedAt: string
  dist: number | null
  baz: number | null
  evla: number | null
  evlo: number | null
  evdp: number | null
  stla: number | null
  stlo: number | null
  mag: number | null
  time: string
  sizeOk: boolean | null
}

export interface FilterSpec {
  text: string
  lineage: string
  period: string
  grade: string
  decision: string
  health: string
  nograde: string
  station: string
  dedupe: boolean
  hideSnr2: boolean
  hideNograde: boolean
  queueOnly: boolean
  sort: string
  ascending: boolean
}

export interface TableStats {
  total: number
  shown: number
  groups: number
  counts: Record<Decision, number>
  grades: Record<string, number>
  reasons: Record<string, number>
  hidden: { snr2: number; nograde: number }
  doneVisible: number
  dedupe: boolean
}

/** 逐条体检结果（精简版，前端只用到这几项）。 */
export interface HealthJson {
  level: 'ok' | 'warn' | 'bad' | 'no_data' | 'no_prod' | string
  level_label?: string
  n_win?: number
  prod_phi_dev?: number | null
  prod_dt_dev?: number | null
  reasons?: string[]
}

export interface MeasurementJson {
  engine: string
  variant: string
  mode: string
  status: string
  phi: number | null
  phiFolded: number | null
  dt: number | null
  dtMs: number | null
  window: [number | null, number | null]
  band: [number | null, number | null]
  grade: string
  note: string
  runtime: number | null
  createdAt: string
  quality: Record<string, number | null>
  isOk: boolean
  hasFs: boolean
  hasSurface: boolean
  sPick: number | null
  isProduction?: boolean
}

export interface WaveformJson {
  recordId: string
  fs: number
  t0: number
  npts: number
  t: number[]
  e: number[]
  n: number[]
  z: number[]
  fullT: [number, number]
  /** 实际绘制范围（S 附近 span 秒，或整条记录） */
  viewT: [number, number]
  /** 实际跨度（秒） */
  span: number
  /** 画图用的预处理模式 id（raw / demean / linear / bp_*） */
  pre?: string
  preLabel?: string
  sPick: number | null
  meta: Record<string, number | string | null>
}

/** 导入面板的三条路径 + 两个隐藏开关。 */
export interface DataPaths {
  data_roots: string[]
  mfast_root: string
  mfast_table_tsv: string
  mfast_all_tsv?: string
  mfast_nograde_tsv?: string
  hide_snr_below2?: boolean
  hide_nograde?: boolean
}

export interface JobJson {
  id: string
  kind: string
  state: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  progress: number
  message: string
  error: string
  elapsed: number
}

const TOKEN = new URLSearchParams(location.search).get('token') || ''
if (TOKEN) sessionStorage.setItem('sws-token', TOKEN)
const tok = () => TOKEN || sessionStorage.getItem('sws-token') || ''
// 同源链接（<a target=_blank> 打开导出图）带不了自定义 header ⇒ 也存一份 cookie，
// 免得把 token 拼进 URL（会进浏览器历史/Referer/服务端日志）。
if (TOKEN) {
  document.cookie = `sws_token=${encodeURIComponent(TOKEN)}; path=/; SameSite=Lax`
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(path: string, init?: RequestInit, timeoutMs = 0): Promise<T> {
  const headers: Record<string, string> = {
    ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
    ...(tok() ? { 'X-SWS-Token': tok() } : {}),
  }
  const ctl = timeoutMs ? new AbortController() : null
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null
  try {
    const r = await fetch(path, { ...init, headers, signal: ctl?.signal })
    if (!r.ok) {
      let detail = r.statusText
      try {
        const j = await r.json()
        if (j && j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
      } catch { /* 非 JSON */ }
      throw new ApiError(r.status, detail)
    }
    if (r.status === 204) return undefined as T
    const ct = r.headers.get('content-type') || ''
    if (ct.includes('application/json')) return (await r.json()) as T
    return (await r.text()) as unknown as T
  } finally {
    if (timer) clearTimeout(timer)
  }
}

export const api = {
  workspace: () => req<any>('/api/workspace'),
  facets: () => req<{ lineages: string[]; periods: string[]; stations: string[] }>('/api/facets'),
  scan: (force = false, dataset?: string) =>
    req<{ job: JobJson }>('/api/scan', { method: 'POST', body: JSON.stringify({ force, dataset }) }),
  job: (id: string) => req<{ job: JobJson; result: any }>(`/api/jobs/${id}`, undefined, 60000),
  jobs: () => req<{ jobs: JobJson[] }>('/api/jobs'),
  cancelJob: (id: string) => req(`/api/jobs/${id}/cancel`, { method: 'POST' }),
  query: (filter: FilterSpec, offset = 0, limit = 300) =>
    req<{ rows: RecordRow[]; total: number; stats: TableStats; offset: number; limit: number }>(
      '/api/records/query',
      { method: 'POST', body: JSON.stringify({ ...filter, offset, limit }) },
      20000),
  record: (id: string) => req<any>(`/api/records/${encodeURIComponent(id)}`),
  /** 切记录用的合并请求：详情 + 波形 + 历史（+ 指定 tab 的绘图数据） */
  bundle: (id: string, opts: { pre?: string; span?: number; tab?: string; maxpts?: number } = {}) => {
    const q = new URLSearchParams()
    if (opts.pre) q.set('pre', opts.pre)
    if (opts.span) q.set('span', String(opts.span))
    if (opts.tab) q.set('tab', opts.tab)
    if (opts.maxpts) q.set('maxpts', String(opts.maxpts))
    return req<any>(`/api/records/${encodeURIComponent(id)}/bundle?${q}`, undefined, 60000)
  },
  waveform: (id: string, maxpts = 20000, pre?: string, span = 20) =>
    req<WaveformJson>(`/api/records/${encodeURIComponent(id)}/waveform?maxpts=${maxpts}&span=${span}` +
      (pre ? `&pre=${encodeURIComponent(pre)}` : '')),
  setViewPre: (mode: string) =>
    req<{ viewPre: string; label: string; modes: { id: string; label: string }[] }>(
      '/api/workspace/preprocess', { method: 'PATCH', body: JSON.stringify({ mode }) }),
  history: (id: string) => req<any>(`/api/records/${encodeURIComponent(id)}/history`),
  plot: (id: string, which: 'fs' | 'motion' | 'surface', variant?: string) =>
    req<any>(`/api/records/${encodeURIComponent(id)}/plotdata/${which}` +
      (variant ? `?variant=${encodeURIComponent(variant)}` : '')),
  measure: (id: string, body: any) =>
    req<any>(`/api/records/${encodeURIComponent(id)}/measure`, { method: 'POST', body: JSON.stringify(body) }, 120000),
  measureJob: (id: string, body: any) =>
    req<{ job: JobJson }>(`/api/records/${encodeURIComponent(id)}/measure/job`, { method: 'POST', body: JSON.stringify(body) }),
  engines: () => req<{ engines: any[] }>('/api/engines'),
  /** 全库批量测量（没有 MFAST 时也能出 φ/δt）。返回 job，进度走 /api/jobs/{id}。 */
  batchMeasure: (body: {
    engine?: string; band?: number[]; windowPre?: number; windowPost?: number
    tlagMax?: number; limit?: number | null; skipMeasured?: boolean
  }) => req<{ job: JobJson }>('/api/measure/batch', { method: 'POST', body: JSON.stringify(body) }),
  check: (id: string, wantSurface: boolean, tlagMax: number) =>
    req<any>(`/api/records/${encodeURIComponent(id)}/check`,
      { method: 'POST', body: JSON.stringify({ wantSurface, tlagMax }) }, 120000),
  checkJob: (id: string, wantSurface: boolean, tlagMax: number) =>
    req<{ job: JobJson }>(`/api/records/${encodeURIComponent(id)}/check/job`,
      { method: 'POST', body: JSON.stringify({ wantSurface, tlagMax }) }),
  setReview: (id: string, decision: Decision, comment = '', reviewer = '') =>
    req<any>(`/api/records/${encodeURIComponent(id)}/review`,
      { method: 'PUT', body: JSON.stringify({ decision, comment, reviewer }) }),
  clearReview: (id: string) => req(`/api/records/${encodeURIComponent(id)}/review`, { method: 'DELETE' }),
  undoReview: (id: string) => req<any>(`/api/records/${encodeURIComponent(id)}/review/undo`, { method: 'POST' }),
  annotation: (id: string) => req<any>(`/api/records/${encodeURIComponent(id)}/annotation`),
  saveAnnotation: (id: string, body: any) =>
    req<any>(`/api/records/${encodeURIComponent(id)}/annotation`, { method: 'POST', body: JSON.stringify(body) }),
  map: (body: any) => req<any>('/api/map', { method: 'POST', body: JSON.stringify(body) }),
  mfastPanels: (id: string) => req<any>(`/api/records/${encodeURIComponent(id)}/mfast-panels`),
  healthResults: (full = false) =>
    req<{ results: Record<string, HealthJson>; counts: Record<string, number>; n: number }>(
      `/api/health/results${full ? '?full=1' : ''}`, undefined, 30000),
  healthBatch: (limit?: number) => 
    req<{ job: JobJson }>(`/api/health/batch${limit ? `?limit=${limit}` : ''}`, { method: 'POST' }),
  exportViewCsv: async (filter: FilterSpec) => {
    const r = await fetch('/api/export/view.csv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(tok() ? { 'X-SWS-Token': tok() } : {}) },
      body: JSON.stringify(filter),
    })
    if (!r.ok) throw new ApiError(r.status, await r.text())   // 别把错误 JSON 当 CSV 下载
    return r.blob()
  },
  exportReviewCsv: async () => {
    const r = await fetch('/api/export/review.csv', { headers: tok() ? { 'X-SWS-Token': tok() } : {} })
    if (!r.ok) throw new ApiError(r.status, await r.text())
    return r.blob()
  },
  exportAnnotations: async () => {
    const r = await fetch('/api/export/annotations.csv', { headers: tok() ? { 'X-SWS-Token': tok() } : {} })
    if (!r.ok) throw new ApiError(r.status, await r.text())
    return r.blob()
  },
  // ------------------------------------------------ 导入数据（数据目录配置）
  dataConfig: () => req<any>('/api/config/data'),
  preflight: (body: DataPaths) =>
    req<{ job: JobJson }>('/api/config/data/preflight',
      { method: 'POST', body: JSON.stringify(body) }),
  saveDataConfig: (body: DataPaths & { rescan: boolean }) =>
    req<any>('/api/config/data', { method: 'POST', body: JSON.stringify(body) }, 60000),
  fsDirs: (path: string) =>
    req<{ path: string; parent: string; dirs: { name: string; path: string }[]; truncated: boolean }>(
      `/api/fs/dirs?path=${encodeURIComponent(path)}`),
  // token 不再放 URL（有 cookie 兜底，见上方 document.cookie）
  figureSvg: (id: string, which: string) =>
    `/api/export/figure.svg?record_id=${encodeURIComponent(id)}&which=${which}`,
}

/** 触发浏览器下载。 */
export function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

/** 任务进度 WebSocket（断线自动重连）。 */
export function openJobSocket(onJob: (j: JobJson) => void): () => void {
  let ws: WebSocket | null = null
  let closed = false
  let retry = 0
  const connect = () => {
    if (closed) return
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const url = `${proto}://${location.host}/ws/jobs${tok() ? `?token=${tok()}` : ''}`
    ws = new WebSocket(url)
    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data)
        if (data && data.id) onJob(data as JobJson)
      } catch { /* ignore */ }
    }
    ws.onclose = (e: CloseEvent) => {
      if (e.code === 4401) { closed = true; return }   // token 失效：别再无限重连
      if (closed) return
      retry = Math.min(retry + 1, 6)
      setTimeout(connect, 400 * retry)
    }
    ws.onopen = () => { retry = 0 }
  }
  connect()
  const pinger = setInterval(() => {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send('ping')
  }, 20000)
  return () => { closed = true; clearInterval(pinger); ws?.close() }
}
