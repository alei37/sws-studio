<template>
  <div ref="host" class="wf" @dblclick="onDblClick"></div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import uPlot from 'uplot'
import 'uplot/dist/uPlot.min.css'

const props = defineProps<{
  waveform: any
  window: [number, number]
  sPick: number | null
  mfastWin?: [number, number] | null
}>()
const emit = defineEmits<{
  (e: 'windowChange', w: [number, number]): void
  (e: 'windowFinished', w: [number, number]): void
  (e: 'seek', t: number): void
}>()

const host = ref<HTMLDivElement | null>(null)
let plot: uPlot | null = null
let drag = 0            // 0 无 / 1 左边界 / 2 右边界 / 3 整体
let dragStartX = 0
let dragOrig: [number, number] = [0, 0]
let dragStartRange: [number, number] = [0, 1]

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888'
}

function build() {
  const el = host.value
  if (!el) return
  plot?.destroy()
  const dpr = window.devicePixelRatio || 1
  const w = el.clientWidth || 800
  const hPx = 232
  plot = new uPlot({
    width: w, height: hPx,
    pxAlign: dpr > 1 ? 0 : 1,
    padding: [8, 10, 0, 0],
    // ⚠ 拖窗由我们自己实现（bindDrag），uPlot 内置拖拽/选择框必须关掉，
    // 否则会多画一个灰选择框并与自绘蓝窗叠在一起。
    cursor: { drag: { x: false, y: false, setScale: false }, lock: false,
      points: { show: false } },
    legend: { show: false },
    scales: { x: { time: false } },
    axes: [
      { stroke: css('--dim'), grid: { stroke: css('--grid'), width: 1 },
        ticks: { stroke: css('--line-strong') },
        font: '10px ' + css('--font'), size: 26,
        values: ((_u: unknown, ticks: number[]) => ticks.map((t) => t.toFixed(1) + 's')) as any },
      { stroke: css('--dim'), grid: { stroke: css('--grid'), width: 1 },
        ticks: { stroke: css('--line-strong') }, font: '10px sans-serif', size: 44 },
    ],
    hooks: {
      draw: [drawOverlay],
    },
    series: [
      {},
      { label: 'E', stroke: css('--accent'), width: 1.1 },
      { label: 'N', stroke: css('--ok'), width: 1.0 },
      { label: 'Z', stroke: css('--dim'), width: 0.9, alpha: 0.75 },
    ],
  } as any, [
    [] as number[],
    [] as number[], [] as number[], [] as number[],
  ], el)
  bindDrag(el)
  applyData()
}

/** 按 [a,b] 窗内的最大值归一化；窗内全零时回落到整条记录的最大值。 */
function normIn(a: number[], t: number[], lo: number, hi: number) {
  const i0 = Math.max(0, Math.min(a.length - 1, Math.round((lo - t[0]) * props.waveform.fs)))
  const i1 = Math.max(i0 + 1, Math.min(a.length, Math.round((hi - t[0]) * props.waveform.fs)))
  let m = 0
  for (let i = i0; i < i1; i++) m = Math.max(m, Math.abs(a[i]))
  if (m <= 0) for (const v of a) m = Math.max(m, Math.abs(v))
  return m > 0 ? a.map(v => v / m) : a
}

function applyData() {
  const wf = props.waveform
  if (!plot || !wf) return
  const t = wf.t as number[]
  // 三分量归一化到各自最大值（不截顶），再错开上下排布
  const norm = (a: number[]) => {
    let m = 0
    for (const v of a) m = Math.max(m, Math.abs(v))
    return m > 0 ? a.map(v => v / m) : a
  }
  // 三分量各自按**当前测量窗内**的幅度归一化：去趋势/带通后整条记录的极值看着很吓人，
  // 用全局最大值归一化会把窗里的波形压成一条直线（v1.3 之前是"整条记录"归一化）
  const [a, b] = props.window
  const e = normIn(wf.e, t, a, b), n = normIn(wf.n, t, a, b), z = normIn(wf.z, t, a, b)
  plot.setData([t, e.map((v: number) => v + 1.15), n, z.map((v: number) => v - 1.15)] as any, true)
  plot.setScale('x', { min: wf.fullT[0], max: wf.fullT[1] })
  plot.setScale('y', { min: -2.1, max: 2.1 })
}

