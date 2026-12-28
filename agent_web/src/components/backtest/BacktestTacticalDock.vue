<template>
  <aside class="tactical-dock">
    <!-- 顶栏：CIO 指挥舱身份态（对齐实盘 AgentMonitor） -->
    <div v-if="isPlaybookEngine" class="tactical-cio-bar">
      <div class="tcb-left">
        <span class="tcb-title">CIO 指挥舱</span>
        <span class="version-pill">
          {{ playbookVersion > 0 ? `v${playbookVersion}` : '初始化' }}
        </span>
        <span
          v-if="strategicBias"
          class="bias-pill"
          :class="`is-${strategicBias}`"
        >
          {{ biasLabel(strategicBias) }}
        </span>
        <span v-if="tacticalRegime" class="regime-pill">
          {{ regimeLabel(tacticalRegime) }}
        </span>
      </div>
      <button
        type="button"
        class="warroom-link"
        @click="$emit('open-warroom')"
      >
        完整研判 →
      </button>
    </div>

    <!-- Tab 栏：行动计划 / 决策中心 / 引擎事件 -->
    <div class="rail-tab-bar" role="tablist">
      <button
        v-if="isPlaybookEngine"
        type="button"
        role="tab"
        class="rail-tab-btn"
        :class="{ 'is-active': activeTab === 'plans' }"
        @click="activeTab = 'plans'"
      >
        行动计划
        <span class="rail-tab-count">{{ normalizedPlans.length }}</span>
      </button>
      <button
        type="button"
        role="tab"
        class="rail-tab-btn"
        :class="{ 'is-active': activeTab === 'decisions' || !isPlaybookEngine }"
        @click="activeTab = 'decisions'"
      >
        决策中心
        <span class="rail-tab-count">{{ decisionTotal ?? decisions.length }}</span>
      </button>
      <button
        v-if="isPlaybookEngine"
        type="button"
        role="tab"
        class="rail-tab-btn"
        :class="{ 'is-active': activeTab === 'events' }"
        @click="activeTab = 'events'"
      >
        事件流
        <span class="rail-tab-count">{{ recentEvents.length }}</span>
      </button>
    </div>

    <!-- Tab 1: 行动计划与哨兵（Playbook 首屏核心） -->
    <div v-if="isPlaybookEngine && activeTab === 'plans'" class="rail-scroll-body">
      <div v-if="tacticalSummary" class="tactical-oneliner">
        <span class="to-tag">
          {{ postConfirmOrderStyle === 'maker_pullback' ? 'Maker回抽' : '市价执行' }}
        </span>
        <span class="to-text">{{ tacticalSummary }}</span>
      </div>

      <div v-if="livePlaybook && livePlaybook.barsEvaluated > 0" class="watch-efficiency-strip">
        <span>本地守望 <b class="mono">{{ livePlaybook.barsEvaluated }}</b> 根</span>
        <span>LLM <b class="mono accent">{{ livePlaybook.llmCallsMade }}</b> 次</span>
        <span class="eff-saved mono">省流 {{ livePlaybook.savedRatioPct.toFixed(1) }}%</span>
      </div>

      <div v-if="normalizedPlans.length" class="rail-plans-list">
        <article
          v-for="plan in normalizedPlans"
          :key="plan.plan_id"
          class="plan-card"
          :class="[`is-${plan.status}`, { 'is-active-sym': isSymbolSelected(plan.symbol) }]"
          @click="$emit('focus-symbol', plan.symbol)"
        >
          <div class="plan-card__head">
            <div class="plan-head-left">
              <strong class="plan-sym">{{ plan.symbol }}</strong>
              <span class="dir-tag" :class="plan.direction === 'long' ? 'is-long' : 'is-short'">
                {{ plan.direction === 'long' ? '做多' : '做空' }}
              </span>
              <span v-if="plan.requested_leverage" class="lev-tag mono">
                {{ plan.requested_leverage }}x
              </span>
            </div>
            <div class="plan-head-right">
              <el-tag size="small" :type="planStatusTagType(plan.status)" effect="light">
                {{ planStatusLabel(plan.status) }}
              </el-tag>
            </div>
          </div>

          <div v-if="plan.scenario_name" class="plan-scenario">
            {{ plan.scenario_name }}
          </div>

          <div class="plan-levels mono">
            <div class="pl-cell">
              <span class="pl-label">
                {{
                  plan.status === 'order_resting' && plan.resting_order_price
                    ? 'Maker挂单'
                    : (plan.status === 'in_position' || plan.status === 'tp1_hit') && plan.entry_price
                      ? '持仓均价'
                      : '入场区间'
                }}
              </span>
              <strong class="pl-val">
                <template v-if="plan.status === 'order_resting' && plan.resting_order_price">
                  {{ formatPx(plan.resting_order_price) }}
                </template>
                <template v-else-if="(plan.status === 'in_position' || plan.status === 'tp1_hit') && plan.entry_price">
                  {{ formatPx(plan.entry_price) }}
                </template>
                <template v-else>
                  {{ formatPx(plan.entry_zone_low) }} - {{ formatPx(plan.entry_zone_high) }}
                </template>
              </strong>
            </div>

            <div class="pl-cell">
              <span class="pl-label">
                {{ plan.breakeven_moved ? '保本 SL' : '止损 SL' }}
              </span>
              <strong class="pl-val is-sl">{{ formatPx(plan.stop_loss_price) }}</strong>
            </div>

            <div v-if="plan.tp1_price" class="pl-cell">
              <span class="pl-label">TP1</span>
              <strong class="pl-val is-tp">{{ formatPx(plan.tp1_price) }}</strong>
            </div>

            <div v-if="plan.tp2_price" class="pl-cell">
              <span class="pl-label">TP2</span>
              <strong class="pl-val is-tp">{{ formatPx(plan.tp2_price) }}</strong>
            </div>

            <div v-if="plan.tp3_price" class="pl-cell">
              <span class="pl-label">TP3</span>
              <strong class="pl-val is-tp">{{ formatPx(plan.tp3_price) }}</strong>
            </div>
          </div>

          <div class="plan-badges-row">
            <span v-if="plan.breakeven_moved" class="mini-pill is-green">已移保本</span>
            <span v-if="plan.scale_in_steps_count" class="mini-pill is-blue">
              滚仓 {{ plan.scale_in_count ?? 0 }}/{{ plan.scale_in_steps_count }}
            </span>
            <span v-if="plan.risk_pct_equity" class="mini-pill">
              风险 {{ plan.risk_pct_equity }}%
            </span>
          </div>

          <p v-if="plan.status_reason || plan.thesis" class="plan-note">
            {{ plan.status_reason || plan.thesis }}
          </p>
        </article>
      </div>

      <div v-else class="rail-empty">
        <span class="rail-empty-title">
          {{
            playbookVersion > 0
              ? capitalPosture === 'goal_achieved'
                ? '已达盈利目标 · 守盈空仓冷静期'
                : '当前空仓观望 · 暂无待触发行动计划'
              : '正在等待 CIO 生成首版作战计划表...'
          }}
        </span>
        <span class="rail-empty-sub">
          {{ triggerReason || '引擎推进至触发点或复核周期时将自动更新计划' }}
        </span>
      </div>

      <!-- 唤醒哨兵 -->
      <div v-if="wakeupTriggers.length" class="rail-sentinels-box">
        <div class="rsb-head">
          <span class="rsb-title">唤醒哨兵 ({{ wakeupTriggers.length }})</span>
        </div>
        <div
          v-for="wt in wakeupTriggers"
          :key="wt.trigger_id"
          class="rsb-row"
          :class="{ 'is-clickable': Boolean(wt.symbol) }"
          @click="wt.symbol && $emit('focus-symbol', wt.symbol)"
        >
          <span class="rsb-badge" :class="`is-${wt.status}`">
            {{ wt.status === 'armed' ? '待回抽' : '守望' }}
          </span>
          <span class="rsb-text">
            <strong v-if="wt.symbol">{{ wt.symbol }}</strong>
            {{ wt.label || `${wt.kind} ${formatPx(wt.target_price || wt.break_level)}` }}
          </span>
        </div>
      </div>
    </div>

    <!-- Tab 2: 决策中心（完整保留 DecisionStreamPanel 的筛选、分页与详情弹窗） -->
    <div
      v-else-if="activeTab === 'decisions' || !isPlaybookEngine"
      class="rail-decision-wrap"
    >
      <DecisionStreamPanel
        class="embedded-decision-stream"
        :backtest-id="backtestId"
        :decisions="decisions"
        :total="decisionTotal"
        :page="decisionPage"
        :page-size="decisionPageSize"
        :truncated-hint="truncatedHint"
        :auto-follow="isLivePhase"
        :active-orders="activeOrders"
        @focus-symbol="(sym) => $emit('focus-symbol', sym)"
        @focus-decision="(row) => $emit('focus-decision', row)"
        @page-change="(p) => $emit('decision-page-change', p)"
      />
    </div>

    <!-- Tab 3: CIO 引擎事件与实时平仓复盘 -->
    <div v-else class="rail-scroll-body">
      <div v-if="recentPostMortems.length" class="rail-sub-section">
        <div class="rail-sub-title">已平仓复盘 ({{ recentPostMortems.length }})</div>
        <div
          v-for="pm in recentPostMortems"
          :key="pm.review_id"
          class="pm-mini-card"
        >
          <div class="pm-mini-head">
            <strong :class="pm.realized_pnl >= 0 ? 'text-profit' : 'text-loss'">
              {{ pm.symbol }} {{ pm.side === 'long' ? '多' : '空' }}
              {{ pm.realized_pnl >= 0 ? '+' : '' }}{{ Number(pm.realized_pnl).toFixed(2) }}U
            </strong>
            <span class="mono pm-score">纪律 {{ pm.discipline_score }}/5</span>
          </div>
          <p class="pm-mini-body">{{ pm.summary || pm.improvement_action || '-' }}</p>
        </div>
      </div>

      <div class="rail-sub-section">
        <div class="rail-sub-title">最近 CIO 引擎事件 ({{ recentEvents.length }})</div>
        <div v-if="recentEvents.length" class="event-timeline">
          <div v-for="(ev, idx) in recentEvents" :key="idx" class="ev-card">
            <div class="ev-top">
              <span class="ev-badge">{{ formatEventType(String(ev.type || '')) }}</span>
              <span class="ev-time mono">{{ formatShortTime(String(ev.timestamp || '')) }}</span>
            </div>
            <p class="ev-desc">
              {{ String(ev.reason || ev.symbol || ev.plan_id || '-') }}
            </p>
          </div>
        </div>
        <div v-else class="rail-empty">
          <span class="rail-empty-title">暂无引擎事件</span>
          <span class="rail-empty-sub">计划修订、入场终审、Maker 挂单与滚仓事件会在此实时记录</span>
        </div>
      </div>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import DecisionStreamPanel from './DecisionStreamPanel.vue'
