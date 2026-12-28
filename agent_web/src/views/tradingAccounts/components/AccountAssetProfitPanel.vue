<template>
  <section class="overview-grid" aria-label="资产余额与近期收益">
    <!-- 左侧：账户余额与币种明细 -->
    <div class="panel-card">
      <div class="panel-head">
        <div class="head-left">
          <h3>账户余额</h3>
          <span class="panel-sub">{{ scopeLabel }}</span>
        </div>
        <div class="head-right">
          <span v-if="activeAccountMeta" class="meta-chip">{{ activeAccountMeta }}</span>
          <span v-if="summary.environment" class="env-badge" :class="summary.environment">
            {{ summary.environment === 'sandbox' ? '模拟盘' : '实盘' }}
          </span>
        </div>
      </div>

      <div class="metric-strip">
        <div class="metric-cell primary">
          <span>总资产折合</span>
          <strong>{{ money(summary.totalEqUsd) }} <small>USD</small></strong>
        </div>
        <div class="metric-cell">
          <span>可用余额</span>
          <strong>{{ money(summary.totalAvailableUsd) }} <small>USD</small></strong>
        </div>
        <div class="metric-cell">
          <span>冻结 / 占用</span>
          <strong>{{ money(summary.totalFrozenUsd) }} <small>USD</small></strong>
        </div>
        <div class="metric-cell">
          <span>未实现盈亏</span>
          <strong :class="pnlClass(summary.totalUnrealizedPnl)">{{ signed(summary.totalUnrealizedPnl) }} <small>USD</small></strong>
        </div>
      </div>

      <div class="balance-table-wrap">
        <el-table
          :data="balances"
          size="small"
          max-height="196"
          empty-text="暂无可用币种余额明细"
        >
          <el-table-column prop="currency" label="币种" min-width="96">
            <template #default="{ row }">
              <span class="currency-cell">{{ row.currency }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="total" label="总额" min-width="92" align="right">
            <template #default="{ row }">{{ quantity(row.total) }}</template>
          </el-table-column>
          <el-table-column prop="available" label="可用" min-width="92" align="right">
            <template #default="{ row }">{{ quantity(row.available) }}</template>
          </el-table-column>
          <el-table-column prop="frozen" label="冻结" min-width="76" align="right">
            <template #default="{ row }">{{ quantity(row.frozen) }}</template>
          </el-table-column>
          <el-table-column prop="eqUsd" label="折合 (USD)" min-width="104" align="right">
            <template #default="{ row }">{{ money(row.eqUsd) }}</template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- 右侧：近期收益与趋势 -->
    <div class="panel-card">
      <div class="panel-head">
        <div class="head-left">
          <div class="title-with-tip">
            <h3>近期收益（近 {{ days }} 天）</h3>
            <el-tooltip
              content="近期收益基于交易所返回的历史平仓记录统计，不含出入金变动"
              placement="top"
            >
              <el-icon class="tip-icon"><InfoFilled /></el-icon>
            </el-tooltip>
          </div>
          <span class="panel-sub">{{ dateRangeLabel }}</span>
        </div>
        <el-radio-group
          :model-value="period"
          size="small"
          @update:model-value="$emit('update:period', $event as 'day' | 'week')"
        >
          <el-radio-button value="day">按日</el-radio-button>
          <el-radio-button value="week">按周</el-radio-button>
        </el-radio-group>
      </div>

      <div class="metric-strip">
        <div class="metric-cell primary">
          <span>区间净收益</span>
          <strong :class="pnlClass(summary.recentNetProfit)">{{ signed(summary.recentNetProfit) }} <small>USD</small></strong>
        </div>
        <div class="metric-cell">
          <span>总手续费</span>
          <strong>{{ money(summary.recentTotalFee) }} <small>USD</small></strong>
        </div>
        <div class="metric-cell">
          <span>平仓笔数</span>
          <strong>{{ summary.recentTradeCount }} <small>笔</small></strong>
        </div>
        <div class="metric-cell">
          <span>胜率</span>
          <strong>{{ summary.winRate != null ? `${summary.winRate}%` : '—' }}</strong>
        </div>
      </div>

      <div ref="chartRef" class="trend-chart"></div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import type { WalletBalanceItem } from '@/api/analytics'
import type {
  TradingAccountProfitTrendPoint,
  TradingAccountSummary,
} from '@/api/tradingAccounts'

const props = defineProps<{
  summary: TradingAccountSummary
  balances: WalletBalanceItem[]
  points: TradingAccountProfitTrendPoint[]
  days: number
  from: string
  to: string
  period: 'day' | 'week'
  scopeLabel: string
  activeAccountMeta?: string
}>()

defineEmits<{
  (e: 'update:period', value: 'day' | 'week'): void
}>()

const chartRef = ref<HTMLElement | null>(null)
let chart: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const dateRangeLabel = computed(() => {
  if (!props.from || !props.to) return '统计区间'
  return `${props.from} 至 ${props.to}`
})

function money(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function signed(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${n > 0 ? '+' : ''}${money(value)}`
}

function quantity(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('en-US', { maximumFractionDigits: 6 })
}

function pnlClass(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n) || n === 0) return ''
  return n > 0 ? 'positive' : 'negative'
}

function formatAxisNumber(val: number) {
  const abs = Math.abs(val)
  if (abs >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`
  if (abs >= 10_000) return `${(val / 1_000).toFixed(1)}k`
  return val.toLocaleString('en-US', { maximumFractionDigits: 0 })
}

function renderChart() {
  if (!chartRef.value) return
  if (!chart) {
    chart = echarts.init(chartRef.value, chartTheme)
  }

  if (!props.points.length) {
    chart.clear()
    chart.setOption({
      title: {
        text: '近期内暂无已平仓收益记录',
        left: 'center',
        top: 'middle',
        textStyle: { color: '#94a3b8', fontSize: 13, fontWeight: 400 },
      },
    })
    chart.resize()
    return
  }

  const dates = props.points.map((p) => p.date)
  const daily = props.points.map((p) => Number(p.profit) || 0)
  const cumulative = props.points.map((p) => Number(p.cumulative) || 0)
  const tradeCounts = props.points.map((p) => p.tradeCount)

  chart.clear()
  chart.setOption({
    grid: { left: 12, right: 16, top: 32, bottom: 16, containLabel: true },
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#0F172A',
      borderColor: '#334155',
      textStyle: { color: '#FFFFFF', fontSize: 12 },
      formatter(params: any) {
        if (!Array.isArray(params) || !params.length) return ''
        const idx = params[0].dataIndex
        const date = dates[idx]
        const dVal = daily[idx]
        const cVal = cumulative[idx]
        const cnt = tradeCounts[idx]
        const fmt = (n: number) => `${n > 0 ? '+' : ''}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USD`
        return [
          `<div style="font-weight:600;margin-bottom:4px">${date}（${cnt} 笔平仓）</div>`,
          `<div>当期盈亏：<b>${fmt(dVal)}</b></div>`,
          `<div>累计收益：<b>${fmt(cVal)}</b></div>`,
        ].join('')
      },
    },
    legend: {
      right: 4,
      top: 0,
      textStyle: { color: '#64748B', fontSize: 11 },
      itemWidth: 10,
      itemHeight: 6,
    },
    xAxis: {
      type: 'category',
      data: dates,
      axisLabel: { color: '#64748B', fontSize: 11, margin: 10 },
      axisLine: { lineStyle: { color: '#e2e8f0' } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      splitNumber: 4,
      axisLabel: {
        color: '#64748B',
        fontSize: 11,
        formatter: (v: number) => formatAxisNumber(v),
      },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.16)' } },
    },
    series: [
      {
        name: '当期盈亏',
        type: 'bar',
        barMaxWidth: 26,
        data: daily.map((v) => ({
          value: v,
          itemStyle: {
            color: v >= 0 ? 'rgba(11, 153, 102, 0.55)' : 'rgba(220, 70, 84, 0.55)',
            borderRadius: v >= 0 ? [3, 3, 0, 0] : [0, 0, 3, 3],
          },
        })),
      },
      {
        name: '累计收益',
        type: 'line',
        smooth: true,
        symbol: 'circle',
        symbolSize: 6,
        showSymbol: props.points.length <= 15,
        data: cumulative,
        lineStyle: { width: 2.2, color: '#2563EB' },
        itemStyle: { color: '#2563EB' },
        areaStyle: { color: 'rgba(37, 99, 235, 0.08)' },
      },
    ],
  })
  chart.resize()
}

watch(
  () => [props.points, props.period],
  async () => {
    await nextTick()
    renderChart()
  },
  { deep: true }
)

onMounted(async () => {
  await nextTick()
  renderChart()
  if (chartRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      chart?.resize()
    })
    resizeObserver.observe(chartRef.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 14px;
  margin-bottom: 14px;
  font-variant-numeric: tabular-nums;
  align-items: stretch;
}

.panel-card {
  background: #ffffff;
  border: 1px solid #e8edf3;
  border-radius: 12px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.head-left {
  min-width: 0;
}

.head-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.title-with-tip {
  display: flex;
  align-items: center;
  gap: 5px;
}

.tip-icon {
  font-size: 13px;
  color: #94a3b8;
  cursor: help;
}

.panel-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #182230;
}

.panel-sub {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  color: #8490a1;
}

.meta-chip {
  font-size: 11px;
  color: #64748b;
  background: #f1f5f9;
  padding: 2px 8px;
  border-radius: 999px;
  font-family: ui-monospace, monospace;
}

.env-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  font-weight: 500;
}

.env-badge.sandbox {
  background: #eff6ff;
  color: #2563eb;
}

.env-badge.live {
  background: #ecfdf5;
  color: #0b9966;
}

.metric-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  padding: 10px 0;
  border-top: 1px solid #edf0f5;
  border-bottom: 1px solid #edf0f5;
  margin-bottom: 10px;
}

.metric-cell span {
  display: block;
  font-size: 11px;
  color: #7b8798;
}

.metric-cell strong {
  display: block;
  margin-top: 3px;
  font-size: 15px;
  font-weight: 650;
  color: #182230;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.metric-cell.primary strong {
  font-size: 17px;
}

.metric-cell small {
  font-size: 11px;
  font-weight: 400;
  color: #64748b;
}

.balance-table-wrap {
  flex: 1;
  min-height: 196px;
}

.currency-cell {
  font-weight: 600;
  white-space: nowrap;
}

.balance-table-wrap :deep(.el-table th.el-table__cell) {
  background: #f8fafc;
  color: #788496;
  font-size: 11px;
  font-weight: 500;
  padding: 7px 8px;
}

.balance-table-wrap :deep(.el-table td.el-table__cell) {
  padding: 8px;
}

.trend-chart {
  width: 100%;
  height: 196px;
  min-height: 196px;
  flex-shrink: 0;
}

.positive {
  color: #0b9966 !important;
}

.negative {
  color: #dc4654 !important;
}

@media (max-width: 1100px) {
  .overview-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .metric-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
