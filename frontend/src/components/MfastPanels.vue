<template>
  <div class="panels">
    <div v-if="!data" class="empty">
      <div>该记录没有 MFAST 原始输出（.sf/.ss/.error/...）</div>
    </div>
    <canvas ref="cv" class="panels-canvas"></canvas>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ data: any }>()
const cv = ref<HTMLCanvasElement | null>(null)

function css(n: string, fb = '#888') {
  return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
}

function line(ctx: CanvasRenderingContext2D, xs: number[], ys: number[], X: (v: number) => number,
  Y: (v: number) => number, color: string, dash: number[] = [], lw = 1) {
  if (!xs || !xs.length) return
  ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.setLineDash(dash)
  ctx.beginPath()
  const step = Math.max(1, Math.floor(xs.length / 1600))
  for (let i = 0; i < xs.length; i += step) {
    const x = X(xs[i]), y = Y(ys[i])
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
  }
  ctx.stroke(); ctx.setLineDash([])
}

function draw() {
  const el = cv.value
  if (!el) return
  const d = props.data
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 900
  const h = Math.max(620, Math.min(1000, w * 1.05))
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  if (!d) return
  const M = 42
  const colW = (w - M * 3) / 2
  const rowH = [h * 0.17, h * 0.17, h * 0.2, h * 0.28]
  const rowY = [M, M + rowH[0] + 18, M + rowH[0] + rowH[1] + 36, M + rowH[0] + rowH[1] + rowH[2] + 54]
  const x0 = M, x1 = M + colW, x2 = M * 2 + colW, x3 = M * 2 + colW * 2
  const ink = css('--ink', '#111'), dim = css('--dim'), grid = css('--grid', '#eee')
  const accent = css('--accent'), slow = css('--slow'), bad = css('--bad'), warn = css('--warn')

  ctx.font = '11px system-ui'
  ctx.fillStyle = dim
  const meta = d.meta || {}
  ctx.fillText(`${meta.event || ''}  ${meta.station || ''}   fast=${meta.phi ?? '—'}°  dt=${meta.dt ?? '—'}s  grade=${meta.grade || '—'}`,
    M, 18)

  const box = (x: number, y: number, ww: number, hh: number) => {
    ctx.strokeStyle = css('--line', '#ddd'); ctx.lineWidth = 1
    ctx.strokeRect(x, y, ww, hh)
  }
  // 行分隔线（防止相邻图串在一起看不清归属）
  const sep = (y: number) => {
    ctx.strokeStyle = css('--line', '#e8e8e8'); ctx.setLineDash([2, 4])
    ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x3, y); ctx.stroke(); ctx.setLineDash([])
  }
  sep(rowY[1] - 14); sep(rowY[2] - 14)
  const gmt = d.gmt || {}
  const sP = gmt.spick
  const t0s = Number(gmt.t0 ?? 0)          // raw 波形的起点（绝对秒）
  // 横轴 = 窗中心相对记录起点（S 拾取）的秒数；同一窗可能有多行，不能直接用 wbeg
  const cxTime = (r: number[]) => (Number(r[0]) + Number(r[1])) / 2 - t0s
  const cxy = d.clustxy
  // MFAST .soln 一行 = [κ, δt, φ]：别把 κ 当 δt 画
  const soln = Array.isArray(d.soln) && d.soln.length ? d.soln[0] : null
  const solLag = soln ? soln[1] : null
  const solPhi = soln ? soln[2] : null

  // ---- (1) fs 原始
  box(x0, rowY[0], colW, rowH[0])
  const sf = d.sf, ss = d.ss
  if (sf && ss) {
    const tmin = sf[0][0], tmax = sf[sf.length - 1][0]
    const X = (v: number) => x0 + (v - tmin) / (tmax - tmin) * colW
    const Y = (v: number) => rowY[0] + rowH[0] / 2 - v * (rowH[0] / 2 - 3)
    line(ctx, sf.map((r: number[]) => r[0]), sf.map((r: number[]) => r[1]), X, Y, ink, [], 1.1)
    line(ctx, ss.map((r: number[]) => r[0]), ss.map((r: number[]) => r[1]), X, Y, slow, [4, 3], 1)
    if (sP) { ctx.strokeStyle = dim; ctx.setLineDash([2, 2]); ctx.beginPath(); ctx.moveTo(X(sP), rowY[0]); ctx.lineTo(X(sP), rowY[0] + rowH[0]); ctx.stroke(); ctx.setLineDash([]) }
    if (gmt.wbeg != null) {
      ctx.fillStyle = 'rgba(128,128,128,.12)'
      ctx.fillRect(X(gmt.wbeg), rowY[0], Math.max(1, X(gmt.wend ?? gmt.wbeg) - X(gmt.wbeg)), rowH[0])
    }
  }
  ctx.fillStyle = dim; ctx.fillText('fs：原始 fast/slow', x0 + 6, rowY[0] + 12)

  // ---- (2) fs 校正
  box(x1, rowY[0], colW, rowH[0])
  if (sf && d.ssc) {
    const ssc = d.ssc
    const tmin = ssc[0][0], tmax = ssc[ssc.length - 1][0]
    const X = (v: number) => x1 + (v - tmin) / (tmax - tmin) * colW
    const Y = (v: number) => rowY[0] + rowH[0] / 2 - v * (rowH[0] / 2 - 3)
    line(ctx, ssc.map((r: number[]) => r[0]), sf.map((r: number[]) => r[1]), X, Y, ink, [], 1.1)
    line(ctx, ssc.map((r: number[]) => r[0]), ssc.map((r: number[]) => r[1]), X, Y, accent, [], 1)
  }
  ctx.fillStyle = dim; ctx.fillText('fs：校正后', x1 + 6, rowY[0] + 12)

  // ---- (3) error λ² 面（按 lag/φ 网格索引重排，画成真正的 2D 面）
  // ⚠ 三行统一用 rowY/rowH 定高，不再让 λ² 面跨行（v1.0-alpha 串图踩过）
  const errH = rowH[0]
  box(x2, rowY[0], colW, errH)
  const err = d.error
  if (err && err.length) {
    const lagU = (Array.from(new Set(err.map((r: number[]) => r[0] as number))) as number[]).sort((a, b) => a - b)
    const phiU = (Array.from(new Set(err.map((r: number[]) => r[1] as number))) as number[]).sort((a, b) => a - b)
    // ⚠ λ² 的少量极小值会主导对比度；用 [5%, 95%] 分位做归一化，才看得见峡谷
    const zs = err.map((r: number[]) => r[2]).sort((a: number, b: number) => a - b)
    const zmin = zs[Math.floor(zs.length * 0.02)]
    const zmax = zs[Math.min(zs.length - 1, Math.floor(zs.length * 0.98))] || zmin + 1e-9
    const grid = new Map<string, number>()
    for (const r of err) grid.set(`${r[0]}|${r[1]}`, r[2])
    const nc = lagU.length, nr = phiU.length
    const cw = colW / nc, ch = errH / nr
    for (let i = 0; i < nr; i++) {
      for (let j = 0; j < nc; j++) {
        const v = grid.get(`${lagU[j]}|${phiU[i]}`)
        if (v == null) continue
        const f = Math.max(0, Math.min(1, (v - zmin) / (zmax - zmin || 1)))
        // 低 λ² = 蓝（好解），高 λ² = 暖色
        const hue = 250 - f * 250
        ctx.fillStyle = `hsl(${hue},${70 - f * 10}%,${50 + f * 20}%)`
        const px = x2 + j * cw, py = rowY[0] + errH - (i + 1) * ch
        if (cw > 3 && ch > 3) ctx.fillRect(px, py, cw + 1, ch + 1)
        else ctx.fillRect(px - 1, py - 1, 2, 2)
      }
    }
    // 最优解（蓝叉）
    if (soln) {
      const xin = x2 + (solLag / (lagU[nc - 1] || 1)) * colW
      const yin = rowY[0] + errH - ((solPhi + 90) / 180) * errH
      ctx.strokeStyle = '#fff'; ctx.lineWidth = 3
      ctx.beginPath(); ctx.moveTo(xin - 6, yin - 6); ctx.lineTo(xin + 6, yin + 6)
      ctx.moveTo(xin + 6, yin - 6); ctx.lineTo(xin - 6, yin + 6); ctx.stroke()
      ctx.strokeStyle = css('--accent'); ctx.lineWidth = 1.4; ctx.stroke()
    }
    ctx.fillStyle = css('--dim'); ctx.font = '10px system-ui'
    ctx.fillText('δt (s) →', x2 + colW - 44, rowY[0] + rowH[0] - 6)
  }
  ctx.fillStyle = dim; ctx.font = '11px system-ui'
  ctx.fillText('λ² 目标函数面（φ–δt）', x2 + 6, rowY[0] + rowH[0] - 6)

  // ---- (4) 逐窗 φ
  box(x0, rowY[1], colW, rowH[1])
  if (cxy && cxy.length) {
    let wmin = Infinity, wmax = -Infinity
    for (const r of cxy) { const v = cxTime(r); if (v < wmin) wmin = v; if (v > wmax) wmax = v }
    const X = (v: number) => x0 + (v - wmin) / (wmax - wmin || 1) * colW
    const Y = (v: number) => rowY[1] + rowH[1] - (v + 90) / 180 * rowH[1]
    for (const r of cxy) {
      ctx.strokeStyle = css('--line-strong', '#ccc'); ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(X(r[0]), Y(r[3] - Math.abs(r[4]))); ctx.lineTo(X(r[0]), Y(r[3] + Math.abs(r[4]))); ctx.stroke()
      ctx.fillStyle = ink; ctx.fillRect(X(r[0]) - 1.2, Y(r[3]) - 1.2, 2.4, 2.4)
    }
    if (soln) { ctx.fillStyle = accent; ctx.fillRect(X(soln[0]) - 3, Y(solPhi) - 3, 6, 6) }
  }
  ctx.fillStyle = dim; ctx.fillText('逐窗 φ（°）', x0 + 6, rowY[1] + 12)

  // ---- (5) 逐窗 δt
  ctx.font = '11px system-ui'
  box(x1, rowY[1], colW, rowH[1])
  if (cxy && cxy.length) {
    let wmin = Infinity, wmax = -Infinity
    for (const r of cxy) { const v = cxTime(r); if (v < wmin) wmin = v; if (v > wmax) wmax = v }
    let dmax = 0
    for (const r of cxy) dmax = Math.max(dmax, r[5])
    dmax = Math.max(dmax, 0.05)
    const X = (v: number) => x1 + (v - wmin) / (wmax - wmin || 1) * colW
    const Y = (v: number) => rowY[1] + rowH[1] - v / dmax * rowH[1]
    for (const r of cxy) {
      ctx.strokeStyle = css('--line-strong', '#ccc'); ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(X(r[0]), Y(Math.max(0, r[5] - Math.abs(r[6])))); ctx.lineTo(X(r[0]), Y(r[5] + Math.abs(r[6]))); ctx.stroke()
      ctx.fillStyle = ink; ctx.fillRect(X(r[0]) - 1.2, Y(r[5]) - 1.2, 2.4, 2.4)
    }
    if (soln) { ctx.fillStyle = accent; ctx.fillRect(X(soln[0]) - 3, Y(solLag) - 3, 6, 6) }
  }
  ctx.fillStyle = dim; ctx.fillText('逐窗 δt（s）', x1 + 6, rowY[1] + 12)

  // ---- (6) clusters
  box(x2, rowY[1], colW, rowH[1] + rowH[2] + 18)
  if (cxy && cxy.length) {
    let tmax = 0
    for (const r of cxy) tmax = Math.max(tmax, r[5])
    tmax = Math.max(tmax, 0.05)
    const X = (v: number) => x2 + v / tmax * colW
    const Y = (v: number) => rowY[1] + (90 - v) / 180 * (rowH[1] + rowH[2] + 18)
    ctx.fillStyle = ink
    for (const r of cxy) ctx.fillRect(X(r[5]) - 1.2, Y(r[3]) - 1.2, 2.4, 2.4)
    for (const c of d.clusters || []) {
      ctx.strokeStyle = bad; ctx.lineWidth = 1.3
      ctx.beginPath(); ctx.moveTo(X(c[0]), Y(c[1]) - 4); ctx.lineTo(X(c[0]) + 4, Y(c[1]) + 3); ctx.lineTo(X(c[0]) - 4, Y(c[1]) + 3); ctx.closePath(); ctx.stroke()
    }
    if (soln) { ctx.strokeStyle = accent; ctx.lineWidth = 2; const x = X(solLag), y = Y(solPhi); ctx.beginPath(); ctx.moveTo(x - 5, y - 5); ctx.lineTo(x + 5, y + 5); ctx.moveTo(x + 5, y - 5); ctx.lineTo(x - 5, y + 5); ctx.stroke() }
  }
  ctx.fillStyle = dim; ctx.font = '11px system-ui'
  ctx.fillText('clusters（红三角 = 聚类中心）', x2 + 6, rowY[1] + rowH[1] - 6)

  // ---- (7) raw E/N/Z
  const raw = d.raw
  box(x0, rowY[2], colW, rowH[2])
  if (raw && raw.t && raw.t.length) {
    const t = raw.t
    const tmin = t[0] ?? 0, tmax = t[t.length - 1] ?? 1
    const X = (v: number) => x0 + (v - tmin) / (tmax - tmin || 1) * colW
    const comps = ['e', 'n', 'z']
    comps.forEach((c, i) => {
      const arr = raw[c] as number[]
      if (!arr) return
      let m = 0
      for (const v of arr) m = Math.max(m, Math.abs(v))
      const mid = rowY[2] + rowH[2] * (0.2 + i * 0.3)
      const amp = rowH[2] * 0.12
      line(ctx, t, arr.map(v => v / (m || 1)), X, (v) => mid - v * amp, ink, [], 0.9)
      ctx.fillStyle = dim; ctx.fillText(c.toUpperCase(), x0 + 3, mid - 12)
    })
    if (gmt.wbeg != null) {
      ctx.fillStyle = 'rgba(128,128,128,.12)'
      ctx.fillRect(X(gmt.wbeg), rowY[2], Math.max(1, X(gmt.wend ?? gmt.wbeg) - X(gmt.wbeg)), rowH[2])
    }
    if (sP) { ctx.strokeStyle = warn; ctx.setLineDash([3, 2]); ctx.beginPath(); ctx.moveTo(X(sP), rowY[2]); ctx.lineTo(X(sP), rowY[2] + rowH[2]); ctx.stroke(); ctx.setLineDash([]) }
  }
  ctx.fillStyle = dim; ctx.fillText('raw E/N/Z（MFAST 滤波后）', x0 + 6, rowY[2] + 12)

  // ---- (8) rt
  box(x1, rowY[2], colW, rowH[2])
  const rt = [['sro', 'Radial'], ['sto', 'Transverse'], ['src', 'Corrected P'], ['stc', 'Corrected T']]
  rt.forEach(([k, lab], i) => {
    const arr = d[k] as number[][]
    if (!arr || !arr.length) return
    const xs = arr.map(r => r[0]), ys = arr.map(r => r[1])
    let m = 0
    for (const v of ys) m = Math.max(m, Math.abs(v))
    const mid = rowY[2] + rowH[2] * (0.15 + i * 0.23)
    const amp = rowH[2] * 0.09
    const tmin = xs[0], tmax = xs[xs.length - 1]
    const X = (v: number) => x1 + (v - tmin) / (tmax - tmin || 1) * colW
    line(ctx, xs, ys.map(v => v / (m || 1)), X, (v) => mid - v * amp, ink, [], 0.9)
    ctx.fillStyle = dim; ctx.fillText(lab, x1 + 3, mid - 9)
  })
  ctx.fillStyle = dim; ctx.fillText('径向 / 横向 / 校正 P/T', x1 + 6, rowY[2] + 12)
}

let ro: ResizeObserver | null = null
function redraw() { nextTick(draw) }
onMounted(() => {
  nextTick(draw)
  window.addEventListener('themechange', redraw)
  ro = new ResizeObserver(() => draw())
  if (cv.value?.parentElement) ro.observe(cv.value.parentElement)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  window.removeEventListener('themechange', redraw)
})
watch(() => props.data, () => nextTick(draw), { deep: false })
</script>

<style scoped>
.panels { position: relative; width: 100%; }
.panels-canvas { display: block; }
</style>