import type {
  BacktestActiveOrder,
  BacktestDecisionRecord,
  BacktestLivePlaybookActionPlan,
  BacktestLivePlaybookPreview,
} from '@/api/backtest'
import type { TradePostMortem, TradingPlaybook } from '@/api/agents'

const props = withDefaults(
  defineProps<{
    backtestId: string
    isPlaybookEngine: boolean
    isLivePhase: boolean
    selectedSymbol?: string
    livePlaybook?: BacktestLivePlaybookPreview | null
    completedPlaybook?: TradingPlaybook | null
    completedPostMortems?: TradePostMortem[]
    decisions: BacktestDecisionRecord[]
    decisionTotal?: number
    decisionPage?: number
    decisionPageSize?: number
    truncatedHint?: string
    activeOrders?: BacktestActiveOrder[]
  }>(),
  {
    selectedSymbol: '',
    livePlaybook: null,
    completedPlaybook: null,
    completedPostMortems: () => [],
    decisionTotal: undefined,
    decisionPage: 1,
    decisionPageSize: 10,
    truncatedHint: '',
    activeOrders: () => [],
  },
)

defineEmits<{
  'open-warroom': []
  'focus-symbol': [symbol: string]
  'focus-decision': [decision: BacktestDecisionRecord]
  'decision-page-change': [payload: { page: number; pageSize: number }]
}>()

