<template>
  <div class="app">
    <div v-if="progress > 0 && progress < 1" class="progress" :style="{ width: progress * 100 + '%' }"></div>
    <header class="topbar">
      <div class="brand"><b>SWS Studio</b><span>剪切波分裂人眼筛查</span></div>
      <div class="seg">
        <button :class="{ on: store.mode === 'review' }" @click="store.setMode('review')">审阅</button>
        <button :class="{ on: store.mode === 'check' }" @click="store.setMode('check')">检查 MFAST</button>
        <button :class="{ on: store.mode === 'annotate' }" @click="store.setMode('annotate')">标注</button>
        <button :class="{ on: store.mode === 'map' }" @click="store.setMode('map')">事件图</button>
      </div>
      <div class="stats" v-if="store.stats">
        <span class="chip">共 <b>{{ store.stats.total }}</b></span>
        <span class="chip mid">显示 <b>{{ store.stats.shown }}</b></span>
        <span class="chip accent">已判 <b>{{ store.stats.doneVisible }}/{{ store.stats.shown }}</b></span>
        <span class="chip ok">合格 <b>{{ store.stats.counts.pass }}</b></span>
        <span class="chip bad">不合格 <b>{{ store.stats.counts.fail }}</b></span>
        <span class="chip flag lo">待复核 <b>{{ store.stats.counts.flag }}</b></span>
        <span class="chip warn mid">半周期 <b>{{ store.stats.counts.cycle }}</b></span>
        <span v-if="store.healthReady" class="chip mid">体检 <b>{{ store.healthN }}</b></span>
      </div>
      <div class="spacer"></div>
      <span v-if="healthPct > 0 && healthPct < 1" class="chip accent">
        体检 {{ (healthPct * 100).toFixed(0) }}%
      </span>
      <button class="btn sm" title="后台批量体检（读 .clustxy，不重跑）"
              @click="store.runHealth()">体检</button>
      <button class="btn sm drawer-btn" :class="{ primary: store.rightOpen }"
              title="展开/收起右侧详情与判定面板（窄屏用）"
              @click="store.toggleRight()">判定</button>
      <button v-if="noMfast" class="btn sm accent-soft"
              title="当前没有 MFAST 数据 —— 用内置 EV 内核自动测量全部记录"
              @click="store.openImport()">无 MFAST · 自动测量</button>
      <button class="btn sm" title="设置 SAC / MFAST / 生产表目录（导入数据）"
              @click="store.openImport()">导入</button>
      <button class="btn sm" title="重新扫描数据目录（不改配置，只是重扫）"
              @click="store.scan(true)">扫描</button>
      <button class="btn sm hide-mid hide-sm" title="导出当前视图 CSV" @click="store.exportView()">导出视图</button>
      <button class="btn sm hide-sm" title="导出核验判定表" @click="store.exportReview()">导出核验</button>
      <button class="btn sm icon theme-btn" :title="themeTip" @click="store.cycleTheme()">
        <span v-if="store.theme === 'auto'" class="theme-ico">◐</span>
        <span v-else-if="store.theme === 'dark'" class="theme-ico">☾</span>
        <span v-else class="theme-ico">☀</span>
        <span class="theme-label">{{ themeLabel }}</span>
      </button>
      <button class="btn sm icon" title="快捷键" @click="help = !help">?</button>
    </header>

    <main class="main" :class="{ 'no-right': store.mode === 'map', 'right-open': store.rightOpen }">
      <!-- ------------------------------------------------------- 左栏 -->
      <aside class="left">
        <div class="filters">
          <input v-model="textQ" class="input" placeholder="搜索 台站 / 事件 / 期次 / 判定"
                 @input="onTextInput" @keyup.enter="applyText" />
          <div class="filter-grid">
            <label class="field">血缘
              <select v-model="store.filter.lineage" class="select" @change="store.setFilter({})">
                <option value="">全部</option>
                <option v-for="l in store.facets.lineages" :key="l" :value="l">{{ l }}</option>
              </select>
            </label>
            <label class="field">期次
              <select v-model="store.filter.period" class="select" @change="store.setFilter({})">
                <option value="">全部</option>
                <option v-for="p in store.facets.periods" :key="p" :value="p">{{ p }}</option>
              </select>
            </label>
            <label class="field">评级
              <select v-model="store.filter.grade" class="select" @change="store.setFilter({})">
                <option value="all">全部</option>
                <option value="ab">A / B</option>
                <option value="cd">C / D</option>
                <option value="nonab">非 AB</option>
                <option value="null">无评级</option>
              </select>
            </label>
            <label class="field">体检
              <select v-model="store.filter.health" class="select" :disabled="!store.healthReady"
                      :title="store.healthReady ? '' : '先点「体检」（扫描后会自动跑）'"
                      @change="store.setFilter({})">
                <option value="all">全部</option>
                <option value="ok">稳</option>
                <option value="susp">全部可疑（坏+可疑+无网格）</option>
                <option value="warn">可疑</option>
                <option value="bad">不可信</option>
                <option value="no_data">无网格</option>
                <option value="no_prod">无生产测量</option>
              </select>
            </label>
            <label class="field">判定
              <select v-model="store.filter.decision" class="select" @change="store.setFilter({})">
                <option value="all">全部</option>
                <option value="pending">未判</option>
                <option value="pass">合格</option>
                <option value="fail">不合格</option>
                <option value="flag">待复核</option>
                <option value="cycle">半周期</option>
              </select>
            </label>
            <label class="field">排序
              <div class="sort-row">
                <select v-model="store.filter.sort" class="select" @change="store.setFilter({})">
                  <option value="station">台站</option>
                  <option value="event">事件</option>
                  <option value="grade">评级</option>
                  <option value="snr">SNR</option>
                  <option value="phi">φ</option>
                  <option value="dt">δt</option>
                  <option value="decision">判定</option>
                </select>
                <button class="btn sm icon" :title="store.filter.ascending ? '升序（点一下改降序）' : '降序（点一下改升序）'"
                        @click="store.setFilter({ ascending: !store.filter.ascending })">
                  {{ store.filter.ascending ? '↑' : '↓' }}
                </button>
              </div>
            </label>
          </div>
          <div class="pos-line">
            <span>第 <b>{{ pos }}</b> / {{ store.total }} 条</span>
            <span class="spacer"></span>
            <span v-if="store.total > store.rows.length" class="dim">
              已加载 {{ store.rows.length }}
            </span>
          </div>
          <label class="check"><input type="checkbox" v-model="store.filter.hideNograde"
                 @change="store.setFilter({})" /> 隐藏无评级记录</label>
          <label class="check"><input type="checkbox" v-model="store.filter.hideSnr2"
                 @change="store.setFilter({ hideSnr2: store.filter.hideSnr2 })" /> 隐藏 SNR&lt;2</label>
          <label class="check"><input type="checkbox" v-model="store.filter.dedupe"
                 @change="store.setFilter({ dedupe: store.filter.dedupe })" /> 按事件去重（real &gt; nlloc &gt; velest）</label>
        </div>
        <div class="rec-list" ref="listEl" role="listbox" aria-label="记录列表">
          <div v-for="r in store.rows" :key="r.id" class="rec" :class="{ on: r.id === store.currentId }"
               role="option" tabindex="0" :aria-selected="r.id === store.currentId"
               :data-rid="r.id"
               @click="store.select(r.id)"
               @keydown.enter.prevent="store.select(r.id)"
               @keydown.space.prevent.stop="store.select(r.id)">
            <div class="bar" :class="r.decision"></div>
            <div style="min-width:0">
              <div class="l1">
                <span class="mono">{{ r.station }}</span>
                <span class="grade" :class="r.grade">{{ r.grade || '–' }}</span>
                <span class="dim" style="font-size:11px">{{ r.period }}</span>
                <span v-if="healthOf(r)" class="hl" :class="healthOf(r)!.level"
                      :title="healthTip(r)">{{ healthOf(r)!.level_label || healthOf(r)!.level }}</span>
              </div>
              <div class="l2">{{ shortEvent(r.event) }}</div>
            </div>
            <div class="vals">
              <div v-if="r.phi != null">{{ r.phi.toFixed(1) }}°</div>
              <div v-if="r.dt != null">{{ (r.dt * 1000).toFixed(0) }} ms</div>
              <div v-if="r.phi == null" class="dim" style="font-size:10px">无评级</div>
            </div>
          </div>
          <div v-if="store.rows.length && store.rows.length < store.total" class="more-row">
            <button class="btn sm" :disabled="store.loadingMore" @click="store.loadMore()">
              {{ store.loadingMore ? '加载中…' : `加载更多（还有 ${store.total - store.rows.length} 条）` }}
            </button>
          </div>
          <div v-if="!store.rows.length" class="empty" style="padding:40px 10px;height:auto">
            <div>没有记录</div>
            <div class="dim" style="font-size:11px">检查筛选条件，或点右上「扫描」</div>
          </div>
        </div>
      </aside>

      <!-- ------------------------------------------------------- 中区 -->
      <section class="center">
        <div v-if="store.mode === 'map'" style="height:100%">
          <MapView :data="mapData" :current-id="store.currentId"
                   @pick="(id) => { store.setMode('review'); store.select(id) }" />
        </div>
        <template v-else-if="store.current">
          <div class="wave-wrap">
            <div class="wave-tools">
              <button class="btn sm ghost" @click="store.prevRecord()">←</button>
              <button class="btn sm ghost" @click="store.nextRecord()">→</button>
            </div>
            <div v-if="winOutside" class="wave-hint">
              测量窗 {{ store.window[0].toFixed(1) }}–{{ store.window[1].toFixed(1) }} s 不在当前显示范围
              （S 附近 {{ store.viewSpan }} s）—— 测量仍按这个窗算，只是图上看不到
            </div>
            <WaveformPlot :waveform="store.waveform" :window="store.window"
                          :s-pick="sPick" :mfast-win="mfastWin"
                          @windowChange="(w) => (store.window = w)"
                          @windowFinished="onWindowFinished"
                          @seek="(t) => (store.window = [t, t + 1.4])" />
            <div class="row measure-bar">
              <span class="field">
                <span class="dim nowrap" style="font-size:11px">测量窗</span>
                <input class="input mono" style="width:66px" type="number" step="0.01"
                       :value="store.window[0].toFixed(2)"
                       @change="setWin(0, $event)" @keyup.enter="blurTarget" />
                <span class="dim">–</span>
                <input class="input mono" style="width:66px" type="number" step="0.01"
                       :value="store.window[1].toFixed(2)"
                       @change="setWin(1, $event)" @keyup.enter="blurTarget" />
              </span>
              <span class="field">
                <span class="dim nowrap" style="font-size:11px">频带</span>
                <input class="input mono" style="width:52px" type="number" step="0.5"
                       :value="store.band[0]" @change="setBand(0, $event)" @keyup.enter="blurTarget" />
                <span class="dim">–</span>
                <input class="input mono" style="width:52px" type="number" step="0.5"
                       :value="store.band[1]" @change="setBand(1, $event)" @keyup.enter="blurTarget" />
                <span class="dim nowrap">Hz</span>
              </span>
              <span class="field">
              <span class="dim nowrap" style="font-size:11px">跨度</span>
              <select class="select" style="width:auto" :value="store.viewSpan"
                      title="波形只画 S 拾取附近这么多秒（不改测量窗）"
                      @change="store.setViewSpan(Number(($event.target as HTMLSelectElement).value))">
                <option :value="6">S±3s</option>
                <option :value="10">S±5s</option>
                <option :value="20">S±10s</option>
                <option :value="30">S±15s</option>
                <option :value="60">S±30s</option>
              </select>
              </span>
              <span class="field">
              <span class="dim nowrap" style="font-size:11px">滤波</span>
              <select class="select" style="width:auto" :value="store.viewPre"
                      :title="store.viewPreModes.find(m => m.id === store.viewPre)?.hint || '波形预处理（只影响画图，不参与测量）'"
                      @change="store.setViewPre(($event.target as HTMLSelectElement).value)">
                <option v-for="m in store.viewPreModes" :key="m.id" :value="m.id"
                        :title="m.hint">{{ m.label }}</option>
              </select>
              </span>
              <button class="btn sm" title="把窗对到 MFAST 生产窗" @click="store.useMfastWindow()">MFAST 窗</button>
              <button class="btn sm" title="回到默认 S 窗" @click="store.useSWindow()">S 窗</button>
              <select class="select" style="width:auto" v-model="store.engine">
                <option v-for="e in store.engines" :key="e.id" :value="e.id"
                        :disabled="e.available === false">{{ e.label || e.id }}</option>
              </select>
              <button class="btn sm primary" :disabled="store.measuring"
                      title="Space —— 用当前窗测量并保存（拖窗/改数字框只预览，不写库）"
                      @click="store.runMeasure()">{{ store.measuring ? '测量中…' : '测量' }}</button>
              <select v-if="store.measurements.length" class="select" style="width:auto; max-width:190px"
                      :value="store.activeVariant"
                      @change="store.setActiveVariant(($event.target as HTMLSelectElement).value)">
                <option v-for="m in store.measurements" :key="m.engine + '/' + m.variant"
                        :value="m.variant">{{ m.engine }}/{{ m.variant }} {{ m.isProduction ? '★' : '' }}</option>
              </select>
            </div>
          </div>
          <div class="tabs">
            <button :class="{ on: store.tab === 'fs' }" @click="store.setTab('fs')">快慢波 <span class="kbd">1</span></button>
            <button :class="{ on: store.tab === 'motion' }" @click="store.setTab('motion')">质点运动 <span class="kbd">2</span></button>
            <button :class="{ on: store.tab === 'surface' }" @click="store.setTab('surface')">目标函数 <span class="kbd">3</span></button>
            <button :class="{ on: store.tab === 'stability' }" @click="store.setTab('stability')">稳定性 <span class="kbd">4</span></button>
            <button :class="{ on: store.tab === 'panels' }" @click="store.setTab('panels')">MFAST 六联 <span class="kbd">5</span></button>
            <div class="spacer"></div>
            <a v-if="store.currentId" class="btn sm ghost" target="_blank"
               :href="figUrl('fs')">导出 SVG</a>
          </div>
          <div class="plot-area">
            <FsPlot v-if="store.tab === 'fs'" :data="store.plotFs?.data" :s-pick="sPick"
                    :window="store.window" />
            <MotionPlot v-else-if="store.tab === 'motion'" :data="store.plotMotion?.data" />
            <SurfaceView v-else-if="store.tab === 'surface'" :data="surfaceData" />
            <StabilityPlot v-else-if="store.tab === 'stability'" :data="store.check?.stability"
                           v-show="store.check?.state === 'ok'" />
            <div v-if="store.tab === 'stability' && store.check && store.check.state !== 'ok'"
                 class="empty">
              <div>{{ store.check.source }}</div>
              <div class="dim">{{ store.check.note }}</div>
            </div>
            <MfastPanels v-else-if="store.tab === 'panels'" :data="panelData" />
          </div>
        </template>
        <div v-else class="empty">
          <div style="font-size:15px">选择左侧一条记录开始</div>
          <div class="dim">← / → 切换记录 · 空格 测量 · 1–4 判定</div>
        </div>
      </section>

      <!-- ------------------------------------------------------- 右栏 -->
      <aside class="right" v-if="store.mode !== 'map'">
        <button class="btn sm ghost drawer-close" title="收起详情面板（Esc）"
                @click="store.closeRight()">×</button>
        <div class="sect">
          <h4>记录</h4>
          <dl class="kv" v-if="cur?.record">
            <dt>台站</dt><dd>{{ cur!.record.station }} · {{ cur!.record.period }}</dd>
            <dt>事件</dt><dd>{{ cur!.record.event }}</dd>
            <dt>血缘</dt><dd>{{ cur!.record.lineage }}</dd>
            <dt>S 拾取</dt><dd>{{ sPick != null ? sPick.toFixed(2) + ' s' : '无' }}</dd>
            <dt>震中距</dt><dd>{{ cur!.record.dist != null ? cur.record.dist.toFixed(1) + ' km' : '—' }}</dd>
            <dt>方位角</dt><dd>{{ cur!.record.baz != null ? cur.record.baz.toFixed(0) + '°' : '—' }}</dd>
            <template v-if="cur!.record.maxSnr != null">
              <dt>最大 SNR</dt><dd>{{ cur!.record.maxSnr.toFixed(1) }}</dd>
            </template>
          </dl>
          <div v-if="cur?.record?.nogradeReason" class="chip warn" style="margin-top:8px">
            无评级：{{ cur!.record.nogradeCode }}
          </div>
        </div>

        <div class="sect">
          <h4>历史 MFAST <span class="dim">({{ cur?.mfastRows?.length || 0 }})</span></h4>
          <table class="mtable" v-if="cur?.mfastRows?.length">
            <thead><tr><th>评级</th><th>φ</th><th>δt</th><th>窗</th><th>频带</th></tr></thead>
            <tbody>
              <tr v-for="(m, i) in cur.mfastRows.slice(0, 8)" :key="i"
                  :class="{ prod: m.isProduction }">
                <td><span class="grade" :class="m.grade">{{ m.grade }}</span></td>
                <td>{{ m.phi != null ? m.phi.toFixed(1) : '—' }}</td>
                <td>{{ m.dt != null ? (m.dt * 1000).toFixed(0) : '—' }}</td>
                <td v-if="m.wbeg != null">{{ m.wbeg.toFixed(1) }}–{{ m.wend?.toFixed(1) }}</td>
                <td v-else>—</td>
                <td>{{ m.bandLo }}–{{ m.bandHi }}</td>
              </tr>
            </tbody>
          </table>
          <div v-else class="dim" style="font-size:12px">无历史 MFAST 结果</div>
        </div>

        <div class="sect">
          <h4>本次测量</h4>
          <div v-if="latest" class="tagline">
            <span class="chip accent">{{ latest.engine }}/{{ latest.variant }}</span>
            <span v-if="!store.lastMeasureSaved" class="chip warn"
                  title="拖窗/改数字框只预览，按空格或点「测量」才写进判定库">预览 · 未存</span>
            <span class="tag" v-if="latest.phi != null">φ {{ latest.phi.toFixed(1) }}°</span>
            <span class="tag" v-if="latest.dtMs != null">δt {{ latest.dtMs.toFixed(0) }} ms</span>
            <span class="tag" v-if="latest.quality?.sigma_phi_deg != null">
              σφ {{ Number(latest.quality.sigma_phi_deg).toFixed(1) }}°</span>
            <span class="tag" v-if="latest.runtime != null">{{ latest.runtime.toFixed(2) }} s</span>
          </div>
          <div v-else class="dim" style="font-size:12px">
            还没测（拖窗松手 = 预览；空格 = 测量并保存）
          </div>
        </div>

        <div class="sect" v-if="store.mode === 'annotate'">
          <h4>人眼标注 <span class="dim" v-if="store.annotation">
            {{ store.annotation.updatedAt?.slice(0, 16).replace('T', ' ') }}</span></h4>
          <div class="field-row">
            <span class="dim">分裂质量</span>
            <div class="qgrid">
              <button v-for="q in annoQualities" :key="q.v" class="btn sm"
                      :class="{ primary: store.annoQuality === q.v }"
                      :title="q.tip" @click="store.setAnnoQuality(q.v)">{{ q.label }}</button>
            </div>
          </div>
          <div class="field-row">
            <span class="dim">置信度</span>
            <div class="qgrid">
              <button v-for="n in 5" :key="n" class="btn sm"
                      :class="{ primary: store.annoConfidence === n }"
                      @click="store.setAnnoConfidence(n)">{{ n }}</button>
            </div>
          </div>
          <textarea class="comment" v-model="store.annoNote"
                    placeholder="标注备注（例如：快慢轴可能选反 / S 窗偏早）"
                    style="margin-top:6px"></textarea>
          <div class="verdict-row">
            <button class="btn sm primary" @click="store.saveAnnotation()">保存标注</button>
            <span class="dim" style="font-size:11px; align-self:center">
              追加式保存，不覆盖历史</span>
          </div>
        </div>

        <div class="sect" v-if="store.mode === 'check'">
          <h4>检查 MFAST</h4>
          <div class="tagline" v-if="store.check?.state === 'ok'">
            <span class="chip" :class="checkClass">{{ store.check.summary?.qc_label }}</span>
            <span class="tag">窗 {{ store.check.summary?.n }}</span>
            <span class="tag" v-if="store.check.summary?.prod_phi_dev != null">
              偏离 {{ Number(store.check.summary.prod_phi_dev).toFixed(1) }}°</span>
          </div>
          <!-- 判据明细：只显示"看一眼就能决定要不要留"的几项 -->
          <table class="mtable checks" v-if="store.check?.state === 'ok' && store.check.summary as any">
            <tbody>
              <tr>
                <th>窗间 φ 离散</th>
                <td :class="cls(spreadPhi, 15)">{{ fmt(spreadPhi, '°', 1) }}
                  <span class="dim">（&gt;15° 占 {{ pct(store.check!.summary.frac_phi_off15) }}）</span></td>
              </tr>
              <tr>
                <th>φ 最大成对差</th>
                <td :class="cls(store.check!.summary.phi_max_pair, 90)">{{ fmt(store.check!.summary.phi_max_pair, '°', 0) }}</td>
              </tr>
              <tr>
                <th>δt 偏离生产</th>
                <td :class="cls(store.check!.summary.prod_dt_dev, 0.1)">{{ fmt(store.check!.summary.prod_dt_dev, ' s', 3) }}</td>
              </tr>
              <tr>
                <th>δt 窗间离散</th>
                <td>{{ fmt(store.check!.summary.dt_spread, ' s', 3) }}</td>
              </tr>
              <tr>
                <th>正交窗占比</th>
                <td :class="cls(store.check!.summary.frac_phi_ortho, 0.2)">{{ pct(store.check!.summary.frac_phi_ortho) }}</td>
              </tr>
              <tr>
                <th>生产解在网格内</th>
                <td :class="store.check!.summary.grid_has_prod ? 'okc' : 'badc'">
                  {{ store.check!.summary.grid_has_prod ? '是' : '否（可能在网格外/半周期）' }}</td>
              </tr>
              <tr>
                <th>窗口 / 频带正常</th>
                <td :class="(store.check!.summary.window_ok && store.check!.summary.band_ok) ? 'okc' : 'warnc'">
                  {{ store.check!.summary.window_ok ? '窗 OK' : '窗异常' }} ·
                  {{ store.check!.summary.band_ok === null ? '频带未判' : store.check!.summary.band_ok ? '频带 OK' : '频带异常' }}
                </td>
              </tr>
              <tr>
                <th>体检评分</th>
                <td>{{ fmt(store.check!.summary.qc_score, '', 2) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="dim" v-if="checkHint" style="font-size:11px; margin-top:4px">{{ checkHint }}</div>
          <div class="verdict-row">
            <button class="btn sm" @click="store.runCheck(false)">重查</button>
            <button class="btn sm" @click="store.runCheck(true)">含目标函数面</button>
          </div>
        </div>

        <div class="sect">
          <h4>判定</h4>
          <div class="verdict-grid">
            <button class="btn ok" :class="{ primary: cur?.review?.decision === 'pass' }"
                    @click="store.decide('pass')">合格 <span class="kbd">1</span></button>
            <button class="btn bad" :class="{ primary: cur?.review?.decision === 'fail' }"
                    @click="store.decide('fail')">不合格 <span class="kbd">2</span></button>
            <button class="btn warn" :class="{ primary: cur?.review?.decision === 'flag' }"
                    @click="store.decide('flag')">待复核 <span class="kbd">3</span></button>
            <button class="btn cycle" :class="{ primary: cur?.review?.decision === 'cycle' }"
                    @click="store.decide('cycle')">半周期 <span class="kbd">4</span></button>
          </div>
          <textarea class="comment" v-model="store.commentDraft" placeholder="备注（随判定一起保存）"
                    style="margin-top:8px"></textarea>
          <div class="verdict-row">
            <button class="btn sm" @click="store.undo()">撤销上一条</button>
            <button class="btn sm" @click="store.decide('pending')">清除判定</button>
          </div>
        </div>
      </aside>
    </main>

    <div class="statusbar">
      <span>{{ store.toast || store.busy || '就绪' }}</span>
      <span class="spacer"></span>
      <span v-if="store.workspace">{{ store.workspace.dataset }} · {{ store.workspace.roots?.join(', ') }}</span>
      <span class="kbd">? 帮助</span>
    </div>
    <div class="toast" v-if="store.toast">{{ store.toast }}</div>
    <div class="err" v-if="store.error" @click="store.error = ''">
      {{ store.error }}<span class="dim" style="margin-left:8px">（点击关闭）</span>
    </div>

    <ImportDialog />

    <div v-if="help" class="help-mask" @click.self="help = false">
      <div class="help card">
        <div class="card-h">快捷键 <span class="spacer"></span>
          <button class="btn sm ghost" @click="help = false">×</button></div>
        <div class="help-body">
          <div><span class="kbd">1</span> 合格</div>
          <div><span class="kbd">2</span> 不合格</div>
          <div><span class="kbd">3</span> 待复核</div>
          <div><span class="kbd">4</span> 半周期</div>
          <div><span class="kbd">←</span> / <span class="kbd">→</span> 上/下一条</div>
          <div><span class="kbd">N</span> 下一条未判</div>
          <div><span class="kbd">空格</span> 测量当前窗</div>
          <div><span class="kbd">Ctrl+1..5</span> 切换图页</div>
          <div><span class="kbd">G</span> 事件图</div>
          <div><span class="kbd">M</span> 检查 MFAST 模式</div>
          <div><span class="kbd">R</span> 重查</div>
          <div><span class="kbd">T</span> 主题（跟随主机 / 浅 / 深）</div>
          <div><span class="kbd">?</span> 本帮助</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../lib/api'
import type { RecordRow } from '../lib/api'
import { useStore } from '../lib/store'
import WaveformPlot from '../components/WaveformPlot.vue'
import FsPlot from '../components/FsPlot.vue'
import MotionPlot from '../components/MotionPlot.vue'
import StabilityPlot from '../components/StabilityPlot.vue'
import MfastPanels from '../components/MfastPanels.vue'
import MapView from '../components/MapView.vue'
import ImportDialog from '../components/ImportDialog.vue'
import SurfaceView from './SurfaceView.vue'

const store = useStore()
const help = ref(false)
/** 有记录但没配 MFAST ⇒ 顶栏给一个「自动测量」入口 */
const noMfast = computed(() =>
  !!store.workspace && !store.workspace.mfastRoot && Number(store.workspace.records || 0) > 0)
const textQ = ref(store.filter.text)
const listEl = ref<HTMLElement | null>(null)
const mapData = ref<any>(null)
const panelData = ref<any>(null)

const cur = computed(() => store.current)
const latest = computed(() =>
  store.lastMeasure ?? store.measurements.find(m => m.mode !== 'history') ?? null)
const sPick = computed(() => store.current?.record?.sPick ?? store.waveform?.sPick ?? null)
const mfastWin = computed(() => {
  const b = store.current?.bestRow
  return b && b.wbeg != null && b.wend != null ? [b.wbeg, b.wend] as [number, number] : null
})
const checkClass = computed(() => {
  const lv = store.check?.summary?.qc_level
  return lv === 'ok' ? 'ok' : lv === 'bad' ? 'bad' : 'warn'
})
const surfaceData = computed(() => {
  const c = store.check
  if (c?.state === 'ok' && c.surface) return { available: true, data: c.surface }
  return store.plotSurface
})
/** 窗间 φ 离散 = 各窗 φ 到**圆中位的残差中位**（stability.circ_spread_deg 口径，
 *  不是两两最大差 —— 后者是 phi_max_pair）。>15° 说明窗之间不一致。 */
const annoQualities = [
  { v: 'good', label: '好', tip: '快慢波分离清晰，可放心使用' },
  { v: 'weak', label: '弱', tip: '有分裂但拟合不稳' },
  { v: 'null', label: '无分裂', tip: '看不到明显分裂（null）' },
  { v: 'unusable', label: '不可用', tip: '数据质量问题，不能用于统计' },
]
const spreadPhi = computed(() => {
  const v = store.check?.summary
  if (!v) return null
  return v.phi_spread != null ? Number(v.phi_spread) : null
})
function fmt(v: any, unit = '', digits = 1) {
  return v == null || v === '' ? '—' : Number(v).toFixed(digits) + unit
}
function pct(v: any) {
  return v == null ? '—' : (Number(v) * 100).toFixed(0) + '%'
}
/** 越界就给警示色（好/坏/警三档） */
function cls(v: any, limit: number) {
  if (v == null) return ''
  return Number(v) > limit ? 'badc' : 'okc'
}
/** 一句话提示：告诉用户这条为什么"可疑"或"不可信" */
const checkHint = computed(() => {
  const s = store.check?.summary
  if (!s) return ''
  const rs: string[] = (s.qc_reasons || []).slice(0, 3)
  if (rs.length) return '体检提示：' + rs.join('；')
  if (s.frac_phi_off15 != null && Number(s.frac_phi_off15) > 0.5) {
    return '过半窗口的 φ 偏离生产解 >15°，建议看稳定性图确认是否半周期'
  }
  if (s.frac_phi_ortho != null && Number(s.frac_phi_ortho) > 0.3) {
    return '正交窗偏多（可能快慢轴选反），建议逐窗核对'
  }
  return ''
})
const healthPct = computed(() => {
  const j = store.jobs[store.healthJob]
  return j && j.state === 'running' ? j.progress : 0
})
const progress = computed(() => {
  const js = Object.values(store.jobs)
  const running = js.find(j => j.state === 'running' || j.state === 'queued')
  return running ? running.progress : 0
})

function shortEvent(e: string) {
  return (e || '').replace(/^20(\d\d)\./, '$1:')
}
function figUrl(which: string) {
  return api.figureSvg(store.currentId, which)
}
function applyText() { store.setFilter({ text: textQ.value }) }
let _textTimer = 0
function onTextInput() {
  window.clearTimeout(_textTimer)
  _textTimer = window.setTimeout(applyText, 350)     // 输入即筛（防抖），不必按回车
}

const pos = computed(() => Math.max(0, store.rows.findIndex(r => r.id === store.currentId)) + 1)

/** 测量窗是否落在波形绘制范围之外（是的话提示：波形上看不到你在测哪段）。 */
const winOutside = computed(() => {
  const vt = store.waveform?.viewT
  if (!vt) return false
  const [a, b] = store.window
  return b <= vt[0] || a >= vt[1]
})

/** 该行的体检结果（只有生产测量行才有；没有就返回 null，不显示徽标）。 */
function healthOf(r: RecordRow) {
  const h = store.health[r.id]
  return h && h.level ? h : null
}
function healthTip(r: RecordRow) {
  const h = healthOf(r)
  if (!h) return ''
  const parts = [`体检：${h.level_label || h.level}`]
  if (h.n_win != null) parts.push(`窗 ${h.n_win}`)
  if (h.prod_phi_dev != null) parts.push(`φ 偏离 ${Number(h.prod_phi_dev).toFixed(1)}°`)
  if (h.reasons?.length) parts.push(h.reasons.join('；'))
  return parts.join(' · ')
}
let _remeasureTimer = 0
function scheduleRemeasure() {
  window.clearTimeout(_remeasureTimer)
  // 改数字框 = 调参 ⇒ 只预览（不落库）；要保存按空格 / 点「测量」
  _remeasureTimer = window.setTimeout(() => {
    if (!store.measuring) store.runMeasure(undefined, { save: false })
  }, 600)
}
/** 数字框回车后失焦：焦点留在 INPUT 里时全局快捷键（空格测量、1–4 判定）会被吃掉。 */
function blurTarget(ev: KeyboardEvent) {
  const el = ev.target as HTMLElement | null
  el?.blur()
  ev.preventDefault()
}
function setWin(i: number, ev: Event) {
  const el = ev.target as HTMLInputElement
  const v = parseFloat(el.value)
  if (!isFinite(v)) { el.value = store.window[i].toFixed(2); return }   // 非法输入回填
  const w: [number, number] = [...store.window] as any
  w[i] = v
  if (w[1] - w[0] < 0.05) w[1] = w[0] + 0.05
  store.window = w
  el.value = w[i].toFixed(2)
  scheduleRemeasure()
}
function setBand(i: number, ev: Event) {
  const el = ev.target as HTMLInputElement
  const v = parseFloat(el.value)
  if (!isFinite(v)) return
  const b: [number, number] = [...store.band] as any
  b[i] = v
  if (b[1] <= b[0]) b[1] = b[0] + 0.5
  store.band = b
  el.value = String(b[i])
  scheduleRemeasure()
}
function onWindowFinished(w: [number, number]) {
  // 松手就测，但**只预览不落库**：拖窗是调参过程，判定库里不该留一串中间窗。
  // 认可这个窗再按空格 / 点「测量」才写库（2026-12-14 用户定）。
  store.window = w
  store.runMeasure(undefined, { save: false })
}
const themeLabel = computed(() => (
  store.theme === 'auto' ? (store.resolvedTheme === 'dark' ? '跟随·深' : '跟随·浅')
    : store.theme === 'dark' ? '深色' : '浅色'
))
const themeTip = computed(() => (
  store.theme === 'auto'
    ? `主题跟随主机（当前 ${store.resolvedTheme === 'dark' ? '深色' : '浅色'}）；点击切到浅色`
    : `主题：${store.theme === 'dark' ? '深色' : '浅色'}；点击${store.theme === 'dark' ? '跟随主机' : '切到深色'}`
))

async function loadMap() {
  try {
    mapData.value = await api.map({
      onlyFiltered: false,
      visibleIds: store.rows.map(r => r.id),
      currentId: store.currentId,
    })
  } catch (e: any) { store.error = e.message }
}
async function loadPanels() {
  const id = store.currentId
  if (!id) return
  try {
    const r = await api.mfastPanels(id)
    if (id !== store.currentId) return        // 期间切走了 ⇒ 丢弃，别把上一条的六联挂到新记录下
    panelData.value = r.available ? r.data : null
  } catch {
    if (id === store.currentId) panelData.value = null
  }
}
// 切到快慢波/质点运动时才去取那张图（不再每条记录都预取两张）
watch(() => store.tab, (t) => { store.ensurePlot(t) })
// 当前行滚进视口：键盘 ←/→ 切记录、以及排序/筛选后列表重排，都要跟一次
// （否则改完排序，当前行可能停在视口外 —— v1.2 截图里出现过）
function scrollCurrentIntoView() {
  const id = store.currentId
  if (!id) return
  nextTick(() => requestAnimationFrame(() => {
    const el = listEl.value?.querySelector<HTMLElement>(`[data-rid="${CSS.escape(id)}"]`)
    el?.scrollIntoView({ block: 'nearest' })
  }))
}
watch(() => store.currentId, scrollCurrentIntoView)
watch(() => store.rows, scrollCurrentIntoView)
watch(() => [store.currentId, store.tab] as const, () => {
  if (store.tab === 'panels') { panelData.value = null; loadPanels() }
  else panelData.value = null
})
watch(() => store.mode, (m) => { if (m === 'map') loadMap() })
watch(() => store.currentId, (id) => { if (store.mode === 'map') loadMap() })

function onKey(ev: KeyboardEvent) {
  const tgt = ev.target as HTMLElement | null
  if (!tgt) return
  const tag = (tgt.tagName || '').toUpperCase()
  if (tgt.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT', 'OPTION'].includes(tag)) return
  if (ev.ctrlKey || ev.metaKey) {
    const map: Record<string, any> = { '1': 'fs', '2': 'motion', '3': 'surface', '4': 'stability', '5': 'panels' }
    if (map[ev.key]) { ev.preventDefault(); store.setTab(map[ev.key]) }
    return
  }
  switch (ev.key) {
    case '1': store.decide('pass'); break
    case '2': store.decide('fail'); break
    case '3': store.decide('flag'); break
    case '4': store.decide('cycle'); break
    case 'ArrowLeft': store.prevRecord(); break
    case 'ArrowRight': store.nextRecord(); break
    case 'n': case 'N': store.nextRecord(true); break
    case ' ': ev.preventDefault(); store.runMeasure(); break
    case 't':
      store.cycleTheme()
      break
    case 'g': case 'G': store.setMode('map'); loadMap(); break
    case 'm': case 'M': store.setMode('check'); break
    case 'r': case 'R': store.runCheck(false); break
    case '?': help.value = !help.value; break
    case 'Escape':
      help.value = false
      if (store.importOpen) store.closeImport()
      break
  }
}

onMounted(() => {
  store.boot()
  window.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<style scoped>
.help-mask { position: fixed; inset: 0; background: rgba(8, 14, 22, .45); z-index: 40;
  display: flex; align-items: center; justify-content: center; }
.help { width: 360px; }
.help-body { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 14px; padding: 14px 16px;
  font-size: 12.5px; color: var(--ink-2); }
</style>
