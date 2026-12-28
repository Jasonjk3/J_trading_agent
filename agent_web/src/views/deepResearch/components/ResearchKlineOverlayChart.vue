<template>
  <div class="kline-overlay-card">
    <div class="chart-toolbar">
      <div class="toolbar-left">
        <span class="chart-title">多周期 K 线与关键价位叠加</span>
        <span class="symbol-pill">{{ symbol }}</span>
        <el-radio-group
          :model-value="activeTimeframe"
          size="small"
          @update:model-value="$emit('update:activeTimeframe', $event as ResearchTimeframe)"
        >
          <el-radio-button label="15m">15m</el-radio-button>
          <el-radio-button label="1h">1H</el-radio-button>
          <el-radio-button label="4h">4H</el-radio-button>
          <el-radio-button label="1d">1D</el-radio-button>
        </el-radio-group>
      </div>

      <div class="toolbar-right">
        <el-checkbox v-model="showLevels" size="small" @change="renderChart">关键价位线</el-checkbox>
        <el-checkbox v-model="showMA" size="small" @change="renderChart">MA5 / MA20</el-checkbox>
      </div>
    </div>

    <div ref="chartRef" class="chart-canvas" />

    <!-- 关键价位图例条 -->
    <div v-if="keyLevels" class="levels-legend">
      <span v-if="keyLevels.strongResistance.length" class="lv-chip is-res">
        强阻力：{{ keyLevels.strongResistance.map(formatNum).join(' / ') }}
      </span>
      <span class="lv-chip is-pivot">
        多空分水岭：{{ formatNum(keyLevels.pivotPrice) }}
      </span>
      <span v-if="keyLevels.watchZone" class="lv-chip is-watch">
        重点观察区：{{ formatNum(keyLevels.watchZone[0]) }} ~ {{ formatNum(keyLevels.watchZone[1]) }}
      </span>
      <span v-if="keyLevels.strongSupport.length" class="lv-chip is-sup">
        强支撑：{{ keyLevels.strongSupport.map(formatNum).join(' / ') }}
      </span>
      <span v-if="keyLevels.invalidationPrice" class="lv-chip is-inv">
        结构失效位：{{ formatNum(keyLevels.invalidationPrice) }}
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import type {
  ResearchKeyLevels,
  ResearchKlineBar,
  ResearchTimeframe,
} from '@/api/deepResearch'

const props = defineProps<{
  symbol: string
  activeTimeframe: ResearchTimeframe
  klineSeries: Record<ResearchTimeframe, ResearchKlineBar[]>
  keyLevels: ResearchKeyLevels
}>()

defineEmits<{
  'update:activeTimeframe': [tf: ResearchTimeframe]
}>()

const chartRef = ref<HTMLElement | null>(null)
const showLevels = ref(true)
const showMA = ref(true)

let chartInstance: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

function calcMA(values: number[], period: number): Array<number | '-'> {
  return values.map((_, idx) => {
    if (idx < period - 1) return '-'
    let sum = 0
    for (let i = idx - period + 1; i <= idx; i += 1) {
      sum += values[i]
    }
    return Number((sum / period).toFixed(6))
  })
}

