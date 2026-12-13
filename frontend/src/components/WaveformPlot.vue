<template>
  <!-- 三分量分三条独立轨道（共享 x 轴与时间窗），不再叠在同一个框里 -->
  <div ref="host" class="wf" @dblclick="onDblClick">
    <div class="wf-head">
      <span class="dim">{{ waveInfo }}</span>
    </div>
    <div class="strip">
      <div :ref="el => (strips.e = el as HTMLElement)" class="strip-plot" />
    </div>
    <div class="strip">
      <div :ref="el => (strips.n = el as HTMLElement)" class="strip-plot" />
    </div>
    <div class="strip">
      <div :ref="el => (strips.z = el as HTMLElement)" class="strip-plot last" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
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

type Comp = 'e' | 'n' | 'z'
const COMPS: Comp[] = ['e', 'n', 'z']
const LABEL: Record<Comp, string> = { e: 'E', n: 'N', z: 'Z' }

const host = ref<HTMLDivElement | null>(null)
const strips = reactive<Record<Comp, HTMLElement | null>>({ e: null, n: null, z: null })
const plots: Partial<Record<Comp, uPlot>> = {}

let drag = 0            // 0 无 / 1 左边界 / 2 右边界 / 3 整体
let dragStartX = 0
let dragOrig: [number, number] = [0, 0]
let dragStartRange: [number, number] = [0, 1]
let lastData: { t: number[]; e: number[]; n: number[]; z: number[] } | null = null

/** 顶部说明：显示的是哪一段、用了什么预处理、测量窗在哪 */
const waveInfo = computed(() => {
  const wf: any = props.waveform
  if (!wf) return ''
  const span = wf.span != null ? `${Number(wf.span).toFixed(1)} s` : ''
  const pre = wf.pre && wf.pre !== 'raw' ? (wf.preLabel || wf.pre) : '原始'
  const [a, b] = props.window
  const win = b > a ? ` · 测量窗 ${a.toFixed(2)}–${b.toFixed(2)} s` : ''
  return `S 附近 ${span} · ${pre}（仅显示，测量仍用原始数据）${win}`
})

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888'
}
function compColor(c: Comp) {
  return c === 'e' ? css('--accent') : c === 'n' ? css('--ok') : css('--dim')
}

/** 每条轨道一个 uPlot；只有最下面一条画时间轴，其余留空但与它共享时间刻度。 */
function build() {
  drag = 0                    // 重建会丢掉 onUp 的机会 ⇒ 先把拖拽状态复位
  COMPS.forEach(destroyStrip)
  lastData = null
  COMPS.forEach((c, i) => buildStrip(c, i === COMPS.length - 1))
  applyData()
}

function destroyStrip(c: Comp) {
  const u = plots[c]
  if (u) { u.destroy(); delete plots[c] }
}

function buildStrip(c: Comp, bottom: boolean) {
  const el = strips[c]
  if (!el) return
  const dpr = window.devicePixelRatio || 1
  const w = el.clientWidth || 800
  const fonts = '10px ' + css('--font')
  plots[c] = new uPlot({
    width: w, height: el.clientHeight || 74,
    pxAlign: dpr > 1 ? 0 : 1,
    padding: [6, 10, bottom ? 0 : 2, 0],
    // ⚠ 拖窗由我们自己实现（bindDrag），uPlot 内置拖拽/选择框必须关掉
    cursor: { drag: { x: false, y: false, setScale: false }, lock: false,
      points: { show: false }, y: false, x: false },
    legend: { show: false },
    scales: {
      x: {
        time: false,
        range: (): [number, number] => {
          const vt = props.waveform?.viewT || props.waveform?.fullT
          return vt ? [vt[0], vt[1]] : [0, 1]
        },
      },
      y: { range: (): [number, number] => [-1.08, 1.08] },
    },
    axes: [
      {
        show: bottom,
        stroke: css('--dim'),
        grid: { show: bottom, stroke: css('--grid'), width: 1 },
        ticks: { show: bottom, stroke: css('--line-strong') },
        font: fonts, size: bottom ? 22 : 0,
        values: ((_u: unknown, ticks: number[]) =>
          ticks.map((t) => t.toFixed(1) + 's')) as any,
        // 非底部轨道也占最小宽度，保证三条轨道的绘图区左右对齐
        gap: 0,
        padding: [0, 0, 0, 0],
      },
      {
        // 归一化道的 y 数字没有物理意义 ⇒ 只画中线 0，轴位置用来写分量字母
        stroke: css('--line-strong'),
        grid: { show: false },
        ticks: { show: true, stroke: css('--line-strong'), size: 2 },
        font: fonts, size: 22,
        values: ((_u: unknown, ticks: number[]) =>
          ticks.map((t) => (Math.abs(t) < 1e-9 ? '0' : ''))) as any,
      },
    ],
    hooks: {
      draw: [(u: uPlot) => drawOverlay(u, c, bottom)],
    },
    series: [
      { label: 't' },
      { label: LABEL[c], stroke: compColor(c), width: 1.05, points: { show: false } },
    ],
  } as any, [[] as number[], [] as number[]], el)
  bindDrag(plots[c]!)
}

