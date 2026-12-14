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

const FONT = css('--font') || 'sans-serif'

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

/** 事件密度底图：在世界坐标里离屏算一次，之后每次重画只是 drawImage。
 *  8341 个点每帧重算太贵，而且密度本身不随平移缩放变。 */
let density: HTMLCanvasElement | null = null
function buildDensity() {
  const d = props.data
  const b = d?.bounds
  if (!d?.events?.length || !(b && b.length === 4)) { density = null; return }
  const N = 420                              // 离屏分辨率（正方形，够用且很便宜）
  const acc = document.createElement('canvas')
  acc.width = N; acc.height = N
  const g = acc.getContext('2d')!
  const [x0, x1, y0, y1] = b
  const dx = (x1 - x0) || 1e-6, dy = (y1 - y0) || 1e-6
  g.fillStyle = 'rgba(0,0,0,0)'; g.fillRect(0, 0, N, N)
  // 每个事件一个 α 很低的小圆：叠起来就是密度
  g.globalCompositeOperation = 'lighter'
  for (const ev of d.events as any[]) {
    const fx = (ev.lon - x0) / dx, fy = (y1 - ev.lat) / dy
    if (fx < -0.02 || fx > 1.02 || fy < -0.02 || fy > 1.02) continue
    const px = fx * N, py = fy * N
    const rad = g.createRadialGradient(px, py, 0, px, py, 9)
    rad.addColorStop(0, 'rgba(255,255,255,.075)')
    rad.addColorStop(1, 'rgba(255,255,255,0)')
    g.fillStyle = rad
    g.beginPath(); g.arc(px, py, 9, 0, Math.PI * 2); g.fill()
  }
  // 一次高斯模糊把点晕开
  const blurred = document.createElement('canvas'); blurred.width = N; blurred.height = N
  const bo = blurred.getContext('2d')!
  bo.filter = 'blur(7px)'
  bo.drawImage(acc, 0, 0)
  bo.filter = 'none'
  // 直接染成主题强调色（这样每帧只需 drawImage 一次，不用新建 canvas）
  bo.globalCompositeOperation = 'source-in'
  bo.fillStyle = css('--accent', '#1565c0')
  bo.fillRect(0, 0, N, N)
  density = blurred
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
  const d = props.data
  const bgA = css('--panel-2', '#fafafa')
  const grad = ctx.createLinearGradient(0, 0, 0, h)
  grad.addColorStop(0, bgA)
  grad.addColorStop(1, css('--panel', '#fff'))
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, w, h)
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

  // 事件密度底晕（信息性底色：哪里记录多一眼看得出来）
  const db = d.bounds
  if (density && db && db.length === 4) {
    ctx.save()
    // 浅色主题用 multiply（压暗）；深色主题用 screen（提亮），否则深底上几乎看不见
    const isDark = (document.documentElement.dataset.theme || '') === 'dark'
    ctx.globalAlpha = isDark ? 0.34 : 0.45
    ctx.globalCompositeOperation = isDark ? 'screen' : 'multiply'
    ctx.drawImage(density, X(db[0]), Y(db[3]),
                  (db[1] - db[0]) * coslat * s, (db[3] - db[2]) * s)
    ctx.restore()
  }

  // 网格
  ctx.strokeStyle = css('--grid', '#eee'); ctx.lineWidth = 1
  ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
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
    ctx.fillStyle = css('--dim'); ctx.font = `9px ${FONT}`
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

  // 图框
  ctx.strokeStyle = css('--line-strong', '#bbb'); ctx.lineWidth = 1
  ctx.strokeRect(ox, oy, (view.x1 - view.x0) * coslat * s, (view.y1 - view.y0) * s)

  // 比例尺（右下，自动选 5/10/20/50 km）
  const kmPerDegLat = 111.19
  const pxPerKm = s / kmPerDegLat
  let km = 5
  for (const cand of [5, 10, 20, 50, 100]) { km = cand; if (cand * pxPerKm >= 54) break }
  const barPx = km * pxPerKm
  const bx = pad + 14, by = h - pad - 16
  ctx.strokeStyle = css('--ink-2', '#456'); ctx.lineWidth = 1.4
  ctx.beginPath()
  ctx.moveTo(bx, by - 4); ctx.lineTo(bx, by); ctx.lineTo(bx + barPx, by); ctx.lineTo(bx + barPx, by - 4)
  ctx.stroke()
  ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
  ctx.fillText(`${km} km`, bx + barPx / 2 - 12, by - 7)

  // 指北针（右上）
  const nx = w - pad - 16, ny = pad + 22
  ctx.strokeStyle = css('--ink-2', '#456'); ctx.fillStyle = css('--ink-2', '#456')
  ctx.lineWidth = 1.2
  ctx.beginPath(); ctx.moveTo(nx, ny - 12); ctx.lineTo(nx + 4.5, ny + 4); ctx.lineTo(nx, ny);
  ctx.lineTo(nx - 4.5, ny + 4); ctx.closePath(); ctx.fill()
  ctx.font = `10px ${FONT}`
  ctx.fillText('N', nx - 3.5, ny + 15)
}

function onTheme() {
  buildDensity()
  draw()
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
  buildDensity()
  nextTick(draw)
})
let ro: ResizeObserver | null = null
onMounted(() => {
  nextTick(draw)
  window.addEventListener('themechange', onTheme)
  ro = new ResizeObserver(() => draw())
  if (cv.value?.parentElement) ro.observe(cv.value.parentElement)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  detachPan()
  window.removeEventListener('themechange', onTheme)
})
</script>

<style scoped>
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 5px; }
.dot.ev { background: var(--fast); }
.dot.st { background: var(--ink-2); }
.dot.cur { background: var(--bad); }
</style>
