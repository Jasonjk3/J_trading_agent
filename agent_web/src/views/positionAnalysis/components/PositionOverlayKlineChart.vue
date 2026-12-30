<template>
  <section class="overlay-kline-card">
    <header class="kline-head">
      <div class="head-left">
        <span class="chart-title">持仓 × 市场结构 增强 K 线</span>
        <el-radio-group v-model="timeframe" size="small">
          <el-radio-button value="15m">15m</el-radio-button>
          <el-radio-button value="1h">1H</el-radio-button>
          <el-radio-button value="4h">4H</el-radio-button>
          <el-radio-button value="1d">1D</el-radio-button>
        </el-radio-group>
      </div>

      <div class="head-toggles">
        <el-checkbox v-model="showPositionLines" size="small">成本/保本/强平</el-checkbox>
        <el-checkbox v-model="showProtectionLines" size="small">挂单TP/SL</el-checkbox>
        <el-checkbox v-model="showKeyLevels" size="small">量化关键位</el-checkbox>
        <el-checkbox v-model="showTradeMarkers" size="small">成交打点</el-checkbox>
        <el-checkbox v-if="aiSuggestedSl || aiSuggestedTps.length" v-model="showAiOverlay" size="small">
          AI 建议位
        </el-checkbox>
      </div>
    </header>

    <div v-if="!position.hasStopLoss" class="naked-banner">
      <span>⚠ 当前仓位未检测到交易所端止损挂单（裸仓状态），建议立即锚定支撑/阻力位补设止损。</span>
      <el-button type="warning" size="small" @click="$emit('open-tpsl')">立即设止损</el-button>
    </div>

    <div ref="chartRef" class="chart-canvas" />

    <footer class="legend-strip">
      <span class="lg-chip is-cost">开仓均价 {{ fmtPx(position.costPrice) }}</span>
      <span class="lg-chip is-be">真实保本 {{ fmtPx(position.trueBreakevenPrice) }}</span>
      <span v-if="position.liqPrice != null" class="lg-chip is-liq">
        强平价 {{ fmtPx(position.liqPrice) }}
      </span>
      <span v-if="activeSl != null" class="lg-chip is-sl">已挂止损 {{ fmtPx(activeSl) }}</span>
      <span v-if="activeTp != null" class="lg-chip is-tp">已挂止盈 {{ fmtPx(activeTp) }}</span>
      <span v-if="keyLevels.strongResistance.length" class="lg-chip is-res">
        阻力 {{ keyLevels.strongResistance.map(fmtPx).join(' / ') }}
      </span>
      <span v-if="keyLevels.strongSupport.length" class="lg-chip is-sup">
        支撑 {{ keyLevels.strongSupport.map(fmtPx).join(' / ') }}
      </span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import type { ResearchKeyLevels, ResearchKlineBar, ResearchTimeframe } from '@/api/deepResearch'
import type { AnalyzedPositionItem, PositionTradeMarker } from '@/api/positionAnalysis'

const props = withDefaults(
  defineProps<{
    position: AnalyzedPositionItem
    klineSeries: Record<ResearchTimeframe, ResearchKlineBar[]>
    keyLevels: ResearchKeyLevels
    tradeMarkers: PositionTradeMarker[]
    aiSuggestedSl?: number | null
    aiSuggestedTps?: number[]
  }>(),
  {
    aiSuggestedSl: null,
    aiSuggestedTps: () => [],
  }
)

defineEmits<{
  'open-tpsl': []
}>()

const timeframe = ref<ResearchTimeframe>('1h')
const showPositionLines = ref(true)
const showProtectionLines = ref(true)
const showKeyLevels = ref(true)
const showTradeMarkers = ref(true)
const showAiOverlay = ref(true)

const chartRef = ref<HTMLElement | null>(null)
let chart: ECharts | null = null
let ro: ResizeObserver | null = null

const activeSl = computed(() => props.position.protectionOrders.find((o) => o.slTriggerPx != null)?.slTriggerPx ?? null)
const activeTp = computed(() => props.position.protectionOrders.find((o) => o.tpTriggerPx != null)?.tpTriggerPx ?? null)

