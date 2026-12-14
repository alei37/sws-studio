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

/** 画布字体与界面一致（原来用 system-ui，中文回退和界面不同字重） */
const FONT = css('--font') || 'sans-serif'

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  if (!el) return
  const dpr = window.devicePixelRatio || 1
  // 高度跟着容器走：原来写死 300，绘图区 484px 时底下空 184px（v1.13 实测）
  const par = el.parentElement
  const w = par?.clientWidth || 800
  const availH = par?.clientHeight || 0
  const h = Math.max(260, Math.min(900, availH > 200 ? availH : 300))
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

  // ⚠ 纵轴不能写死 ±1：payload 只按 |fast| 归一化，slow/慢波校正后的幅值可以远超 1
  //   （实测 dt=0.3 s 时 1.85 倍）⇒ 原来曲线会画到面板外面，看着像"出界"。
  //   这里按所有曲线的实际最大值定标，两块面板共用同一刻度（振幅比才可比）。
  const tail = Math.max(0, Number(d.alignTail) || 0)   // slow_adv 末尾被夹平的样点数
  const ampOf = (arr?: number[]): number => {
    let m = 0
    for (const v of arr ?? []) if (v != null && Number.isFinite(v)) m = Math.max(m, Math.abs(v))
    return m
  }
  const vmax = Math.max(0.2, ampOf(d.fast), ampOf(d.slow), ampOf(d.slowAligned)) * 1.06

  const panels = [
    { y: 20, h: panelH, series: [
      { v: d.fast, color: css('--ink', '#111'), label: 'fast', dash: [] as number[], trim: 0 },
      { v: d.slow, color: css('--slow'), label: 'slow', dash: [4, 3], trim: 0 },
    ], title: '原始 fast / slow（未对齐）' },
    { y: 20 + panelH + gap, h: panelH, series: [
      { v: d.fast, color: css('--ink', '#111'), label: 'fast', dash: [] as number[], trim: 0 },
      // slow(δt) 末尾 tail 个点是 np.interp 的边界填充，不是真数据 ⇒ 不画
      { v: d.slowAligned, color: css('--accent'), label: 'slow (δt)', dash: [] as number[], trim: tail },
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
    ctx.font = `10px ${FONT}`
    for (let k = 0; k <= 4; k += 2) {
      const v = vmax * (1 - k / 2)
      ctx.fillText((Math.abs(v) < 1e-9 ? 0 : v).toFixed(vmax >= 1 ? 1 : 2),
                   6, top + (p.h * k) / 4 + 3)
    }
    // 标题
    ctx.fillStyle = css('--ink-2', '#333'); ctx.font = `11px ${FONT}`
    ctx.fillText(p.title, padL + 6, top - 4)
    // S 线
    if (props.sPick != null) {
      const xs = X(props.sPick)
      ctx.strokeStyle = 'rgba(150,150,150,.7)'
      ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(xs, top); ctx.lineTo(xs, bot); ctx.stroke()
      ctx.setLineDash([])
    }
    // 曲线（裁剪到面板内：任何超出 vmax 的部分都不许画出去）
    ctx.save()
    ctx.beginPath(); ctx.rect(padL, top, (w - padL - padR), p.h); ctx.clip()
    for (const s of p.series) {
      if (!s.v || !s.v.length) continue
      ctx.strokeStyle = s.color; ctx.lineWidth = 1.2
      ctx.setLineDash(s.dash)
      ctx.beginPath()
      const mid = top + p.h / 2
      const amp = p.h / 2 - 4
      const end = Math.max(1, s.v.length - (s.trim || 0))   // 去掉 interp 夹平的尾部
      const step = Math.max(1, Math.floor(end / (w * 2)))
      for (let i = 0; i < end; i += step) {
        const v = s.v[i]
        if (v == null || !Number.isFinite(v)) continue
        const x = X(t[i]); const y = mid - (v / vmax) * amp
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
      }
      ctx.stroke()
      ctx.setLineDash([])
    }
    ctx.restore()
    // 图例
    let lx = w - padR - 8
    ctx.font = `10px ${FONT}`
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
  ctx.fillStyle = css('--dim', '#888'); ctx.font = `9px ${FONT}`
  const cap = d.source === 'mfast'
    ? `数据源：MFAST 原始输出 .sf/.ss/.ssc（各自归一化，纵轴 ±${vmax.toFixed(2)}）`
    : `数据源：本地重算（纵轴 = 相对 fast 峰值 ±${vmax.toFixed(2)}）`
  ctx.fillText(cap, w - padR - ctx.measureText(cap).width, 12)

  // x 轴刻度
  ctx.fillStyle = css('--dim', '#888'); ctx.font = `10px ${FONT}`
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
.fs-wrap { position: relative; width: 100%; height: 100%; min-height: 260px; }
.fs-canvas { display: block; }
</style>