function drawOverlay(u: uPlot) {
  const { ctx } = u
  const y0 = u.bbox.top
  const y1 = u.bbox.top + u.bbox.height
  const x0 = u.bbox.left
  const x1 = u.bbox.left + u.bbox.width
  // 测量窗
  const [a, b] = props.window
  if (b > a) {
    const xa = Math.max(x0, u.valToPos(a, 'x', true))
    const xb = Math.min(x1, u.valToPos(b, 'x', true))
    ctx.fillStyle = 'rgba(21,101,192,.09)'
    ctx.fillRect(xa, y0, Math.max(1, xb - xa), y1 - y0)
    ctx.strokeStyle = css('--accent')
    ctx.lineWidth = 1.2
    ctx.beginPath()
    ctx.moveTo(xa, y0); ctx.lineTo(xa, y1)
    ctx.moveTo(xb, y0); ctx.lineTo(xb, y1)
    ctx.stroke()
    // 把手
    ctx.fillStyle = css('--accent')
    ctx.fillRect(xa - 2.5, y0 + 2, 5, 8)
    ctx.fillRect(xb - 2.5, y0 + 2, 5, 8)
    ctx.font = '10px ' + css('--font')
    ctx.fillStyle = css('--accent')
    ctx.fillText(`${a.toFixed(2)}–${b.toFixed(2)} s`, xa + 4, y1 - 6)
  }
  // MFAST 生产窗（虚线）
  const mw = props.mfastWin
  if (mw && mw[1] > mw[0]) {
    ctx.setLineDash([4, 3])
    ctx.strokeStyle = css('--warn')
    ctx.lineWidth = 1
    const xa = u.valToPos(mw[0], 'x', true)
    const xb = u.valToPos(mw[1], 'x', true)
    ctx.beginPath()
    ctx.moveTo(xa, y0); ctx.lineTo(xa, y1)
    ctx.moveTo(xb, y0); ctx.lineTo(xb, y1)
    ctx.stroke()
    ctx.setLineDash([])
  }
  // S 拾取
  const s = props.sPick
  if (s != null) {
    const xs = u.valToPos(s, 'x', true)
    ctx.strokeStyle = css('--bad')
    ctx.lineWidth = 1.2
    ctx.beginPath()
    ctx.moveTo(xs, y0); ctx.lineTo(xs, y1)
    ctx.stroke()
    ctx.fillStyle = css('--bad')
    ctx.font = '600 10px ' + css('--font')
    ctx.fillText('S', xs + 3, y0 + 11)
  }
  // 预处理标注（去均值/带通后**不是原始数据**，必须显式写出来）
  const pre = props.waveform?.pre
  if (pre && pre !== 'raw') {
    ctx.fillStyle = css('--dim')
    ctx.font = '10px ' + css('--font')
    ctx.fillText(`显示：${props.waveform.preLabel || pre}（仅显示，测量仍用原始数据）`, x1 - 210, y0 + 11)
  }
  // 分量标签
  ctx.fillStyle = css('--dim')
  ctx.font = '10px ' + css('--font')
  ;[['E', 1.15], ['N', 0], ['Z', -1.15]].forEach(([lab, off]) => {
    const y = u.valToPos(off as number, 'y', true)
    ctx.fillText(lab as string, x0 + 4, y - 2)
  })
}

function px2val(u: uPlot, px: number): number {
  return u.posToVal(px, 'x')
}

function bindDrag(el: HTMLElement) {
  const u = plot!
  const onDown = (ev: MouseEvent) => {
    const rect = u.over.getBoundingClientRect()
    const px = ev.clientX - rect.left
    const [a, b] = props.window
    const xa = u.valToPos(a, 'x', true) - u.bbox.left
    const xb = u.valToPos(b, 'x', true) - u.bbox.left
    const tol = 7
    dragStartX = px
    dragOrig = [a, b]
    dragStartRange = [u.scales.x.min!, u.scales.x.max!]
    if (Math.abs(px - xa) <= tol) drag = 1
    else if (Math.abs(px - xb) <= tol) drag = 2
    else if (px > xa && px < xb) drag = 3
    else drag = 0
    if (drag) {
      ev.preventDefault()
      ev.stopPropagation()
      window.addEventListener('mousemove', onMove, true)
      window.addEventListener('mouseup', onUp, true)
    }
  }
  const onMove = (ev: MouseEvent) => {
    if (!drag) return
    const rect = u.over.getBoundingClientRect()
    const px = ev.clientX - rect.left
    const t = Math.max(0, Math.min(1, px / rect.width))
    const v = dragStartRange[0] + t * (dragStartRange[1] - dragStartRange[0])
    const dpx = px - dragStartX
    const dval = dpx / rect.width * (dragStartRange[1] - dragStartRange[0])
    const tmin = props.waveform?.fullT?.[0] ?? 0
    const tmax = props.waveform?.fullT?.[1] ?? 1
    let [a, b] = dragOrig
    if (drag === 1) a = Math.min(v, b - 0.05)
    else if (drag === 2) b = Math.max(v, a + 0.05)
    else { a += dval; b += dval }
    if (a < tmin) { b += tmin - a; a = tmin }
    if (b > tmax) { a -= b - tmax; b = tmax }
    a = Math.max(tmin, a); b = Math.min(tmax, b)
    emit('windowChange', [a, b])
  }
  const onUp = (ev: MouseEvent) => {
    window.removeEventListener('mousemove', onMove, true)
    window.removeEventListener('mouseup', onUp, true)
    const rect = u.over.getBoundingClientRect()
    const moved = Math.abs(ev.clientX - rect.left - dragStartX) > 2
    const was = drag
    drag = 0
    // 只有真的拖动过才触发「松手测量」；点一下不算
    if (moved && (was === 1 || was === 2 || was === 3)) {
      emit('windowFinished', [...props.window] as any)
    }
  }
  u.over.addEventListener('mousedown', onDown)
}

function onDblClick(ev: MouseEvent) {
  const u = plot
  if (!u) return
  const rect = u.over.getBoundingClientRect()
  const v = u.posToVal(ev.clientX - rect.left, 'x')
  emit('seek', v)
}

function resize() {
  if (!plot || !host.value) return
  plot.setSize({ width: host.value.clientWidth || 800, height: 232 })
  plot.redraw()
}

let ro: ResizeObserver | null = null
onMounted(() => {
  build()
  ro = new ResizeObserver(() => resize())
  if (host.value) ro.observe(host.value)
  window.addEventListener('themechange', restyle)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  window.removeEventListener('themechange', restyle)
  plot?.destroy()
  plot = null
})

function restyle() {
  if (plot) { build() }
}

watch(() => props.window, () => { applyData() }, { deep: true })
watch(() => props.waveform, () => { applyData() }, { deep: false })
watch(() => props.sPick, () => { plot?.redraw() })
</script>

<style scoped>
.wf { width: 100%; height: 232px; }
:deep(.u-over) { cursor: crosshair; }
</style>
