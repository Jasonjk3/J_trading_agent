<template>
  <div class="kline-replay-box">
    <div class="replay-toolbar">
      <div class="toolbar-left">
        <span class="replay-title">K 线买卖点回放</span>
        <span v-if="replayData" class="replay-symbol">{{ replayData.symbol }}</span>
        <span v-if="replayData?.windowHigh && replayData?.windowLow" class="window-range">
          窗口高 {{ formatNumber(replayData.windowHigh) }} / 低 {{ formatNumber(replayData.windowLow) }}
        </span>
      </div>
      <div class="toolbar-right">
        <el-radio-group v-model="selectedInterval" size="small" @change="fetchReplay">
          <el-radio-button label="auto">自动</el-radio-button>
          <el-radio-button label="5m">5m</el-radio-button>
          <el-radio-button label="15m">15m</el-radio-button>
          <el-radio-button label="1h">1h</el-radio-button>
          <el-radio-button label="4h">4h</el-radio-button>
          <el-radio-button label="1d">1d</el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <div v-loading="loading" class="chart-stage" :style="{ height: `${height}px` }">
      <div v-show="hasKlines" ref="chartRef" class="chart-canvas" />
      <div v-if="!loading && !hasKlines" class="chart-empty">
        <p class="empty-msg">{{ replayData?.warning || errorText || '暂无可展示的 K 线回放数据' }}</p>
        <el-button size="small" @click="fetchReplay">重新加载</el-button>
      </div>
    </div>

    <!-- 买卖点图例与窗口标注列表 -->
    <div v-if="replayData?.markers?.length" class="marker-legend">
      <span
        v-for="m in replayData.markers"
        :key="m.tradeId"
        class="marker-chip"
        :class="markerToneClass(m.action)"
      >
        {{ actionLabel(m.action) }} @ {{ formatNumber(m.price) }}
        <span class="marker-time">{{ formatShortTime(m.executedAt) }}</span>
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import {
  tradeTrajectoryApi,
  type KlineBarItem,
  type KlineReplayRes,
  type KlineTradeMarker,
} from '@/api/tradeTrajectory'

const props = withDefaults(
  defineProps<{
    tradeIds: string[]
    height?: number
  }>(),
  { height: 300 }
)

const loading = ref(false)
const selectedInterval = ref('auto')
const replayData = ref<KlineReplayRes | null>(null)
const errorText = ref('')
const chartRef = ref<HTMLElement | null>(null)

let chartInstance: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const hasKlines = computed(() => (replayData.value?.klines?.length || 0) > 0)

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

function findBarIndex(tradeIso: string, klines: KlineBarItem[]): number {
  if (!klines.length) return -1
  const targetTs = new Date(tradeIso).getTime()
  if (Number.isNaN(targetTs)) return 0
  for (let i = klines.length - 1; i >= 0; i -= 1) {
    const barTs = new Date(klines[i].time).getTime()
    if (!Number.isNaN(barTs) && targetTs >= barTs) {
      return i
    }
  }
  return 0
}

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

function markerToneClass(action: string): string {
  if (action === 'open_long' || action === 'buy') return 'is-open-long'
  if (action === 'close_long' || action === 'sell') return 'is-close-long'
  if (action === 'open_short') return 'is-open-short'
  return 'is-close-short'
}

function markerStyle(action: string): { color: string; symbol: string; symbolRotate: number } {
  if (action === 'open_long' || action === 'buy') {
    return { color: '#16A34A', symbol: 'triangle', symbolRotate: 0 }
  }
  if (action === 'open_short') {
    return { color: '#DC2626', symbol: 'triangle', symbolRotate: 180 }
  }
  if (action === 'close_long' || action === 'sell') {
    return { color: '#2563EB', symbol: 'diamond', symbolRotate: 0 }
  }
  return { color: '#D97706', symbol: 'diamond', symbolRotate: 0 }
}

function formatAxisTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
  return d.toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatShortTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatNumber(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === '') return '-'
  const num = Number(val)
  if (!Number.isFinite(num)) return String(val)
  return num.toLocaleString('en-US', { maximumFractionDigits: 6 })
}