function formatNum(val: number): string {
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

function formatAxisTime(iso: string, tf: ResearchTimeframe): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
  if (tf === '1d') {
    return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
  }
  return d.toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function renderChart() {
  if (!chartRef.value) return
  const bars = props.klineSeries?.[props.activeTimeframe] || []
  if (!bars.length) return

  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value)
  }

  const times = bars.map((b) => formatAxisTime(b.time, props.activeTimeframe))
  const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high])
  const closes = bars.map((b) => b.close)
  const volumes = bars.map((b) => ({
    value: b.volume,
    itemStyle: {
      color: b.close >= b.open ? 'rgba(22, 163, 74, 0.35)' : 'rgba(220, 38, 38, 0.35)',
    },
  }))

  const markLines: Array<Record<string, unknown>> = []
  const markAreas: Array<[Record<string, unknown>, Record<string, unknown>]> = []

  if (showLevels.value && props.keyLevels) {
    const lv = props.keyLevels
    lv.strongResistance.forEach((price, idx) => {
      markLines.push({
        yAxis: price,
        lineStyle: { color: '#DC2626', type: 'dashed', width: idx === 0 ? 1.5 : 1 },
        label: {
          formatter: `阻力${idx + 1} ${formatNum(price)}`,
          position: 'insideEndTop',
          color: '#DC2626',
          backgroundColor: '#FEF2F2',
          borderColor: '#FECACA',
          borderWidth: 1,
          borderRadius: 3,
          padding: [2, 5],
          fontSize: 10,
          fontWeight: 600,
        },
      })
    })

    markLines.push({
      yAxis: lv.pivotPrice,
      lineStyle: { color: '#2563EB', type: 'solid', width: 1.5, opacity: 0.85 },
      label: {
        formatter: `分水岭 ${formatNum(lv.pivotPrice)}`,
        position: 'insideEndTop',
        color: '#1D4ED8',
        backgroundColor: '#EFF6FF',
        borderColor: '#BFDBFE',
        borderWidth: 1,
        borderRadius: 3,
        padding: [2, 5],
        fontSize: 10,
        fontWeight: 700,
      },
    })

    lv.strongSupport.forEach((price, idx) => {
      markLines.push({
        yAxis: price,
        lineStyle: { color: '#16A34A', type: 'dashed', width: idx === 0 ? 1.5 : 1 },
        label: {
          formatter: `支撑${idx + 1} ${formatNum(price)}`,
          position: 'insideEndBottom',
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
    })

    if (lv.invalidationPrice) {
      markLines.push({
        yAxis: lv.invalidationPrice,
        lineStyle: { color: '#D97706', type: 'dotted', width: 1.5 },
        label: {
          formatter: `失效位 ${formatNum(lv.invalidationPrice)}`,
          position: 'insideStartBottom',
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

    if (lv.watchZone) {
      markAreas.push([
        {
          yAxis: lv.watchZone[0],
          itemStyle: { color: 'rgba(37, 99, 235, 0.08)' },
          label: {
            show: true,
            position: 'insideLeft',
            formatter: '重点观察区',
            color: '#2563EB',
            fontSize: 10,
          },
        },
        { yAxis: lv.watchZone[1] },
      ])
    }
  }

  const series: echarts.SeriesOption[] = [
    {
      name: 'K线',
      type: 'candlestick',
      data: ohlc,
      itemStyle: {
        color: '#16A34A',
        color0: '#DC2626',
        borderColor: '#16A34A',
        borderColor0: '#DC2626',
      },
      markLine: {
        symbol: ['none', 'none'],
        silent: true,
        data: markLines as any,
      },
      markArea: {
        silent: true,
        data: markAreas as any,
      },
    },
    {
      name: '成交量',
      type: 'bar',
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: volumes,
    },
  ]

  if (showMA.value) {
    series.push(
      {
        name: 'MA5',
        type: 'line',
        data: calcMA(closes, 5),
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.2, color: '#2563EB', opacity: 0.8 },
      },
      {
        name: 'MA20',
        type: 'line',
        data: calcMA(closes, 20),
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.2, color: '#D97706', opacity: 0.8 },
      }
    )
  }

  chartInstance.setOption(
    {
      ...chartTheme,
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        backgroundColor: '#FFFFFF',
        borderColor: '#E2E8F0',
        borderWidth: 1,
        textStyle: { color: '#0F172A', fontSize: 12 },
      },
      grid: [
        { left: 66, right: 20, top: 20, height: '63%' },
        { left: 66, right: 20, top: '81%', height: '12%' },
      ],
      xAxis: [
        {
          type: 'category',
          data: times,
          boundaryGap: true,
          axisLine: { lineStyle: { color: '#CBD5E1' } },
          axisLabel: { color: '#64748B', fontSize: 11 },
          splitLine: { show: false },
        },
        {
          type: 'category',
          gridIndex: 1,
          data: times,
          axisLabel: { show: false },
          axisTick: { show: false },
          axisLine: { lineStyle: { color: '#E2E8F0' } },
        },
      ],
      yAxis: [
        {
          scale: true,
          axisLabel: { color: '#64748B', fontSize: 11 },
          splitLine: { lineStyle: { color: '#F1F5F9' } },
        },
        {
          scale: true,
          gridIndex: 1,
          splitNumber: 2,
          axisLabel: { show: false },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
        },
      ],
      dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: 20, end: 100 }],
      series,
    },
    true
  )
  chartInstance.resize()
}

watch(
  () => [props.symbol, props.activeTimeframe, props.klineSeries, props.keyLevels],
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
      chartInstance?.resize()
    })
    resizeObserver.observe(chartRef.value)
  }
})

onUnmounted(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<style scoped>
.kline-overlay-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.chart-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 16px;
  background: var(--color-bg-secondary);
  border-bottom: 1px solid var(--color-border);
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.chart-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.symbol-pill {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-primary);
  background: var(--color-info-bg);
  border: 1px solid var(--color-info-border);
  padding: 1px 8px;
  border-radius: var(--radius-xs);
}

.chart-canvas {
  width: 100%;
  height: 390px;
}

.levels-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 16px;
  border-top: 1px solid var(--color-border-light);
  background: #FAFBFD;
}

.lv-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-full);
  font-variant-numeric: tabular-nums;
}

.lv-chip.is-res {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.lv-chip.is-pivot {
  color: var(--color-primary-dark);
  background: var(--color-info-bg);
}

.lv-chip.is-watch {
  color: var(--color-primary);
  background: #F5F8FF;
  border: 1px solid var(--color-info-border);
}

.lv-chip.is-sup {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.lv-chip.is-inv {
  color: var(--color-warning);
  background: var(--color-warning-bg);
}
</style>
