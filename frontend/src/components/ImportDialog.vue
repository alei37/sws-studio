<template>
  <div v-if="store.importOpen" class="mask" @click.self="store.closeImport()">
    <div class="card imp">
      <div class="card-h">
        <b>导入数据</b>
        <span class="hint">指向已有目录即可，程序只读、不搬移任何文件</span>
        <span class="spacer"></span>
        <button class="btn sm ghost" @click="store.closeImport()">×</button>
      </div>

      <div class="body">
        <!-- ------------------------------------------------ SAC 根目录 -->
        <div class="row">
          <div class="lbl">
            <b>SAC 根目录 <em class="req">必需</em></b>
            <span>三分量 <code>.e/.n/.z</code> 所在目录，可填多个</span>
          </div>
          <div class="vals">
            <div v-for="(r, i) in store.importPaths.data_roots" :key="i" class="line">
              <input v-model="store.importPaths.data_roots[i]" class="input mono"
                     placeholder="/mnt/wdblue3t/cut_m95" spellcheck="false" />
              <button class="btn sm ghost" title="浏览服务器目录"
                      @click="browse('root', i)">浏览</button>
              <button v-if="store.importPaths.data_roots.length > 1" class="btn sm ghost"
                      title="删掉这一行" @click="store.importPaths.data_roots.splice(i, 1)">−</button>
            </div>
            <button class="btn sm ghost add" @click="store.importPaths.data_roots.push('')">
              + 再加一个目录
            </button>
          </div>
        </div>

        <!-- ------------------------------------------------ MFAST 根目录 -->
        <div class="row">
          <div class="lbl">
            <b>MFAST 根目录 <em class="opt">可选</em></b>
            <span>有它才有历史 MFAST / 六联图 / 检查模式；<b>没有也能用内置内核自动测量</b></span>
          </div>
          <div class="vals">
            <div class="line">
              <input v-model="store.importPaths.mfastRoot" class="input mono"
                     placeholder="/mnt/wdblue3t/mfast_in" spellcheck="false" />
              <button class="btn sm ghost" @click="browse('mfast', 0)">浏览</button>
            </div>
          </div>
        </div>

        <!-- ------------------------------------------------ 生产表 -->
        <div class="row">
          <div class="lbl">
            <b>生产测量表 <em class="opt">可选</em></b>
            <span>留空自动找 <code>&lt;MFAST根&gt;/mfast_ab_measurements.tsv</code></span>
          </div>
          <div class="vals">
            <div class="line">
              <input v-model="store.importPaths.tableTsv" class="input mono"
                     placeholder="（留空 = 自动）" spellcheck="false" />
              <button class="btn sm ghost" @click="browse('table', 0)">浏览</button>
            </div>
          </div>
        </div>

        <!-- ------------------------------------------------ 预检报告 -->
        <div v-if="store.importBusy" class="busy">
          <span class="spinner"></span>{{ store.importBusy }}
        </div>
        <div v-else-if="report" class="report">
          <div class="rhead" :class="report.verdict">
            预检结果：{{ verdictText }}
          </div>
          <div v-for="(c, i) in report.checks" :key="i" class="chk" :class="c.level">
            <span class="mark">{{ mark(c.level) }}</span>
            <span class="k">{{ kindText(c.kind) }}</span>
            <span class="msg">{{ c.message }}</span>
          </div>
          <div class="detail">
            <template v-if="sacOk">
              SAC：<b>{{ sacOk.n_records }}</b> 条三分量 / <b>{{ sacOk.n_stations }}</b> 台
              <span v-if="sacOk.n_partial">，另有 {{ sacOk.n_partial }} 组缺分量（不收录）</span>
              <span v-if="sacOk.sd?.checked">，抽检 {{ sacOk.sd.checked }} 个 .e
                坏 {{ sacOk.sd.bad }}</span>
            </template>
            <template v-if="mfastOk">
              ｜ MFAST：<b>{{ mfastOk.n_res }}</b> 个 .res / {{ mfastOk.n_stations }} 台
              <span v-if="mfastOk.n_clustxy">（含 {{ mfastOk.n_clustxy }} 个 .clustxy）</span>
            </template>
            <template v-if="tableOk">
              ｜ 生产表：<b>{{ tableOk.n_rows }}</b> 行
            </template>
          </div>
          <div v-if="badNames.length" class="detail warn">
            文件名不合规（至少 5 段点分）：{{ badNames.join('、') }}
          </div>
        </div>

        <!-- ------------------------------------------------ 自动测量 -->
        <div class="auto">
          <div class="auto-h">
            <b>没有 MFAST 也能出结果：用内置 EV 内核自动测量</b>
          </div>
          <div class="auto-b">
            逐条跑 fast EV（Silver &amp; Chan）：固定窗 S−{{ pre }}s … S+{{ post }}s、
            带通 1–8 Hz、δt 上限 {{ tlag }} s。结果写进判定库，
            <b>中断后再点会跳过已测记录</b>（断点续跑）。
          </div>
          <div class="auto-a">
            <button class="btn sm" :disabled="!canAuto || !!store.batchMeasureJob"
                    title="按当前已扫描的记录逐条跑（约 12 ms/条）"
                    @click="store.runBatchMeasure()">
              自动测量 {{ nRecords }} 条
            </button>
            <button class="btn sm ghost" :disabled="!canAuto || !!store.batchMeasureJob"
                    title="先跑 200 条看看速度和结果质量" @click="store.runBatchMeasure({ limit: 200 })">
              先试 200 条
            </button>
            <button v-if="store.batchMeasureJob" class="btn sm ghost"
                    @click="store.cancelBatchMeasure()">取消</button>
            <span v-if="store.batchMeasureJob" class="auto-p">
              {{ Math.round(store.batchMeasurePct * 100) }}% · {{ store.batchMeasureMsg }}
            </span>
            <span v-else-if="store.batchMeasureResult" class="auto-r">
              上次：成功 {{ store.batchMeasureResult.n_done }} / 跳过
              {{ store.batchMeasureResult.n_skip }} / 无解 {{ store.batchMeasureResult.n_null }}
              / 失败 {{ store.batchMeasureResult.n_err }}
            </span>
            <span v-else class="auto-p">
              当前库里有 {{ nRecords }} 条记录{{ nRecords ? '' : '（先「保存并扫描」）' }}
            </span>
          </div>
        </div>
      </div>

      <div class="foot">
        <span class="foot-hint">{{ report ? '确认数字对得上再保存' : '先预检，看清楚会导入什么' }}</span>
        <span class="spacer"></span>
        <button class="btn" :disabled="!!store.importBusy" @click="store.runPreflight()">预检</button>
        <button class="btn primary" :disabled="!canSave || !!store.importBusy"
                @click="store.saveImport()">保存并扫描</button>
      </div>

      <!-- ------------------------------------------------ 目录浏览 -->
      <div v-if="picker" class="picker">
        <div class="phead">
          <button class="btn sm ghost" @click="goParent()">↑ 上级</button>
          <span class="pth" :title="picker.path">{{ picker.path }}</span>
        </div>
        <div class="plist">
          <button v-for="d in picker.dirs" :key="d.path" class="pitem"
                  @click="goInto(d.path)">
            <span class="ico">▸</span>{{ d.name }}
          </button>
          <div v-if="!picker.dirs.length" class="empty">这个目录下没有子目录</div>
        </div>
        <div class="pfoot">
          <button class="btn sm" @click="pickHere()">选这个目录</button>
          <button class="btn sm ghost" @click="picker = null">取消</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { api } from '../lib/api'
