<template>
  <div class="bt-war-room">
    <!-- 1. 完成态：直接呈现完整版 CIO 战报（含历史版本演进、全部复盘、沉淀纪律） -->
    <BacktestPlaybookPanel
      v-if="hasCompletedHistory"
      :statistics="completedStatistics!"
    />

    <!-- 2. 运行态 / 中断态：实时 CIO 作战室 -->
    <template v-else-if="livePlaybook">
      <!-- 顶部资金与执行护栏概览 -->
      <section class="wr-card wr-overview">
        <div class="wr-overview__top">
          <div class="wr-title-row">
            <h3 class="wr-title">CIO 实时作战室</h3>
            <el-tag type="primary" effect="dark" size="small">
              {{ livePlaybook.version > 0 ? `v${livePlaybook.version}` : '初始化中' }}
            </el-tag>
            <el-tag
              v-if="livePlaybook.capitalPosture"
              :type="postureTagType(livePlaybook.capitalPosture)"
              size="small"
              effect="light"
            >
              {{ postureLabel(livePlaybook.capitalPosture) }}
            </el-tag>
            <el-tag size="small" type="success" effect="plain">
              {{ livePlaybook.postConfirmOrderStyle === 'maker_pullback' ? 'Maker 回抽限价' : '市价执行' }}
            </el-tag>
            <el-tag v-if="livePlaybook.freezeTacticalReplanInPosition" size="small" type="info" effect="plain">
              持仓期冻结重规划
            </el-tag>
            <el-tag v-if="livePlaybook.requireCandleCloseForPositionGuard" size="small" type="info" effect="plain">
              收盘确认护栏
            </el-tag>
          </div>
          <span v-if="livePlaybook.asOf" class="wr-meta mono">
            计划时间 {{ formatTime(livePlaybook.asOf) }}
          </span>
        </div>

        <div class="wr-kpi-grid">
          <div class="wr-kpi">
            <span class="wr-kpi-label">本地零 Token 守望</span>
            <strong class="wr-kpi-val mono">
              {{ livePlaybook.barsEvaluated }} 根 · LLM {{ livePlaybook.llmCallsMade }} 次
            </strong>
            <span class="wr-kpi-sub text-profit">
              节省 {{ livePlaybook.savedRatioPct.toFixed(1) }}% Token 调用
            </span>
          </div>
          <div class="wr-kpi">
            <span class="wr-kpi-label">盈利目标进度</span>
            <strong class="wr-kpi-val mono">
              {{ Number(livePlaybook.goalProgressPct ?? 0).toFixed(1) }}%
            </strong>
            <span class="wr-kpi-sub mono">
              {{ formatSigned(livePlaybook.currentProfitUsdt ?? 0) }} / {{ Number(livePlaybook.targetProfitUsdt ?? 0).toFixed(2) }} U
            </span>
          </div>
          <div class="wr-kpi">
            <span class="wr-kpi-label">风控红线</span>
            <strong class="wr-kpi-val mono">
              单笔风险 {{ Number(livePlaybook.maxSingleTradeRiskPct ?? 0).toFixed(2) }}%
            </strong>
            <span class="wr-kpi-sub mono">
              现金留存 {{ Number(livePlaybook.cashReservePct ?? 0).toFixed(0) }}% · 回撤 {{ Number(livePlaybook.drawdownPct ?? 0).toFixed(2) }}%
            </span>
          </div>
          <div class="wr-kpi">
            <span class="wr-kpi-label">计划演进与复盘</span>
            <strong class="wr-kpi-val mono">
              {{ livePlaybook.playbookRevisions }} 版 · {{ livePlaybook.postMortemsCount ?? 0 }} 笔复盘
            </strong>
            <span class="wr-kpi-sub">
              {{ livePlaybook.triggerReason || '按计划节拍运行中' }}
            </span>
          </div>
        </div>
      </section>

      <!-- 战略视野 + 战术研判 -->
      <div class="wr-two-col">
        <section class="wr-card">
          <div class="wr-card-head">
            <h4>战略视野</h4>
            <el-tag
              v-if="livePlaybook.strategicBias"
              :type="biasTagType(livePlaybook.strategicBias)"
              size="small"
            >
              {{ biasLabel(livePlaybook.strategicBias) }}
            </el-tag>
          </div>
          <p class="wr-body-text">
            {{ livePlaybook.macroNarrative || '等待 CIO 产出战略级宏观叙述...' }}
          </p>
          <div class="wr-meta-chips">
            <span v-if="livePlaybook.strategicTargetRange" class="meta-chip">
              目标区间 {{ livePlaybook.strategicTargetRange }}
            </span>
            <span v-if="livePlaybook.falsificationPrice" class="meta-chip is-danger">
              战略证伪线 {{ formatPx(livePlaybook.falsificationPrice) }}
            </span>
          </div>
          <div v-if="(livePlaybook.keySupports?.length || 0) + (livePlaybook.keyResistances?.length || 0) > 0" class="levels-row">
            <div v-if="livePlaybook.keySupports?.length" class="level-group">
              <span class="lg-label">关键支撑</span>
              <span v-for="s in livePlaybook.keySupports" :key="s" class="lg-pill is-sup mono">
                {{ formatPx(s) }}
              </span>
            </div>
            <div v-if="livePlaybook.keyResistances?.length" class="level-group">
              <span class="lg-label">关键阻力</span>
              <span v-for="r in livePlaybook.keyResistances" :key="r" class="lg-pill is-res mono">
                {{ formatPx(r) }}
              </span>
            </div>
          </div>
        </section>

        <section class="wr-card">
          <div class="wr-card-head">
            <h4>战术研判</h4>
            <el-tag v-if="livePlaybook.tacticalRegime" size="small" type="info">
              {{ regimeLabel(livePlaybook.tacticalRegime) }}
            </el-tag>
          </div>
          <p class="wr-body-text">
            {{ livePlaybook.tacticalSummary || '等待 CIO 生成当前周期战术计划...' }}
          </p>
          <p v-if="livePlaybook.revisionSummary" class="wr-sub-note">
            <strong>本版修订：</strong>{{ livePlaybook.revisionSummary }}
          </p>
          <p v-if="livePlaybook.invalidationNarrative" class="wr-sub-note">
            <strong>失效条件：</strong>{{ livePlaybook.invalidationNarrative }}
          </p>
        </section>
      </div>

      <!-- 行动计划全量卡片 -->
      <section class="wr-card">
        <div class="wr-card-head">
          <h4>当前行动计划 ({{ livePlaybook.actionPlans?.length ?? 0 }})</h4>
          <span class="wr-hint">点击卡片可跳回交易台并定位到对应标的 K 线</span>
        </div>
        <div v-if="livePlaybook.actionPlans?.length" class="wr-plan-grid">
          <article
            v-for="plan in livePlaybook.actionPlans"
            :key="plan.plan_id"
            class="wr-plan-card"
            @click="$emit('focus-symbol-on-desk', plan.symbol)"
          >
            <div class="wpc-head">
              <div class="wpc-title">
                <strong>{{ plan.symbol }}</strong>
                <span class="dir-tag" :class="plan.direction === 'long' ? 'is-long' : 'is-short'">
                  {{ plan.direction === 'long' ? '做多' : '做空' }}
                </span>
                <span v-if="plan.requested_leverage" class="mono wpc-lev">{{ plan.requested_leverage }}x</span>
              </div>
              <el-tag size="small" :type="planStatusTagType(plan.status)">
                {{ planStatusLabel(plan.status) }}
              </el-tag>
            </div>
            <div v-if="plan.scenario_name" class="wpc-scenario">{{ plan.scenario_name }}</div>
            <div class="wpc-levels mono">
              <span>入场 {{ formatPx(plan.entry_zone_low) }} - {{ formatPx(plan.entry_zone_high) }}</span>
              <span v-if="plan.resting_order_price" class="text-warn">Maker挂单 {{ formatPx(plan.resting_order_price) }}</span>
              <span v-if="plan.entry_price" class="text-primary">均价 {{ formatPx(plan.entry_price) }}</span>
              <span class="text-loss">{{ plan.breakeven_moved ? '保本SL' : 'SL' }} {{ formatPx(plan.stop_loss_price) }}</span>
              <span v-if="plan.tp1_price" class="text-profit">TP1 {{ formatPx(plan.tp1_price) }}</span>
              <span v-if="plan.tp2_price" class="text-profit">TP2 {{ formatPx(plan.tp2_price) }}</span>
              <span v-if="plan.tp3_price" class="text-profit">TP3 {{ formatPx(plan.tp3_price) }}</span>
              <span v-if="plan.scale_in_steps_count">滚仓 {{ plan.scale_in_count ?? 0 }}/{{ plan.scale_in_steps_count }}</span>
            </div>
            <p v-if="plan.thesis || plan.status_reason" class="wpc-thesis">
              {{ plan.thesis || plan.status_reason }}
            </p>
          </article>
        </div>
        <el-empty v-else description="当前版本暂无行动计划" :image-size="48" />
      </section>

      <!-- 唤醒哨兵 & 平仓复盘 & 引擎事件 -->
      <div class="wr-two-col">
        <section class="wr-card">
          <div class="wr-card-head">
            <h4>平仓自动复盘 ({{ livePlaybook.recentPostMortems?.length ?? 0 }})</h4>
          </div>
          <div v-if="livePlaybook.recentPostMortems?.length" class="wr-list">
            <div
              v-for="pm in livePlaybook.recentPostMortems"
              :key="pm.review_id"
              class="wr-list-item"
            >
              <div class="wli-top">
                <strong :class="pm.realized_pnl >= 0 ? 'text-profit' : 'text-loss'">
                  {{ pm.symbol }} {{ pm.side === 'long' ? '做多' : '做空' }}
                  {{ pm.realized_pnl >= 0 ? '+' : '' }}{{ Number(pm.realized_pnl).toFixed(2) }} USDT
                </strong>
                <span class="mono wli-meta">纪律 {{ pm.discipline_score }}/5</span>
              </div>
              <p class="wli-body">{{ pm.summary || '-' }}</p>
              <p v-if="pm.improvement_action" class="wli-sub">
                改进：{{ pm.improvement_action }}
              </p>
            </div>
          </div>
          <el-empty v-else description="本轮回测尚未产生已平仓复盘" :image-size="44" />
        </section>

        <section class="wr-card">
          <div class="wr-card-head">
            <h4>最近 CIO 引擎事件 ({{ livePlaybook.recentEvents?.length ?? 0 }})</h4>
          </div>
          <div v-if="livePlaybook.recentEvents?.length" class="wr-list">
            <div
              v-for="(ev, idx) in livePlaybook.recentEvents"
              :key="idx"
              class="wr-list-item"
            >
              <div class="wli-top">
                <el-tag size="small" effect="plain">{{ formatEventType(String(ev.type || '')) }}</el-tag>
                <span class="mono wli-meta">{{ formatTime(String(ev.timestamp || '')) }}</span>
              </div>
              <p class="wli-body">{{ String(ev.reason || ev.symbol || ev.plan_id || '-') }}</p>
            </div>
          </div>
          <el-empty v-else description="暂无引擎事件" :image-size="44" />
        </section>
      </div>
    </template>

    <el-empty v-else description="当前回测未启用 CIO Playbook 计划驱动引擎" :image-size="60" />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import BacktestPlaybookPanel from './BacktestPlaybookPanel.vue'
