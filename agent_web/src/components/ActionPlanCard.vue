<template>
  <div
    class="plan-card"
    :class="[
      `is-${plan.direction}`,
      { 'is-compact': compact, 'is-focused': focused, 'is-clickable': clickable },
    ]"
    @click="clickable && $emit('focus', plan)"
  >
    <!-- 顶部标题行 -->
    <div class="plan-head">
      <div class="plan-head-left">
        <span class="plan-dir-pill" :class="plan.direction === 'long' ? 'is-long' : 'is-short'">
          {{ plan.direction === 'long' ? '多' : '空' }}
        </span>
        <strong class="plan-symbol">{{ plan.symbol }}</strong>
        <span class="plan-status-pill" :class="`is-${plan.status}`">
          {{ statusLabel(plan.status) }}
        </span>
        <span
          v-if="deferredUntilText"
          class="defer-pill"
          :title="`AI 终审暂缓等待右侧确认（第 ${plan.entry_wait_count || 1} 次观察），在此之前零 Token 静默不追单`"
        >
          暂缓等确认 · {{ deferredUntilText }}
        </span>
        <span v-if="rrRatioText" class="rr-pill" title="综合盈亏比（按入场中值与止损计算）">
          R:R {{ rrRatioText }}
        </span>
      </div>

      <div class="plan-head-actions" @click.stop>
        <el-button
          v-if="plan.status === 'watching' || plan.status === 'order_resting'"
          size="small"
          text
          type="warning"
          class="mini-op-btn"
          @click="$emit('action', plan.plan_id, 'pause')"
        >
          {{ plan.status === 'order_resting' ? '撤单暂停' : '暂停' }}
        </el-button>
        <el-button
          v-if="plan.status === 'paused'"
          size="small"
          text
          type="success"
          class="mini-op-btn"
          @click="$emit('action', plan.plan_id, 'resume')"
        >
          恢复
        </el-button>
        <el-button
          v-if="plan.status === 'watching' || plan.status === 'order_resting' || plan.status === 'paused'"
          size="small"
          text
          type="danger"
          class="mini-op-btn"
          @click="$emit('action', plan.plan_id, 'void')"
        >
          {{ plan.status === 'order_resting' ? '撤单作废' : '撤销' }}
        </el-button>
      </div>
    </div>

    <!-- 情景名称 + 距现价实时距离 -->
    <div class="plan-subhead">
      <div class="plan-subhead-left">
        <span
          v-if="plan.sniper_grade"
          class="sniper-grade-chip"
          :class="`is-${plan.trend_alignment || 'with_macro'}`"
          :title="plan.applied_risk_multiplier ? `三维仓位系数 ${plan.applied_risk_multiplier}×` : plan.sniper_grade"
        >
          {{ plan.sniper_grade }}
        </span>
        <span v-else-if="plan.goal_role" class="goal-role-chip">{{ plan.goal_role }}</span>
        <span class="plan-scenario" :title="plan.scenario_name || plan.scenario_group">
          {{ plan.scenario_name || plan.scenario_group }}
        </span>
      </div>
      <span v-if="distanceBadge" class="dist-badge" :class="distanceBadge.tone">
        {{ distanceBadge.text }}
      </span>
    </div>

    <!-- 就地拦截 / 逾期告警条 -->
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

    <!-- 可视化价位梯度条（SL -> Entry -> TP1 -> TP2 + 实时现价标尺） -->
    <div v-if="ladderGeom" class="ladder-wrap">
      <div class="ladder-track">
        <!-- 止损风险区间 -->
        <div
          class="ladder-seg ladder-seg--risk"
          :style="{ left: `${ladderGeom.riskLeft}%`, width: `${ladderGeom.riskWidth}%` }"
        />
        <!-- 止盈收益区间 -->
        <div
          class="ladder-seg ladder-seg--reward"
          :style="{ left: `${ladderGeom.rewardLeft}%`, width: `${ladderGeom.rewardWidth}%` }"
        />
        <!-- 入场带 -->
        <div
          class="ladder-zone"
          :style="{ left: `${ladderGeom.entryLeft}%`, width: `${Math.max(3, ladderGeom.entryWidth)}%` }"
          title="计划入场区间"
        />
        <!-- TP1 节点 -->
        <div
          v-if="ladderGeom.tp1Pct !== null"
          class="ladder-tick ladder-tick--tp1"
          :style="{ left: `${ladderGeom.tp1Pct}%` }"
          :title="`TP1: ${formatDynamicPrice(plan.tp1_price)}`"
        />
        <!-- 实时现价锚点 -->
        <div
          v-if="ladderGeom.curPct !== null"
          class="ladder-pin"
          :style="{ left: `${ladderGeom.curPct}%` }"
          :title="`当前市价: ${formatDynamicPrice(currentPrice)}`"
        />
      </div>
      <div class="ladder-labels">
        <span class="ll-left">{{ ladderGeom.leftLabel }}</span>
        <span class="ll-mid">入场 {{ formatDynamicPrice(plan.entry_zone_low) }}-{{ formatDynamicPrice(plan.entry_zone_high) }}</span>
        <span class="ll-right">{{ ladderGeom.rightLabel }}</span>
      </div>
    </div>

    <!-- 4 格价位矩阵 -->
    <div class="price-matrix" :class="{ 'is-compact': compact }">
      <div class="pm-cell">
        <span class="pm-label">入场区间</span>
        <span class="pm-val">{{ formatDynamicPrice(plan.entry_zone_low) }}-{{ formatDynamicPrice(plan.entry_zone_high) }}</span>
      </div>
      <div class="pm-cell">
        <span class="pm-label">硬止损</span>
        <span class="pm-val text-loss">
          {{ formatDynamicPrice(plan.current_stop_loss || plan.stop_loss_price) }}
          <span v-if="plan.breakeven_moved" class="be-chip">保本</span>
        </span>
      </div>
      <div class="pm-cell">
        <span class="pm-label">TP1 ({{ Math.round((plan.tp1_close_ratio || 0.5) * 100) }}%)</span>
        <span class="pm-val text-profit">{{ formatDynamicPrice(plan.tp1_price) }}</span>
      </div>
      <div class="pm-cell">
        <span class="pm-label">TP2 目标</span>
        <span class="pm-val text-profit">{{ formatDynamicPrice(plan.tp2_price) }}</span>
      </div>
    </div>

    <!-- 目标盈利贡献核算条 -->
    <div
      v-if="plan.estimated_profit_usdt != null || plan.estimated_margin_usdt != null"
      class="plan-econ-strip"
    >
      <span v-if="plan.estimated_margin_usdt != null">
        保证金 <b>{{ formatEconUsdt(plan.estimated_margin_usdt) }}U</b>
      </span>
      <span v-if="plan.estimated_risk_usdt != null" class="text-loss">
        止损 <b>-{{ formatEconUsdt(plan.estimated_risk_usdt) }}U</b>
      </span>
      <span v-if="plan.estimated_profit_usdt != null" class="text-profit">
        预计赚 <b>+{{ formatEconUsdt(plan.estimated_profit_usdt) }}U</b>
      </span>
      <span
        v-if="plan.goal_contribution_pct != null"
        class="goal-contrib-pill"
        :class="{ 'is-tiny': plan.goal_contribution_pct < 2 }"
        title="按当前保证金预算、杠杆与 TP1/TP2 加权测算：该笔计划完整兑现后推进总目标盈利的百分比"
      >
        推进目标 +{{ plan.goal_contribution_pct.toFixed(1) }}%
      </span>
    </div>

    <!-- 核心参数条 -->
    <div class="meta-row">
      <span>失效 <b>{{ formatDynamicPrice(plan.invalidation_price) }}</b></span>
      <template v-if="plan.cancel_if_price">
        <span>·</span>
        <span title="未成交前行情先触达此价将自动撤单作废">踏空撤单 <b>{{ formatDynamicPrice(plan.cancel_if_price) }}</b></span>
      </template>
      <span>·</span>
      <span>风险 <b>{{ plan.risk_pct_equity }}%</b></span>
      <span>·</span>
      <span><b>{{ plan.requested_leverage }}x</b></span>
      <span v-if="plan.expires_at" class="meta-exp">
        至 {{ formatShortTime(plan.expires_at) }}
      </span>
    </div>

    <!-- 逻辑说明（紧凑模式默认折叠 2 行，点击可展开） -->
    <template v-if="plan.thesis">
      <p
        class="plan-thesis"
        :class="{ 'is-clamped': compact && !thesisExpanded }"
        @click.stop="compact && (thesisExpanded = !thesisExpanded)"
      >
        {{ plan.thesis }}
      </p>
    </template>

    <div v-if="plan.status_reason" class="plan-status-reason">
      {{ plan.status_reason }}
    </div>

    <div v-if="!compact" class="plan-foot">
      <span>
        创建 {{ formatShortTime(plan.created_at || playbookAsOf) }}
        <template v-if="plan.entry_time"> · 入场 {{ formatShortTime(plan.entry_time) }}</template>
        <template v-else-if="plan.resting_order_placed_at"> · 挂单 {{ formatShortTime(plan.resting_order_placed_at) }}</template>
      </span>
      <span v-if="plan.closed_at">平仓 {{ formatShortTime(plan.closed_at) }}</span>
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
    watching: '守望待触发',
    order_resting: '已挂限价单',
    paused: '已暂停',
    confirming: '终审中',
    in_position: '持仓执行中',
    tp1_hit: 'TP1保本中',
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
    leftLabel: isLong ? `SL ${formatDynamicPrice(sl)}` : `TP ${formatDynamicPrice(target)}`,
    rightLabel: isLong ? `TP ${formatDynamicPrice(target)}` : `SL ${formatDynamicPrice(sl)}`,
  }
})
</script>

