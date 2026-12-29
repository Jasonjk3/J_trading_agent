<template>
  <div
    class="plan-card"
    :class="[
      `is-${plan.direction}`,
      { 'is-compact': compact, 'is-focused': focused, 'is-clickable': clickable },
    ]"
    @click="clickable && $emit('focus', plan)"
  >
    <!-- 顶部单行：方向圆点 + 标的 + 单一克制状态标 -->
    <div class="plan-head">
      <div class="plan-head-left">
        <span class="plan-dir-dot" :class="plan.direction === 'long' ? 'is-long' : 'is-short'" />
        <span class="plan-eyebrow">
          {{ plan.direction === 'long' ? '做多限价' : '做空限价' }} · {{ plan.symbol }}
        </span>
      </div>
      <span class="plan-status-pill" :class="`is-${plan.status}`">
        {{ statusLabel(plan.status) }}
      </span>
    </div>

    <!-- 主视觉焦点：大号入场区间 + 一行轻量距离/盈亏比（全卡仅展示一次） -->
    <div class="plan-hero">
      <div class="plan-hero-label">限价入场区间</div>
      <div class="plan-hero-price">
        {{ formatDynamicPrice(plan.entry_zone_low) }} – {{ formatDynamicPrice(plan.entry_zone_high) }}
      </div>
      <div class="plan-hero-meta">
        <span v-if="distanceBadge">{{ distanceBadge.text }}</span>
        <template v-if="distanceBadge && rrRatioText">
          <span class="meta-dot">·</span>
        </template>
        <span v-if="rrRatioText">盈亏比 {{ rrRatioText }}</span>
        <template v-if="deferredUntilText">
          <span class="meta-dot">·</span>
          <span>观察至 {{ deferredUntilText }}</span>
        </template>
      </div>
    </div>

    <!-- 仅真实执行受阻时展示轻量告警条 -->
    <div
      v-if="effectiveMissedNotice"
      class="missed-inline-strip"
      :class="`is-${effectiveMissedNotice.severity}`"
    >
      <span class="missed-inline-badge">
        {{ effectiveMissedNotice.severity === 'critical' ? '执行受阻' : '未执行提醒' }}
      </span>
      <span class="missed-inline-text">{{ effectiveMissedNotice.reason }}</span>
    </div>

    <!-- 极简价位轴 + 唯一一次止盈/TP1/止损读数 -->
    <div v-if="ladderGeom" class="ladder-wrap">
      <div class="ladder-track">
        <div
          class="ladder-seg ladder-seg--risk"
          :style="{ left: `${ladderGeom.riskLeft}%`, width: `${ladderGeom.riskWidth}%` }"
        />
        <div
          class="ladder-seg ladder-seg--reward"
          :style="{ left: `${ladderGeom.rewardLeft}%`, width: `${ladderGeom.rewardWidth}%` }"
        />
        <div
          class="ladder-zone"
          :style="{ left: `${ladderGeom.entryLeft}%`, width: `${Math.max(4, ladderGeom.entryWidth)}%` }"
          title="计划入场区间"
        />
        <div
          v-if="ladderGeom.tp1Pct !== null"
          class="ladder-tick ladder-tick--tp1"
          :style="{ left: `${ladderGeom.tp1Pct}%` }"
          :title="`TP1: ${formatDynamicPrice(plan.tp1_price)}`"
        />
        <div
          v-if="ladderGeom.curPct !== null"
          class="ladder-pin"
          :style="{ left: `${ladderGeom.curPct}%` }"
          :title="`当前市价: ${formatDynamicPrice(currentPrice)}`"
        />
      </div>
      <div class="ladder-labels">
        <span class="ll-item" :class="plan.direction === 'long' ? 'is-loss' : 'is-profit'">
          {{ ladderGeom.leftLabel }}
        </span>
        <span v-if="plan.tp1_price" class="ll-item is-profit">
          TP1 {{ formatDynamicPrice(plan.tp1_price) }}
        </span>
        <span class="ll-item" :class="plan.direction === 'long' ? 'is-profit' : 'is-loss'">
          {{ ladderGeom.rightLabel }}
          <span v-if="plan.breakeven_moved" class="be-chip">保本</span>
        </span>
      </div>
    </div>
    <div v-else class="fallback-levels">
      <span class="text-loss">止损 {{ formatDynamicPrice(plan.current_stop_loss || plan.stop_loss_price) }}</span>
      <span v-if="plan.tp1_price" class="text-profit">TP1 {{ formatDynamicPrice(plan.tp1_price) }}</span>
      <span v-if="plan.tp2_price" class="text-profit">TP2 {{ formatDynamicPrice(plan.tp2_price) }}</span>
    </div>

    <!-- 2 列精简资金与盈亏预估 -->
    <div class="plan-econ-grid">
      <div class="econ-col">
        <span class="econ-label">保证金 / 杠杆</span>
        <span class="econ-val">
          <template v-if="plan.estimated_margin_usdt != null">{{ formatEconUsdt(plan.estimated_margin_usdt) }} U · </template>
          {{ plan.target_effective_leverage || plan.requested_leverage }}x
        </span>
      </div>
      <div class="econ-col is-right">
        <span class="econ-label">预计盈亏</span>
        <span class="econ-val">
          <template v-if="plan.estimated_profit_usdt != null">
            <span class="text-profit">+{{ formatEconUsdt(plan.estimated_profit_usdt) }}</span>
          </template>
          <template v-if="plan.estimated_profit_usdt != null && plan.estimated_risk_usdt != null">
            <span class="econ-sep">/</span>
          </template>
          <template v-if="plan.estimated_risk_usdt != null">
            <span class="text-loss">-{{ formatEconUsdt(plan.estimated_risk_usdt) }} U</span>
          </template>
          <template v-if="plan.estimated_profit_usdt == null && plan.estimated_risk_usdt == null">
            单笔风险 {{ plan.risk_pct_equity }}%
          </template>
        </span>
      </div>
    </div>

    <!-- 底部极简交互行：左折叠依据 / 右轻操作 -->
    <div class="plan-action-bar" @click.stop>
      <button
        v-if="plan.thesis || plan.cancel_if_price || plan.expires_at || plan.status_reason"
        type="button"
        class="rationale-toggle"
        @click="thesisExpanded = !thesisExpanded"
      >
        {{ thesisExpanded ? '收起依据' : '查看依据' }}
      </button>
      <span v-else class="plan-exp-inline">
        {{ plan.scenario_name || '' }}
      </span>

      <div class="plan-head-actions">
        <button
          v-if="plan.status === 'watching' || plan.status === 'order_resting'"
          type="button"
          class="text-op-btn"
          @click="$emit('action', plan.plan_id, 'pause')"
        >
          暂停
        </button>
        <button
          v-if="plan.status === 'paused'"
          type="button"
          class="text-op-btn is-primary"
          @click="$emit('action', plan.plan_id, 'resume')"
        >
          恢复
        </button>
        <button
          v-if="plan.status === 'watching' || plan.status === 'order_resting' || plan.status === 'paused'"
          type="button"
          class="text-op-btn is-danger"
          @click="$emit('action', plan.plan_id, 'void')"
        >
          {{ plan.status === 'order_resting' ? '撤单' : '撤销' }}
        </button>
      </div>
    </div>

    <!-- 按需展开的策略依据与有效期细节 -->
    <div v-if="thesisExpanded" class="plan-detail-drawer" @click.stop>
      <p v-if="plan.thesis" class="plan-thesis">{{ plan.thesis }}</p>
      <div class="plan-detail-meta">
        <span v-if="plan.cancel_if_price">未成交作废 {{ formatDynamicPrice(plan.cancel_if_price) }}</span>
        <span v-if="plan.invalidation_price && Number(plan.invalidation_price) !== Number(plan.stop_loss_price)">
          失效位 {{ formatDynamicPrice(plan.invalidation_price) }}
        </span>
        <span v-if="plan.expires_at">有效至 {{ formatShortTime(plan.expires_at) }}</span>
      </div>
      <div v-if="plan.status_reason" class="plan-status-reason">
        {{ plan.status_reason }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ActionPlanItem } from '@/api/agents'
