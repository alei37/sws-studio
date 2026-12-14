/** 全局状态（Pinia）：工作区、筛选、当前记录、测量、检查结果、任务进度。 */
import { defineStore } from 'pinia'
import { api, openJobSocket, type Decision, type FilterSpec, type HealthJson, type JobJson,
  type MeasurementJson, type RecordRow, type TableStats, type WaveformJson } from './api'

export type Mode = 'review' | 'check' | 'annotate' | 'map'
export type Tab = 'fs' | 'motion' | 'surface' | 'stability' | 'panels'
export type Theme = 'light' | 'dark' | 'auto'

const MQ_DARK = '(prefers-color-scheme: dark)'

/** 把「期望主题」解析成实际生效的 light/dark，并写到 <html data-theme>。 */
function resolveTheme(want: Theme): 'light' | 'dark' {
  if (want === 'auto') {
    const mq = window.matchMedia?.(MQ_DARK)
    return mq?.matches ? 'dark' : 'light'
  }
  return want === 'dark' ? 'dark' : 'light'
}

/** 应用主题：写 data-theme、记忆选择、通知所有画布重绘。 */
export function applyTheme(want: Theme, persist = true): 'light' | 'dark' {
  const resolved = resolveTheme(want)
  document.documentElement.dataset.theme = resolved
  document.documentElement.style.colorScheme = resolved   // 原生控件（select/滚动条）也跟着变
  if (persist) localStorage.setItem(LS.theme, want)
  window.dispatchEvent(new Event('themechange'))
  return resolved
}

/** 监听系统主题变化；auto 模式下系统一换，页面立刻跟着换。返回取消函数。 */
export function watchSystemTheme(onChange: (dark: boolean) => void): () => void {
  const mq = window.matchMedia?.(MQ_DARK)
  if (!mq) return () => {}
  const handler = (e: MediaQueryListEvent) => onChange(e.matches)
  mq.addEventListener('change', handler)
  return () => mq.removeEventListener('change', handler)
}

let _toastTimer = 0
/** 记录代次：每次切记录 +1；异步回包只在代次未变时写入状态（防旧记录覆盖新记录） */
let _gen = 0          // 记录选择代次（select 用）
let _qseq = 0         // 列表查询序号（reload/loadMore 用；旧响应不许写回）

const LS = {
  theme: 'sws-theme',
  filter: 'sws-filter',
  modes: 'sws-ui',
}

function loadJson<T>(key: string, fb: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? { ...fb, ...JSON.parse(raw) } : fb
  } catch { return fb }
}

export const defaultFilter = (): FilterSpec => ({
  text: '', lineage: '', period: '', grade: 'all', decision: 'all',
  health: 'all', nograde: 'all', station: '', dedupe: true,
  hideSnr2: true, hideNograde: true, queueOnly: false,
  sort: 'station', ascending: true,
})

