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

const FONT = css('--font') || 'sans-serif'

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

/** 把 `rgb(r,g,b)` / `#rgb` 解析成三元组（CSS 变量取出来是 rgb(...) 形式）。 */
function parseColor(v: string, fallback: [number, number, number]): [number, number, number] {
  const t = (v || '').trim()
  let m = t.match(/^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/)
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])]
  m = t.match(/^#([0-9a-f]{6})$/i)
  if (m) {
    const n = parseInt(m[1], 16)
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
  }
  return fallback
}

/** λ² 配色：极小值=深蓝（要显眼）→ 中间色 → 大值=**面板底色**（深浅主题各自退到背景）。 */
function lsqRamp(f: number, bg: [number, number, number]): [number, number, number] {
  const dark = (bg[0] + bg[1] + bg[2]) < 3 * 110     // 深色主题
  const stops: [number, [number, number, number]][] = dark
    ? [
        [0.0, [64, 132, 232]],       // 深色主题里极小值用亮蓝
        [0.18, [40, 84, 170]],
        [0.45, [30, 54, 104]],
        [0.75, bg],
        [1.0, bg],
      ]
    : [
        [0.0, [26, 58, 140]],
        [0.18, [72, 126, 205]],
        [0.45, [168, 206, 238]],
        [0.75, bg],
        [1.0, bg],
      ]
  for (let i = 1; i < stops.length; i++) {
    if (f <= stops[i][0]) {
      const [a, ca] = stops[i - 1]
      const [b, cb] = stops[i]
      const t = (f - a) / (b - a || 1)
      return [
        Math.round(ca[0] + (cb[0] - ca[0]) * t),
        Math.round(ca[1] + (cb[1] - ca[1]) * t),
        Math.round(ca[2] + (cb[2] - ca[2]) * t),
      ]
    }
  }
  return stops[stops.length - 1][1]
}