<style scoped>
.plan-card {
  border: 1px solid var(--color-border);
  border-radius: 10px;
  padding: 12px 14px;
  background: #FFFFFF;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
  border-left: 3px solid transparent;
}

.plan-card.is-long {
  border-left-color: #16A34A;
}

.plan-card.is-short {
  border-left-color: #DC2626;
}

.plan-card.is-clickable {
  cursor: pointer;
}

.plan-card.is-clickable:hover {
  border-color: #93C5FD;
  box-shadow: 0 3px 10px rgba(37, 99, 235, 0.08);
}

.plan-card.is-focused {
  border-color: #2563EB;
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.14);
}

.plan-card.is-compact {
  padding: 10px 12px;
  gap: 7px;
}

.plan-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.plan-head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.plan-dir-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
}

.plan-dir-pill.is-long {
  background: #F0FDF4;
  color: #15803D;
}

.plan-dir-pill.is-short {
  background: #FEF2F2;
  color: #B91C1C;
}

.plan-symbol {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.plan-status-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 5px;
  background: #EFF6FF;
  color: #1D4ED8;
}

.plan-status-pill.is-order_resting {
  background: #D97706;
  color: #FFFFFF;
}

.plan-status-pill.is-in_position,
.plan-status-pill.is-tp1_hit {
  background: #16A34A;
  color: #FFFFFF;
}