export const useStore = defineStore('sws', {
  state: () => ({
    ready: false,
    error: '' as string,
    toast: '' as string,
    workspace: null as any,
    facets: { lineages: [] as string[], periods: [] as string[], stations: [] as string[] },
    rows: [] as RecordRow[],
    total: 0,
    stats: null as TableStats | null,
    filter: loadJson<FilterSpec>(LS.filter, defaultFilter()),
    currentId: '' as string,
    current: null as any,
    waveform: null as WaveformJson | null,
    measurements: [] as MeasurementJson[],
    activeVariant: '' as string,
    plotFs: null as any,
    plotMotion: null as any,
    plotSurface: null as any,
    check: null as any,
    checkJob: '' as string,
    /** record_id → 精简体检结果（level/标签/窗数/偏离/原因） */
    health: {} as Record<string, HealthJson>,
    // 人眼标注（标注模式）：quality_label / split_confidence / 备注
    /** 窄屏右栏抽屉是否拉开（宽屏无意义，CSS 直接常驻显示） */
    rightOpen: false,
    annotation: null as any,
    annoQuality: '' as string,
    annoConfidence: null as number | null,
    annoNote: '' as string,
    healthCounts: {} as Record<string, number>,
    healthN: 0,
    healthJob: '' as string,
    mode: 'review' as Mode,
    tab: 'fs' as Tab,
    // light | dark | auto（auto = 跟随主机/系统的 prefers-color-scheme）
    theme: (localStorage.getItem(LS.theme) as Theme) || 'auto',
    /** auto 模式下「此刻实际是深色还是浅色」——所有画布/图表按这个取色 */
    resolvedTheme: 'light' as 'light' | 'dark',
    /** 系统是否声明了浅色偏好（auto 循环三态时用来跳过一半） */
    systemDark: false,
    // 看波形的预处理：只影响画图，不参与测量（raw / demean / linear / bp_0.02_20 …）
    viewPre: 'auto' as string,
    viewPreModes: [] as { id: string; label: string; hint?: string }[],
    /** 波形显示跨度（秒，以 S 为中心） */
    viewSpan: 20,
    busy: '' as string,
    jobs: {} as Record<string, JobJson>,
    engines: [] as any[],
    engine: 'ev_fast',
    band: [1, 8] as [number, number],
    tlagMax: 0.5,
    window: [0, 0] as [number, number],
    /** window 属于哪条记录（切记录途中 window 还是上一条的 ⇒ 不许拿去测量） */
    windowFor: '' as string,
    /** 导入数据面板：是否打开 + 当前填的路径 + 预检进度/报告 */
    importOpen: false,
    importPaths: { data_roots: [] as string[], mfastRoot: '', tableTsv: '' },
    importBusy: '' as string,
    importReport: null as any,
    importDone: false,
    /** 批量自动测量（无 MFAST 时兜底）：job id + 进度 + 上次结果 */
    batchMeasureJob: '' as string,
    batchMeasurePct: 0,
    batchMeasureMsg: '',
    batchMeasureResult: null as any,
    commentDraft: '' as string,
    undoStack: [] as string[],
    lastMeasureVariant: '' as string,
    measuring: false as boolean,
    loadingMore: false as boolean,
    lastMeasure: null as any,
    /** 当前「本次测量」是不是真的写库了（false = 拖窗预览） */
    lastMeasureSaved: true,
    healthReady: false as boolean,
  }),
  actions: {
    // ---------------------------------------------------------- 启动
    async boot() {
      // 主题：先按用户选择（默认 auto = 跟随主机）落定，再接管系统变化
      this.systemDark = !!window.matchMedia?.(MQ_DARK)?.matches
      this.resolvedTheme = applyTheme(this.theme, false)
      watchSystemTheme((dark) => {
        this.systemDark = dark
        if (this.theme === 'auto') this.setTheme('auto')
      })
      try {
        const [ws, facets, eng] = await Promise.all([
          api.workspace(), api.facets(), api.engines(),
        ])
        this.workspace = ws
        this.facets = facets
        this.engines = eng.engines
        const d = ws.defaults || {}
        if (d.band) this.band = [d.band[0], d.band[1]]
        if (d.tlagMax) this.tlagMax = d.tlagMax
        this.viewPre = ws.viewPre || this.viewPre
        this.viewPreModes = ws.viewPreModes || []
        this.healthReady = !!ws.health?.ready
        this.healthN = Number(ws.health?.n || 0)
        this.healthCounts = ws.health?.counts || {}
        if (this.healthReady) {
          // 逐条体检结果存在服务端内存里 ⇒ 刷新页面要重新取（精简版，几百 KB）
          try {
            const h = await api.healthResults()
            this.health = h.results || {}
            this.healthCounts = h.counts || this.healthCounts
            this.healthN = Number(h.n || this.healthN)
          } catch { /* 取不到只影响徽标，不影响筛选（筛选走后端） */ }
        }
        this.filter = { ...defaultFilter(), ...this.filter }
        this.ready = true
        if (ws.records > 0) await this.reload()
        else this.status('尚未扫描：点右上角「扫描」')
      } catch (e: any) {
        this.error = `后端连接失败：${e.message}`
      }
      openJobSocket((j) => this.onJob(j))
    },

    status(msg: string) {
      this.toast = msg
      window.clearTimeout(_toastTimer)
      _toastTimer = window.setTimeout(() => { this.toast = '' }, 4000)
    },

    setTheme(t: Theme) {
      this.theme = t
      this.resolvedTheme = applyTheme(t)
      this.systemDark = !!window.matchMedia?.(MQ_DARK)?.matches
    },

    /** 在三态间轮转：跟随主机 → 浅色 → 深色 → 跟随主机 */
    cycleTheme() {
      const order: Theme[] = ['auto', 'light', 'dark']
      this.setTheme(order[(order.indexOf(this.theme) + 1) % 3])
    },

    // ---------------------------------------------------------- 记录表
    async reload(keepSelection = true) {
      localStorage.setItem(LS.filter, JSON.stringify(this.filter))
      const seq = ++_qseq                       // 新的一轮筛选：作废所有在途查询
      this.busy = '加载记录…'
      try {
        const res = await api.query(this.filter, 0, 400)
        if (seq !== _qseq) return               // 期间又改了筛选 ⇒ 丢弃这次结果
        this.rows = res.rows
        this.total = res.total
        this.stats = res.stats
        if (!keepSelection || !this.rows.some(r => r.id === this.currentId)) {
          if (this.rows.length) await this.select(this.rows[0].id)
          else this.clearCurrent()
        } else {
          const r = this.rows.find(x => x.id === this.currentId)!
          this.currentId = r.id
        }
      } catch (e: any) {
        if (seq === _qseq) this.error = e.message
      } finally {
        if (seq === _qseq) this.busy = ''
      }
    },

    /** 续加载下一页（列表一次只取 400 条，视图里可能有几千条）。 */
    async loadMore() {
      if (this.loadingMore || this.rows.length >= this.total) return
      const seq = _qseq                          // 只接同一轮筛选的续页
      this.loadingMore = true
      try {
        const res = await api.query(this.filter, this.rows.length, 400)
        if (seq !== _qseq) return                // 筛选已变 ⇒ 这批是旧条件的结果，别拼进来
        const seen = new Set(this.rows.map(r => r.id))
        this.rows = [...this.rows, ...res.rows.filter(r => !seen.has(r.id))]
        this.total = res.total
      } catch (e: any) {
        this.error = `加载更多失败：${e.message}`
      } finally {
        this.loadingMore = false
      }
    },

    setFilter(patch: Partial<FilterSpec>) {
      this.filter = { ...this.filter, ...patch }
      return this.reload()
    },

    // ---------------------------------------------------------- 导入数据
    async openImport() {
      this.importOpen = true
      this.importReport = null
      this.importDone = false
      this.importBusy = ''
      try {
        const d = await api.dataConfig()
        this.importPaths = {
          data_roots: d.data_roots?.length ? [...d.data_roots] : [''],
          mfastRoot: d.mfast_root || '',
          tableTsv: d.mfast_table_tsv || '',
        }
      } catch (e: any) {
        this.toast = `读取配置失败：${e.message}`
      }
    },

    closeImport() {
      this.importOpen = false
      this.importBusy = ''
    },

    /** 预检走后台 job（全库遍历 10–30 s），拿到结果前不允许保存。 */
    async runPreflight() {
      const roots = this.importPaths.data_roots.map((r) => r.trim()).filter(Boolean)
      if (!roots.length) { this.toast = '先填 SAC 根目录'; return }
      this.importBusy = '预检中…'
      this.importReport = null
      this.importDone = false
      try {
        const { job } = await api.preflight({
          data_roots: roots,
          mfast_root: this.importPaths.mfastRoot.trim(),
          mfast_table_tsv: this.importPaths.tableTsv.trim(),
        })
        // 轮询（预检很慢，不能靠 ws：ws 只推进度，结果还得取一次）
        for (let i = 0; i < 600; i++) {
          await new Promise((r) => setTimeout(r, 500))
          const st = await api.job(job.id)
          if (st.job.state === 'running' || st.job.state === 'queued') {
            this.importBusy = `预检中… ${(st.job.progress * 100).toFixed(0)}% ${st.job.message || ''}`
            continue
          }
          if (st.job.state === 'failed') throw new Error(st.job.error || '预检失败')
          if (st.job.state === 'cancelled') throw new Error('预检已取消')
          this.importReport = st.result
          this.importDone = true
          break
        }
      } catch (e: any) {
        this.toast = `预检失败：${e.message}`
      } finally {
        this.importBusy = ''
      }
    },

    async saveImport() {
      const roots = this.importPaths.data_roots.map((r) => r.trim()).filter(Boolean)
      this.importBusy = '保存并扫描…'
      try {
        const r = await api.saveDataConfig({
          data_roots: roots,
          mfast_root: this.importPaths.mfastRoot.trim(),
          mfast_table_tsv: this.importPaths.tableTsv.trim(),
          rescan: true,
        })
        this.toast = r.job
          ? `已保存到 ${r.savedTo}，正在重新扫描…`
          : `已保存到 ${r.savedTo}`
        this.importOpen = false
        this.importReport = null
        this.importDone = false
        // 扫描结束后前端自己拉一次工作区状态（比等 ws 简单）
        if (r.job) setTimeout(() => this.refreshAfterScan(r.job.id), 800)
      } catch (e: any) {
        this.toast = `保存失败：${e.message}`
      } finally {
        this.importBusy = ''
      }
    },

    /** 全库批量测量（EV 内核）。没有 MFAST 时用它先出一版 φ/δt。 */
    async runBatchMeasure(opts: { limit?: number | null } = {}) {
      if (this.batchMeasureJob) { this.toast = '已经有一批在跑了'; return }
      try {
        const { job } = await api.batchMeasure({
          engine: 'ev_fast', band: [1, 8], windowPre: 0.5, windowPost: 0.9,
          tlagMax: this.tlagMax, limit: opts.limit ?? null, skipMeasured: true,
        })
        this.batchMeasureJob = job.id
        this.batchMeasurePct = 0
        this.batchMeasureMsg = '排队中…'
        this.batchMeasureResult = null
        let lastPct = -1
        for (let i = 0; i < 20000; i++) {
          await new Promise((r) => setTimeout(r, 700))
          const st = await api.job(job.id)
          this.batchMeasurePct = st.job.progress
          this.batchMeasureMsg = st.job.message || ''
          if (st.job.state === 'running' || st.job.state === 'queued') {
            if (Math.floor(st.job.progress * 100) !== lastPct) {
              lastPct = Math.floor(st.job.progress * 100)
              this.busy = `自动测量 ${lastPct}%`
            }
            continue
          }
          this.batchMeasureResult = st.result
          if (st.job.state === 'failed') throw new Error(st.job.error || '测量失败')
          const r: any = st.result || {}
          this.toast = r.cancelled
            ? '自动测量已取消（已测的已存库，再点会接着跑）'
            : `自动测量完成：成功 ${r.n_done ?? 0} / 跳过 ${r.n_skip ?? 0} / ` +
              `无解 ${r.n_null ?? 0} / 失败 ${r.n_err ?? 0}，写库 ${r.n_saved ?? 0} 行`
          break
        }
      } catch (e: any) {
        this.toast = `自动测量失败：${e.message}`
      } finally {
        this.batchMeasureJob = ''
        this.busy = ''
        // 结果落在 measurements 表里 ⇒ 重查列表让每行带上新测量
        await this.reload(true)
      }
    },

    async cancelBatchMeasure() {
      if (!this.batchMeasureJob) return
      try {
        await api.cancelJob(this.batchMeasureJob)
        this.toast = '正在取消…'
      } catch (e: any) {
        this.toast = e.message
      }
    },

    /** 等扫描 job 跑完再刷新列表与统计。 */
    async refreshAfterScan(jobId: string) {
      this.busy = '重新扫描…'
      try {
        for (let i = 0; i < 1200; i++) {
          await new Promise((r) => setTimeout(r, 500))
          const st = await api.job(jobId)
          const s2 = st.job.state
          if (s2 === 'running' || s2 === 'queued') {
            this.busy = `重新扫描… ${(st.job.progress * 100).toFixed(0)}%`
            continue
          }
          break
        }
        await this.boot()
        this.toast = '数据已导入'
      } catch (e: any) {
        this.toast = `扫描后刷新失败：${e.message}`
      } finally {
        this.busy = ''
      }
    },

    async scan(force = false) {
      this.busy = '扫描中…'
      try {
        const { job } = await api.scan(force)
        this.jobs[job.id] = job
        this.status('扫描已开始')
      } catch (e: any) { this.error = e.message } finally { this.busy = '' }
    },

    async onJob(j: JobJson) {
      const prev = this.jobs[j.id]
      this.jobs[j.id] = j
      if (j.state === 'done' && (!prev || prev.state !== 'done')) {
        if (j.kind === 'scan') {
          this.status('扫描完成')
          await this.reload(false)
          this.healthReady = false
        } else if (j.kind === 'health') {
          // 结果可能由服务端持有（扫描后自动体检），以 /api/workspace 的 health 为准
          await this.reload()
          this.healthReady = true
          this.status('体检完成')
          try {
            const h = await api.healthResults()
            this.health = h.results || {}
            this.healthCounts = h.counts || {}
            this.healthN = Number(h.n || 0)
          } catch { /* 结果拉不到也不影响筛选（服务端已保存） */ }
        } else if (j.kind === 'measure') {
          const res = await api.job(j.id)
          const ms = res.result?.measurements || []
          if (ms.length) await this.afterMeasure(ms)
        } else if (j.kind === 'check') {
          const res = await api.job(j.id)
          if (res.result) this.check = res.result
        }
      }
      if (j.state === 'failed') this.status(`${j.kind} 失败：${j.error}`)
    },

    // ---------------------------------------------------------- 当前记录
    clearCurrent() {
      this.currentId = ''
      this.current = null
      this.waveform = null
      this.measurements = []
      this.lastMeasure = null
      this.lastMeasureSaved = true
      this.activeVariant = ''
      this.plotFs = this.plotMotion = this.plotSurface = null
      this.check = null
      this.annotation = null
      this.annoQuality = ''
      this.annoConfidence = null
      this.annoNote = ''
      this.commentDraft = ''
      this.window = [0, 0]
      this.windowFor = ''            // 没有记录 ⇒ 窗也失效，防着拿旧窗去测
    },

    async select(id: string) {
      if (!id) return
      if (this.currentId === id && this.current) return
      const gen = ++_gen
      this.currentId = id
      this.busy = '读取记录…'
      // 只有当前 tab 是「快慢波 / 质点运动」时才顺带取那张图：
      // 检查模式下这两张图根本不显示，以前也照拉不误（每切一条记录多 2 个请求）。
      const wantTab = (this.tab === 'fs' || this.tab === 'motion') ? this.tab : ''
      try {
        const b = await api.bundle(id, {
          pre: this.viewPre, span: this.viewSpan, tab: wantTab, maxpts: 20000,
        })
        if (gen !== _gen) return                 // 期间又切了记录
        this.current = b
        this.waveform = b.waveform
        this.commentDraft = b.review?.comment || ''
        const s = b.waveform?.sPick ?? b.record?.sPick
        const wf = b.waveform
        const d = this.workspace?.defaults || {}
        const pre = d.windowPre ?? 0.5
        const post = d.windowPost ?? 0.9
        const dur = wf?.fullT?.[1] ?? 0
        this.window = (s != null && dur > 0)
          ? [Math.max(0, s - pre), Math.min(dur, s + post)]
          : [Math.max(0, dur * 0.2), Math.min(dur, dur * 0.2 + 2.5)]
        this.windowFor = id                 // 窗现在属于这条记录了，才可以拿去测量

        // 历史测量（bundle 里已经带回，不再单独发 /history）
        const hist = b.history?.measurements || []
        this.measurements = hist
        this.activeVariant = hist.find((m: MeasurementJson) => m.isOk)?.variant
          || hist[0]?.variant || ''
        this.lastMeasure = null
        this.lastMeasureSaved = true

        // 绘图数据：bundle 里带回来的那张图直接用；其余按需在切 tab 时再取
        this.plotFs = null
        this.plotMotion = null
        this.plotSurface = null
        if (b.plot && b.plotTab === 'fs') this.plotFs = b.plot
        else if (b.plot && b.plotTab === 'motion') this.plotMotion = b.plot
        if (b.plot?.variants?.length) this.measurements = b.plot.variants

        this.check = null
        this.annotation = null
        this.annoQuality = ''
        this.annoConfidence = null
        this.annoNote = ''
        if (this.mode === 'annotate') this.loadAnnotation()
        // ⚠ 不再按 mode 强行改 tab：用户点过「目标函数」只该临时算一次面，
        //   不该让后面每切一条记录都被拽回「稳定性」（v0.18 遗留的行为）。
        if (this.tab === 'stability' && this.mode === 'check') await this.runCheck(false)
        else await this.ensurePlot(this.tab)
      } catch (e: any) {
        if (gen === _gen) this.error = `读取失败：${e.message}`
      } finally {
        if (gen === _gen) this.busy = ''
      }
    },

    async loadMeasurements() {
      const id = this.currentId
      if (!id) return
      const gen = _gen
      const h = await api.history(id)
      if (gen !== _gen || id !== this.currentId) return   // 切走了：丢弃
      this.measurements = h.measurements || []
      this.activeVariant = this.measurements.find((m: MeasurementJson) => m.isOk)?.variant
        || this.measurements[0]?.variant || ''
      this.lastMeasure = null
      this.lastMeasureSaved = true
    },

    /** 读入该记录已有的人眼标注（标注模式用）。 */
    async loadAnnotation() {
      const id = this.currentId
      if (!id) return
      const gen = _gen
      try {
        const r = await api.annotation(id)
        if (gen !== _gen || id !== this.currentId) return
        this.annotation = r.annotation || null
        this.annoQuality = r.annotation?.qualityLabel || ''
        this.annoConfidence = r.annotation?.splitConfidence ?? null
        this.annoNote = r.annotation?.note || ''
      } catch (e: any) {
        if (gen === _gen) this.error = `读标注失败：${e.message}`
      }
    },

    /** 保存人眼标注（追加式，不覆盖历史）。 */
    async saveAnnotation() {
      const id = this.currentId
      if (!id) return
      try {
        const r = await api.saveAnnotation(id, {
          tFast: null, tSlow: null,
          winStart: this.window[0], winEnd: this.window[1],
          decision: 'ok',
          qualityLabel: this.annoQuality,
          splitConfidence: this.annoConfidence,
          note: this.annoNote,
        })
        this.annotation = r.annotation || null
        this.status('标注已保存')
      } catch (e: any) {
        this.error = `保存标注失败：${e.message}`
      }
    },

    toggleRight() { this.rightOpen = !this.rightOpen },
    closeRight() { this.rightOpen = false },

    setAnnoQuality(q: string) { this.annoQuality = this.annoQuality === q ? '' : q },
    setAnnoConfidence(n: number) { this.annoConfidence = this.annoConfidence === n ? null : n },

    /** 按需加载某张图（同一记录已加载过就不重复请求）。 */
    async ensurePlot(tab: string, force = false) {
      const id = this.currentId
      if (!id) return
      if (tab !== 'fs' && tab !== 'motion') return
      const have = tab === 'fs' ? this.plotFs : this.plotMotion
      if (have && !force) return
      const gen = _gen
      try {
        const d = await api.plot(id, tab, this.activeVariant).catch(() => null)
        if (gen !== _gen || id !== this.currentId) return
        if (tab === 'fs') this.plotFs = d
        else this.plotMotion = d
        if (d?.variants?.length) this.measurements = d.variants
      } catch (e: any) {
        if (gen === _gen) this.error = `绘图数据加载失败：${e.message}`
      }
    },

    /** 兼容旧调用：两张图都取（仅"导出/对比"等需要时用）。 */
    async loadPlots() {
      await Promise.all([this.ensurePlot('fs', true), this.ensurePlot('motion', true)])
    },

    async loadSurface() {
      if (!this.currentId) return
      const id = this.currentId
      const s = await api.plot(id, 'surface', this.activeVariant).catch(() => null)
      if (this.currentId === id) this.plotSurface = s
    },

    // ---------------------------------------------------------- 测量
    /** ``save=false`` 只预览不落库（拖窗/改数字框时用）；空格与「测量」按钮才写库。 */
    async runMeasure(engine?: string, opts: { save?: boolean } = {}) {
      if (!this.currentId) return
      if (this.measuring) return                 // 防重入：连点空格不再并发写库
      // ⚠ 刚按 → 的时候 select() 还没回来：currentId 已是新记录、window 还是上一条的
      //   ⇒ 会把「A 的窗 + B 的数据」连同 save:true 写进库，事后从判定表看不出来。
      if (this.windowFor !== this.currentId) {
        this.status('记录还在加载，稍后再测')
        return
      }
      this.measuring = true
      this.busy = '测量中…'
      const engineId = engine || this.engine
      const id = this.currentId
      const gen = _gen
      try {
        const save = opts.save !== false
        const body = {
          engine: engineId, window: this.window, band: this.band,
          tlagMax: this.tlagMax, save,
        }
        const res = await api.measure(id, body)
        if (gen === _gen && id === this.currentId) {
          await this.afterMeasure(res.measurements || [], save)
        }
      } catch (e: any) {
        this.error = `测量失败：${e.message}`
      } finally {
        this.measuring = false
        if (gen === _gen) this.busy = ''
      }
    },

    async afterMeasure(ms: MeasurementJson[], saved = true) {
      const fresh = ms.filter(m => m.mode !== 'history')
      if (!fresh.length) return
      const best = fresh.find(m => m.isOk) || fresh[0]
      this.lastMeasure = best
      this.lastMeasureSaved = saved
      this.activeVariant = best.variant
      this.lastMeasureVariant = best.variant
      this.measurements = [...fresh, ...this.measurements.filter(
        m => !fresh.some(f => f.variant === m.variant && f.engine === m.engine))]
      // ⚠ 不要抢 tab：原来这里无条件 `this.tab = 'fs'`，导致「拖窗调参时想盯着
      //   质点运动/目标函数面」的人一松手就被拽回快慢波，等于每次调整都要多点一下。
      //   现在只刷新**当前正在看**的那张图（fs/motion 各 1 个请求，surface 也算一次）。
      const tab = this.tab
      if (tab === 'fs' || tab === 'motion') await this.ensurePlot(tab, true)
      else if (tab === 'surface') await this.loadSurface()
      // 预览不写库 ⇒ 提示里写清楚，免得用户以为已经存了
      this.status(`${saved ? '已测并保存' : '预览（未写库，空格保存）'}：` +
        `${best.engine} ${best.variant} ` +
        (best.isOk ? `φ=${best.phi?.toFixed(1)}° δt=${best.dtMs?.toFixed(0)} ms` : best.status))
    },

    setActiveVariant(v: string) {
      if (!v || v === this.activeVariant) return
      this.activeVariant = v
      this.loadPlots()
    },

    /** 换波形显示跨度（S 附近多少秒）；**不动测量窗**，只重拉显示数据。 */
    async setViewSpan(span: number) {
      if (!span || span === this.viewSpan) return
      this.viewSpan = span
      const id = this.currentId
      if (!id) return
      const gen = _gen
      try {
        const wf = await api.waveform(id, 20000, this.viewPre, span)
        if (gen === _gen && id === this.currentId) this.waveform = wf
      } catch (e: any) {
        this.error = `波形重载失败：${e.message}`
      }
    },

    /** 换「看波形」的预处理：重拉当前记录的波形（**不重算测量**）。 */
    async setViewPre(mode: string) {
      if (mode === this.viewPre) return
      this.viewPre = mode
      try {
        const r = await api.setViewPre(mode)      // 记住选择
        this.viewPreModes = r.modes?.length ? r.modes : this.viewPreModes
      } catch { /* 存不上不影响本次显示 */ }
      const id = this.currentId
      if (!id) return
      const gen = _gen
      try {
        const wf = await api.waveform(id, 20000, mode, this.viewSpan)
        if (gen === _gen && id === this.currentId) this.waveform = wf
      } catch (e: any) {
        this.error = `波形重载失败：${e.message}`
      }
    },

    useMfastWindow() {
      const b = this.current?.bestRow
      if (!b || b.wbeg == null || b.wend == null) {
        this.status('该记录没有生产表窗')
        return
      }
      this.window = [b.wbeg, b.wend]
      this.setBand(b.bandLo, b.bandHi)
      this.status(`已切到 MFAST 生产窗 ${b.wbeg.toFixed(2)}–${b.wend.toFixed(2)} s`)
    },

    useSWindow() {
      const s = this.waveform?.sPick ?? this.current?.record?.sPick
      const d = this.workspace?.defaults || {}
      if (s == null || !this.waveform) return
      const dur = this.waveform.fullT[1]
      this.window = [Math.max(0, s - (d.windowPre ?? 0.5)),
        Math.min(dur, s + (d.windowPost ?? 0.9))]
    },

    setBand(lo: number | null, hi: number | null) {
      if (lo != null && hi != null) this.band = [lo, hi]
    },

    // ---------------------------------------------------------- 检查
    async runCheck(wantSurface = false) {
      if (!this.currentId) return
      const id = this.currentId
      const gen = _gen
      this.busy = '检查中…'
      try {
        const res = await api.check(id, wantSurface, this.tlagMax)
        if (gen !== _gen || id !== this.currentId) return
        this.check = res
        if (res.state !== 'ok') this.status(res.source || '检查无数据')
        else this.status(`检查完成：${res.qc?.level_label || res.qc?.level} · ` +
          `窗 ${res.stability?.summary?.n ?? 0}`)
      } catch (e: any) {
        if (gen === _gen) this.error = `检查失败：${e.message}`
      } finally {
        if (gen === _gen) this.busy = ''
      }
    },

    // ---------------------------------------------------------- 判定
    async decide(decision: Decision, comment?: string, advance = true) {
      const id = this.currentId
      if (!id) return
      const row = this.rows.find(r => r.id === id)
      // ⚠ 必须先快照成基本类型：旧实现直接改写 row.decision 后又拿它去算增减/回滚，
      // 于是顶栏计数永远不动、失败回滚也回到「刚失败的那次判定」（v1.2 实测复现）。
      const oldDecision: Decision = row ? row.decision : 'pending'
      const oldComment: string = row ? row.comment : ''
      const cmt = comment !== undefined ? comment : this.commentDraft
      const wasJudged = oldDecision !== 'pending'
      const nowJudged = decision !== 'pending'

      // 乐观更新
      if (row) { row.decision = decision; row.comment = cmt }
      if (this.current?.review) {
        this.current.review.decision = decision
        this.current.review.comment = cmt
      }
      try {
        await api.setReview(id, decision, cmt)
        this.undoStack.push(id)
        if (this.stats) {
          const c = { ...this.stats.counts }
          if (oldDecision !== decision) {
            c[oldDecision] = Math.max(0, (c[oldDecision] || 0) - 1)
            c[decision] = (c[decision] || 0) + 1
          }
          this.stats.counts = c
          // 「已判 x/y」按当前视图里有判定的条数算
          if (!wasJudged && nowJudged) this.stats.doneVisible += 1
          else if (wasJudged && !nowJudged) this.stats.doneVisible = Math.max(0, this.stats.doneVisible - 1)
        }
        // 清除判定不该跳走（留在当前记录上复核）
        // 慢回包时用户可能已经自己走开了 ⇒ 只在还停在刚判那条时才自动前进
        if (advance && nowJudged) {
          if (this.currentId === id) await this.nextRecord()
          else await this.reload()
        }
      } catch (e: any) {
        this.error = `判定保存失败：${e.message}`
        // 回滚到**判定前**的值
        const r = this.rows.find(x => x.id === id)
        if (r) { r.decision = oldDecision; r.comment = oldComment }
        if (this.current?.review) {
          this.current.review.decision = oldDecision
          this.current.review.comment = oldComment
        }
        if (this.currentId === id) await this.select2(id)
        else await this.reload(false)
      }
    },

    async undo() {
      // 先不弹出：请求失败时保留栈顶才能重试
      const id = this.undoStack[this.undoStack.length - 1]
      if (!id) return
      try {
        await api.undoReview(id)
      } catch (e: any) {
        this.error = `撤销失败：${e.message}`
        return
      }
      this.undoStack.pop()
      if (id === this.currentId) await this.select2(id)
      await this.reload()
    },

    async select2(id: string) {
      this.currentId = ''
      await this.select(id)
    },

    async nextRecord(pendingOnly = false) {
      const scan = () => {
        const idx = this.rows.findIndex(r => r.id === this.currentId)
        for (let k = 1; idx + k < this.rows.length; k++) {
          const r = this.rows[idx + k]
          if (pendingOnly && r.decision !== 'pending') continue
          return r
        }
        return null
      }
      let r = scan()
      if (!r && this.rows.length < this.total) {
        // 已加载的部分走到头了，但视图里还有记录 ⇒ 续加载，而不是绕回开头
        await this.loadMore()
        r = scan()
      }
      if (r) return this.select(r.id)
      // 真到头了：绕回开头
      const wrap = pendingOnly ? this.rows.find(x => x.decision === 'pending') : this.rows[0]
      if (wrap && wrap.id !== this.currentId) return this.select(wrap.id)
    },

    async prevRecord() {
      const idx = this.rows.findIndex(r => r.id === this.currentId)
      for (let k = 1; k <= this.rows.length; k++) {
        const r = this.rows[(idx - k + this.rows.length) % this.rows.length]
        if (!r) break
        return this.select(r.id)
      }
    },

    async runHealth(limit?: number) {
      try {
        const j: any = await api.healthBatch(limit)
        if (j?.reused && j.job) {
          this.healthJob = j.job.id
          this.status('体检正在进行中（复用同一个任务）')
          return
        }
        const { job } = j
        this.healthJob = job.id
        this.jobs[job.id] = job
        this.status('批量体检已开始（后台）')
      } catch (e: any) { this.status(`体检失败：${e.message}`) }
    },

    /** 切模式：'check' 只是「把检查相关的图/面板放到显眼位置」，不再强行改 tab */
    setMode(m: Mode) {
      const prev = this.mode
      this.mode = m
      if (m === 'check') {
        // 进检查模式时若当前停在快慢波/质点运动，默认切到稳定性（那才是检查用的图）
        if (this.tab === 'fs' || this.tab === 'motion') this.tab = 'stability'
        this.runCheck(false)
      } else if (prev === 'check' && this.tab === 'stability') {
        this.tab = 'fs'
      }
      if (m === 'annotate') this.loadAnnotation()
    },

    setTab(t: Tab) {
      this.tab = t
      if (t === 'surface') {
        // 目标函数面来自「检查 MFAST」（带 tlag/生产窗），历史测量的 artifacts 里通常没有。
        // 只临时算一次面，**不动全局 mode** —— 否则顶栏会跳到「检查 MFAST」，
        // 之后每切一条记录都被拉去重跑检查。
        if (this.check?.state === 'ok' && this.check.surface) return
        this.runCheck(true)
      }
    },

    // ---------------------------------------------------------- 导出
    async exportView() {
      try {
        const blob = await api.exportViewCsv(this.filter)
        const { downloadBlob } = await import('./api')
        downloadBlob(blob, 'sws_view.csv')
      } catch (e: any) {
        this.error = `导出视图失败：${e.message}`
      }
    },
    async exportReview() {
      try {
        const blob = await api.exportReviewCsv()
        const { downloadBlob } = await import('./api')
        downloadBlob(blob, 'sws_review.csv')
      } catch (e: any) {
        this.error = `导出核验失败：${e.message}`
      }
    },
    async exportAnnotations() {
      try {
        const blob = await api.exportAnnotations()
        const { downloadBlob } = await import('./api')
        downloadBlob(blob, 'sws_annotations.csv')
      } catch (e: any) {
        this.error = `导出标注失败：${e.message}`
      }
    },
  },
})