const activeTab = ref<'plans' | 'decisions' | 'events'>(
  props.isPlaybookEngine ? 'plans' : 'decisions',
)

watch(
  () => props.isPlaybookEngine,
  (enabled) => {
    if (!enabled && activeTab.value !== 'decisions') {
      activeTab.value = 'decisions'
    }
  },
)

const playbookVersion = computed(() => {
  if (props.livePlaybook && props.livePlaybook.version > 0) return props.livePlaybook.version
  if (props.completedPlaybook) return props.completedPlaybook.version
  return 0
})

const strategicBias = computed(
  () => props.livePlaybook?.strategicBias || props.completedPlaybook?.strategic_view?.bias || null,
)

const tacticalRegime = computed(
  () => props.livePlaybook?.tacticalRegime || props.completedPlaybook?.tactical_view?.regime || null,
)

const tacticalSummary = computed(
  () => props.livePlaybook?.tacticalSummary || props.completedPlaybook?.tactical_view?.summary || '',
)

const capitalPosture = computed(
  () => props.livePlaybook?.capitalPosture || props.completedPlaybook?.capital_plan?.capital_posture || null,
)

const triggerReason = computed(
  () => props.livePlaybook?.triggerReason || props.completedPlaybook?.trigger_reason || '',
)

const postConfirmOrderStyle = computed(
  () => props.livePlaybook?.postConfirmOrderStyle || 'maker_pullback',
)

