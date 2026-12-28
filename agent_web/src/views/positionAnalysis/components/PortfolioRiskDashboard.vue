<template>
  <div class="portfolio-risk-dashboard">
    <!-- 1. 敞口分布 & 相关性热力图双栏 -->
    <div class="charts-row">
      <section class="panel-card">
        <header class="card-head">
          <div>
            <h3>多空敞口与币种集中度</h3>
            <p>名义价值分布 · HHI {{ (kpis.hhiConcentration * 100).toFixed(0) }}% · 等效 BTC 净敞口 {{ kpis.btcEquivalentExposureUsd >= 0 ? '+' : '' }}${{ fmtMoney(kpis.btcEquivalentExposureUsd) }}</p>
          </div>
          <div class="net-pill" :class="kpis.netExposureUsd >= 0 ? 'is-long' : 'is-short'">
            净{{ kpis.netExposureUsd >= 0 ? '多' : '空' }} {{ Math.abs(kpis.netExposurePct).toFixed(0) }}%
          </div>
        </header>
        <div ref="exposureChartRef" class="chart-box" />
      </section>

      <section class="panel-card">
        <header class="card-head">
          <div>
            <h3>持仓相关性矩阵（近 14D 收益率）</h3>
            <p>平均两两相关系数 {{ correlation.avgPairwiseCorr.toFixed(2) }} · 识别同向高相关“伪分散”风险</p>
          </div>
          <span class="corr-badge" :class="correlation.highRiskPairs.length ? 'is-warn' : 'is-good'">
            {{ correlation.highRiskPairs.length ? `${correlation.highRiskPairs.length} 组高共振预警` : '分散度良好' }}
          </span>
        </header>
        <div ref="corrChartRef" class="chart-box" />
        <div v-if="correlation.highRiskPairs.length" class="corr-warnings">
          <div v-for="pair in correlation.highRiskPairs" :key="`${pair.symbolA}-${pair.symbolB}`" class="corr-warn-item">
            <span class="warn-dot" />
            <span>{{ pair.warning }}</span>
          </div>
        </div>
      </section>
    </div>

    <!-- 2. 资金费率侵蚀 & 真实保本价审计表 -->
    <section class="panel-card">
      <header class="card-head">
        <div>
          <h3>资金费率侵蚀、止损保护与真实保本价审计</h3>
          <p>综合开仓手续费与累计资金费测算真实保本价，快速定位裸奔高风险仓位</p>
        </div>
        <div class="head-stats">
          <span class="mini-stat">
            预计 8h 资金费：<strong :class="kpis.estFunding8hTotal >= 0 ? 'is-profit' : 'is-loss'">{{ signedUsd(kpis.estFunding8hTotal) }}</strong>
          </span>
          <span class="mini-stat">
            预计日资金费：<strong :class="kpis.estFundingDailyTotal >= 0 ? 'is-profit' : 'is-loss'">{{ signedUsd(kpis.estFundingDailyTotal) }}</strong>
          </span>
        </div>
      </header>

      <el-table :data="positions" size="small" class="audit-table" @row-click="$emit('select-position', $event)">
        <el-table-column label="交易对 / 杠杆" min-width="175">
          <template #default="{ row }">
            <div class="sym-cell">
              <strong>{{ row.symbol }}</strong>
              <div class="sym-sub">
                <el-tag :type="row.side === 'long' ? 'success' : 'danger'" size="small" effect="light">
                  {{ row.side === 'long' ? '多' : '空' }} {{ row.lever }}x
                </el-tag>
                <span>{{ row.mgnMode === 'cross' ? '全仓' : '逐仓' }}</span>
                <span>β={{ row.betaToBtc.toFixed(2) }}</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="名义价值 / 浮盈亏" min-width="150" align="right">
          <template #default="{ row }">
            <div>${{ fmtMoney(row.notional) }}</div>
            <div :class="row.unrealizedPnl >= 0 ? 'is-profit' : 'is-loss'">
              {{ signedUsd(row.unrealizedPnl) }} ({{ row.unrealizedPnlRate >= 0 ? '+' : '' }}{{ row.unrealizedPnlRate.toFixed(1) }}%)
            </div>
          </template>
        </el-table-column>

        <el-table-column label="成本价 / 真实保本价" min-width="155" align="right">
          <template #default="{ row }">
            <div>{{ fmtPx(row.costPrice) }}</div>
            <div class="muted-sub">保本 {{ fmtPx(row.trueBreakevenPrice) }}</div>
          </template>
        </el-table-column>

        <el-table-column label="强平价 / ATR 缓冲" min-width="145" align="right">
          <template #default="{ row }">
            <div>{{ row.liqPrice != null ? fmtPx(row.liqPrice) : '—' }}</div>
            <div :class="(row.liqBufferAtr ?? 9) < 2 ? 'is-loss' : 'muted-sub'">
              {{ row.liqBufferAtr != null ? `${row.liqBufferAtr.toFixed(2)}× ATR (${row.liqDistancePct?.toFixed(1)}%)` : '—' }}
            </div>
          </template>
        </el-table-column>

        <el-table-column label="止损保护状态" min-width="150" align="center">
          <template #default="{ row }">
            <template v-if="row.hasStopLoss">
              <el-tag type="success" size="small" effect="light">
                止损 {{ fmtPx(row.protectionOrders[0]?.slTriggerPx) }}
              </el-tag>
              <div class="muted-sub">
                风险 {{ row.riskAtStopUsd === 0 ? '保本无损' : `$${fmtMoney(row.riskAtStopUsd ?? 0)}` }}
              </div>
            </template>
            <template v-else>
              <el-tag type="danger" size="small" effect="dark">⚠ 裸仓无止损</el-tag>
            </template>
          </template>
        </el-table-column>

        <el-table-column label="费率 / 预计日收支" min-width="145" align="right">
          <template #default="{ row }">
            <div>{{ (row.fundingRatePct >= 0 ? '+' : '') + row.fundingRatePct.toFixed(4) }}%</div>
            <div :class="row.estFundingDaily >= 0 ? 'is-profit' : 'is-loss'">
              {{ signedUsd(row.estFundingDaily) }}/日
            </div>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="150" align="right" fixed="right">
          <template #default="{ row }">
            <div class="ops-row" @click.stop>
              <el-button link type="primary" size="small" @click="$emit('select-position', row)">穿透分析</el-button>
              <el-button
                :type="row.hasStopLoss ? 'default' : 'warning'"
                size="small"
                plain
                @click="$emit('open-tpsl', row)"
              >
                {{ row.hasStopLoss ? '改TP/SL' : '设止损' }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import type {
  AnalyzedPositionItem,
  CorrelationMatrixData,
  PortfolioSummaryKpis,
} from '@/api/positionAnalysis'

const props = defineProps<{
  kpis: PortfolioSummaryKpis
  positions: AnalyzedPositionItem[]
  correlation: CorrelationMatrixData
}>()

defineEmits<{
  'select-position': [pos: AnalyzedPositionItem]
  'open-tpsl': [pos: AnalyzedPositionItem]
}>()

const exposureChartRef = ref<HTMLElement | null>(null)
const corrChartRef = ref<HTMLElement | null>(null)
let exposureChart: ECharts | null = null
let corrChart: ECharts | null = null
let ro: ResizeObserver | null = null

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function signedUsd(val: number): string {
  return `${val > 0 ? '+' : val < 0 ? '-' : ''}$${fmtMoney(val)}`
}

function fmtPx(val?: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

function shortSym(sym: string): string {
  return sym.replace('-USDT-SWAP', '').replace('-USDT', '')
}

function renderExposureChart() {
  if (!exposureChartRef.value) return
  exposureChart ??= echarts.init(exposureChartRef.value, chartTheme)
  const sorted = [...props.positions].sort((a, b) => b.notional - a.notional)
  const labels = sorted.map((p) => `${shortSym(p.symbol)} (${p.side === 'long' ? '多' : '空'})`)
  const data = sorted.map((p) => ({
    value: p.side === 'long' ? Number(p.notional.toFixed(0)) : -Number(p.notional.toFixed(0)),
    itemStyle: {
      color: p.side === 'long' ? '#16A34A' : '#DC2626',
      borderRadius: p.side === 'long' ? [0, 4, 4, 0] : [4, 0, 0, 4],
    },
  }))

  exposureChart.setOption({
    animationDuration: 300,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (items: any) => {
        const it = Array.isArray(items) ? items[0] : items
        const v = Number(it.value)
        return `${it.name}<br/>名义敞口：<strong>${v >= 0 ? '多 +' : '空 -'}$${Math.abs(v).toLocaleString()}</strong>`
      },
    },
    grid: { left: 82, right: 24, top: 14, bottom: 26 },
    xAxis: {
      type: 'value',
      axisLabel: {
        color: '#64748b',
        fontSize: 11,
        formatter: (v: number) => `${v === 0 ? '0' : `${v > 0 ? '+' : ''}${(v / 1000).toFixed(0)}k`}`,
      },
      splitLine: { lineStyle: { color: '#eef2f6', type: 'dashed' } },
    },
    yAxis: {
      type: 'category',
      data: labels,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#334155', fontSize: 11, fontWeight: 600 },
    },
    series: [
      {
        type: 'bar',
        barMaxWidth: 22,
        data,
        label: {
          show: true,
          position: 'outside',
          fontSize: 10,
          color: '#475569',
          formatter: (p: any) => `$${(Math.abs(Number(p.value)) / 1000).toFixed(1)}k`,
        },
      },
    ],
  }, true)
}

function renderCorrChart() {
  if (!corrChartRef.value) return
  corrChart ??= echarts.init(corrChartRef.value, chartTheme)
  const syms = props.correlation.symbols.map(shortSym)
  const points: Array<[number, number, number]> = []
  props.correlation.matrix.forEach((row, i) => {
    row.forEach((v, j) => {
      points.push([j, i, Number(v.toFixed(2))])
    })
  })

  corrChart.setOption({
    animation: false,
    tooltip: {
      position: 'top',
      formatter: (p: any) => {
        const [x, y, v] = p.value
        return `${syms[y]} ↔ ${syms[x]}<br/>14D 收益率相关系数：<strong>${v}</strong>`
      },
    },
    grid: { left: 54, right: 16, top: 12, bottom: 32 },
    xAxis: {
      type: 'category',
      data: syms,
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: { color: '#475569', fontSize: 11, fontWeight: 600 },
    },
    yAxis: {
      type: 'category',
      data: syms,
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: { color: '#475569', fontSize: 11, fontWeight: 600 },
    },
    visualMap: {
      min: 0.3,
      max: 1,
      show: false,
      inRange: {
        color: ['#EFF6FF', '#BFDBFE', '#60A5FA', '#2563EB', '#1E3A8A'],
      },
    },
    series: [
      {
        type: 'heatmap',
        data: points,
        label: {
          show: true,
          fontSize: 11,
          fontWeight: 600,
          formatter: (p: any) => p.value[2].toFixed(2),
          color: (p: any) => (p.value[2] >= 0.8 ? '#FFFFFF' : '#1E293B'),
        },
        itemStyle: {
          borderColor: '#FFFFFF',
          borderWidth: 2,
          borderRadius: 4,
        },
      },
    ],
  }, true)
}

function renderAll() {
  void nextTick(() => {
    renderExposureChart()
    renderCorrChart()
  })
}

watch(() => [props.positions, props.correlation], renderAll, { deep: true })

onMounted(() => {
  renderAll()
  ro = new ResizeObserver(() => {
    exposureChart?.resize()
    corrChart?.resize()
  })
  if (exposureChartRef.value) ro.observe(exposureChartRef.value)
  if (corrChartRef.value) ro.observe(corrChartRef.value)
})

onBeforeUnmount(() => {
  ro?.disconnect()
  exposureChart?.dispose()
  corrChart?.dispose()
})
</script>

<style scoped>
.portfolio-risk-dashboard {
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-variant-numeric: tabular-nums;
}

.charts-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.panel-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 14px 16px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.card-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.card-head p {
  margin: 3px 0 0;
  font-size: 11px;
  color: #64748b;
}

.net-pill,
.corr-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.net-pill.is-long { background: #f0fdf4; color: #15803d; }
.net-pill.is-short { background: #fef2f2; color: #dc2626; }
.corr-badge.is-good { background: #f0fdf4; color: #15803d; }
.corr-badge.is-warn { background: #fffbeb; color: #b45309; }

.chart-box {
  height: 220px;
  width: 100%;
}

.corr-warnings {
  margin-top: 8px;
  padding: 8px 10px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.corr-warn-item {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11px;
  color: #92400e;
  line-height: 1.4;
}

.warn-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #d97706;
  margin-top: 5px;
  flex-shrink: 0;
}

.head-stats {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.mini-stat {
  font-size: 12px;
  color: #64748b;
}

.audit-table :deep(.el-table__row) {
  cursor: pointer;
}

.sym-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.sym-sub {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: #64748b;
}

.muted-sub {
  font-size: 11px;
  color: #64748b;
}

.ops-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.is-profit { color: #16a34a; font-weight: 600; }
.is-loss { color: #dc2626; font-weight: 600; }

@media (max-width: 1100px) {
  .charts-row {
    grid-template-columns: 1fr;
  }
}
</style>