import { formatDynamicPrice } from '@/utils/indicators'

const props = withDefaults(
  defineProps<{
    plan: ActionPlanItem
    currentPrice?: number | null
    playbookAsOf?: string | null
    compact?: boolean
    focused?: boolean
    clickable?: boolean
    missedNotice?: { severity: 'critical' | 'warning' | 'info'; reason: string } | null
  }>(),
  {
    currentPrice: null,
    playbookAsOf: null,
    compact: false,
    focused: false,
    clickable: false,
    missedNotice: null,
  },
)

defineEmits<{
  action: [planId: string, action: 'pause' | 'resume' | 'void']
  focus: [plan: ActionPlanItem]
}>()

const thesisExpanded = ref(false)

function statusLabel(s: string): string {
  const map: Record<string, string> = {
    watching: '待触发',
    order_resting: '已挂限价',
    paused: '已暂停',
    confirming: '确认中',
    in_position: '持仓中',
    tp1_hit: 'TP1 已保本',
    completed: '已完成',
    invalidated: '已失效',
    expired: '已过期',
    voided: '已撤销',
  }
  return map[s] ?? s
}

function formatShortTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}

function formatEconUsdt(val?: number | null): string {
  const n = Number(val || 0)
  if (!Number.isFinite(n)) return '0'
  return n >= 100 ? n.toFixed(0) : n.toFixed(1)
}

