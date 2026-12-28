<template>
  <section class="live-playbook-banner">
    <div class="pb-top-bar">
      <div class="pb-identity">
        <span class="pb-badge">CIO PLAYBOOK</span>
        <strong class="pb-version">
          {{ playbook.version > 0 ? `v${playbook.version}` : '初始化中' }}
        </strong>
        <el-tag
          v-if="playbook.strategicBias"
          :type="biasTagType(playbook.strategicBias)"
          size="small"
          effect="light"
        >
          战略 {{ biasLabel(playbook.strategicBias) }}
        </el-tag>
        <el-tag
          v-if="playbook.tacticalRegime"
          size="small"
          type="info"
          effect="plain"
        >
          {{ regimeLabel(playbook.tacticalRegime) }}
        </el-tag>
        <el-tag
          v-if="playbook.capitalPosture"
          :type="postureTagType(playbook.capitalPosture)"
          size="small"
          effect="plain"
        >
          {{ postureLabel(playbook.capitalPosture) }}
        </el-tag>
        <el-tag size="small" type="success" effect="plain">
          {{ playbook.postConfirmOrderStyle === 'maker_pullback' ? 'Maker 回抽限价' : '市价执行' }}
        </el-tag>
      </div>

      <div class="pb-telemetry">
        <span class="tele-item" title="本地零 Token 守望评估 K 线根数 / 实际唤醒 LLM 次数">
          守望 <strong class="mono">{{ playbook.barsEvaluated }}</strong> 根 · LLM
          <strong class="mono accent">{{ playbook.llmCallsMade }}</strong> 次
          <em class="mono">(省流 {{ playbook.savedRatioPct.toFixed(1) }}%)</em>
        </span>
        <span class="tele-item">
          复盘 <strong class="mono">{{ playbook.postMortemsCount ?? 0 }}</strong> 笔
        </span>
        <el-button
          text
          size="small"
          type="primary"
          @click="expanded = !expanded"
        >
          {{ expanded ? '收起计划详情' : '展开计划详情' }}
        </el-button>
      </div>
    </div>

    <div class="pb-summary-line">
      <span v-if="playbook.tacticalSummary" class="pb-summary-text">
        {{ playbook.tacticalSummary }}
      </span>
      <span v-else class="pb-summary-text pb-summary-text--muted">
        等待 CIO 制定当前周期作战计划...
      </span>
      <span v-if="playbook.triggerReason" class="pb-trigger-chip">
        触发：{{ playbook.triggerReason }}
      </span>
    </div>

    <div v-if="activePlans.length" class="pb-plan-strip">
      <div
        v-for="plan in activePlans"
        :key="plan.plan_id"
        class="pb-plan-chip"
        :class="`pb-plan-chip--${plan.status}`"
      >
        <div class="pb-plan-chip__head">
          <strong>{{ plan.symbol }}</strong>
          <span class="dir-tag" :class="plan.direction === 'long' ? 'is-long' : 'is-short'">
            {{ plan.direction === 'long' ? '做多' : '做空' }}
          </span>
          <el-tag size="small" :type="planStatusTagType(plan.status)" effect="light">
            {{ planStatusLabel(plan.status) }}
          </el-tag>
          <el-tag v-if="plan.breakeven_moved" size="small" type="success" effect="plain">
            已移保本
          </el-tag>
          <span v-if="plan.scale_in_steps_count" class="mini-meta">
            滚仓 {{ plan.scale_in_count ?? 0 }}/{{ plan.scale_in_steps_count }}
          </span>
        </div>
        <div class="pb-plan-chip__levels mono">
          <span v-if="plan.resting_order_price && plan.status === 'order_resting'">
            Maker挂单 {{ formatPx(plan.resting_order_price) }}
          </span>
          <span v-else-if="plan.entry_price && (plan.status === 'in_position' || plan.status === 'tp1_hit')">
            持仓均价 {{ formatPx(plan.entry_price) }}
          </span>
          <span v-else>
            入场 {{ formatPx(plan.entry_zone_low) }}-{{ formatPx(plan.entry_zone_high) }}
          </span>
          <span class="lv-sl">SL {{ formatPx(plan.stop_loss_price) }}</span>
          <span v-if="plan.tp1_price" class="lv-tp">TP1 {{ formatPx(plan.tp1_price) }}</span>
          <span v-if="plan.tp2_price" class="lv-tp">TP2 {{ formatPx(plan.tp2_price) }}</span>
          <span v-if="plan.tp3_price" class="lv-tp">TP3 {{ formatPx(plan.tp3_price) }}</span>
        </div>
      </div>
    </div>

    <div v-if="expanded" class="pb-expanded-grid">
      <div class="pb-sub-box">
        <div class="pb-sub-title">
          最近 CIO 引擎事件 ({{ recentEvents.length }})
        </div>
        <div v-if="recentEvents.length" class="pb-event-list">
          <div v-for="(ev, idx) in recentEvents" :key="idx" class="pb-event-row">
            <span class="ev-type">{{ formatEventType(String(ev.type || '')) }}</span>
            <span class="ev-reason">{{ String(ev.reason || ev.symbol || '-') }}</span>
            <span class="ev-time mono">{{ formatShortTime(String(ev.timestamp || '')) }}</span>
          </div>
        </div>
        <div v-else class="pb-empty-mini">暂无最新事件</div>
      </div>

      <div class="pb-sub-box">
        <div class="pb-sub-title">
          已完成平仓复盘 ({{ recentPostMortems.length }})
        </div>
        <div v-if="recentPostMortems.length" class="pb-event-list">
          <div v-for="pm in recentPostMortems" :key="pm.review_id" class="pb-event-row">
            <span class="ev-type" :class="pm.realized_pnl >= 0 ? 'text-profit' : 'text-loss'">
              {{ pm.symbol }} {{ pm.side === 'long' ? '多' : '空' }}
              {{ pm.realized_pnl >= 0 ? '+' : '' }}{{ Number(pm.realized_pnl).toFixed(2) }}U
            </span>
            <span class="ev-reason">{{ pm.summary || pm.improvement_action || '-' }}</span>
            <span class="ev-time mono">纪律 {{ pm.discipline_score }}/5</span>
          </div>
        </div>
        <div v-else class="pb-empty-mini">本轮回测尚未产生已平仓复盘</div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { BacktestLivePlaybookPreview } from '@/api/backtest'