function fmtPx(val?: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

function fmtTime(iso: string, tf: ResearchTimeframe): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
  if (tf === '1d') return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
  return d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function renderChart() {
  if (!chartRef.value) return
  const bars = props.klineSeries?.[timeframe.value] || []
  if (!bars.length) return
  chart ??= echarts.init(chartRef.value, chartTheme)

  const times = bars.map((b) => fmtTime(b.time, timeframe.value))
  const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high])
  const volumes = bars.map((b) => ({
    value: b.volume,
    itemStyle: { color: b.close >= b.open ? 'rgba(22, 163, 74, 0.34)' : 'rgba(220, 38, 38, 0.34)' },
  }))

  const markLines: Array<Record<string, unknown>> = []

  if (showPositionLines.value) {
    markLines.push({
      yAxis: props.position.costPrice,
      lineStyle: { color: '#2563EB', type: 'dashed', width: 1.6 },
      label: {
        formatter: `开仓成本 ${fmtPx(props.position.costPrice)}`,
        position: 'insideStartTop',
        color: '#1D4ED8',
        backgroundColor: '#EFF6FF',
        borderColor: '#BFDBFE',
        borderWidth: 1,
        borderRadius: 3,
        padding: [2, 5],
        fontSize: 10,
        fontWeight: 600,
      },
    })
    markLines.push({
      yAxis: props.position.trueBreakevenPrice,
      lineStyle: { color: '#0891B2', type: 'dotted', width: 1.3 },
      label: {
        formatter: `真实保本 ${fmtPx(props.position.trueBreakevenPrice)}`,
        position: 'insideStartBottom',
        color: '#0E7490',
        backgroundColor: '#ECFEFF',
        borderColor: '#A5F3FC',
        borderWidth: 1,
        borderRadius: 3,
        padding: [2, 5],
        fontSize: 10,
      },
    })
    if (props.position.liqPrice != null) {
      markLines.push({
        yAxis: props.position.liqPrice,
        lineStyle: { color: '#DC2626', type: 'solid', width: 2 },
        label: {
          formatter: `强平线 ${fmtPx(props.position.liqPrice)}`,
          position: 'insideEndBottom',
          color: '#FFFFFF',
          backgroundColor: '#DC2626',
          borderRadius: 3,
          padding: [2, 6],
          fontSize: 10,
          fontWeight: 700,
        },
      })
    }
  }

  if (showProtectionLines.value) {
    if (activeSl.value != null) {
      markLines.push({
        yAxis: activeSl.value,
        lineStyle: { color: '#D97706', type: 'dashed', width: 1.6 },
        label: {
          formatter: `已挂止损 ${fmtPx(activeSl.value)}`,
          position: 'insideEndTop',
          color: '#B45309',
          backgroundColor: '#FFFBEB',
          borderColor: '#FDE68A',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 5],
          fontSize: 10,
          fontWeight: 600,
        },
      })
    }
    if (activeTp.value != null) {
      markLines.push({
        yAxis: activeTp.value,
        lineStyle: { color: '#16A34A', type: 'dashed', width: 1.6 },
        label: {
          formatter: `已挂止盈 ${fmtPx(activeTp.value)}`,
          position: 'insideEndTop',
          color: '#15803D',
          backgroundColor: '#F0FDF4',
          borderColor: '#BBF7D0',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 5],
          fontSize: 10,
          fontWeight: 600,
        },
      })
    }
  }

  if (showKeyLevels.value && props.keyLevels) {
    if (props.keyLevels.strongResistance[0] != null) {
      markLines.push({
        yAxis: props.keyLevels.strongResistance[0],
        lineStyle: { color: '#EF4444', type: 'dotted', width: 1.2, opacity: 0.75 },
        label: { formatter: `阻力 ${fmtPx(props.keyLevels.strongResistance[0])}`, position: 'insideEndTop', color: '#DC2626', fontSize: 10 },
      })
    }
    if (props.keyLevels.strongSupport[0] != null) {
      markLines.push({
        yAxis: props.keyLevels.strongSupport[0],
        lineStyle: { color: '#22C55E', type: 'dotted', width: 1.2, opacity: 0.75 },
        label: { formatter: `支撑 ${fmtPx(props.keyLevels.strongSupport[0])}`, position: 'insideEndBottom', color: '#15803D', fontSize: 10 },
      })
    }
  }

  if (showAiOverlay.value) {
    if (props.aiSuggestedSl != null) {
      markLines.push({
        yAxis: props.aiSuggestedSl,
        lineStyle: { color: '#9333EA', type: 'dashed', width: 1.6 },
        label: {
          formatter: `AI建议止损 ${fmtPx(props.aiSuggestedSl)}`,
          position: 'insideMiddleBottom',
          color: '#7E22CE',
          backgroundColor: '#FAF5FF',
          borderColor: '#D8B4FE',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 5],
          fontSize: 10,
          fontWeight: 600,
        },
      })
    }
    if (props.aiSuggestedTps[0] != null) {
      markLines.push({
        yAxis: props.aiSuggestedTps[0],
        lineStyle: { color: '#9333EA', type: 'dotted', width: 1.4 },
        label: {
          formatter: `AI目标1 ${fmtPx(props.aiSuggestedTps[0])}`,
          position: 'insideMiddleTop',
          color: '#7E22CE',
          backgroundColor: '#FAF5FF',
          borderColor: '#D8B4FE',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 5],
          fontSize: 10,
        },
      })
    }
  }

  const markPoints: Array<Record<string, unknown>> = []
  if (showTradeMarkers.value && props.tradeMarkers.length && timeframe.value === '1h') {
    props.tradeMarkers.forEach((mk) => {
      const targetTs = new Date(mk.time).getTime()
      let bestIdx = 0
      let minDiff = Infinity
      bars.forEach((b, i) => {
        const diff = Math.abs(new Date(b.time).getTime() - targetTs)
        if (diff < minDiff) {
          minDiff = diff
          bestIdx = i
        }
      })
      const isBuy = mk.action.includes('long') && !mk.action.includes('reduce')
      markPoints.push({
        name: mk.label,
        coord: [times[bestIdx], mk.price],
        value: mk.label,
        symbol: isBuy ? 'triangle' : 'pin',
        symbolSize: isBuy ? 14 : 22,
        itemStyle: { color: isBuy ? '#16A34A' : '#DC2626' },
        label: {
          show: true,
          position: isBuy ? 'bottom' : 'top',
          fontSize: 10,
          color: '#1E293B',
          backgroundColor: '#FFFFFF',
          borderColor: '#CBD5E1',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 4],
          formatter: `${mk.label} ${fmtPx(mk.price)}`,
        },
      })
    })
  }

  chart.setOption(
    {
      animation: false,
      tooltip: {
        trigger: 'axis',
        confine: true,
        axisPointer: { type: 'cross' },
        extraCssText: 'max-width: 300px; white-space: normal !important; word-break: break-word;',
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: [
        { left: 10, right: 74, top: 14, height: '65%' },
        { left: 10, right: 74, top: '78%', height: '14%' },
      ],
      xAxis: [0, 1].map((idx) => ({
        type: 'category',
        gridIndex: idx,
        data: times,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { show: idx === 1, color: '#94a3b8', fontSize: 10, hideOverlap: true },
      })),
      yAxis: [0, 1].map((idx) => ({
        gridIndex: idx,
        position: 'right',
        scale: true,
        splitNumber: idx ? 2 : 5,
        axisLabel: { color: '#64748b', fontSize: 10 },
        splitLine: { show: !idx, lineStyle: { color: '#eef2f6', type: 'dashed' } },
      })),
      dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: 25, end: 100 }],
      series: [
        {
          name: props.position.symbol,
          type: 'candlestick',
          data: ohlc,
          itemStyle: { color: '#16A34A', color0: '#DC2626', borderColor: '#16A34A', borderColor0: '#DC2626' },
          markLine: { silent: true, symbol: 'none', data: markLines },
          markPoint: { data: markPoints },
        },
        {
          name: '成交量',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: volumes,
        },
      ],
    },
    true
  )
}

