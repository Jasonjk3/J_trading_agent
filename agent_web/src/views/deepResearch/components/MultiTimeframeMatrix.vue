<template>
  <div class="side-intel-stack">
    <!-- 多周期共振矩阵 -->
    <section class="panel-card">
      <div class="card-head">
        <h4>多周期共振矩阵</h4>
        <span class="head-hint">点击行联动切换 K 线</span>
      </div>

      <div class="tf-list">
        <div
          v-for="row in timeframes"
          :key="row.timeframe"
          class="tf-row"
          :class="{ 'is-active': row.timeframe === activeTimeframe }"
          @click="$emit('select-timeframe', row.timeframe)"
        >
          <div class="tf-top">
            <div class="tf-name-wrap">
              <span class="tf-code">{{ row.timeframe.toUpperCase() }}</span>
              <span class="tf-label">{{ row.label }}</span>
            </div>
            <span class="bias-pill" :class="biasClass(row.bias)">
              {{ biasLabel(row.bias) }}
            </span>
          </div>

          <div class="tf-metrics">
            <span>RSI <strong>{{ row.rsi14.toFixed(1) }}</strong></span>
            <span>ATR <strong>{{ row.atrPct.toFixed(2) }}%</strong></span>
            <span>{{ row.bbPosition }}</span>
          </div>

          <p class="tf-signal">{{ row.keySignal }}</p>
        </div>
      </div>
    </section>

    <!-- 衍生品与资金面微观情绪 -->
    <section v-if="derivatives" class="panel-card">
      <div class="card-head">
        <h4>衍生品与资金情绪</h4>
        <span class="funding-tag" :class="fundingToneClass(derivatives.fundingState)">
          {{ fundingStateLabel(derivatives.fundingState) }}
        </span>
      </div>

      <div class="deriv-grid">
        <div class="deriv-cell">
          <span class="d-label">资金费率</span>
          <span class="d-val" :class="derivatives.fundingRatePct > 0.025 ? 'is-warn' : ''">
            {{ (derivatives.fundingRatePct >= 0 ? '+' : '') + derivatives.fundingRatePct.toFixed(4) }}%
          </span>
          <span class="d-sub">年化 {{ derivatives.fundingAnnualizedPct.toFixed(1) }}%</span>
        </div>

        <div class="deriv-cell">
          <span class="d-label">合约持仓量 (OI)</span>
          <span class="d-val">{{ formatUsdCompact(derivatives.openInterestUsd) }}</span>
          <span
            class="d-sub"
            :class="derivatives.openInterestChange24hPct >= 0 ? 'is-up' : 'is-down'"
          >
            24h {{ derivatives.openInterestChange24hPct >= 0 ? '+' : '' }}{{ derivatives.openInterestChange24hPct.toFixed(2) }}%
          </span>
        </div>
      </div>

      <!-- 多空账户占比条 -->
      <div class="ratio-block">
        <div class="ratio-head">
          <span>全网多空账户比</span>
          <span class="ratio-nums">
            <em class="is-up">多 {{ derivatives.longAccountPct.toFixed(1) }}%</em> /
            <em class="is-down">空 {{ derivatives.shortAccountPct.toFixed(1) }}%</em>
          </span>
        </div>
        <div class="dual-bar">
          <div class="bar-long" :style="{ width: `${derivatives.longAccountPct}%` }" />
          <div class="bar-short" :style="{ width: `${derivatives.shortAccountPct}%` }" />
        </div>
      </div>

      <!-- 盘口买卖深度比 -->
      <div class="ratio-block">
        <div class="ratio-head">
          <span>盘口买卖深度比（基差 {{ derivatives.basisPct >= 0 ? '+' : '' }}{{ derivatives.basisPct.toFixed(2) }}%）</span>
          <span class="ratio-nums">买盘 {{ derivatives.orderbookBidPct.toFixed(1) }}%</span>
        </div>
        <div class="dual-bar">
          <div class="bar-bid" :style="{ width: `${derivatives.orderbookBidPct}%` }" />
          <div class="bar-ask" :style="{ width: `${100 - derivatives.orderbookBidPct}%` }" />
        </div>
      </div>

      <p class="deriv-summary">{{ derivatives.summary }}</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import type {
  DerivativesSentiment,
  ResearchBias,
  ResearchTimeframe,
  TimeframeResonanceItem,
} from '@/api/deepResearch'