function renderChart() {
  if (!chartRef.value || !replayData.value || !replayData.value.klines.length) return
  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value)
  }

  const klines = replayData.value.klines
  const markers = replayData.value.markers || []
  const times = klines.map((k) => formatAxisTime(k.time))
  const ohlc = klines.map((k) => [k.open, k.close, k.low, k.high])
  const closes = klines.map((k) => k.close)
  const volumes = klines.map((k) => ({
    value: k.volume,
    itemStyle: {
      color: k.close >= k.open ? 'rgba(22, 163, 74, 0.35)' : 'rgba(220, 38, 38, 0.35)',
    },
  }))

  const markPoints = markers.map((m: KlineTradeMarker) => {
    const idx = findBarIndex(m.executedAt, klines)
    const style = markerStyle(m.action)
    const price = Number(m.price) || klines[Math.max(0, idx)].close
    return {
      name: actionLabel(m.action),
      coord: [idx, price],
      value: `${actionLabel(m.action)}`,
      symbol: style.symbol,
      symbolSize: 13,
      symbolRotate: style.symbolRotate,
      itemStyle: {
        color: style.color,
        borderColor: '#FFFFFF',
        borderWidth: 1.5,
      },
      label: {
        show: true,
        position: (style.symbolRotate === 180 ? 'top' : 'bottom') as 'top' | 'bottom',
        distance: 6,
        color: style.color,
        backgroundColor: '#FFFFFF',
        borderColor: style.color,
        borderWidth: 1,
        borderRadius: 4,
        padding: [2, 5],
        fontSize: 10,
        fontWeight: 700,
        formatter: `${actionLabel(m.action)}`,
      },
    }
  })

  // 如果只有 1-2 个关键点，叠加水平参考虚线帮助看清盈亏空间
  const markLines = markers.slice(0, 2).map((m: KlineTradeMarker) => {
    const style = markerStyle(m.action)
    return {
      name: actionLabel(m.action),
      yAxis: Number(m.price),
      lineStyle: { color: style.color, type: 'dashed' as const, width: 1, opacity: 0.65 },
      label: {
        formatter: `${actionLabel(m.action)} ${formatNumber(m.price)}`,
        color: style.color,
        fontSize: 10,
        position: 'insideEndTop' as const,
      },
    }
  })

  const option: echarts.EChartsOption = {
    ...chartTheme,
    animation: false,
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'cross' },
      backgroundColor: '#FFFFFF',
      borderColor: '#E2E8F0',
      borderWidth: 1,
      extraCssText: 'max-width: 300px; white-space: normal !important; word-break: break-word;',
      textStyle: { color: '#0F172A', fontSize: 12 },
    },
    grid: [
      { left: 56, right: 20, top: 18, height: '62%' },
      { left: 56, right: 20, top: '80%', height: '13%' },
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
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
    ],
    series: [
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
        markPoint: { data: markPoints },
        markLine: {
          symbol: ['none', 'none'],
          silent: true,
          data: markLines,
        },
      },
      {
        name: 'MA5',
        type: 'line',
        data: calcMA(closes, 5),
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.2, color: '#2563EB', opacity: 0.75 },
      },
      {
        name: 'MA20',
        type: 'line',
        data: calcMA(closes, 20),
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.2, color: '#D97706', opacity: 0.75 },
      },
      {
        name: '成交量',
        type: 'bar',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volumes,
      },
    ],
  }

  chartInstance.setOption(option, true)
  chartInstance.resize()
}

async function fetchReplay() {
  const ids = (props.tradeIds || []).filter(Boolean)
  if (!ids.length) {
    replayData.value = null
    return
  }
  loading.value = true
  errorText.value = ''
  try {
    const res = await tradeTrajectoryApi.getKlineReplay({
      tradeIds: ids.join(','),
      interval: selectedInterval.value,
      paddingBars: 36,
    })
    replayData.value = res
    await nextTick()
    if (res.klines && res.klines.length) {
      renderChart()
    }
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : '加载 K 线回放失败'
    replayData.value = null
  } finally {
    loading.value = false
  }
}

watch(
  () => props.tradeIds.join(','),
  () => {
    selectedInterval.value = 'auto'
    fetchReplay()
  },
  { immediate: true }
)

onMounted(() => {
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
.kline-replay-box {
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  background: #FFFFFF;
  overflow: hidden;
}

.replay-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 14px;
  background: var(--color-bg-secondary);
  border-bottom: 1px solid var(--color-border);
}

.toolbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.replay-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.replay-symbol {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-primary);
  background: var(--color-info-bg);
  padding: 1px 7px;
  border-radius: var(--radius-xs);
}

.window-range {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.chart-stage {
  position: relative;
  width: 100%;
}

.chart-canvas {
  width: 100%;
  height: 100%;
}

.chart-empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 20px;
  text-align: center;
}

.empty-msg {
  font-size: 12px;
  color: var(--color-text-muted);
  max-width: 420px;
}

.marker-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 14px;
  border-top: 1px solid var(--color-border-light);
  background: #FAFBFD;
}

.marker-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
  font-variant-numeric: tabular-nums;
}

.marker-chip.is-open-long {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.marker-chip.is-open-short {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.marker-chip.is-close-long {
  color: var(--color-primary);
  background: var(--color-info-bg);
}

.marker-chip.is-close-short {
  color: var(--color-warning);
  background: var(--color-warning-bg);
}

.marker-time {
  margin-left: 4px;
  font-weight: 400;
  opacity: 0.8;
}
</style>