function draw() {
  const el = cv.value
  if (!el) return
  const d = props.data
  const dpr = window.devicePixelRatio || 1
  const w = el.parentElement?.clientWidth || 900
  const availH = el.parentElement?.clientHeight || 0
  // 六联图 4 行：优先铺满容器高度（不滚动），但不超过按宽度算的合理上限
  const byWidth = w * 0.62
  const h = Math.max(460, Math.min(1000, availH > 200 ? Math.min(availH, byWidth) : byWidth))
  el.width = w * dpr; el.height = h * dpr
  el.style.width = w + 'px'; el.style.height = h + 'px'
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  if (!d) return
  const M = 42                     // 左边距
  const GAP = 22                   // 列间距
  const COLS = 3
  const colW = (w - M * 2 - GAP * (COLS - 1)) / COLS
  const rowH = [h * 0.19, h * 0.19, h * 0.22, h * 0.20]
  const rowY = [M, M + rowH[0] + 16, M + rowH[0] + rowH[1] + 34,
                M + rowH[0] + rowH[1] + rowH[2] + 52]
  // ⚠ 三列必须都有独立 x：v1.x 之前 colW 按 2 列算却画 3 列，第 2、3 列重叠 86%
  const x0 = M
  const x1 = x0 + colW + GAP
  const x2 = x1 + colW + GAP
  const x3 = x0 + w - M * 2
  const ink = css('--ink', '#111'), dim = css('--dim'), grid = css('--grid', '#eee')
  const accent = css('--accent'), slow = css('--slow'), bad = css('--bad'), warn = css('--warn')

  ctx.font = `11px ${FONT}`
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
  // .clustxy 列 = [窗序号 i, wbeg, wend, φ, dφ, δt, dδt]（见 stability.read_clustxy）
  // ⚠ r[0] 是**窗序号**不是时间；横轴取窗中心 (wbeg+wend)/2 再减去记录起点。
  //   旧代码 (r[0]+r[1])/2 把序号和时间相加，画点又用 X(r[0]) ⇒ 一半点落到框外。
  const cxTime = (r: number[]) => (Number(r[1]) + Number(r[2])) / 2 - t0s
  // 生产窗中心（gmt.wbeg/wend 是绝对秒）：解标记画在这个位置
  const solTime = gmt.wbeg != null
    ? (Number(gmt.wbeg) + Number(gmt.wend ?? gmt.wbeg)) / 2 - t0s : null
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
  const errH = rowH[0]
  box(x2, rowY[0], colW, errH)
  ctx.fillStyle = dim; ctx.font = `11px ${FONT}`
  ctx.fillText('λ² 目标函数面（φ–δt）', x2 + 6, rowY[0] + 12)
  const err = d.error
  if (err && err.length) {
    const lagU = (Array.from(new Set(err.map((r: number[]) => r[0] as number))) as number[]).sort((a, b) => a - b)
    const phiU = (Array.from(new Set(err.map((r: number[]) => r[1] as number))) as number[]).sort((a, b) => a - b)
    const lagMin = lagU[0], lagMax = lagU[lagU.length - 1] || 1
    // 分位裁掉极端值只用于**配色**，不改变几何
    const zs = err.map((r: number[]) => r[2]).sort((a: number, b: number) => a - b)
    const zmin = zs[0]
    const zmax = zs[Math.max(1, Math.floor(zs.length * 0.97))] || zmin + 1e-9
    const grid = new Map<string, number>()
    for (const r of err) grid.set(`${r[0]}|${r[1]}`, r[2])
    const nc = lagU.length, nr = phiU.length
    const plotTop = rowY[0] + 18, plotH = errH - 24
    const li = new Map<number, number>(), pi = new Map<number, number>()
    lagU.forEach((v, j) => li.set(v, j)); phiU.forEach((v, i) => pi.set(v, i))
    // 稠密网格（缺失填 NaN）
    const Z = new Float32Array(nr * nc).fill(NaN)
    for (const r of err) {
      const j = li.get(r[0]), i = pi.get(r[1])
      if (i != null && j != null) Z[i * nc + j] = r[2]
    }
    // 逐显示像素做双线性插值 → 连续热图（比逐格 fillRect 干净，也没有等值线"点状"锯齿）
    const W = Math.max(1, Math.round(colW)), H = Math.max(1, Math.round(plotH))
    const bg = parseColor(css('--panel', '#fff'), [247, 246, 242])
    const img = ctx.createImageData(W, H)
    const d32 = img.data
    const logMin = Math.log(zmin), logSpan = (Math.log(zmax) - logMin) || 1
    const sample = (fx: number, fy: number): number => {
      const j0 = Math.max(0, Math.min(nc - 1, Math.floor(fx)))
      const i0 = Math.max(0, Math.min(nr - 1, Math.floor(fy)))
      const j1 = Math.min(nc - 1, j0 + 1), i1 = Math.min(nr - 1, i0 + 1)
      const tx = Math.max(0, Math.min(1, fx - j0)), ty = Math.max(0, Math.min(1, fy - i0))
      const g = (i: number, j: number) => Z[i * nc + j]
      const a = g(i0, j0), b = g(i0, j1), c = g(i1, j0), d = g(i1, j1)
      if (Number.isNaN(a) && Number.isNaN(b) && Number.isNaN(c) && Number.isNaN(d)) return NaN
      const m = (p: number, q: number, t: number) =>
        (Number.isNaN(p) ? q : Number.isNaN(q) ? p : p + (q - p) * t)
      return m(m(a, b, tx), m(c, d, tx), ty)
    }
    for (let py = 0; py < H; py++) {
      const fy = (1 - (py + 0.5) / H) * (nr - 1)          // 行 = φ，从下往上
      for (let px = 0; px < W; px++) {
        const fx = ((px + 0.5) / W) * (nc - 1)            // 列 = δt
        const v = sample(fx, fy)
        const o = (py * W + px) * 4
        if (Number.isNaN(v)) { d32[o + 3] = 0; continue }
        const f = Math.max(0, Math.min(1, (Math.log(v) - logMin) / logSpan))
        // 极小值 = 深蓝（显眼），大值 = 浅米色（退到背景里）
        const [cr, cg, cb] = lsqRamp(f, bg)
        d32[o] = cr; d32[o + 1] = cg; d32[o + 2] = cb; d32[o + 3] = 235
      }
    }
    // 贴到临时 canvas 再缩放画上去（避免每格 fillRect 的接缝）
    const tmp = document.createElement('canvas')
    tmp.width = W; tmp.height = H
    tmp.getContext('2d')!.putImageData(img, 0, 0)
    ctx.imageSmoothingEnabled = true
    ctx.drawImage(tmp, x2, plotTop, colW, plotH)

    // 4) 最优解（面板色描边 + 强调色叉）：描边用面板色才能在热力图上"挖"出一圈，
    //    写死 #fff 在深色主题下是一团刺眼的白
    if (soln && solLag != null && solPhi != null) {
      const xin = x2 + (solLag / (lagMax || 1)) * colW
      const yin = plotTop + plotH - ((solPhi + 90) / 180) * plotH
      ctx.strokeStyle = css('--panel', '#fff'); ctx.lineWidth = 3.5
      ctx.beginPath(); ctx.moveTo(xin - 5, yin - 5); ctx.lineTo(xin + 5, yin + 5)
      ctx.moveTo(xin + 5, yin - 5); ctx.lineTo(xin - 5, yin + 5); ctx.stroke()
      ctx.strokeStyle = css('--accent'); ctx.lineWidth = 1.6; ctx.stroke()
    }
    // 轴注释
    ctx.fillStyle = dim; ctx.font = `9px ${FONT}`
    ctx.fillText('δt →', x2 + colW - 26, rowY[0] + errH - 5)
    ctx.save()
    ctx.translate(x2 + 8, rowY[0] + 26)
    ctx.rotate(-Math.PI / 2)
    ctx.fillText('φ', 0, 0)
    ctx.restore()
  }

  // ---- (4) 逐窗 φ
  box(x0, rowY[1], colW, rowH[1])
  if (cxy && cxy.length) {
    let wmin = Infinity, wmax = -Infinity
    for (const r of cxy) { const v = cxTime(r); if (v < wmin) wmin = v; if (v > wmax) wmax = v }
    const X = (v: number) => x0 + (v - wmin) / (wmax - wmin || 1) * colW
    const Y = (v: number) => rowY[1] + rowH[1] - (v + 90) / 180 * rowH[1]
    for (const r of cxy) {
      const xt = X(cxTime(r))          // ⚠ 横轴是时间，不是窗序号 r[0]
      ctx.strokeStyle = css('--line-strong', '#ccc'); ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(xt, Y(r[3] - Math.abs(r[4]))); ctx.lineTo(xt, Y(r[3] + Math.abs(r[4]))); ctx.stroke()
      ctx.fillStyle = ink; ctx.fillRect(xt - 1.2, Y(r[3]) - 1.2, 2.4, 2.4)
    }
    if (soln && solTime != null) { ctx.fillStyle = accent; ctx.fillRect(X(solTime) - 3, Y(solPhi) - 3, 6, 6) }
  }
  ctx.fillStyle = dim; ctx.fillText('逐窗 φ（°）', x0 + 6, rowY[1] + 12)

  // ---- (5) 逐窗 δt
  ctx.font = `11px ${FONT}`
  box(x1, rowY[1], colW, rowH[1])
  if (cxy && cxy.length) {
    let wmin = Infinity, wmax = -Infinity
    for (const r of cxy) { const v = cxTime(r); if (v < wmin) wmin = v; if (v > wmax) wmax = v }
    let dmax = 0
    for (const r of cxy) dmax = Math.max(dmax, r[5] + Math.abs(r[6]))   // 含误差棒
    dmax = Math.max(dmax, 0.05)
    const X = (v: number) => x1 + (v - wmin) / (wmax - wmin || 1) * colW
    const Y = (v: number) => rowY[1] + rowH[1] - v / dmax * rowH[1]
    for (const r of cxy) {
      const xt = X(cxTime(r))
      ctx.strokeStyle = css('--line-strong', '#ccc'); ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(xt, Y(Math.max(0, r[5] - Math.abs(r[6])))); ctx.lineTo(xt, Y(r[5] + Math.abs(r[6]))); ctx.stroke()
      ctx.fillStyle = ink; ctx.fillRect(xt - 1.2, Y(r[5]) - 1.2, 2.4, 2.4)
    }
    if (soln && solTime != null) { ctx.fillStyle = accent; ctx.fillRect(X(solTime) - 3, Y(solLag) - 3, 6, 6) }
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
  ctx.fillStyle = dim; ctx.font = `11px ${FONT}`
  ctx.fillText('clusters（红三角 = 聚类中心）', x2 + 6, rowY[1] + 12)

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
      // 三条道在标题下面平均分（原来 0.2/0.5/0.8 会让第 1 道顶到标题上）
      const top = rowY[2] + 16
      const lane = (rowH[2] - 16) / 3
      const mid = top + lane * (i + 0.5)
      const amp = lane * 0.44
      line(ctx, t, arr.map(v => v / (m || 1)), X, (v) => mid - v * amp, ink, [], 0.9)
      ctx.fillStyle = dim; ctx.font = `9px ${FONT}`
      ctx.fillText(c.toUpperCase(), x0 - 15, mid + 3)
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
  // 左边距只有 42px：短标签放轴位，全名写在标题行
  const rt = [['sro', 'R'], ['sto', 'T'], ['src', 'P'], ['stc', "T'"]]
  rt.forEach(([k, lab], i) => {
    const arr = d[k] as number[][]
    if (!arr || !arr.length) return
    const xs = arr.map(r => r[0]), ys = arr.map(r => r[1])
    let m = 0
    for (const v of ys) m = Math.max(m, Math.abs(v))
    const top = rowY[2] + 16
    const lane = (rowH[2] - 16) / 4
    const mid = top + lane * (i + 0.5)
    const amp = lane * 0.42
    const tmin = xs[0], tmax = xs[xs.length - 1]
    const X = (v: number) => x1 + (v - tmin) / (tmax - tmin || 1) * colW
    line(ctx, xs, ys.map(v => v / (m || 1)), X, (v) => mid - v * amp, ink, [], 0.9)
    ctx.fillStyle = dim; ctx.font = `9px ${FONT}`
    ctx.fillText(lab, x1 - 15, mid + 3)
  })
  ctx.fillStyle = dim; ctx.font = `11px ${FONT}`
  ctx.fillText("R 径向 · T 横向 · P/T' 校正后", x1 + 6, rowY[2] + 12)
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