function applyData() {
  const wf = props.waveform
  if (!wf) return
  const t = wf.t as number[]
  const norm = (a: number[]) => {
    let m = 0
    for (const v of a) m = Math.max(m, Math.abs(v))
    return m > 0 ? a.map(v => (v / m) * 0.92) : a
  }
  const d = { t, e: norm(wf.e), n: norm(wf.n), z: norm(wf.z) }
  lastData = d
  COMPS.forEach((c) => {
    const u = plots[c]
    if (!u) return
    u.setData([t, d[c]] as any, true)   // resetScales=true ⇒ 重新走 range 函数取范围
    u.redraw()
  })
}

function drawOverlay(u: uPlot, c: Comp, bottom: boolean) {
  const { ctx } = u
  // ⚠ uPlot 的 canvas 没有做过 ctx 缩放：bbox / valToPos(...,true) 都是**设备像素**。
  //   所以线宽、字号、手柄尺寸都要乘 dpr，否则 2x 屏上覆盖层只有一半大。
  const pr = (u as any).pxRatio || window.devicePixelRatio || 1
  const y0 = u.bbox.top
  const y1 = u.bbox.top + u.bbox.height
  const x0 = u.bbox.left
  const x1 = u.bbox.left + u.bbox.width
  // 测量窗（每条轨道都画，三格对齐才看得出窗覆盖哪一段）
  const [a, b] = props.window
  if (b > a) {
    const xa = Math.max(x0, u.valToPos(a, 'x', true))
    const xb = Math.min(x1, u.valToPos(b, 'x', true))
    ctx.fillStyle = 'rgba(21,101,192,.08)'
    ctx.fillRect(xa, y0, Math.max(1, xb - xa), y1 - y0)
    ctx.strokeStyle = css('--accent')
    ctx.lineWidth = 1.1 * pr
    ctx.beginPath()
    ctx.moveTo(xa, y0); ctx.lineTo(xa, y1)
    ctx.moveTo(xb, y0); ctx.lineTo(xb, y1)
    ctx.stroke()
    if (bottom) {
      ctx.fillStyle = css('--accent')
      ctx.fillRect(xa - 2.5 * pr, y0 + pr, 5 * pr, 6 * pr)
      ctx.fillRect(xb - 2.5 * pr, y0 + pr, 5 * pr, 6 * pr)
    }
  }
  // MFAST 生产窗（虚线）
  const mw = props.mfastWin
  if (mw && mw[1] > mw[0]) {
    ctx.setLineDash([4 * pr, 3 * pr])
    ctx.strokeStyle = css('--warn')
    ctx.lineWidth = 1 * pr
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
    ctx.lineWidth = 1.3 * pr
    ctx.beginPath()
    ctx.moveTo(xs, y0); ctx.lineTo(xs, y1)
    ctx.stroke()
    if (bottom) {
      ctx.fillStyle = css('--bad')
      ctx.font = `600 ${10 * pr}px ` + css('--font')
      ctx.fillText('S', xs + 3 * pr, y0 + 11 * pr)
    }
  }
  // 零基线（很淡；归一化道没有刻度时靠它判断正负）
  const yz = u.valToPos(0, 'y', true)
  ctx.strokeStyle = css('--line')
  ctx.lineWidth = 1 * pr
  ctx.beginPath()
  ctx.moveTo(x0, yz); ctx.lineTo(x1, yz)
  ctx.stroke()
  // 分量字母（画在绘图区左上角，配色点）
  ctx.fillStyle = compColor(c)
  ctx.beginPath(); ctx.arc(x0 + 7 * pr, y0 + 9 * pr, 3 * pr, 0, Math.PI * 2); ctx.fill()
  ctx.fillStyle = css('--ink-2')
  ctx.font = `600 ${10 * pr}px ` + css('--font')
  ctx.fillText(LABEL[c], x0 + 14 * pr, y0 + 12 * pr)
  // 预处理标注只在最上面那条写一次
}