const props = defineProps<{
  playbook: BacktestLivePlaybookPreview
}>()

const expanded = ref(false)

const activePlans = computed(() => {
  const list = props.playbook.actionPlans ?? []
  const priority = list.filter((p) =>
    ['in_position', 'tp1_hit', 'order_resting', 'confirming', 'watching'].includes(p.status),
  )
  return (priority.length ? priority : list).slice(0, 4)
})

const recentEvents = computed(() => (props.playbook.recentEvents ?? []).slice(0, 6))
const recentPostMortems = computed(() => (props.playbook.recentPostMortems ?? []).slice(0, 4))

function formatPx(val?: number | null): string {
  if (val == null || Number.isNaN(Number(val))) return '—'
  return Number(val).toLocaleString('en-US', { maximumFractionDigits: 4 })
}

function formatShortTime(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
  return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function biasLabel(b?: string | null): string {
  return ({ bullish: '看多', bearish: '看空', neutral: '中性' } as Record<string, string>)[b || ''] ?? (b || '-')
}

function biasTagType(b?: string | null): 'success' | 'danger' | 'info' {
  if (b === 'bullish') return 'success'
  if (b === 'bearish') return 'danger'
  return 'info'
}

function regimeLabel(r?: string | null): string {
  return ({ trend: '趋势市', range: '震荡市', transition: '过渡市' } as Record<string, string>)[r || ''] ?? (r || '-')
}

function postureLabel(p?: string | null): string {
  return (
    {
      normal_accumulation: '正常累积',
      defensive_drawdown: '回撤防御',
      profit_protection: '利润保护',
      goal_achieved: '达标守盈',
    } as Record<string, string>
  )[p || ''] ?? (p || '-')
}

function postureTagType(p?: string | null): 'success' | 'warning' | 'danger' | 'info' {
  if (p === 'goal_achieved') return 'success'
  if (p === 'profit_protection') return 'warning'
  if (p === 'defensive_drawdown') return 'danger'
  return 'info'
}

function planStatusLabel(s: string): string {
  return (
    {
      watching: '零Token守望',
      order_resting: 'Maker挂单中',
      confirming: '终审中',
      in_position: '持仓中',
      tp1_hit: 'TP1已保本',
      completed: '已完结',
      invalidated: '已失效',
      expired: '已过期',
      voided: '已撤销',
      paused: '已暂停',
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
      playbook_replanned: '重估计划',
      entry_confirmed: '终审放行',
      entry_deferred: '等收线暂缓',
      entry_cancelled: '终审否决',
      entry_risk_rejected: '风控拦截',
      post_mortem_completed: '平仓复盘',
      scale_in_confirmed: '浮盈滚仓',
      position_guard_held: '哨兵静守',
      position_guard_intraday_exit_blocked: '拦盘中割肉',
      position_guard_action_approved: '哨兵减/平仓',
    } as Record<string, string>
  )[t] ?? t
}
</script>

<style scoped>
.live-playbook-banner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
  padding: 10px 14px;
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.pb-top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.pb-identity {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.pb-badge {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  padding: 2px 7px;
  border-radius: 4px;
  background: rgba(var(--color-primary-rgb), 0.12);
  color: var(--color-primary);
}

.pb-version {
  font-size: 13px;
  color: var(--color-text-primary);
}

.pb-telemetry {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.tele-item em {
  font-style: normal;
  color: var(--color-text-muted);
  margin-left: 4px;
}

.accent {
  color: var(--color-primary);
}

.pb-summary-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--color-text-primary);
}

.pb-summary-text--muted {
  color: var(--color-text-muted);
}

.pb-trigger-chip {
  font-size: 11.5px;
  color: var(--color-text-muted);
  background: var(--color-bg-elevated);
  padding: 2px 8px;
  border-radius: 4px;
}

.pb-plan-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 8px;
}