const entryMid = computed(() => (Number(props.plan.entry_zone_low) + Number(props.plan.entry_zone_high)) / 2)

const deferredUntilText = computed(() => {
  if (props.plan.status !== 'watching' || !props.plan.entry_defer_until) return ''
  const d = new Date(props.plan.entry_defer_until)
  if (Number.isNaN(d.getTime()) || d.getTime() <= Date.now()) return ''
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
})

const effectiveMissedNotice = computed<{ severity: 'critical' | 'warning' | 'info'; reason: string } | null>(() => {
  if (props.missedNotice && props.missedNotice.reason) {
    return props.missedNotice
  }
  if (props.plan.status === 'watching' && props.plan.status_reason) {
    const r = props.plan.status_reason
    if (/拦截|RiskKernel|失败|未预挂|跨价|不足|暂未挂出/.test(r)) {
      return {
        severity: /失败|RiskKernel/.test(r) ? 'warning' : 'warning',
        reason: r,
      }
    }
  }
  return null
})

const rrRatioText = computed(() => {
  const entry = entryMid.value
  const sl = Number(props.plan.stop_loss_price || 0)
  const risk = Math.abs(entry - sl)
  if (!(risk > 0)) return ''
  const tp1 = props.plan.tp1_price ? Math.abs(Number(props.plan.tp1_price) - entry) : 0
  const tp2 = props.plan.tp2_price ? Math.abs(Number(props.plan.tp2_price) - entry) : tp1
  const r1 = Math.min(1, Math.max(0, Number(props.plan.tp1_close_ratio || 0.5)))
  const weightedReward = tp1 > 0 && tp2 > 0 ? tp1 * r1 + tp2 * (1 - r1) : Math.max(tp1, tp2)
  if (!(weightedReward > 0)) return ''
  return `${(weightedReward / risk).toFixed(1)}:1`
})

const distanceBadge = computed<{ text: string; tone: string } | null>(() => {
  const cur = Number(props.currentPrice || 0)
  if (!(cur > 0)) return null
  const low = Number(props.plan.entry_zone_low)
  const high = Number(props.plan.entry_zone_high)
  if (cur >= low && cur <= high) {
    return { text: '已进入入场区间', tone: 'is-hit' }
  }
  const mid = entryMid.value
  const pct = ((mid - cur) / cur) * 100
  const sign = pct >= 0 ? '+' : ''
  const absPct = Math.abs(pct)
  return {
    text: `距入场 ${sign}${pct.toFixed(2)}%`,
    tone: absPct <= 1.0 ? 'is-near' : 'is-normal',
  }
})

