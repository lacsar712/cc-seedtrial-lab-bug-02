export const overviewView = `
<section class="view" v-if="tab===0">
  <header class="view-head"><h2>审定总览</h2><p class="muted">试验季 · 小区 · DUS · 证书同源计数 · 重复推进灯由落库重复组数实时驱动</p></header>
  <div class="cards">
    <div class="card"><div class="k">试验季</div><div class="v">{{ overview.seasons }}</div></div>
    <div class="card"><div class="k">小区</div><div class="v">{{ overview.plots }}</div></div>
    <div class="card"><div class="k">性状行</div><div class="v">{{ overview.phenotype_rows }}</div></div>
    <div class="card"><div class="k">DUS已封</div><div class="v">{{ overview.dus_sealed }}</div></div>
    <div class="card"><div class="k">正式证</div><div class="v">{{ overview.certs_formal }}</div></div>
    <div class="card"><div class="k">草案证</div><div class="v">{{ overview.certs_draft }}</div></div>
    <div class="card rep-lamp-card" :class="overview.rep_lamp && overview.rep_lamp.lamp==='green' ? 'lamp-green' : 'lamp-red'">
      <div class="k">重复推进灯（全局）</div>
      <div class="v">{{ overview.rep_lamp ? (overview.rep_lamp.lamp==='green' ? '绿灯 · 可推进' : '红灯 · 推进阻塞') : '—' }}</div>
      <div class="rep-lamp-sub" v-if="overview.rep_lamp">
        齐套候选 {{ overview.rep_lamp.ready_candidates }}/{{ overview.rep_lamp.candidate_total }}（下限 {{ overview.rep_lamp.min_replicates }} 组）
        <span v-if="overview.rep_lamp.advance_blocked"> · 阻塞：{{ overview.rep_lamp.blocked_codes.join('、') }}</span>
        <span v-else> · 无阻塞品种</span>
      </div>
    </div>
  </div>
  <div class="panel">
    <h3>当前试验季看板</h3>
    <div class="toolbar">
      <select v-model.number="selectedSeason"><option v-for="s in seasons" :key="s.id" :value="s.id">{{ s.code }} · {{ s.crop }}</option></select>
      <button class="btn" @click="loadSeasonBoard">刷新</button>
      <button class="btn accent" @click="tab=2">去小区布设推进</button>
    </div>
    <p class="muted" v-if="seasonBoard">入试 {{ seasonBoard.entries }} · 小区 {{ seasonBoard.plots }} · DUS {{ formatMap(seasonBoard.dus_by_status) }} · 证书 {{ formatMap(seasonBoard.certs_by_kind) }}</p>
    <div class="rep-lamp-line" v-if="seasonBoard && seasonBoard.rep_lamp">
      <span class="rep-lamp-title">重复推进灯</span>
      <span class="pill" :class="seasonBoard.rep_lamp.lamp==='green' ? 'ok' : 'bad'">
        {{ seasonBoard.rep_lamp.lamp==='green' ? '绿灯' : '红灯' }} · {{ seasonBoard.rep_lamp.label }}
      </span>
      <span class="muted">下限 {{ seasonBoard.rep_lamp.min_replicates }} 组重复；阻塞品种：{{ seasonBoard.rep_lamp.blocked_codes.length ? seasonBoard.rep_lamp.blocked_codes.join('、') : '无' }}</span>
    </div>
    <table class="data-table stripe" v-if="seasonBoard && seasonBoard.rep_lamp">
      <thead><tr><th>品种</th><th>重复组数</th><th>小区数</th><th>齐套</th></tr></thead>
      <tbody>
        <tr v-for="it in seasonBoard.rep_lamp.items" :key="it.entry_id" :class="{ 'rep-blocked-row': !it.replicate_ok }">
          <td>{{ it.variety_name }} <span class="muted">{{ it.variety_code }}</span></td>
          <td class="num">{{ it.replicate_groups }} / {{ it.min_replicates }}</td>
          <td class="num">{{ it.plot_count }}</td>
          <td><span class="pill" :class="it.replicate_ok ? 'ok' : 'bad'">{{ it.replicate_ok ? '齐套可推进' : '缺重复禁推进' }}</span></td>
        </tr>
      </tbody>
    </table>
    <p class="hint">总览灯与小区布设页「重复推进灯」、报表 <code>/api/reports/season/{id}/rep_readiness</code> 共用同一重复计数口径；齐套映绿、缺重复映红，不做任何颜色涂装覆盖。</p>
  </div>
</section>`;