import { useStore } from '../lib/store'

const store = useStore()
const picker = ref<{ path: string; parent: string; dirs: { name: string; path: string }[] } | null>(null)
let pickTarget: { kind: string; index: number } | null = null

const report = computed(() => store.importReport)
const canSave = computed(() => !!report.value && !!report.value.can_save)
const sacOk = computed(() => (report.value?.checks || []).find((c: any) => c.kind === 'sac' && c.n_records))
const mfastOk = computed(() => (report.value?.checks || []).find((c: any) => c.kind === 'mfast' && c.n_res))
const tableOk = computed(() => (report.value?.checks || []).find((c: any) => c.kind === 'table' && c.n_rows))
const badNames = computed(() => (report.value?.checks || [])
  .flatMap((c: any) => c.bad_names || []).slice(0, 5))
const nRecords = computed(() => Number(store.workspace?.records || 0))
const canAuto = computed(() => nRecords.value > 0 && !store.batchMeasureJob)
const d = computed(() => store.workspace?.defaults || {})
const pre = computed(() => d.value.windowPre ?? 0.5)
const post = computed(() => d.value.windowPost ?? 0.9)
const tlag = computed(() => d.value.tlagMax ?? 0.5)
const verdictText = computed(() => ({
  ok: '可以导入', warn: '可以导入，但有警告', error: '不能导入',
}[report.value?.verdict as string] || ''))

function mark(level: string) { return level === 'ok' ? '✓' : level === 'warn' ? '!' : '×' }
function kindText(k: string) {
  return k === 'sac' ? 'SAC' : k === 'mfast' ? 'MFAST' : k === 'table' ? '生产表' : k
}

async function browse(kind: string, index: number) {
  pickTarget = { kind, index }
  const cur = kind === 'root'
    ? (store.importPaths.data_roots[index] || '')
    : kind === 'mfast' ? store.importPaths.mfastRoot : store.importPaths.tableTsv
  // 有值就从它的父目录起（能直接看到同级候选），没值从家目录起
  const start = cur.trim()
    ? (cur.trim().endsWith('/') ? cur.trim() : cur.trim().replace(/\/[^/]*$/, '') || '/')
    : '~'
  await go(start)
}

async function go(path: string) {
  try {
    const r = await api.fsDirs(path || '~')
    picker.value = { path: r.path, parent: r.parent, dirs: r.dirs }
  } catch (e: any) {
    store.toast = e.message
  }
}

