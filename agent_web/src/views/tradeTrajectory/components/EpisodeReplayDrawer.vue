<template>
  <el-drawer
    :model-value="modelValue"
    title="交易回合 K 线回放"
    size="780px"
    destroy-on-close
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div v-if="episode" class="ep-drawer-body">
      <!-- 回合摘要卡 -->
      <section class="ep-summary">
        <div class="ep-top">
          <div class="ep-title-group">
            <span class="ep-symbol">{{ episode.symbol }}</span>
            <span class="dir-badge" :class="episode.direction === 'long' ? 'is-long' : 'is-short'">
              {{ episode.direction === 'long' ? '做多回合' : '做空回合' }}
            </span>
            <span class="status-badge" :class="episode.status === 'closed' ? 'is-closed' : 'is-open'">
              {{ episode.status === 'closed' ? '已平仓' : '持仓中' }}
            </span>
            <span class="meta-text">{{ episode.accountRemark }}</span>
          </div>
          <div class="ep-pnl" :class="pnlClass(episode.realizedPnl)">
            {{ formatSignedMoney(episode.realizedPnl) }}
            <span v-if="episode.returnRate !== null" class="ep-ret">
              ({{ episode.returnRate > 0 ? '+' : '' }}{{ episode.returnRate.toFixed(2) }}%)
            </span>
          </div>
        </div>

        <div class="ep-grid">
          <div class="ep-cell">
            <span class="c-label">入场均价</span>
            <span class="c-val">{{ episode.entryAvgPrice ? formatNumber(episode.entryAvgPrice) : '-' }}</span>
          </div>
          <div class="ep-cell">
            <span class="c-label">出场均价</span>
            <span class="c-val">{{ episode.exitAvgPrice ? formatNumber(episode.exitAvgPrice) : '-' }}</span>
          </div>
          <div class="ep-cell">
            <span class="c-label">最大持仓</span>
            <span class="c-val">{{ formatNumber(episode.maxPositionQty) }}</span>
          </div>
          <div class="ep-cell">
            <span class="c-label">持仓时长</span>
            <span class="c-val">{{ formatHoldDuration(episode.holdSeconds) }}</span>
          </div>
          <div class="ep-cell">
            <span class="c-label">合计手续费</span>
            <span class="c-val">{{ formatNumber(episode.feeTotal) }} {{ episode.feeCcy || '' }}</span>
          </div>
        </div>
      </section>

      <!-- 全回合 K 线回放 -->
      <TradeKlineReplayChart :trade-ids="episodeTradeIds" :height="340" />

      <!-- 回合内逐笔成交清单 -->
      <section class="legs-section">
        <div class="legs-head">
          <h4>回合子成交明细（{{ episode.trades.length }} 笔）</h4>
          <span class="legs-sub">已复盘 {{ episode.reviewedCount }} / {{ episode.trades.length }}</span>
        </div>

        <div class="legs-list">
          <div v-for="t in episode.trades" :key="t.id" class="leg-row">
            <div class="leg-main">
              <span class="leg-time">{{ formatDateTime(t.executedAt) }}</span>
              <span class="leg-action" :class="actionTone(t.action)">{{ actionLabel(t.action) }}</span>
              <span class="leg-num">价 {{ formatNumber(t.price) }}</span>
              <span class="leg-num">量 {{ formatNumber(t.quantity) }}</span>
              <span class="leg-pnl" :class="pnlClass(t.realizedPnl)">
                {{ formatSignedMoney(t.realizedPnl) }}
              </span>
            </div>
            <div class="leg-ops">
              <span v-if="t.reviewed" class="leg-reviewed">已复盘</span>
              <el-button size="small" link type="primary" @click="$emit('review-trade', t)">
                {{ t.reviewed ? '编辑复盘' : '写复盘' }}
              </el-button>
            </div>
          </div>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import TradeKlineReplayChart from './TradeKlineReplayChart.vue'
import type { TradeEpisodeItem, TradeTrajectoryItem } from '@/api/tradeTrajectory'

const props = defineProps<{
  modelValue: boolean
  episode: TradeEpisodeItem | null
}>()

defineEmits<{
  'update:modelValue': [value: boolean]
  'review-trade': [trade: TradeTrajectoryItem]
}>()

const episodeTradeIds = computed(() => (props.episode?.trades || []).map((t) => t.id))

function actionLabel(action: string): string {
  const map: Record<string, string> = {
    open_long: '开多',
    close_long: '平多',
    open_short: '开空',
    close_short: '平空',
    buy: '买入',
    sell: '卖出',
  }
  return map[action] || action
}

function actionTone(action: string): string {
  return action === 'open_long' || action === 'buy' || action === 'close_short' ? 'is-long' : 'is-short'
}

function pnlClass(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return 'is-flat'
  return n > 0 ? 'is-profit' : 'is-loss'
}

function formatNumber(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === '') return '-'
  const n = Number(val)
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 6 }) : String(val)
}

function formatSignedMoney(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return '0.00'
  return `${n > 0 ? '+' : ''}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
}

function formatHoldDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '持仓中'
  if (seconds < 60) return `${seconds} 秒`
  const mins = Math.floor(seconds / 60)
  if (mins < 60) return `${mins} 分钟`
  const hours = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hours < 24) return remMins > 0 ? `${hours} 小时 ${remMins} 分` : `${hours} 小时`
  const days = Math.floor(hours / 24)
  const remHours = hours % 24
  return remHours > 0 ? `${days} 天 ${remHours} 小时` : `${days} 天`
}

function formatDateTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}
</script>

<style scoped>
.ep-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ep-summary {
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 16px;
}

.ep-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.ep-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ep-symbol {
  font-size: 17px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.dir-badge,
.status-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.dir-badge.is-long {
  color: var(--color-profit);
  background: var(--color-profit-bg);
  border: 1px solid var(--color-profit-border);
}

.dir-badge.is-short {
  color: var(--color-loss);
  background: var(--color-loss-bg);
  border: 1px solid var(--color-loss-border);
}

.status-badge.is-closed {
  color: var(--color-text-secondary);
  background: #FFFFFF;
  border: 1px solid var(--color-border);
}

.status-badge.is-open {
  color: var(--color-primary);
  background: var(--color-info-bg);
  border: 1px solid var(--color-info-border);
}

.meta-text {
  font-size: 12px;
  color: var(--color-text-muted);
}

.ep-pnl {
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.ep-pnl.is-profit { color: var(--color-profit); }
.ep-pnl.is-loss { color: var(--color-loss); }
.ep-pnl.is-flat { color: var(--color-text-muted); }

.ep-ret {
  font-size: 13px;
  font-weight: 600;
  margin-left: 4px;
}

.ep-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--color-border);
}

.ep-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.c-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.c-val {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.legs-section {
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 14px 16px;
  background: #FFFFFF;
}

.legs-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.legs-head h4 {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.legs-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.legs-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.leg-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
}

.leg-main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.leg-time {
  color: var(--color-text-muted);
}

.leg-action {
  font-weight: 600;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
}

.leg-action.is-long {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.leg-action.is-short {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.leg-num {
  color: var(--color-text-primary);
  font-weight: 500;
}

.leg-pnl {
  font-weight: 700;
}

.leg-pnl.is-profit { color: var(--color-profit); }
.leg-pnl.is-loss { color: var(--color-loss); }
.leg-pnl.is-flat { color: var(--color-text-muted); }

.leg-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

.leg-reviewed {
  font-size: 11px;
  color: var(--color-primary);
  background: var(--color-info-bg);
  padding: 1px 7px;
  border-radius: var(--radius-full);
}
</style>