.plan-status-pill.is-paused {
  background: #FEF3C7;
  color: #B45309;
}

.plan-status-pill.is-invalidated,
.plan-status-pill.is-voided,
.plan-status-pill.is-expired {
  background: #F1F5F9;
  color: #64748B;
}

.confirm-mode-pill {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 5px;
  background: #F5F3FF;
  border: 1px solid #DDD6FE;
  color: #6D28D9;
}

.defer-pill {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 5px;
  background: #EEF2FF;
  border: 1px solid #C7D2FE;
  color: #4338CA;
  font-variant-numeric: tabular-nums;
}

.rr-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F8FAFC;
  border: 1px solid var(--color-border);
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
}

.plan-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.mini-op-btn {
  padding: 2px 6px !important;
  height: auto !important;
  font-size: 11.5px !important;
}

.plan-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.plan-subhead-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.goal-role-chip {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: #EEF2FF;
  color: #4338CA;
}

.plan-econ-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 5px 8px;
  border-radius: 6px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  font-size: 11px;
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
}

.goal-contrib-pill {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #ECFDF5;
  color: #047857;
}

.goal-contrib-pill.is-tiny {
  background: #FEF3C7;
  color: #B45309;
}

.plan-scenario {
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dist-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  font-variant-numeric: tabular-nums;
}

