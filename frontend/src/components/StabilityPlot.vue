<template>
  <div class="stb">
    <div class="stb-verdict" :class="verdictClass">{{ verdictText }}</div>
    <canvas ref="cv" class="stb-canvas"></canvas>
    <div class="stb-stats">{{ statsText }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any }>()
const cv = ref<HTMLCanvasElement | null>(null)

const rows = computed(() => props.data?.rows || [])
const fixed = computed(() => props.data?.fixed || { xMin: 0, xMax: 30, phiMin: -90, phiMax: 90, dtMin: 0, dtMax: 1 })
const verdict = computed(() => props.data?.summary?.qc_level || '')
const verdictText = computed(() => {
  const label = props.data?.summary?.qc_label || verdict.value || '—'
  return `体检：${label}`
})
const verdictClass = computed(() => {
  const lv = verdict.value
  if (lv === 'ok') return 'ok'
  if (lv === 'bad') return 'bad'
  if (lv === 'warn') return 'warn'
  return 'dim'
})
const statsText = computed(() => {
  const s = props.data?.summary || {}
  const n = s.n ?? 0
  const nul = s.n_null ?? 0
  const pm = s.phi_median
  const dm = s.dt_median
  const dev = s.prod_phi_dev
  const parts = [`窗 ${n}（null ${nul}）`]
  if (pm != null) parts.push(`φ 中位 ${Number(pm).toFixed(1)}°`)
  if (dev != null) parts.push(`偏离生产 ${Number(dev).toFixed(1)}°`)
  if (dm != null) parts.push(`δt 中位 ${(Number(dm) * 1000).toFixed(0)} ms`)
  if (s.prod_phi != null) parts.push(`生产 φ ${Number(s.prod_phi).toFixed(1)}°`)
  if (props.data?.summary?.window_ok === false) parts.push('窗不匹配')
  return parts.join(' · ')
})