const ladderGeom = computed(() => {
  const low = Number(props.plan.entry_zone_low)
  const high = Number(props.plan.entry_zone_high)
  const sl = Number(props.plan.current_stop_loss || props.plan.stop_loss_price || 0)
  const tp1 = props.plan.tp1_price ? Number(props.plan.tp1_price) : null
  const tp2 = props.plan.tp2_price ? Number(props.plan.tp2_price) : null
  const target = tp2 ?? tp1
  if (!(low > 0 && high > 0 && sl > 0 && target && target > 0)) return null

  const points = [low, high, sl, target]
  if (tp1) points.push(tp1)
  const cur = Number(props.currentPrice || 0)
  if (cur > 0) points.push(cur)

  const minPx = Math.min(...points)
  const maxPx = Math.max(...points)
  const span = maxPx - minPx
  if (!(span > 0)) return null

  const toPct = (px: number) => Math.max(0, Math.min(100, ((px - minPx) / span) * 100))
  const isLong = props.plan.direction === 'long'

  const slPct = toPct(sl)
  const eLowPct = toPct(low)
  const eHighPct = toPct(high)
  const tgtPct = toPct(target)
  const entryMidPct = (eLowPct + eHighPct) / 2

  const riskLeft = Math.min(slPct, entryMidPct)
  const riskWidth = Math.abs(entryMidPct - slPct)
  const rewardLeft = Math.min(entryMidPct, tgtPct)
  const rewardWidth = Math.abs(tgtPct - entryMidPct)

  return {
    riskLeft,
    riskWidth,
    rewardLeft,
    rewardWidth,
    entryLeft: Math.min(eLowPct, eHighPct),
    entryWidth: Math.abs(eHighPct - eLowPct),
    tp1Pct: tp1 && tp2 ? toPct(tp1) : null,
    curPct: cur > 0 ? toPct(cur) : null,
    leftLabel: isLong ? `止损 ${formatDynamicPrice(sl)}` : `止盈 ${formatDynamicPrice(target)}`,
    rightLabel: isLong ? `止盈 ${formatDynamicPrice(target)}` : `止损 ${formatDynamicPrice(sl)}`,
  }
})
</script>

