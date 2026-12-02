export const plotView = `
<section class="view" v-if="tab===2">
  <header class="view-head">
    <h2>小区布设</h2>
    <p class="muted">重复区与候选/对照角色 · 重复齐套口径与报表、审定总览同源（seedtrial-bugfix-02）</p>
  </header>
  <div class="toolbar">
    <select v-model.number="selectedSeason"><option v-for="s in seasons" :key="s.id" :value="s.id">{{ s.code }} · {{ s.crop }}</option></select>
    <button class="btn" @click="loadPlots">刷新小区</button>
    <button class="btn" @click="loadPlotReadiness">刷新齐套灯</button>
  </div>

  <div class="panel rep-lamp-panel" v-if="plotReadiness">
    <div class="rep-lamp-head">
      <h3>重复推进灯</h3>
      <span class="pill" :class="plotReadiness.lamp==='green' ? 'ok' : 'bad'">
        {{ plotReadiness.lamp==='green' ? '绿灯 · ' : '红灯 · ' }}{{ plotReadiness.label }}（下限 {{ plotReadiness.min_replicates }} 组）
      </span>
      <span class="muted" v-if="plotReadiness.advance_blocked">阻塞品种：{{ plotReadiness.blocked_codes.join('、') }}</span>
      <span class="muted" v-else>本季候选品种重复全部齐套，可走小区推进</span>
    </div>
    <table class="data-table stripe">
      <thead><tr><th>品种</th><th>入试行</th><th>小区数</th><th>重复组数</th><th>齐套判定</th><th>推进口</th></tr></thead>
      <tbody>
        <tr v-for="it in plotReadiness.items" :key="it.entry_id" :class="{ 'rep-blocked-row': !it.replicate_ok }">
          <td>{{ it.variety_name }} <span class="muted">{{ it.variety_code }}</span></td>
          <td class="num">#{{ it.entry_id }}</td>
          <td class="num">{{ it.plot_count }}</td>
          <td class="num">{{ it.replicate_groups }} / {{ it.min_replicates }}</td>
          <td><span class="pill" :class="it.replicate_ok ? 'ok' : 'bad'">{{ it.replicate_ok ? '重复齐套' : '重复未齐' }}</span></td>
          <td>
            <button class="btn sm accent" :disabled="!canDispatch || !it.replicate_ok"
                    :title="!canDispatch ? '仅审定调度员可推进（鉴权落点维持现网）' : (!it.replicate_ok ? '重复组数不足，缺重复禁推进' : '齐套：落独立影子推进草案（乙路径）')"
                    @click="advancePlot(it.variety_id)">小区推进</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p class="hint">
      「小区推进」是本链路唯一 canonical 推进口（并发占位键：小区推进互斥；落败会话仅留争用痕）。
      齐套后只写独立影子草案，正式证栏保持静默；请前往「证书」页对影子草案执行「升正草案」，由服务端在同一事务复核重复齐套后原子迁入正式区。
      重复不足的品种由同一口径直接拒绝（缺重复禁推进链路保持有效）。
    </p>
  </div>
  <div class="panel" v-else>
    <p class="muted">重复推进灯加载中…（切换试验季或登录后自动刷新）</p>
  </div>

  <h3 class="sub-head">小区明细</h3>
  <table class="data-table stripe">
    <thead><tr><th>小区</th><th>品种</th><th>重复</th><th>角色</th><th>面积㎡</th></tr></thead>
    <tbody>
      <tr v-for="p in plots" :key="p.id">
        <td>{{ p.plot_code }}</td><td>{{ p.variety_name }} <span class="muted">{{ p.variety_code }}</span></td>
        <td class="num">{{ p.replicate_no }}</td><td><span class="pill">{{ p.plot_role }}</span></td>
        <td class="num">{{ p.area_m2 }}</td>
      </tr>
    </tbody>
  </table>
</section>`;