const normalizedPlans = computed<BacktestLivePlaybookActionPlan[]>(() => {
  if (props.livePlaybook?.actionPlans?.length) {
    return props.livePlaybook.actionPlans
  }
  if (props.completedPlaybook?.action_plans?.length) {
    return props.completedPlaybook.action_plans.map((p) => ({
      plan_id: p.plan_id,
      symbol: p.symbol,
      scenario_name: p.scenario_name,
      direction: p.direction,
      trigger_type: p.trigger_type,
      status: p.status,
      status_reason: p.status_reason || undefined,
      entry_zone_low: p.entry_zone_low,
      entry_zone_high: p.entry_zone_high,
      order_type: p.order_type,
      risk_pct_equity: p.risk_pct_equity,
      requested_leverage: p.requested_leverage,
      stop_loss_price: p.current_stop_loss ?? p.stop_loss_price,
      tp1_price: p.tp1_price,
      tp2_price: p.tp2_price,
      tp3_price: p.tp3_price,
      breakeven_moved: p.breakeven_moved,
      resting_order_price: p.resting_order_price,
      entry_price: p.entry_price,
      thesis: p.thesis,
      rationale: p.rationale,
      scale_in_steps_count: p.scale_in_steps?.length ?? 0,
      scale_in_count: p.scale_in_count ?? 0,
    }))
  }
  return []
})

const wakeupTriggers = computed(() => {
  if (props.livePlaybook?.wakeupTriggers?.length) return props.livePlaybook.wakeupTriggers
  if (props.completedPlaybook?.wakeup_triggers?.length) {
    return props.completedPlaybook.wakeup_triggers.filter((w) =>
      ['watching', 'armed'].includes(w.status),
    )
  }
  return []
})

const recentEvents = computed(() => props.livePlaybook?.recentEvents ?? [])

const recentPostMortems = computed<TradePostMortem[]>(() => {
  if (props.livePlaybook?.recentPostMortems?.length) return props.livePlaybook.recentPostMortems
  return props.completedPostMortems ?? []
})

function isSymbolSelected(sym: string): boolean {
  const norm = (s: string) => s.replace(/[-_/]/g, '').toUpperCase()
  return Boolean(props.selectedSymbol && norm(sym) === norm(props.selectedSymbol))
}

function formatPx(val?: number | null): string {
  if (val == null || !Number.isFinite(Number(val))) return '—'
  return Number(val).toLocaleString('en-US', { maximumFractionDigits: 4 })
}

