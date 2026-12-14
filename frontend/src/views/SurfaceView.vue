<template>
  <div class="surf">
    <div v-if="!data?.available" class="empty">
      <div>{{ data?.reason || '目标函数面未计算（切到此页自动算；需要生产窗/频带）' }}</div>
    </div>
    <canvas v-else ref="cv" class="surf-canvas"></canvas>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any }>()
const cv = ref<HTMLCanvasElement | null>(null)

const FONT = css('--font') || 'sans-serif'

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function draw() {
  const el = cv.value
  const d = props.data?.data
  if (!el || !d) return
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 800
  const h = 380
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  const padL = 52, padR = 70, padT = 26, padB = 40
  const plotW = w - padL - padR, plotH = h - padT - padB
  const phis = d.phi as number[], lags = d.lag as number[], z = d.z as number[][]
  const vmin = d.vmin, vmax = d.vmax
  const nc = lags.length, nr = phis.length
  const cw = plotW / nc, ch = plotH / nr
  for (let i = 0; i < nr; i++) {
    for (let j = 0; j < nc; j++) {
      const v = (z[i][j] - vmin) / (vmax - vmin || 1)
      const hue = 250 - v * 250
      const light = 78 - v * 34
      ctx.fillStyle = `hsl(${hue},72%,${light}%)`
      ctx.fillRect(padL + j * cw, padT + plotH - (i + 1) * ch, cw + 0.6, ch + 0.6)
    }
  }
  // 最佳解
  if (d.best) {
    const j = Math.round(((d.best.lag - lags[0]) / (lags[lags.length - 1] - lags[0] || 1)) * (nc - 1))
    const i = Math.round(((d.best.phi - phis[0]) / (phis[phis.length - 1] - phis[0] || 1)) * (nr - 1))
    const x = padL + (j + 0.5) * cw, y = padT + plotH - (i + 0.5) * ch
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 3
    ctx.beginPath(); ctx.moveTo(x - 7, y - 7); ctx.lineTo(x + 7, y + 7); ctx.moveTo(x + 7, y - 7); ctx.lineTo(x - 7, y + 7); ctx.stroke()
    ctx.strokeStyle = css('--bad'); ctx.lineWidth = 1.5; ctx.stroke()
  }
  // 轴
  ctx.strokeStyle = css('--line-strong', '#bbb'); ctx.lineWidth = 1
  ctx.strokeRect(padL, padT, plotW, plotH)
  ctx.fillStyle = css('--dim'); ctx.font = `10px ${FONT}`
  for (let k = 0; k <= 5; k++) {
    const v = lags[0] + (lags[lags.length - 1] - lags[0]) * k / 5
    ctx.fillText(v.toFixed(2), padL + (plotW * k / 5) - 10, h - padB + 14)
  }
  for (let k = 0; k <= 4; k++) {
    const v = phis[0] + (phis[phis.length - 1] - phis[0]) * k / 4
    ctx.fillText(v.toFixed(0), 16, padT + plotH - (plotH * k / 4) + 3)
  }
  ctx.fillText('δt (s)', padL + plotW / 2 - 14, h - 8)
  ctx.save()
  ctx.translate(14, padT + plotH / 2 + 12); ctx.rotate(-Math.PI / 2)
  ctx.fillText('φ (°)', 0, 0); ctx.restore()
  // 色标
  const cbX = w - padR + 18, cbW = 12
  const grad = ctx.createLinearGradient(0, padT, 0, padT + plotH)
  grad.addColorStop(0, 'hsl(250,72%,44%)')
  grad.addColorStop(1, 'hsl(0,72%,78%)')
  ctx.fillStyle = grad
  ctx.fillRect(cbX, padT, cbW, plotH)
  ctx.fillStyle = css('--dim')
  ctx.fillText(vmax.toFixed(1), cbX + 16, padT + 8)
  ctx.fillText(vmin.toFixed(1), cbX + 16, padT + plotH)
  ctx.fillText('λ²', cbX - 2, padT - 6)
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
watch(() => props.data, () => nextTick(draw), { deep: false })
</script>

<style scoped>
.surf { position: relative; width: 100%; height: 380px; }
.surf-canvas { display: block; }
</style>
