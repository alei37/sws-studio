<template>
  <div class="fs-wrap">
    <canvas ref="cv" class="fs-canvas"></canvas>
    <div v-if="!hasData" class="empty">该记录没有快慢波数据（历史 MFAST 或 EV 测量）</div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any; sPick: number | null; window: [number, number] }>()

const cv = ref<HTMLCanvasElement | null>(null)
const hasData = computed(() => !!(props.data && props.data.t && props.data.t.length))

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  if (!el) return
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 800
  const h = 300
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  const d = props.data
  if (!d || !d.t || !d.t.length) return
  const padL = 46, padR = 12, gap = 34, panelH = (h - 30 - gap) / 2
  const t = d.t as number[]
  const t0 = t[0], t1 = t[t.length - 1]
  const X = (v: number) => padL + (v - t0) / (t1 - t0 || 1) * (w - padL - padR)

  const panels = [
    { y: 20, h: panelH, series: [
      { v: d.fast, color: css('--ink', '#111'), label: 'fast', dash: [] as number[] },
      { v: d.slow, color: css('--slow'), label: 'slow', dash: [4, 3] },
    ], title: '原始 fast / slow（未对齐）' },
    { y: 20 + panelH + gap, h: panelH, series: [
      { v: d.fast, color: css('--ink', '#111'), label: 'fast', dash: [] as number[] },
      { v: d.slowAligned, color: css('--accent'), label: 'slow (δt)', dash: [] as number[] },
    ], title: '校正后（两峰应对齐）' },
  ]

  for (const p of panels) {
    const top = p.y, bot = p.y + p.h
    // 网格 + 轴
    ctx.strokeStyle = css('--grid', '#eee'); ctx.lineWidth = 1
    for (let k = 0; k <= 4; k++) {
      const y = top + (p.h * k) / 4
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke()
    }
    ctx.fillStyle = css('--dim', '#888')
    ctx.font = '10px system-ui'
    for (let k = 0; k <= 4; k += 2) {
      const v = 1 - k / 2
      ctx.fillText(v.toFixed(1), 6, top + (p.h * k) / 4 + 3)
    }
    // 标题
    ctx.fillStyle = css('--ink-2', '#333'); ctx.font = '11px system-ui'
    ctx.fillText(p.title, padL + 6, top - 4)
    // S 线
    if (props.sPick != null) {
      const xs = X(props.sPick)
      ctx.strokeStyle = 'rgba(150,150,150,.7)'
      ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(xs, top); ctx.lineTo(xs, bot); ctx.stroke()
      ctx.setLineDash([])
    }
    // 曲线
    for (const s of p.series) {
      if (!s.v || !s.v.length) continue
      ctx.strokeStyle = s.color; ctx.lineWidth = 1.2
      ctx.setLineDash(s.dash)
      ctx.beginPath()
      const mid = top + p.h / 2
      const amp = p.h / 2 - 4
      const step = Math.max(1, Math.floor(s.v.length / (w * 2)))
      for (let i = 0; i < s.v.length; i += step) {
        const x = X(t[i]); const y = mid - s.v[i] * amp
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
      }
      ctx.stroke()
      ctx.setLineDash([])
    }
    // 图例
    let lx = w - padR - 8
    ctx.font = '10px system-ui'
    for (const s of [...p.series].reverse()) {
      const tw = ctx.measureText(s.label).width
      lx -= tw
      ctx.fillStyle = s.color
      ctx.fillText(s.label, lx, top + 11)
      ctx.fillRect(lx - 16, top + 7, 12, 2)
      lx -= 26
    }
    // 测量窗
    const [a, b] = props.window
    if (b > a) {
      ctx.fillStyle = 'rgba(21,101,192,.07)'
      ctx.fillRect(X(a), top, Math.max(1, X(b) - X(a)), p.h)
    }
  }
  // x 轴刻度
  ctx.fillStyle = css('--dim', '#888'); ctx.font = '10px system-ui'
  for (let k = 0; k <= 8; k++) {
    const v = t0 + (t1 - t0) * k / 8
    ctx.fillText(v.toFixed(1), X(v) - 8, h - 6)
  }
  ctx.fillText('time (s)', w - padR - 46, h - 6)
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
watch(() => [props.data, props.window, props.sPick], () => nextTick(draw), { deep: true })
</script>

<style scoped>
.fs-wrap { position: relative; width: 100%; height: 300px; }
.fs-canvas { display: block; }
</style>