defineProps<{
  timeframes: TimeframeResonanceItem[]
  activeTimeframe: ResearchTimeframe
  derivatives: DerivativesSentiment | null
}>()

defineEmits<{
  'select-timeframe': [tf: ResearchTimeframe]
}>()

function biasLabel(bias: ResearchBias): string {
  const map: Record<ResearchBias, string> = {
    strong_bullish: '强烈看多',
    bullish: '偏多',
    neutral: '震荡中性',
    bearish: '偏空',
    strong_bearish: '强烈看空',
  }
  return map[bias]
}

function biasClass(bias: ResearchBias): string {
  if (bias === 'strong_bullish' || bias === 'bullish') return 'is-bull'
  if (bias === 'strong_bearish' || bias === 'bearish') return 'is-bear'
  return 'is-neutral'
}

function fundingStateLabel(state: DerivativesSentiment['fundingState']): string {
  if (state === 'overheated') return '多头偏拥挤'
  if (state === 'negative') return '空头付费'
  return '费率健康'
}

function fundingToneClass(state: DerivativesSentiment['fundingState']): string {
  if (state === 'overheated') return 'is-warn'
  if (state === 'negative') return 'is-info'
  return 'is-ok'
}

function formatUsdCompact(val: number): string {
  if (val >= 1e9) return `$${(val / 1e9).toFixed(2)}B`
  if (val >= 1e6) return `$${(val / 1e6).toFixed(1)}M`
  return `$${val.toLocaleString('en-US')}`
}
</script>

<style scoped>
.side-intel-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.panel-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 14px 16px;
  box-shadow: var(--shadow-card);
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.card-head h4 {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.head-hint {
  font-size: 11px;
  color: var(--color-text-muted);
}

.tf-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tf-row {
  padding: 9px 11px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-light);
  background: var(--color-bg-secondary);
  cursor: pointer;
  transition: all var(--transition-fast);
}

.tf-row:hover {
  border-color: var(--color-border-strong);
}

.tf-row.is-active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
}

.tf-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.tf-name-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tf-code {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-text-primary);
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  padding: 1px 6px;
  border-radius: var(--radius-xs);
}

.tf-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.bias-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: var(--radius-full);
}

.bias-pill.is-bull {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.bias-pill.is-bear {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.bias-pill.is-neutral {
  color: var(--color-text-secondary);
  background: var(--color-bg-hover);
}

.tf-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  margin-bottom: 4px;
}

.tf-metrics strong {
  color: var(--color-text-primary);
}

.tf-signal {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.45;
}

/* Derivatives */
.funding-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.funding-tag.is-ok {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.funding-tag.is-warn {
  color: var(--color-warning);
  background: var(--color-warning-bg);
}

.funding-tag.is-info {
  color: var(--color-primary);
  background: var(--color-info-bg);
}

.deriv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}

.deriv-cell {
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-md);
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.d-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.d-val {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.d-val.is-warn {
  color: var(--color-warning);
}

.d-sub {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.is-up { color: var(--color-profit); font-style: normal; }
.is-down { color: var(--color-loss); font-style: normal; }

.ratio-block {
  margin-bottom: 10px;
}

.ratio-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--color-text-muted);
  margin-bottom: 4px;
}

.ratio-nums {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.dual-bar {
  display: flex;
  height: 7px;
  border-radius: var(--radius-full);
  overflow: hidden;
  background: var(--color-bg-hover);
}

.bar-long,
.bar-bid {
  background: var(--color-profit);
}

.bar-short,
.bar-ask {
  background: var(--color-loss);
}

.deriv-summary {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}
</style>