watch(
  () => [
    props.position,
    props.klineSeries,
    props.aiSuggestedSl,
    props.aiSuggestedTps,
    timeframe.value,
    showPositionLines.value,
    showProtectionLines.value,
    showKeyLevels.value,
    showTradeMarkers.value,
    showAiOverlay.value,
  ],
  () => void nextTick(renderChart),
  { deep: true }
)

onMounted(() => {
  void nextTick(renderChart)
  ro = new ResizeObserver(() => chart?.resize())
  if (chartRef.value) ro.observe(chartRef.value)
})

onBeforeUnmount(() => {
  ro?.disconnect()
  chart?.dispose()
})
</script>

<style scoped>
.overlay-kline-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 14px 16px;
  font-variant-numeric: tabular-nums;
}

.kline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
}

.head-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.chart-title {
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.head-toggles {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.naked-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  margin-bottom: 10px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
  font-size: 12px;
  color: #92400e;
}

.chart-canvas {
  height: 310px;
  width: 100%;
}

.legend-strip {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.lg-chip {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 4px;
  font-weight: 500;
}
.lg-chip.is-cost { background: #eff6ff; color: #1d4ed8; }
.lg-chip.is-be { background: #ecfeff; color: #0e7490; }
.lg-chip.is-liq { background: #fef2f2; color: #dc2626; font-weight: 600; }
.lg-chip.is-sl { background: #fffbeb; color: #b45309; }
.lg-chip.is-tp { background: #f0fdf4; color: #15803d; }
.lg-chip.is-res { background: #fef2f2; color: #b91c1c; }
.lg-chip.is-sup { background: #f0fdf4; color: #15803d; }
</style>