const FONT = css('--font') || 'sans-serif'

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  if (!el) return
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 800
  // 高度跟着容器走（原来写死 340，在 600px 的区里下半截全空着）
  const par = el.parentElement
  const avail = par
    ? par.clientHeight - (par.querySelector('.stb-verdict')?.clientHeight || 0)
      - (par.querySelector('.stb-stats')?.clientHeight || 0) - 4
    : 0
  const h = Math.max(320, Math.min(760, avail > 260 ? avail : 420))
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  const f = fixed.value
  const padL = 52, padR = 16, gap = 44
  const ph = (h - 46 - gap) / 2
  const histW = Math.max(90, Math.min(190, w * 0.22))     // 右侧直方图宽
  const plotR = w - padR - histW - 26                    // 散点区右界
  const X = (v: number) => padL + (v - f.xMin) / (f.xMax - f.xMin) * (plotR - padL)
  const panels = [
    { y: 18, h: ph, k: 'phiRel', err: 'dphi', min: f.phiMin, max: f.phiMax,
      color: css('--fast'), title: 'φ 相对生产解的偏离（°）', ref: 0,
      guides: [-30, -15, 15, 30] },
    { y: 18 + ph + gap, h: ph, k: 'dt', err: 'ddt', min: f.dtMin, max: f.dtMax,
      color: css('--slow'), title: 'δt（s）', ref: props.data?.prodDt ?? null,
      guides: [] as number[] },
  ]
  for (const p of panels) {
    const Y = (v: number) => p.y + p.h - (v - p.min) / (p.max - p.min) * p.h
    ctx.strokeStyle = css('--grid', '#eee'); ctx.lineWidth = 1
    ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
    const ticks = 4
    for (let k = 0; k <= ticks; k++) {
      const v = p.min + (p.max - p.min) * k / ticks
      const y = Y(v)
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(plotR, y); ctx.stroke()
      ctx.fillText(p.max <= 1 ? v.toFixed(2) : v.toFixed(0), 8, y + 3)
    }
    // ±15° / ±30° 一致性带（只对 φ 面板）
    for (const g of p.guides) {
      const y = Y(g)
      ctx.strokeStyle = Math.abs(g) === 15 ? css('--ok') : css('--warn')
      ctx.globalAlpha = Math.abs(g) === 15 ? .7 : .5
      ctx.setLineDash([3, 4]); ctx.lineWidth = Math.abs(g) === 15 ? 1.3 : 1
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(plotR, y); ctx.stroke()
      ctx.globalAlpha = 1; ctx.setLineDash([])
    }
    ctx.fillStyle = css('--ink-2'); ctx.font = `11px ${FONT}`
    ctx.fillText(p.title, padL + 6, p.y - 4)
    // 参考线
    if (p.ref != null) {
      ctx.strokeStyle = css('--bad'); ctx.setLineDash([4, 3]); ctx.lineWidth = 1
      const y = Y(p.ref)
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(plotR, y); ctx.stroke()
      ctx.setLineDash([])
    }
    // 点
    for (const r of rows.value) {
      const xv = p.k === 'dt' ? r.wend : r.wbeg
      const yv = r[p.k]
      if (xv == null || yv == null) continue
      const x = X(xv), y = Y(Math.max(p.min, Math.min(p.max, yv)))
      const err = r[p.err]
      if (err) {
        ctx.strokeStyle = css('--line-strong', '#ccc'); ctx.globalAlpha = .55
        ctx.beginPath(); ctx.moveTo(x, Y(Math.max(p.min, yv - err))); ctx.lineTo(x, Y(Math.min(p.max, yv + err))); ctx.stroke()
        ctx.globalAlpha = 1
      }
      ctx.fillStyle = p.color
      ctx.beginPath(); ctx.arc(x, y, 1.8, 0, Math.PI * 2); ctx.fill()
    }
    // 产生生产窗位置
    if (props.data?.prodWbeg != null && p.k === 'phiRel') {
      ctx.strokeStyle = css('--warn'); ctx.setLineDash([2, 3])
      const xa = X(props.data.prodWbeg), xb = X(props.data.prodWend ?? props.data.prodWbeg)
      ctx.beginPath(); ctx.moveTo(xa, p.y); ctx.lineTo(xa, p.y + p.h)
      ctx.moveTo(xb, p.y); ctx.lineTo(xb, p.y + p.h); ctx.stroke()
      ctx.setLineDash([])
    }
    // ---- 右侧：同 y 轴的横向直方图（一眼看出有多少窗支持生产解）
    const vals = rows.value
      .map((r: any) => r[p.k])
      .filter((v: any) => v != null && Number.isFinite(Number(v)))
      .map((v: any) => Math.max(p.min, Math.min(p.max, Number(v))))
    const bins = 26
    const counts = new Array(bins).fill(0)
    for (const v of vals) {
      const bi = Math.min(bins - 1, Math.max(0, Math.floor((v - p.min) / (p.max - p.min) * bins)))
      counts[bi]++
    }
    const cmax = Math.max(1, ...counts)
    const hx0 = plotR + 26
    const bh = p.h / bins
    for (let i = 0; i < bins; i++) {
      if (!counts[i]) continue
      const bw = (counts[i] / cmax) * (histW - 4)
      const yTop = p.y + p.h - (i + 1) * bh
      ctx.fillStyle = p.color
      ctx.globalAlpha = .55
      ctx.fillRect(hx0, yTop + 0.5, bw, Math.max(1, bh - 1))
      ctx.globalAlpha = 1
    }
    // 直方图里的 ±15° 参考带
    for (const g of p.guides) {
      const y = Y(g)
      ctx.strokeStyle = Math.abs(g) === 15 ? css('--ok') : css('--warn')
      ctx.globalAlpha = .45; ctx.setLineDash([3, 4]); ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(hx0, y); ctx.lineTo(hx0 + histW, y); ctx.stroke()
      ctx.globalAlpha = 1; ctx.setLineDash([])
    }
    ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
    ctx.fillText('窗数分布', hx0, p.y - 4)
    // max 标注
    ctx.fillText(String(cmax), hx0 + histW - 14, p.y + p.h - 3)
  }
  ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
  for (let k = 0; k <= 6; k++) {
    const v = f.xMin + (f.xMax - f.xMin) * k / 6
    ctx.fillText(v.toFixed(0), X(v) - 5, h - 16)
  }
  ctx.textAlign = 'right'
  ctx.fillText('窗时间 (s) · 坐标固定，不随记录变化', plotR, h - 3)
  ctx.textAlign = 'left'
  ctx.fillStyle = css('--ok'); ctx.font = `10px ${FONT}`
  ctx.fillText('—— ±15°（一致）', padL + 190, 10)
  ctx.fillStyle = css('--warn')
  ctx.fillText('—— ±30°', padL + 300, 10)
}

let ro: ResizeObserver | null = null
onMounted(() => {
  nextTick(draw)
  ro = new ResizeObserver(() => draw())
  window.addEventListener('themechange', draw)
  if (cv.value?.parentElement) ro.observe(cv.value.parentElement)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  window.removeEventListener('themechange', draw)
})
watch(() => props.data, () => nextTick(draw), { deep: true })
</script>

<style scoped>
.stb { display: flex; flex-direction: column; height: 100%; }
.stb-verdict { padding: 7px 12px; font-size: 12.5px; font-weight: 600;
  border-bottom: 1px solid var(--line); }
.stb-verdict.ok { color: var(--ok); background: var(--ok-soft); }
.stb-verdict.bad { color: var(--bad); background: var(--bad-soft); }
.stb-verdict.warn { color: var(--warn); background: var(--warn-soft); }
.stb-verdict.dim { color: var(--dim); background: var(--panel-2); }
.stb-canvas { display: block; }
.stb-stats { padding: 8px 12px; font-size: 11.5px; color: var(--ink-2);
  font-family: var(--mono); border-top: 1px solid var(--line); }
</style>
