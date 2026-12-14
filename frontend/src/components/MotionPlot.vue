<template>
  <div class="mot-wrap">
    <canvas ref="cv" class="mot-canvas"></canvas>
    <div v-if="!hasData" class="empty">没有质点运动数据</div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any }>()
const cv = ref<HTMLCanvasElement | null>(null)
const hasData = computed(() => !!(props.data && (props.data.raw || props.data.corrected)))

const FONT = css('--font') || 'sans-serif'

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  if (!el) return
  const dpr = window.devicePixelRatio || 1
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
  if (!d) return
  const size = Math.min((w - 40) / 2, h - 40)
  const items = [
    { key: 'raw', label: '原始（P 波应近似直线）', x: 20 + size / 2 },
    { key: 'corrected', label: '校正后（应接近直线）', x: 20 + size * 1.5 + 40 },
  ]
  for (const it of items) {
    const seg = d[it.key]
    const cx = it.x, cy = h / 2
    const R = size / 2
    // 框
    ctx.strokeStyle = css('--line', '#ddd'); ctx.lineWidth = 1
    ctx.strokeRect(cx - R, cy - R, size, size)
    // 十字
    ctx.strokeStyle = css('--grid', '#eee')
    ctx.beginPath()
    ctx.moveTo(cx - R, cy); ctx.lineTo(cx + R, cy)
    ctx.moveTo(cx, cy - R); ctx.lineTo(cx, cy + R)
    ctx.stroke()
    if (seg && seg.slow && seg.slow.length) {
      let mx = 0, my = 0
      for (const v of seg.slow) mx = Math.max(mx, Math.abs(v))
      for (const v of seg.fast) my = Math.max(my, Math.abs(v))
      mx = mx || 1; my = my || 1
      ctx.strokeStyle = it.key === 'raw' ? css('--ink-2', '#345') : css('--fast')
      ctx.lineWidth = 0.9
      ctx.beginPath()
      const nn = seg.slow.length
      const step = Math.max(1, Math.floor(nn / 1500))
      for (let i = 0; i < nn; i += step) {
        const x = cx + (seg.slow[i] / mx) * (R - 2)
        const y = cy - (seg.fast[i] / my) * (R - 2)
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
      }
      ctx.stroke()
    } else {
      ctx.fillStyle = css('--dim'); ctx.font = `11px ${FONT}`
      ctx.fillText('无数据', cx - 16, cy)
    }
    ctx.fillStyle = css('--ink-2'); ctx.font = `11px ${FONT}`
    ctx.fillText(it.label, cx - R, cy + R + 16)
    ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
    ctx.fillText('slow', cx + R - 26, cy + 12)
    ctx.fillText('fast', cx + 4, cy - R + 10)
  }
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
.mot-wrap { position: relative; width: 100%; height: 100%; min-height: 260px; }
.mot-canvas { display: block; }
</style>
