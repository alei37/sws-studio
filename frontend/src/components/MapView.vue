<template>
  <div class="map-wrap">
    <canvas ref="cv" class="map-canvas"
            @pointerdown="panStart" @wheel.prevent="onWheel"
            @pointermove="onMove" @pointerup="panEnd" @pointercancel="panEnd"
            @dblclick="resetView"></canvas>
    <div class="map-legend">
      <div class="row"><span class="dot ev"></span> 事件（短棒 = 快波 φ）</div>
      <div class="row"><span class="dot st"></span> 台站</div>
      <div class="row"><span class="dot cur"></span> 当前记录</div>
      <div class="dim" style="margin-top:4px">滚轮缩放 · 拖动平移 · 双击复位</div>
    </div>
    <div v-if="!data" class="empty">地图加载中…</div>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any; currentId: string }>()
const emit = defineEmits<{ (e: 'pick', id: string): void }>()
const cv = ref<HTMLCanvasElement | null>(null)
let view = { x0: 97.5, x1: 99.5, y0: 23.7, y1: 26.0 }
let panning = false
let last = { x: 0, y: 0 }

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  if (!el) return
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 800
  const h = el.parentElement?.clientHeight || 500
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = css('--panel-2', '#fafafa')
  ctx.fillRect(0, 0, w, h)
  const d = props.data
  if (!d) return
  const pad = 46
  // 保持等距（经纬按 cos 纬度）
  const coslat = Math.cos(((view.y0 + view.y1) / 2) * Math.PI / 180)
  const sx = (w - pad * 2) / ((view.x1 - view.x0) * coslat)
  const sy = (h - pad * 2) / (view.y1 - view.y0)
  const s = Math.min(sx, sy)
  const ox = pad + ((w - pad * 2) - (view.x1 - view.x0) * coslat * s) / 2
  const oy = pad + ((h - pad * 2) - (view.y1 - view.y0) * s) / 2
  const X = (lon: number) => ox + (lon - view.x0) * coslat * s
  const Y = (lat: number) => oy + (view.y1 - lat) * s

  // 网格
  ctx.strokeStyle = css('--grid', '#eee'); ctx.lineWidth = 1
  ctx.fillStyle = css('--dim'); ctx.font = '10px system-ui'
  const stepX = (view.x1 - view.x0) > 1 ? 0.5 : 0.1
  const stepY = (view.y1 - view.y0) > 1 ? 0.5 : 0.1
  for (let x = Math.ceil(view.x0 / stepX) * stepX; x <= view.x1; x += stepX) {
    ctx.beginPath(); ctx.moveTo(X(x), pad); ctx.lineTo(X(x), h - pad); ctx.stroke()
    ctx.fillText(x.toFixed(1) + '°', X(x) - 10, h - pad + 14)
  }
  for (let y = Math.ceil(view.y0 / stepY) * stepY; y <= view.y1; y += stepY) {
    ctx.beginPath(); ctx.moveTo(pad, Y(y)); ctx.lineTo(w - pad, Y(y)); ctx.stroke()
    ctx.fillText(y.toFixed(1) + '°', 6, Y(y) + 3)
  }
  // 断层
  ctx.strokeStyle = css('--line-strong', '#bbb'); ctx.lineWidth = 1.1
  for (const seg of d.faults || []) {
    ctx.beginPath()
    seg.forEach(([lon, lat]: number[], i: number) => {
      const x = X(lon), y = Y(lat)
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
    })
    ctx.stroke()
  }
  // 台站
  for (const st of d.stations || []) {
    if (st.lon == null) continue
    const x = X(st.lon), y = Y(st.lat)
    ctx.fillStyle = css('--panel'); ctx.strokeStyle = css('--ink-2', '#456')
    ctx.lineWidth = 1.2
    ctx.beginPath(); ctx.moveTo(x, y - 4); ctx.lineTo(x + 4, y); ctx.lineTo(x, y + 4)
    ctx.lineTo(x - 4, y); ctx.closePath(); ctx.fill(); ctx.stroke()
    ctx.fillStyle = css('--dim'); ctx.font = '9px system-ui'
    ctx.fillText(st.station, x + 6, y + 3)
  }
  // 事件 + 快波短棒
  const cur = d.current
  for (const ev of d.events || []) {
    const x = X(ev.lon), y = Y(ev.lat)
    const isCur = cur && ev.id === cur.id
    if (ev.phi != null) {
      const L = 5 + Math.min(9, Math.abs(ev.dt || 0) * 20)
      const a = (ev.phi - 90) * Math.PI / 180
      ctx.strokeStyle = isCur ? css('--bad') : css('--fast')
      ctx.lineWidth = isCur ? 2 : 1.1
      ctx.beginPath()
      ctx.moveTo(x - Math.cos(a) * L, y - Math.sin(a) * L)
      ctx.lineTo(x + Math.cos(a) * L, y + Math.sin(a) * L)
      ctx.stroke()
    }
    ctx.fillStyle = isCur ? css('--bad') : css('--ink-2', '#456')
    ctx.beginPath(); ctx.arc(x, y, isCur ? 4.5 : 2.4, 0, Math.PI * 2); ctx.fill()
  }
  // 当前站–震连线
  if (cur && cur.evla != null && cur.stla != null) {
    ctx.strokeStyle = css('--bad'); ctx.setLineDash([3, 3]); ctx.lineWidth = 1
    ctx.beginPath(); ctx.moveTo(X(cur.stlo), Y(cur.stla)); ctx.lineTo(X(cur.evlo), Y(cur.evla)); ctx.stroke()
    ctx.setLineDash([])
  }
}