function goInto(p: string) { go(p) }
function goParent() { if (picker.value) go(picker.value.parent) }

function pickHere() {
  if (!picker.value || !pickTarget) return
  const p = picker.value.path
  if (pickTarget.kind === 'root') store.importPaths.data_roots[pickTarget.index] = p
  else if (pickTarget.kind === 'mfast') store.importPaths.mfastRoot = p
  else store.importPaths.tableTsv = p
  picker.value = null
}
</script>

<style scoped>
.mask { position: fixed; inset: 0; background: rgba(8, 14, 22, .45); z-index: 60;
        display: flex; align-items: center; justify-content: center; padding: 20px; }
.imp { width: min(760px, 96vw); max-height: 92vh; display: flex; flex-direction: column;
       position: relative; overflow: hidden; }
.card-h { display: flex; align-items: center; gap: 10px; }
.card-h .hint { color: var(--dim); font-size: 12px; font-weight: 400; }
.body { padding: 14px 16px; overflow: auto; display: grid; gap: 14px; }
.row { display: grid; grid-template-columns: 168px 1fr; gap: 12px; align-items: start; }
.lbl { display: flex; flex-direction: column; gap: 3px; }
.lbl span { color: var(--dim); font-size: 11.5px; line-height: 1.4; }
.lbl code { font-size: 11px; }
.vals { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.line { display: flex; gap: 6px; align-items: center; }
.line .input { flex: 1; min-width: 0; }
.mono { font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; }
.add { align-self: flex-start; }
.busy { display: flex; align-items: center; gap: 8px; color: var(--ink-2); font-size: 13px; }
.spinner { width: 13px; height: 13px; border: 2px solid var(--line-strong);
           border-top-color: var(--accent); border-radius: 50%; animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.report { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.rhead { padding: 7px 11px; font-size: 12.5px; font-weight: 600; }
.rhead.ok { background: color-mix(in srgb, var(--ok) 12%, transparent); color: var(--ok-ink, var(--ok)); }
.rhead.warn { background: color-mix(in srgb, var(--warn) 14%, transparent); color: var(--warn-ink, var(--warn)); }
.rhead.error { background: color-mix(in srgb, var(--bad) 14%, transparent); color: var(--bad); }
.chk { display: flex; gap: 8px; padding: 6px 11px; font-size: 12.5px; border-top: 1px solid var(--line); }
.mark { font-weight: 700; width: 12px; }
.chk.ok .mark { color: var(--ok); }
.chk.warn .mark { color: var(--warn); }
.chk.error .mark { color: var(--bad); }
.chk .k { color: var(--dim); width: 52px; flex: none; }
.chk .msg { flex: 1; }
.detail { padding: 8px 11px; font-size: 12px; color: var(--ink-2);
          border-top: 1px solid var(--line); background: var(--panel-2); line-height: 1.7; }
.detail.warn { color: var(--warn); }
.req, .opt { font-size: 10.5px; font-weight: 600; font-style: normal; padding: 1px 5px;
             border-radius: 4px; margin-left: 5px; vertical-align: 1px; }
.req { background: color-mix(in srgb, var(--bad) 14%, transparent); color: var(--bad); }
.opt { background: var(--panel-3, rgba(0,0,0,.06)); color: var(--dim); }
.auto { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px;
        display: grid; gap: 6px; background: var(--panel-2); }
.auto-h { font-size: 12.5px; }
.auto-b { font-size: 11.5px; color: var(--dim); line-height: 1.6; }
.auto-a { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.auto-p, .auto-r { font-size: 11.5px; color: var(--dim); }
.auto-r { color: var(--ink-2); }
.foot { display: flex; align-items: center; gap: 8px; padding: 10px 16px;
        border-top: 1px solid var(--line); background: var(--panel-2); }
.foot-hint { font-size: 12px; color: var(--dim); }
.picker { position: absolute; right: 16px; top: 54px; width: 380px; max-height: 62%;
          background: var(--panel); border: 1px solid var(--line-strong); border-radius: 8px;
          box-shadow: 0 10px 30px rgba(0, 0, 0, .22); display: flex; flex-direction: column;
          z-index: 5; }
.phead { display: flex; gap: 8px; align-items: center; padding: 8px; border-bottom: 1px solid var(--line); }
.pth { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11.5px;
       color: var(--dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.plist { overflow: auto; padding: 4px; }
.pitem { display: flex; gap: 6px; width: 100%; text-align: left; padding: 5px 8px;
         border: 0; background: transparent; color: var(--ink); font-size: 12.5px;
         border-radius: 5px; cursor: pointer; }
.pitem:hover { background: var(--hover, rgba(0, 0, 0, .06)); }
.pitem .ico { color: var(--dim); }
.plist .empty { padding: 12px; color: var(--dim); font-size: 12px; text-align: center; }
.pfoot { display: flex; gap: 8px; padding: 8px; border-top: 1px solid var(--line); }
</style>