import type { BacktestLivePlaybookPreview, BacktestStatistics } from '@/api/backtest'

const props = defineProps<{
  livePlaybook?: BacktestLivePlaybookPreview | null
  completedStatistics?: BacktestStatistics | null
}>()

defineEmits<{
  'focus-symbol-on-desk': [symbol: string]
}>()

const hasCompletedHistory = computed(() => {
  const s = props.completedStatistics
  if (!s) return false
  return Boolean(
    (s.playbookHistory && s.playbookHistory.length > 0) ||
      (s.postMortems && s.postMortems.length > 0) ||
      s.playbookSummary?.enabled,
  )
})

function formatPx(val?: number | null): string {
  if (val == null || !Number.isFinite(Number(val))) return '—'
  return Number(val).toLocaleString('en-US', { maximumFractionDigits: 4 })
}

function formatSigned(val: number): string {
  const n = Number(val) || 0
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}`
}

function formatTime(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16)
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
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
  if (p === 'defensive_drawdown') return 'danger'
  if (p === 'profit_protection') return 'warning'
  if (p === 'goal_achieved') return 'success'
  return 'info'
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
.bt-war-room {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.wr-card {
  background: var(--color-bg-card, #FFFFFF);
  border: 1px solid var(--color-border, #E2E8F0);
  border-radius: 12px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.wr-overview__top,
.wr-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.wr-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.wr-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: #0F172A;
}

.wr-card-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: #0F172A;
}

.wr-meta,
.wr-hint {
  font-size: 12px;
  color: #64748B;
}

.wr-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.wr-kpi {
  padding: 12px 14px;
  border-radius: 9px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wr-kpi-label {
  font-size: 11.5px;
  color: #64748B;
}

.wr-kpi-val {
  font-size: 15px;
  color: #0F172A;
}

.wr-kpi-sub {
  font-size: 11.5px;
  color: #64748B;
}

.wr-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.wr-body-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: #334155;
  white-space: pre-wrap;
}

.wr-sub-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: #475569;
  padding: 8px 10px;
  border-radius: 7px;
  background: #F8FAFC;
}

.wr-meta-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-chip {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 5px;
  background: #EFF6FF;
  color: #1D4ED8;
  font-weight: 600;
}

.meta-chip.is-danger {
  background: #FEF2F2;
  color: #DC2626;
}

.levels-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.level-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.lg-label {
  font-size: 11px;
  color: #64748B;
  font-weight: 600;
}

.lg-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 4px;
}

.lg-pill.is-sup {
  background: #E0F2FE;
  color: #0369A1;
}

.lg-pill.is-res {
  background: #F3E8FF;
  color: #7E22CE;
}

.wr-plan-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 12px;
}

.wr-plan-card {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #E2E8F0;
  background: #FAFCFF;
  cursor: pointer;
  transition: all 0.14s ease;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wr-plan-card:hover {
  border-color: #93C5FD;
  box-shadow: 0 3px 10px rgba(37, 99, 235, 0.08);
}

.wpc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wpc-title {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dir-tag {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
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

.wpc-lev {
  font-size: 11px;
  color: #64748B;
}

.wpc-scenario {
  font-size: 12.5px;
  font-weight: 600;
  color: #1E293B;
}

.wpc-levels {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 12px;
  color: #334155;
}

.wpc-thesis {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: #64748B;
}

.wr-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wr-list-item {
  padding: 10px 12px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wli-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
}

.wli-meta {
  font-size: 11px;
  color: #94A3B8;
}

.wli-body {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: #334155;
}

.wli-sub {
  margin: 0;
  font-size: 11.5px;
  color: #2563EB;
}

.text-profit { color: #16A34A; }
.text-loss { color: #DC2626; }
.text-warn { color: #D97706; }
.text-primary { color: #2563EB; }

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 960px) {
  .wr-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .wr-two-col {
    grid-template-columns: 1fr;
  }
}
</style>