.pb-plan-chip {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  background: var(--color-bg-elevated);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm, 6px);
}

.pb-plan-chip--in_position,
.pb-plan-chip--tp1_hit {
  border-color: rgba(34, 197, 94, 0.45);
}

.pb-plan-chip--order_resting {
  border-color: rgba(245, 158, 11, 0.5);
}

.pb-plan-chip__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12.5px;
}

.dir-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
}

.dir-tag.is-long {
  background: rgba(34, 197, 94, 0.14);
  color: #16a34a;
}

.dir-tag.is-short {
  background: rgba(239, 68, 68, 0.14);
  color: #dc2626;
}

.mini-meta {
  font-size: 11px;
  color: var(--color-text-muted);
}

.pb-plan-chip__levels {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.lv-sl {
  color: #dc2626;
}

.lv-tp {
  color: #16a34a;
}

.pb-expanded-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 10px;
  padding-top: 6px;
  border-top: 1px dashed var(--color-border);
}

.pb-sub-box {
  padding: 8px 10px;
  background: var(--color-bg-elevated);
  border-radius: var(--radius-sm, 6px);
}

.pb-sub-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  margin-bottom: 6px;
}

.pb-event-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.pb-event-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.ev-type {
  font-weight: 600;
  white-space: nowrap;
  color: var(--color-text-primary);
}

.ev-reason {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--color-text-secondary);
}

.ev-time {
  white-space: nowrap;
  font-size: 11px;
  color: var(--color-text-muted);
}

.pb-empty-mini {
  font-size: 12px;
  color: var(--color-text-muted);
}

.mono {
  font-variant-numeric: tabular-nums;
}

.text-profit {
  color: #16a34a;
}

.text-loss {
  color: #dc2626;
}
</style>