.dist-badge.is-normal {
  background: #F1F5F9;
  color: #475569;
}

.dist-badge.is-near {
  background: #FFFBEB;
  color: #D97706;
}

.dist-badge.is-hit {
  background: #EFF6FF;
  color: #1D4ED8;
}

.resting-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 5px 9px;
  border-radius: 6px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  font-size: 11.5px;
  color: #92400E;
  font-variant-numeric: tabular-nums;
}

.resting-badge {
  background: #D97706;
  color: #FFFFFF;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}

.resting-oid {
  margin-left: auto;
  color: #B45309;
  font-size: 11px;
}

.missed-inline-strip {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  font-size: 11px;
  line-height: 1.4;
  color: #92400E;
}

.missed-inline-strip.is-critical {
  background: #FEF2F2;
  border-color: #FECACA;
  color: #991B1B;
}

.missed-inline-badge {
  flex-shrink: 0;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #D97706;
  color: #FFFFFF;
}

.missed-inline-strip.is-critical .missed-inline-badge {
  background: #DC2626;
}

.missed-inline-text {
  word-break: break-word;
}

/* 可视化价位标尺 */
.ladder-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ladder-track {
  position: relative;
  height: 7px;
  border-radius: 999px;
  background: #F1F5F9;
  overflow: visible;
}

.ladder-seg {
  position: absolute;
  top: 1px;
  height: 5px;
  border-radius: 999px;
}

.ladder-seg--risk {
  background: rgba(239, 68, 68, 0.25);
}

.ladder-seg--reward {
  background: rgba(16, 185, 129, 0.28);
}

.ladder-zone {
  position: absolute;
  top: 0;
  height: 7px;
  border-radius: 3px;
  background: #2563EB;
  opacity: 0.78;
}

.ladder-tick {
  position: absolute;
  top: -1px;
  width: 2px;
  height: 9px;
  border-radius: 1px;
  transform: translateX(-50%);
}

.ladder-tick--tp1 {
  background: #059669;
}

.ladder-pin {
  position: absolute;
  top: 50%;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #0F172A;
  border: 2px solid #FFFFFF;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.45);
  transform: translate(-50%, -50%);
  z-index: 2;
}

.ladder-labels {
  display: flex;
  justify-content: space-between;
  font-size: 10.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.ll-mid {
  color: #1D4ED8;
  font-weight: 600;
}

/* 4格价位矩阵 */
.price-matrix {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
}

.price-matrix.is-compact {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
  padding: 7px 9px;
}

.pm-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pm-label {
  font-size: 10.5px;
  color: var(--color-text-muted);
}

.pm-val {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.be-chip {
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  background: #DCFCE7;
  color: #15803D;
  margin-left: 3px;
}

.meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 11.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.meta-row b {
  color: var(--color-text-secondary);
  font-weight: 600;
}

.meta-exp {
  margin-left: auto;
}

.plan-thesis {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--color-text-secondary);
}

.plan-thesis.is-clamped {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  cursor: pointer;
}

.plan-status-reason {
  font-size: 11.5px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  color: var(--color-text-secondary);
}

.plan-foot {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: var(--color-text-muted);
  padding-top: 4px;
  border-top: 1px dashed var(--color-border-light);
}

.text-profit {
  color: #16A34A;
}

.text-loss {
  color: #DC2626;
}

.sniper-grade-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  white-space: nowrap;
}

.sniper-grade-chip.is-with_macro {
  background: rgba(22, 163, 74, 0.12);
  color: #15803D;
}

.sniper-grade-chip.is-range_boundary {
  background: rgba(217, 119, 6, 0.12);
  color: #B45309;
}

.sniper-grade-chip.is-counter_macro {
  background: rgba(147, 51, 234, 0.12);
  color: #7E22CE;
}
</style>