<style scoped>
.plan-card {
  border: 1px solid var(--color-border);
  border-radius: 14px;
  padding: 16px 18px;
  background: #FFFFFF;
  display: flex;
  flex-direction: column;
  gap: 13px;
  box-shadow: var(--shadow-card);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.plan-card.is-clickable {
  cursor: pointer;
}

.plan-card.is-clickable:hover {
  border-color: #D4D4D8;
  box-shadow: var(--shadow-card-hover);
}

.plan-card.is-focused {
  border-color: #141416;
  box-shadow: 0 0 0 2px rgba(20, 20, 22, 0.08);
}

.plan-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.plan-head-left {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.plan-dir-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.plan-dir-dot.is-long {
  background: #16A34A;
}

.plan-dir-dot.is-short {
  background: #DC2626;
}

.plan-eyebrow {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--color-text-muted);
  letter-spacing: 0.02em;
}

.plan-status-pill {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 6px;
  background: #F4F4F5;
  color: #27272A;
  flex-shrink: 0;
}

.plan-status-pill.is-in_position,
.plan-status-pill.is-tp1_hit {
  background: #F0FDF4;
  color: #15803D;
}

.plan-status-pill.is-paused {
  background: #FFFBEB;
  color: #B45309;
}

.plan-status-pill.is-invalidated,
.plan-status-pill.is-voided,
.plan-status-pill.is-expired {
  background: #F4F4F5;
  color: #A1A1AA;
}

.plan-hero {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.plan-hero-label {
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.plan-hero-price {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
  letter-spacing: -0.03em;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.plan-hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 11.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  margin-top: 2px;
}

.meta-dot {
  color: #D4D4D8;
}

.missed-inline-strip {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 6px 9px;
  border-radius: 8px;
  background: #FFFBEB;
  border: 1px solid #FEF3C7;
  font-size: 11.5px;
  line-height: 1.4;
  color: #92400E;
}

.missed-inline-strip.is-critical {
  background: #FEF2F2;
  border-color: #FEE2E2;
  color: #991B1B;
}

.missed-inline-badge {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 600;
}

.missed-inline-text {
  word-break: break-word;
}

/* 极简价位标尺 */
.ladder-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 2px;
}

.ladder-track {
  position: relative;
  height: 6px;
  border-radius: 999px;
  background: #F1F1F3;
  overflow: visible;
}

.ladder-seg {
  position: absolute;
  top: 0;
  height: 6px;
  border-radius: 999px;
}

.ladder-seg--risk {
  background: rgba(220, 38, 38, 0.22);
}

.ladder-seg--reward {
  background: rgba(22, 163, 74, 0.24);
}

.ladder-zone {
  position: absolute;
  top: 0;
  height: 6px;
  border-radius: 999px;
  background: #141416;
}

.ladder-tick {
  position: absolute;
  top: -1px;
  width: 2px;
  height: 8px;
  border-radius: 1px;
  transform: translateX(-50%);
}

.ladder-tick--tp1 {
  background: #16A34A;
}

.ladder-pin {
  position: absolute;
  top: 50%;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #FFFFFF;
  border: 2px solid #141416;
  box-shadow: 0 1px 3px rgba(9, 9, 11, 0.25);
  transform: translate(-50%, -50%);
  z-index: 2;
}

.ladder-labels {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.ll-item.is-profit {
  color: #16A34A;
  font-weight: 500;
}

.ll-item.is-loss {
  color: #DC2626;
  font-weight: 500;
}

.be-chip {
  font-size: 10px;
  padding: 0 4px;
  border-radius: 4px;
  background: #F0FDF4;
  color: #15803D;
  margin-left: 3px;
}

.fallback-levels {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.plan-econ-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--color-border-light);
  font-variant-numeric: tabular-nums;
}

.econ-col {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.econ-col.is-right {
  align-items: flex-end;
  text-align: right;
}

.econ-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.econ-val {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.econ-sep {
  color: #D4D4D8;
  margin: 0 4px;
  font-weight: 400;
}

.plan-action-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--color-border-light);
}

.rationale-toggle {
  border: none;
  background: transparent;
  padding: 0;
  font-size: 12px;
  color: var(--color-text-muted);
  cursor: pointer;
  transition: color 0.14s ease;
}

.rationale-toggle:hover {
  color: var(--color-text-primary);
}

.plan-exp-inline {
  font-size: 11.5px;
  color: var(--color-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.text-op-btn {
  border: none;
  background: transparent;
  padding: 0;
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-secondary);
  cursor: pointer;
  transition: color 0.14s ease, opacity 0.14s ease;
}

.text-op-btn:hover {
  color: var(--color-text-primary);
}

.text-op-btn.is-primary {
  color: #16A34A;
}

.text-op-btn.is-danger {
  color: #DC2626;
}

.text-op-btn.is-danger:hover {
  opacity: 0.78;
}

.plan-detail-drawer {
  padding: 10px 12px;
  border-radius: 10px;
  background: #FAFAFB;
  border: 1px solid var(--color-border-light);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.plan-thesis {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--color-text-secondary);
}

.plan-detail-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.plan-status-reason {
  font-size: 11.5px;
  color: var(--color-text-secondary);
  padding-top: 4px;
  border-top: 1px solid var(--color-border-light);
}

.text-profit {
  color: #16A34A;
}

.text-loss {
  color: #DC2626;
}
</style>