function formatShortTime(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
  return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function biasLabel(b?: string | null): string {
  return ({ bullish: '偏多', bearish: '偏空', neutral: '中性' } as Record<string, string>)[b || ''] ?? (b || '-')
}

function regimeLabel(r?: string | null): string {
  return ({ trend: '趋势市', range: '震荡市', transition: '过渡市' } as Record<string, string>)[r || ''] ?? (r || '-')
}

function planStatusLabel(s: string): string {
  return (
    {
      watching: '守望中',
      order_resting: 'Maker挂单中',
      confirming: '终审中',
      in_position: '持仓中',
      tp1_hit: 'TP1已达',
      closed: '已平仓',
      expired: '已过期',
      invalidated: '已失效',
      cancelled: '已取消',
    } as Record<string, string>
  )[s] ?? s
}

function planStatusTagType(s: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  if (s === 'in_position' || s === 'tp1_hit') return 'success'
  if (s === 'order_resting' || s === 'confirming') return 'warning'
  if (s === 'watching') return 'primary'
  if (s === 'invalidated') return 'danger'
  return 'info'
}

function formatEventType(t: string): string {
  return (
    {
      replan: '制定/更新计划',
      entry_confirm: '入场终审',
      entry_confirm_execute: '终审通过',
      entry_confirm_skip: '终审观望',
      pullback_limit_submitted: '挂 Maker 回抽单',
      scale_in: '浮盈滚仓',
      tp1_hit: '触发 TP1',
      tp2_hit: '触发 TP2',
      post_mortem: '平仓复盘',
      goal_achieved_lockout_activated: '达标冷静锁定',
    } as Record<string, string>
  )[t] ?? (t || '事件')
}
</script>

<style scoped>
.tactical-dock {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--color-bg-card, #FFFFFF);
  border: 1px solid var(--color-border, #E2E8F0);
  border-radius: 12px;
  overflow: hidden;
}

.tactical-cio-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 12px;
  border-bottom: 1px solid var(--color-border-light, #F1F5F9);
  background: #FAFCFF;
  flex-shrink: 0;
}

.tcb-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.tcb-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-primary, #0F172A);
}

.version-pill {
  padding: 1px 6px;
  border-radius: 5px;
  background: #EFF6FF;
  border: 1px solid #BFDBFE;
  color: #1D4ED8;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.bias-pill {
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 700;
}

.bias-pill.is-bullish {
  background: #F0FDF4;
  color: #15803D;
}

.bias-pill.is-bearish {
  background: #FEF2F2;
  color: #B91C1C;
}

.bias-pill.is-neutral {
  background: #F1F5F9;
  color: #475569;
}

.regime-pill {
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 600;
  background: #F8FAFC;
  color: #475569;
  border: 1px solid #E2E8F0;
}

.warroom-link {
  border: none;
  background: transparent;
  color: #2563EB;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  padding: 2px 4px;
  border-radius: 4px;
}

.warroom-link:hover {
  background: #EFF6FF;
}

.rail-tab-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--color-border-light, #F1F5F9);
  background: #FFFFFF;
  flex-shrink: 0;
}

.rail-tab-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #64748B;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.14s ease;
}

.rail-tab-btn:hover {
  color: #0F172A;
  background: #F8FAFC;
}

.rail-tab-btn.is-active {
  color: #1D4ED8;
  background: #EFF6FF;
}

.rail-tab-count {
  font-size: 10.5px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.06);
  font-variant-numeric: tabular-nums;
}

.rail-tab-btn.is-active .rail-tab-count {
  background: rgba(37, 99, 235, 0.15);
  color: #1D4ED8;
}

.rail-scroll-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rail-decision-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.embedded-decision-stream {
  flex: 1;
  min-height: 0;
  border: none !important;
  border-radius: 0 !important;
  box-shadow: none !important;
}

.tactical-oneliner {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 7px 9px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  font-size: 11.5px;
  line-height: 1.45;
  color: #334155;
}