function bindDrag(u: uPlot) {
  const onDown = (ev: MouseEvent) => {
    const rect = u.over.getBoundingClientRect()   // CSS px
    const px = ev.clientX - rect.left             // CSS px（相对绘图区左缘）
    const [a, b] = props.window
    // ⚠ 鼠标事件是 CSS px，而 valToPos(...,true)/bbox 是设备 px。
    //   用不带 can 的 valToPos（CSS px）并减去 CSS 左边距，两边同单位才对得上；
    //   原来混用 ⇒ 2x 屏上拖窗命中判定全失效（实测 dpr=2 完全拖不动）。
    //   实测：valToPos(v,'x') 返回的就是「相对绘图区左缘的 CSS px」（uPlot 内部已减 plotLftCss），
    //   与 over 的 clientX 同原点 ⇒ 直接用，不要再减 bbox.left。
    const xa = u.valToPos(a, 'x')
    const xb = u.valToPos(b, 'x')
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
    // 拖窗不能拖出**绘制范围**（S 附近 span 秒）；绝对记录范围只用于测量窗本身
    const vt = props.waveform?.viewT || props.waveform?.fullT
    const tmin = vt?.[0] ?? 0
    const tmax = vt?.[1] ?? 1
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
    if (moved && (was === 1 || was === 2 || was === 3)) {
      emit('windowFinished', [...props.window] as any)
    }
  }
  u.over.addEventListener('mousedown', onDown)
}

function onDblClick(ev: MouseEvent) {
  const u = plots.z || plots.e || plots.n
  if (!u) return
  const rect = u.over.getBoundingClientRect()
  emit('seek', u.posToVal(ev.clientX - rect.left, 'x'))
}

function resize() {
  const w = host.value?.clientWidth || 800
  COMPS.forEach((c) => {
    const u = plots[c]
    const el = strips[c]
    if (u && el) u.setSize({ width: w, height: el.clientHeight || 74 })
  })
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
  COMPS.forEach(destroyStrip)
})

function restyle() {
  build()
}

// 只看窗位置变化重绘遮罩（数据不变，不重算归一化）
watch(() => props.window, () => {
  COMPS.forEach((c) => plots[c]?.redraw())
}, { deep: true })
watch(() => props.waveform, () => { applyData() }, { deep: false })
watch(() => props.sPick, () => {
  COMPS.forEach((c) => plots[c]?.redraw())
})
</script>

<style scoped>
/* 高度跟着窗口走：小屏不挤占工具条，大屏不浪费垂直空间 */
.wf { width: 100%; height: clamp(232px, 33vh, 396px);
      display: flex; flex-direction: column; }
.strip { position: relative; flex: 1 1 0; min-height: 0; display: flex; flex-direction: column;
         border-top: 1px solid var(--line); }
.strip:first-of-type { border-top: 0; }
.strip-plot { flex: 1 1 0; min-height: 0; }
.wf-head { display: flex; align-items: center; gap: 8px; font-size: 10.5px;
           color: var(--dim); padding: 0 4px 2px 4px; }
.wf-head .dim { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
:deep(.u-over) { cursor: crosshair; }
</style>