let inited = false
let downAt = { x: 0, y: 0 }
function panStart(ev: PointerEvent) {
  panning = true
  last = { x: ev.clientX, y: ev.clientY }
  downAt = { ...last }
  // pointer capture：拖出画布后再松手，事件仍会回到 canvas
  ;(ev.target as HTMLElement | null)?.setPointerCapture?.(ev.pointerId)
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onPanEndWindow)
}
function resetView() {
  const b = props.data?.bounds
  if (b && b.length === 4) view = { x0: b[0], x1: b[1], y0: b[2], y1: b[3] }
  draw()
}
function detachPan() {
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerup', onPanEndWindow)
}
function onPanEndWindow(ev: PointerEvent) {
  // 鼠标在画布外松手：只结束拖拽，不把它当成一次点击选事件
  panning = false
  detachPan()
}
function panEnd(ev: PointerEvent) {
  // 点击判定用「按下点」而不是上个 mousemove 点，避免拖动后误选
  if (panning && Math.abs(ev.clientX - downAt.x) < 3 && Math.abs(ev.clientY - downAt.y) < 3) {
    // 点击：选最近事件
    const el = cv.value!
    const rect = el.getBoundingClientRect()
    const w = rect.width, h = rect.height, pad = 46
    const coslat = Math.cos(((view.y0 + view.y1) / 2) * Math.PI / 180)
    const s = Math.min((w - pad * 2) / ((view.x1 - view.x0) * coslat), (h - pad * 2) / (view.y1 - view.y0))
    const ox = pad + ((w - pad * 2) - (view.x1 - view.x0) * coslat * s) / 2
    const oy = pad + ((h - pad * 2) - (view.y1 - view.y0) * s) / 2
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top
    let best: any = null, bestD = 14
    for (const e of props.data?.events || []) {
      const x = ox + (e.lon - view.x0) * coslat * s
      const y = oy + (view.y1 - e.lat) * s
      const dd = Math.hypot(x - mx, y - my)
      if (dd < bestD) { bestD = dd; best = e }
    }
    if (best) emit('pick', best.id)
  }
  panning = false
}
function onMove(ev: PointerEvent) {
  if (!panning) return
  const el = cv.value!
  const rect = el.getBoundingClientRect()
  const dx = ev.clientX - last.x, dy = ev.clientY - last.y
  const coslat = Math.cos(((view.y0 + view.y1) / 2) * Math.PI / 180)
  const s = Math.min((rect.width - 92) / ((view.x1 - view.x0) * coslat), (rect.height - 92) / (view.y1 - view.y0))
  view.x0 -= dx / (s * coslat); view.x1 -= dx / (s * coslat)
  view.y0 += dy / s; view.y1 += dy / s
  last = { x: ev.clientX, y: ev.clientY }
  draw()
}
function onWheel(ev: WheelEvent) {
  const k = ev.deltaY > 0 ? 1.12 : 1 / 1.12
  const el = cv.value!
  const rect = el.getBoundingClientRect()
  const mx = ev.clientX - rect.left, my = ev.clientY - rect.top
  const fx = mx / rect.width, fy = my / rect.height
  const ccx = view.x0 + (view.x1 - view.x0) * fx
  const ccy = view.y1 - (view.y1 - view.y0) * fy
  view.x0 = ccx + (view.x0 - ccx) * k; view.x1 = ccx + (view.x1 - ccx) * k
  view.y0 = ccy + (view.y0 - ccy) * k; view.y1 = ccy + (view.y1 - ccy) * k
  draw()
}

watch(() => props.data, () => {
  const b = props.data?.bounds
  if (b && b.length === 4 && !inited) {
    view = { x0: b[0], x1: b[1], y0: b[2], y1: b[3] }
    inited = true
  }
  nextTick(draw)
})
let ro: ResizeObserver | null = null
onMounted(() => {
  nextTick(draw)
  window.addEventListener('themechange', draw)
  ro = new ResizeObserver(() => draw())
  if (cv.value?.parentElement) ro.observe(cv.value.parentElement)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  detachPan()
  window.removeEventListener('themechange', draw)
})
</script>

<style scoped>
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 5px; }
.dot.ev { background: var(--fast); }
.dot.st { background: var(--ink-2); }
.dot.cur { background: var(--bad); }
</style>