.to-tag {
  flex-shrink: 0;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.to-text {
  min-width: 0;
}

.watch-efficiency-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 9px;
  border-radius: 7px;
  background: #FAFCFF;
  border: 1px dashed #CBD5E1;
  font-size: 11px;
  color: #475569;
}

.watch-efficiency-strip .accent {
  color: #2563EB;
}

.eff-saved {
  font-weight: 700;
  color: #059669;
}

.rail-plans-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.plan-card {
  padding: 9px 10px;
  border-radius: 9px;
  border: 1px solid #E2E8F0;
  background: #FFFFFF;
  cursor: pointer;
  transition: border-color 0.14s ease, box-shadow 0.14s ease;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.plan-card:hover {
  border-color: #93C5FD;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.08);
}

.plan-card.is-in_position,
.plan-card.is-tp1_hit {
  border-color: #86EFAC;
  background: linear-gradient(180deg, #F0FDF4 0%, #FFFFFF 36%);
}

.plan-card.is-order_resting {
  border-color: #FCD34D;
  background: linear-gradient(180deg, #FFFBEB 0%, #FFFFFF 36%);
}

.plan-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.plan-head-left {
  display: flex;
  align-items: center;
  gap: 5px;
}

.plan-sym {
  font-size: 12.5px;
  font-weight: 800;
  color: #0F172A;
}

.dir-tag {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 700;
}

.dir-tag.is-long {
  background: #DCFCE7;
  color: #15803D;
}

.dir-tag.is-short {
  background: #FEE2E2;
  color: #B91C1C;
}

.lev-tag {
  font-size: 10.5px;
  font-weight: 600;
  color: #64748B;
}

.plan-scenario {
  font-size: 11.5px;
  font-weight: 600;
  color: #334155;
}

.plan-levels {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #F8FAFC;
}

.pl-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.pl-label {
  font-size: 10px;
  color: #64748B;
}

.pl-val {
  font-size: 11.5px;
  color: #0F172A;
}

.pl-val.is-sl {
  color: #DC2626;
}

.pl-val.is-tp {
  color: #059669;
}

.plan-badges-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mini-pill {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F1F5F9;
  color: #475569;
}

.mini-pill.is-green {
  background: #DCFCE7;
  color: #15803D;
}

.mini-pill.is-blue {
  background: #DBEAFE;
  color: #1D4ED8;
}

.plan-note {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
  color: #64748B;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.rail-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 28px 14px;
  gap: 6px;
  border-radius: 9px;
  background: #F8FAFC;
  border: 1px dashed #CBD5E1;
}

.rail-empty-title {
  font-size: 12.5px;
  font-weight: 600;
  color: #334155;
}

.rail-empty-sub {
  font-size: 11px;
  color: #64748B;
  line-height: 1.45;
}

.rail-sentinels-box {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 6px;
  border-top: 1px solid #F1F5F9;
}

.rsb-head {
  font-size: 11px;
  font-weight: 700;
  color: #64748B;
}

.rsb-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  background: #F8FAFC;
  font-size: 11px;
  color: #334155;
}

.rsb-row.is-clickable {
  cursor: pointer;
}

.rsb-row.is-clickable:hover {
  background: #EEF2FF;
}

.rsb-badge {
  flex-shrink: 0;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #E0E7FF;
  color: #4338CA;
}

.rsb-badge.is-armed {
  background: #FEF3C7;
  color: #B45309;
}

.rsb-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rail-sub-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rail-sub-title {
  font-size: 11.5px;
  font-weight: 700;
  color: #475569;
}

.pm-mini-card,
.ev-card {
  padding: 8px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.pm-mini-head,
.ev-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11.5px;
}

.pm-score {
  font-size: 10.5px;
  color: #64748B;
}

.pm-mini-body,
.ev-desc {
  margin: 0;
  font-size: 11px;
  line-height: 1.45;
  color: #475569;
}

.event-timeline {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ev-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #EFF6FF;
  color: #1D4ED8;
}

.ev-time {
  font-size: 10.5px;
  color: #94A3B8;
}

.text-profit {
  color: #16A34A;
}

.text-loss {
  color: #DC2626;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
</style>
