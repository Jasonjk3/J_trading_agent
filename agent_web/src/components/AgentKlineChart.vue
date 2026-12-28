<template>
  <div class="kline-terminal-card">
    <!-- 1. 极简单行行情与工具栏（释放 +100px 纵向 K 线视野） -->
    <div class="kline-top-bar">
      <div class="kline-top-left">
        <div class="symbol-pills">
          <button
            v-for="sym in normalizedSymbols"
            :key="sym"
            type="button"
            class="symbol-pill"
            :class="{ 'is-active': activeSymbol === sym }"
            @click="selectSymbol(sym)"
          >
            <span class="sym-code">{{ sym }}</span>
            <span v-if="hasPositionOn(sym)" class="sym-dot sym-dot--pos" title="有持仓" />
            <span v-else-if="hasActiveOrderOn(sym)" class="sym-dot sym-dot--ord" title="有挂单" />
          </button>
        </div>

        <el-tooltip :content="marketSourceTooltip" placement="bottom">
          <button
            type="button"
            class="market-source-badge"
            :class="[`is-${selectedEnv}`, { 'is-comparing': isComparingEnv }]"
            @click="toggleMarketEnv"
          >
            <span class="msb-dot" />
            <span>{{ selectedEnv === 'sandbox' ? '模拟盘' : '实盘' }}</span>
            <span v-if="isComparingEnv" class="msb-cmp">对比中</span>
          </button>
        </el-tooltip>

        <div class="ticker-strip">
          <span class="ticker-price" :class="changeClass">
            {{ formatDynamicPrice(liveLatestPrice) }}
          </span>
          <span v-if="change24hNum !== null" class="ticker-change" :class="changeClass">
            {{ change24hNum >= 0 ? '+' : '' }}{{ change24hNum.toFixed(2) }}%
          </span>
          <span v-if="indicators?.recommendation" class="trend-chip" :class="`is-${indicators.recommendation}`">
            {{ trendLabel(indicators.recommendation) }}
          </span>
        </div>
      </div>

      <div class="kline-top-right">
        <div class="tf-group" role="tablist" aria-label="K线周期">
          <button
            v-for="tf in intervals"
            :key="tf.value"
            type="button"
            class="tf-btn"
            :class="{ 'is-active': activeInterval === tf.value }"
            @click="selectInterval(tf.value)"
          >
            {{ tf.label }}
          </button>
        </div>

        <el-popover placement="bottom-end" :width="280" trigger="click">
          <template #reference>
            <button type="button" class="kline-menu-btn">
              指标 ▾
            </button>
          </template>
          <div class="kline-pop-body">
            <div class="kline-pop-section">
              <span class="kline-pop-label">主图均线 / 通道</span>
              <div class="kline-pop-chips">
                <button
                  v-for="item in mainOverlayOptions"
                  :key="item.key"
                  type="button"
                  class="ind-chip"
                  :class="{ 'is-on': mainOverlays[item.key] }"
                  @click="toggleMainOverlay(item.key)"
                >
                  {{ item.label }}
                </button>
              </div>
            </div>
            <div class="kline-pop-section">
              <span class="kline-pop-label">副图指标</span>
              <div class="kline-pop-chips">
                <button
                  v-for="item in subPanelOptions"
                  :key="item.key"
                  type="button"
                  class="ind-chip"
                  :class="{ 'is-on': subPanels[item.key] }"
                  @click="toggleSubPanel(item.key)"
                >
                  {{ item.label }}
                </button>
              </div>
            </div>
          </div>
        </el-popover>

        <el-popover placement="bottom-end" :width="240" trigger="click">
          <template #reference>
            <button type="button" class="kline-menu-btn is-accent">
              叠加 ({{ planOverlayCount + activeSymbolTriggers.length }}) ▾
            </button>
          </template>
          <div class="kline-pop-body">
            <div class="kline-pop-chips">
              <button
                type="button"
                class="ind-chip ind-chip--accent"
                :class="{ 'is-on': showPlanOverlays }"
                @click="showPlanOverlays = !showPlanOverlays"
              >
                计划 / 持仓 ({{ planOverlayCount }})
              </button>
              <button
                v-if="activeSymbolTriggers.length"
                type="button"
                class="ind-chip ind-chip--sentinel"
                :class="{ 'is-on': showSentinelOverlays }"
                @click="showSentinelOverlays = !showSentinelOverlays"
              >
                唤醒哨兵 ({{ activeSymbolTriggers.length }})
              </button>
              <button
                type="button"
                class="ind-chip"
                :class="{ 'is-on': showKeyLevels }"
                @click="showKeyLevels = !showKeyLevels"
              >
                战略支撑阻力
              </button>
            </div>
          </div>
        </el-popover>

        <button
          type="button"
          class="zoom-btn zoom-btn--reset"
          title="重置默认缩放视野"
          @click="adjustZoom('reset')"
        >
          重置
        </button>

        <el-tooltip content="刷新 K 线与指标" placement="bottom">
          <button
            type="button"
            class="icon-refresh-btn"
            :class="{ 'is-spinning': loading }"
            @click="fetchMarketData(true)"
          >
            <el-icon><Refresh /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </div>

    <!-- 3. 实时 OHLCV + 选中指标数值读数条（悬停随K线联动） -->
    <div v-if="activeBarReadout" class="readout-strip">
      <div class="readout-ohlc">
        <span class="ro-time">{{ activeBarReadout.timeLabel }}</span>
        <span>开 <b>{{ formatDynamicPrice(activeBarReadout.open) }}</b></span>
        <span>高 <b class="text-up">{{ formatDynamicPrice(activeBarReadout.high) }}</b></span>
        <span>低 <b class="text-down">{{ formatDynamicPrice(activeBarReadout.low) }}</b></span>
        <span>收 <b :class="activeBarReadout.isUp ? 'text-up' : 'text-down'">{{ formatDynamicPrice(activeBarReadout.close) }}</b></span>
        <span :class="activeBarReadout.isUp ? 'text-up' : 'text-down'">
          ({{ activeBarReadout.changePct >= 0 ? '+' : '' }}{{ activeBarReadout.changePct.toFixed(2) }}%)
        </span>
      </div>
      <div class="readout-inds">
        <template v-if="mainOverlays.ema">
          <span class="ro-ind" style="color: #2563EB">EMA7 {{ formatDynamicPrice(activeBarReadout.ema7) }}</span>
          <span class="ro-ind" style="color: #D97706">EMA20 {{ formatDynamicPrice(activeBarReadout.ema20) }}</span>
          <span class="ro-ind" style="color: #7C3AED">EMA50 {{ formatDynamicPrice(activeBarReadout.ema50) }}</span>
          <span v-if="activeBarReadout.ema200 !== '-'" class="ro-ind" style="color: #0F172A">EMA200 {{ formatDynamicPrice(activeBarReadout.ema200) }}</span>
        </template>
        <template v-if="mainOverlays.ma">
          <span class="ro-ind" style="color: #0284C7">MA5 {{ formatDynamicPrice(activeBarReadout.ma5) }}</span>
          <span class="ro-ind" style="color: #EA580C">MA10 {{ formatDynamicPrice(activeBarReadout.ma10) }}</span>
          <span class="ro-ind" style="color: #9333EA">MA20 {{ formatDynamicPrice(activeBarReadout.ma20) }}</span>
        </template>
        <template v-if="mainOverlays.boll && activeBarReadout.bollMid !== '-'">
          <span class="ro-ind" style="color: #0D9488">
            BOLL {{ formatDynamicPrice(activeBarReadout.bollUp) }} / {{ formatDynamicPrice(activeBarReadout.bollMid) }} / {{ formatDynamicPrice(activeBarReadout.bollLow) }}
          </span>
        </template>
        <template v-if="subPanels.macd && activeBarReadout.macdDif !== '-'">
          <span class="ro-ind" style="color: #2563EB">DIF {{ activeBarReadout.macdDif }}</span>
          <span class="ro-ind" style="color: #D97706">DEA {{ activeBarReadout.macdDea }}</span>
        </template>
        <template v-if="subPanels.rsi && activeBarReadout.rsi14 !== '-'">
          <span class="ro-ind" style="color: #7C3AED">RSI14 {{ activeBarReadout.rsi14 }}</span>
        </template>
        <template v-if="subPanels.kdj && activeBarReadout.kdjK !== '-'">
          <span class="ro-ind" style="color: #0284C7">K {{ activeBarReadout.kdjK }}</span>
          <span class="ro-ind" style="color: #D97706">D {{ activeBarReadout.kdjD }}</span>
          <span class="ro-ind" style="color: #DB2777">J {{ activeBarReadout.kdjJ }}</span>
        </template>
      </div>
    </div>

    <!-- 4. ECharts K线主图 + 多副图联动容器 -->
    <div v-loading="loading && !klines.length" class="chart-stage" :style="{ height: `${chartHeightPx}px` }">
      <div ref="chartEl" class="chart-canvas" />
      <div v-if="!loading && errorText && !klines.length" class="chart-fallback">
        <span>{{ errorText }}</span>
        <el-button size="small" type="primary" plain @click="fetchMarketData(true)">重试加载</el-button>
      </div>
      <div v-else-if="!loading && !klines.length" class="chart-fallback">
        <span>请选择交易对查看实时 K 线与技术指标</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch, nextTick } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { marketApi, type KlineItem, type MarketIndicators, type MarketInterval } from '@/api/market'
import type { ActionPlanItem, TradingPlaybook, WakeupTrigger } from '@/api/agents'
import type { OrderListItem } from '@/api/orders'
import {
  calcBOLL,
  calcEMA,
  calcKDJ,
  calcMACD,
  calcRSI,
  calcSMA,
  formatDynamicPrice,
  type IndicatorValue,
} from '@/utils/indicators'

interface SimplePositionItem {
  symbol: string
  side: string
  avgPrice?: string | number | null
  costPrice?: string | number | null
  markPrice?: string | number | null
  stopLossPrice?: number | null
  takeProfitPrice?: number | null
  unrealizedPnl?: string | number | null
}

const props = withDefaults(
  defineProps<{
    symbols: string[]
    modelValue?: string
    playbook?: TradingPlaybook | null
    positions?: SimplePositionItem[]
    orders?: OrderListItem[]
    focusedPlanId?: string | null
    defaultInterval?: MarketInterval
    instType?: 'SWAP' | 'SPOT'
    environment?: 'live' | 'sandbox'
  }>(),
  {
    modelValue: '',
    playbook: null,
    positions: () => [],
    orders: () => [],
    focusedPlanId: null,
    defaultInterval: '1h',
    instType: 'SWAP',
    environment: 'live',
  },
)

const emit = defineEmits<{
  'update:modelValue': [symbol: string]
  'price-updated': [payload: { symbol: string; price: number; change24h: number | null }]
  'open-vision': []
}>()

const intervals: Array<{ label: string; value: MarketInterval }> = [
  { label: '15m', value: '15m' },
  { label: '1H', value: '1h' },
  { label: '4H', value: '4h' },
  { label: '1D', value: '1d' },
]

const mainOverlayOptions = [
  { key: 'ema' as const, label: 'EMA 7/20/50/200' },
  { key: 'ma' as const, label: 'MA 5/10/20' },
  { key: 'boll' as const, label: 'BOLL' },
]

const subPanelOptions = [
  { key: 'vol' as const, label: 'VOL' },
  { key: 'macd' as const, label: 'MACD' },
  { key: 'rsi' as const, label: 'RSI' },
  { key: 'kdj' as const, label: 'KDJ' },
]

const activeInterval = ref<MarketInterval>(props.defaultInterval)
const mainOverlays = reactive({
  ema: true,
  ma: false,
  boll: false,
})
const subPanels = reactive({
  vol: true,
  macd: true,
  rsi: false,
  kdj: false,
})
const showPlanOverlays = ref(true)
const showSentinelOverlays = ref(false)
const showKeyLevels = ref(false)

const loading = ref(false)
const errorText = ref('')
const klines = ref<KlineItem[]>([])
const indicators = ref<MarketIndicators | null>(null)
const hoveredIndex = ref<number | null>(null)
const selectedEnv = ref<'live' | 'sandbox'>(props.environment)
const resolvedInstId = ref<string>('')

const isComparingEnv = computed(() => selectedEnv.value !== props.environment)

const marketSourceTooltip = computed(() => {
  const inst = resolvedInstId.value || `${activeSymbol.value || 'ETHUSDT'}(${props.instType})`
  if (selectedEnv.value === 'sandbox') {
    return `当前 K 线为 OKX 模拟盘永续行情 (${inst})，与模拟盘 Agent 实际成交与止损触发一致（含模拟盘真实盘口插针）。点击可切换查看实盘永续对比`
  }
  return `当前 K 线为 OKX 正式实盘永续行情 (${inst})，点击可切换查看模拟盘永续对比`
})

function toggleMarketEnv() {
  selectedEnv.value = selectedEnv.value === 'sandbox' ? 'live' : 'sandbox'
}

const chartEl = ref<HTMLElement | null>(null)
let chart: ECharts | null = null
let resizeObserver: ResizeObserver | null = null
let refreshTimer: ReturnType<typeof setInterval> | null = null
let reqSeq = 0
let zoomState: { start: number; end: number } = { start: 45, end: 100 }

function canonSym(raw?: string | null): string {
  const s = String(raw || '').trim().toUpperCase()
  return s.replace(/-SWAP$/i, '').replace(/[-_/]/g, '')
}

const normalizedSymbols = computed<string[]>(() => {
  const set = new Set<string>()
  for (const s of props.symbols || []) {
    const c = canonSym(s)
    if (c) set.add(c)
  }
  for (const p of props.positions || []) {
    const c = canonSym(p.symbol)
    if (c) set.add(c)
  }
  for (const pl of props.playbook?.action_plans || []) {
    const c = canonSym(pl.symbol)
    if (c) set.add(c)
  }
  for (const wt of props.playbook?.wakeup_triggers || []) {
    const c = canonSym(wt.symbol)
    if (c) set.add(c)
  }
  return Array.from(set)
})

const activeSymbol = ref<string>('')

function resolveInitialSymbol(): string {
  const propCanon = canonSym(props.modelValue)
  if (propCanon && normalizedSymbols.value.includes(propCanon)) return propCanon
  return normalizedSymbols.value[0] || propCanon || 'ETHUSDT'
}

function selectSymbol(sym: string) {
  const c = canonSym(sym)
  if (!c || c === activeSymbol.value) return
  activeSymbol.value = c
  emit('update:modelValue', c)
  zoomState = { start: 45, end: 100 }
  void fetchMarketData(true)
}

function selectInterval(tf: MarketInterval) {
  if (tf === activeInterval.value) return
  activeInterval.value = tf
  zoomState = { start: 45, end: 100 }
  void fetchMarketData(true)
}

function toggleMainOverlay(key: 'ema' | 'ma' | 'boll') {
  mainOverlays[key] = !mainOverlays[key]
}

function toggleSubPanel(key: 'vol' | 'macd' | 'rsi' | 'kdj') {
  subPanels[key] = !subPanels[key]
}

function adjustZoom(mode: 'in' | 'out' | 'reset') {
  if (mode === 'reset') {
    zoomState = { start: 45, end: 100 }
  } else {
    const span = Math.max(8, zoomState.end - zoomState.start)
    const nextSpan = mode === 'in' ? Math.max(12, span * 0.72) : Math.min(100, span * 1.38)
    // 以右侧最新K线为锚点缩放，避免放大后视野跑偏
    const anchorEnd = zoomState.end >= 98 ? 100 : zoomState.end
    const nextStart = Math.max(0, anchorEnd - nextSpan)
    const nextEnd = Math.min(100, nextStart + nextSpan)
    zoomState = {
      start: Number(nextStart.toFixed(2)),
      end: Number(nextEnd.toFixed(2)),
    }
  }
  chart?.dispatchAction({
    type: 'dataZoom',
    start: zoomState.start,
    end: zoomState.end,
  })
}

function hasPositionOn(sym: string): boolean {
  const c = canonSym(sym)
  return (props.positions || []).some((p) => canonSym(p.symbol) === c)
}

function isOrderLive(status?: string): boolean {
  const s = String(status || '').toLowerCase()
  return s === 'open' || s === 'live' || s === 'pending' || s === 'partial' || s === 'partially_filled'
}

function hasActiveOrderOn(sym: string): boolean {
  const c = canonSym(sym)
  return (props.orders || []).some((o) => canonSym(o.symbol) === c && isOrderLive(o.status) && !o.isAlgoOrder)
}

const activeSymbolPlans = computed<ActionPlanItem[]>(() => {
  const target = canonSym(activeSymbol.value)
  if (!target) return []
  return (props.playbook?.action_plans || []).filter(
    (p) =>
      canonSym(p.symbol) === target &&
      ['watching', 'order_resting', 'confirming', 'in_position', 'tp1_hit'].includes(p.status),
  )
})

const activeSymbolPositions = computed(() => {
  const target = canonSym(activeSymbol.value)
  return (props.positions || []).filter((p) => canonSym(p.symbol) === target)
})

const activeSymbolOrders = computed(() => {
  const target = canonSym(activeSymbol.value)
  return (props.orders || []).filter(
    (o) => canonSym(o.symbol) === target && isOrderLive(o.status) && !o.isAlgoOrder && Number(o.price) > 0,
  )
})

const activeSymbolTriggers = computed<WakeupTrigger[]>(() => {
  const target = canonSym(activeSymbol.value)
  if (!target) return []
  return (props.playbook?.wakeup_triggers || []).filter(
    (wt) =>
      canonSym(wt.symbol) === target &&
      (wt.status === 'watching' || wt.status === 'armed') &&
      wt.kind !== 'scheduled_time',
  )
})

const planOverlayCount = computed(
  () =>
    activeSymbolPlans.value.length +
    activeSymbolPositions.value.length +
    activeSymbolOrders.value.length,
)

const activeSubPanelList = computed<Array<'vol' | 'macd' | 'rsi' | 'kdj'>>(() => {
  const list: Array<'vol' | 'macd' | 'rsi' | 'kdj'> = []
  if (subPanels.vol) list.push('vol')
  if (subPanels.macd) list.push('macd')
  if (subPanels.rsi) list.push('rsi')
  if (subPanels.kdj) list.push('kdj')
  return list
})

const chartHeightPx = computed(() => {
  const count = activeSubPanelList.value.length
  if (count === 0) return 500
  if (count === 1) return 580
  if (count === 2) return 660
  if (count === 3) return 740
  return 820
})

const computedSeries = computed(() => {
  const rows = klines.value
  const opens = rows.map((r) => Number(r.open))
  const highs = rows.map((r) => Number(r.high))
  const lows = rows.map((r) => Number(r.low))
  const closes = rows.map((r) => Number(r.close))
  const volumes = rows.map((r) => Number(r.volume))
  const times = rows.map((r) => formatKlineTime(r.time, activeInterval.value))
  return {
    rows,
    opens,
    highs,
    lows,
    closes,
    volumes,
    times,
    ema7: calcEMA(closes, 7),
    ema20: calcEMA(closes, 20),
    ema50: calcEMA(closes, 50),
    ema200: calcEMA(closes, 200),
    ma5: calcSMA(closes, 5),
    ma10: calcSMA(closes, 10),
    ma20: calcSMA(closes, 20),
    boll: calcBOLL(closes, 20, 2),
    macd: calcMACD(closes, 12, 26, 9),
    rsi6: calcRSI(closes, 6),
    rsi14: calcRSI(closes, 14),
    kdj: calcKDJ(highs, lows, closes, 9, 3, 3),
  }
})

const liveLatestPrice = computed<number | null>(() => {
  const indPx = Number(indicators.value?.latestPrice)
  if (Number.isFinite(indPx) && indPx > 0) return indPx
  const closes = computedSeries.value.closes
  return closes.length ? closes[closes.length - 1] : null
})

const change24hNum = computed<number | null>(() => {
  const n = Number(indicators.value?.change24h)
  return Number.isFinite(n) ? n : null
})

const changeClass = computed(() => {
  if (change24hNum.value === null) return ''
  return change24hNum.value >= 0 ? 'text-up' : 'text-down'
})

const activeBarReadout = computed(() => {
  const s = computedSeries.value
  if (!s.rows.length) return null
  const idx =
    hoveredIndex.value !== null && hoveredIndex.value >= 0 && hoveredIndex.value < s.rows.length
      ? hoveredIndex.value
      : s.rows.length - 1
  const open = s.opens[idx]
  const close = s.closes[idx]
  const high = s.highs[idx]
  const low = s.lows[idx]
  const prevClose = idx > 0 ? s.closes[idx - 1] : open
  const changePct = prevClose > 0 ? ((close - prevClose) / prevClose) * 100 : 0
  return {
    timeLabel: s.times[idx],
    open,
    high,
    low,
    close,
    isUp: close >= open,
    changePct,
    ema7: s.ema7[idx] ?? '-',
    ema20: s.ema20[idx] ?? '-',
    ema50: s.ema50[idx] ?? '-',
    ema200: s.ema200[idx] ?? '-',
    ma5: s.ma5[idx] ?? '-',
    ma10: s.ma10[idx] ?? '-',
    ma20: s.ma20[idx] ?? '-',
    bollUp: s.boll.upper[idx] ?? '-',
    bollMid: s.boll.mid[idx] ?? '-',
    bollLow: s.boll.lower[idx] ?? '-',
    macdDif: s.macd.dif[idx] ?? '-',
    macdDea: s.macd.dea[idx] ?? '-',
    rsi14: s.rsi14[idx] ?? '-',
    kdjK: s.kdj.k[idx] ?? '-',
    kdjD: s.kdj.d[idx] ?? '-',
    kdjJ: s.kdj.j[idx] ?? '-',
  }
})

function trendLabel(rec?: string): string {
  if (rec === 'bullish') return '技术偏多'
  if (rec === 'bearish') return '技术偏空'
  return '区间震荡'
}

function formatKlineTime(raw: string, interval: MarketInterval): string {
  const num = Number(raw)
  const date = Number.isFinite(num) && num > 1e9 ? new Date(num) : new Date(raw)
  if (Number.isNaN(date.getTime())) return String(raw).slice(0, 16)
  if (interval === '1d') {
    return date.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
  }
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

type MarkLabelPos =
  | 'insideEndTop'
  | 'insideEndBottom'
  | 'insideStartTop'
  | 'insideStartBottom'
  | 'insideMiddleTop'

function makePriceMarkLine(
  label: string,
  price: number,
  color: string,
  lineType: 'solid' | 'dashed' | 'dotted' = 'dashed',
  emphasized = false,
  labelPos: MarkLabelPos = 'insideEndTop',
): Record<string, unknown> {
  return {
    name: label,
    yAxis: price,
    lineStyle: {
      color,
      type: lineType,
      width: emphasized ? 1.8 : 1.2,
      opacity: emphasized ? 0.96 : 0.82,
    },
    label: {
      show: true,
      position: labelPos,
      distance: [4, 2],
      formatter: `${label} ${formatDynamicPrice(price)}`,
      color: '#FFFFFF',
      backgroundColor: color,
      fontSize: 10,
      fontWeight: 600,
      padding: [2, 5],
      borderRadius: 3,
    },
  }
}

function buildOverlayMarks() {
  const markLines: Array<Record<string, unknown>> = []
  const markAreas: Array<[Record<string, unknown>, Record<string, unknown>]> = []

  // 计算当前可视窗口价格跨度，用于同侧标签防重叠错峰排布
  const s = computedSeries.value
  const totalLen = s.rows.length
  const visStart = Math.max(0, Math.floor((zoomState.start / 100) * totalLen))
  const visEnd = Math.min(totalLen, Math.ceil((zoomState.end / 100) * totalLen))
  let visMin = Infinity
  let visMax = -Infinity
  for (let i = visStart; i < visEnd; i++) {
    if (s.lows[i] < visMin) visMin = s.lows[i]
    if (s.highs[i] > visMax) visMax = s.highs[i]
  }
  const priceSpan = Number.isFinite(visMax - visMin) && visMax > visMin ? visMax - visMin : 1
  const nearGap = priceSpan * 0.055

  const rightEntries: Array<{
    label: string
    price: number
    color: string
    lineType: 'solid' | 'dashed' | 'dotted'
    emphasized: boolean
  }> = []
  const leftEntries: Array<{
    label: string
    price: number
    color: string
    lineType: 'solid' | 'dashed' | 'dotted'
    emphasized: boolean
  }> = []

  const hasNearPrice = (
    list: Array<{ price: number }>,
    px: number,
    tolRatio = 0.0015,
  ) => list.some((it) => Math.abs(it.price - px) / Math.max(1e-9, px) < tolRatio)

  // 当前最新价水平参考线（标签位于右侧 Y 轴外沿）
  if (liveLatestPrice.value && liveLatestPrice.value > 0) {
    const pxColor = (change24hNum.value ?? 0) >= 0 ? '#10B981' : '#EF4444'
    markLines.push({
      name: '现价',
      yAxis: liveLatestPrice.value,
      lineStyle: { color: pxColor, type: 'dotted', width: 1, opacity: 0.75 },
      label: {
        show: true,
        position: 'end',
        formatter: formatDynamicPrice(liveLatestPrice.value),
        color: '#FFFFFF',
        backgroundColor: pxColor,
        fontSize: 10.5,
        fontWeight: 700,
        padding: [2, 6],
        borderRadius: 3,
      },
    })
  }

  if (showPlanOverlays.value) {
    // 1. 当前持仓均价 + 止损止盈
    for (const pos of activeSymbolPositions.value) {
      const entry = Number(pos.avgPrice ?? pos.costPrice ?? 0)
      const isLong = String(pos.side).toLowerCase() === 'long'
      if (entry > 0) {
        rightEntries.push({
          label: isLong ? '持仓多' : '持仓空',
          price: entry,
          color: isLong ? '#16A34A' : '#DC2626',
          lineType: 'solid',
          emphasized: true,
        })
      }
      if (pos.stopLossPrice && Number(pos.stopLossPrice) > 0) {
        rightEntries.push({
          label: '持仓止损',
          price: Number(pos.stopLossPrice),
          color: '#DC2626',
          lineType: 'dashed',
          emphasized: false,
        })
      }
      if (pos.takeProfitPrice && Number(pos.takeProfitPrice) > 0) {
        rightEntries.push({
          label: '持仓止盈',
          price: Number(pos.takeProfitPrice),
          color: '#059669',
          lineType: 'dashed',
          emphasized: false,
        })
      }
    }

    // 2. 活动挂单
    for (const ord of activeSymbolOrders.value) {
      const px = Number(ord.price)
      if (px > 0) {
        const prefix = ord.executionRole === 'playbook_resting_limit' ? '预挂' : '挂单'
        const dir = ord.side === 'buy' ? '多' : '空'
        rightEntries.push({
          label: `${prefix}${dir}`,
          price: px,
          color: '#D97706',
          lineType: 'solid',
          emphasized: true,
        })
      }
    }

    // 3. CIO 行动计划（V8 极简狙击完整叠加：多空入场区 + 挂单中值 + SL/TP1/TP2 + 未成交作废线 + 战略证伪线）
    for (const plan of activeSymbolPlans.value) {
      const isFocused = Boolean(props.focusedPlanId && props.focusedPlanId === plan.plan_id)
      const isLong = plan.direction === 'long'
      const isInPosition = plan.status === 'in_position' || plan.status === 'tp1_hit'
      const zoneColor = isLong ? 'rgba(22, 163, 74, 0.08)' : 'rgba(220, 38, 38, 0.08)'
      const borderColor = isLong ? '#16A34A' : '#DC2626'
      const low = Number(plan.entry_zone_low)
      const high = Number(plan.entry_zone_high)
      const dirTag = isLong ? '多' : '空'
      const gradePrefix = plan.sniper_grade ? `${plan.sniper_grade.slice(0, 2)}·` : ''
      if (!isInPosition && low > 0 && high > 0) {
        markAreas.push([
          {
            name: `${gradePrefix}挂${dirTag}区 ${formatDynamicPrice(low)}-${formatDynamicPrice(high)}`,
            yAxis: Math.min(low, high),
            itemStyle: {
              color: zoneColor,
              borderColor,
              borderWidth: isFocused ? 1.5 : 0.9,
              borderType: 'dashed',
            },
            label: {
              show: true,
              position: 'insideLeft',
              color: borderColor,
              fontSize: 10,
              fontWeight: 600,
              padding: [2, 6],
            },
          },
          { yAxis: Math.max(low, high) },
        ])
      }
      // 预挂 Maker 限价精准线（若交易所挂单列表尚未含同价位，则由计划表直接标出）
      const restPx = Number(plan.resting_order_price || 0)
      if (!isInPosition && restPx > 0 && !hasNearPrice(rightEntries, restPx)) {
        rightEntries.push({
          label: `预挂${dirTag}`,
          price: restPx,
          color: '#D97706',
          lineType: 'solid',
          emphasized: isFocused || plan.status === 'order_resting',
        })
      }
      // V8 未成交作废撤单线（左侧错峰展示，防止与右侧 SL/TP 标签重叠）
      const cxlPx = Number(plan.cancel_if_price || 0)
      if (!isInPosition && cxlPx > 0 && !hasNearPrice(leftEntries, cxlPx)) {
        leftEntries.push({
          label: `作废撤${dirTag}`,
          price: cxlPx,
          color: '#B45309',
          lineType: 'dotted',
          emphasized: isFocused,
        })
      }
      const sl = Number(plan.current_stop_loss || plan.stop_loss_price || 0)
      if (sl > 0 && !hasNearPrice(rightEntries, sl)) {
        rightEntries.push({
          label: plan.breakeven_moved ? '保本SL' : `止损SL(${dirTag})`,
          price: sl,
          color: '#EF4444',
          lineType: 'dashed',
          emphasized: isFocused,
        })
      }
      // 持仓中或选中聚焦该计划时绘制 TP1/TP2/TP3，方便一眼核对整套狙击赔率结构
      if (isInPosition || isFocused) {
        if (plan.status !== 'tp1_hit' && plan.tp1_price && Number(plan.tp1_price) > 0 && !hasNearPrice(rightEntries, Number(plan.tp1_price))) {
          rightEntries.push({
            label: 'TP1(保本)',
            price: Number(plan.tp1_price),
            color: '#10B981',
            lineType: 'dashed',
            emphasized: isFocused,
          })
        }
        if (!plan.tp2_executed_at && plan.tp2_price && Number(plan.tp2_price) > 0 && !hasNearPrice(rightEntries, Number(plan.tp2_price))) {
          rightEntries.push({
            label: 'TP2',
            price: Number(plan.tp2_price),
            color: '#047857',
            lineType: 'dotted',
            emphasized: isFocused,
          })
        }
        if (plan.tp3_price && Number(plan.tp3_price) > 0 && !hasNearPrice(rightEntries, Number(plan.tp3_price))) {
          rightEntries.push({
            label: 'TP3',
            price: Number(plan.tp3_price),
            color: '#065F46',
            lineType: 'dotted',
            emphasized: isFocused,
          })
        }
      }
    }

    // 3.2 V8 1D 战略证伪硬开关线（仅当当前标的是单标的或计划表关联标的时绘于左侧）
    const falsifPx = Number(props.playbook?.strategic_view?.falsification_price || 0)
    const isTrackedByPlaybook =
      activeSymbolPlans.value.length > 0 ||
      (props.playbook?.capital_plan?.symbol_budgets || []).some(
        (b) => canonSym(b.symbol) === canonSym(activeSymbol.value),
      )
    if (falsifPx > 0 && isTrackedByPlaybook && !hasNearPrice(leftEntries, falsifPx)) {
      leftEntries.push({
        label: '1D证伪线',
        price: falsifPx,
        color: '#9333EA',
        lineType: 'dashed',
        emphasized: false,
      })
    }
  }

  // 3.5 零 Token 条件唤醒哨兵（独立开关，标签统一放左侧与右侧持仓/止盈止损错峰隔离）
  if (showSentinelOverlays.value) {
    for (const wt of activeSymbolTriggers.value) {
      if (wt.kind === 'breakout_retest') {
        const isArmed = wt.status === 'armed'
        const lv = Number(wt.break_level || 0)
        const lineColor = isArmed ? '#D97706' : '#4F46E5'
        if (lv > 0) {
          leftEntries.push({
            label: isArmed ? '已破待回抽' : '哨兵破位',
            price: lv,
            color: lineColor,
            lineType: isArmed ? 'dashed' : 'dotted',
            emphasized: isArmed,
          })
        }
        const zLow = Number(wt.retest_zone_low || 0)
        const zHigh = Number(wt.retest_zone_high || 0)
        if (zLow > 0 && zHigh > 0) {
          markAreas.push([
            {
              name: `${isArmed ? '回抽唤醒区' : '回抽带'} ${formatDynamicPrice(zLow)}-${formatDynamicPrice(zHigh)}`,
              yAxis: Math.min(zLow, zHigh),
              itemStyle: {
                color: isArmed ? 'rgba(217, 119, 6, 0.10)' : 'rgba(79, 70, 229, 0.06)',
                borderColor: lineColor,
                borderWidth: isArmed ? 1.1 : 0.7,
                borderType: 'dotted',
              },
              label: {
                show: true,
                position: 'insideBottomLeft',
                color: lineColor,
                fontSize: 9.5,
                fontWeight: 600,
                padding: [2, 6],
              },
            },
            { yAxis: Math.max(zLow, zHigh) },
          ])
        }
      } else {
        const tp = Number(wt.target_price || 0)
        if (tp > 0) {
          const isGuard = wt.purpose === 'position_guard'
          const tag = isGuard
            ? '持仓哨兵'
            : wt.kind === 'candle_close'
              ? `${(wt.timeframe || '1h').toUpperCase()}收盘哨兵`
              : '唤醒哨兵'
          leftEntries.push({
            label: tag,
            price: tp,
            color: isGuard ? '#9333EA' : '#4F46E5',
            lineType: 'dotted',
            emphasized: isGuard,
          })
        }
      }
    }
  }

  // 4. 长期战略支撑 / 阻力位（可选开关，标签放左侧）
  if (showKeyLevels.value && props.playbook?.strategic_view) {
    const sv = props.playbook.strategic_view
    for (const sup of (sv.key_supports || []).slice(0, 3)) {
      const n = Number(sup)
      if (n > 0) leftEntries.push({ label: '支撑', price: n, color: '#0EA5E9', lineType: 'dotted', emphasized: false })
    }
    for (const res of (sv.key_resistances || []).slice(0, 3)) {
      const n = Number(res)
      if (n > 0) leftEntries.push({ label: '阻力', price: n, color: '#8B5CF6', lineType: 'dotted', emphasized: false })
    }
  }

  // 同侧近距离标签防碰撞错峰排布
  const pushStaggered = (
    entries: typeof rightEntries,
    primaryPos: MarkLabelPos,
    altPos: MarkLabelPos,
    midPos: MarkLabelPos,
  ) => {
    const sorted = [...entries].sort((a, b) => b.price - a.price)
    let prevPrice: number | null = null
    let prevSlot = 0
    for (const e of sorted) {
      let slot = 0
      if (prevPrice !== null && Math.abs(prevPrice - e.price) < nearGap) {
        slot = (prevSlot + 1) % 3
      }
      const pos = slot === 0 ? primaryPos : slot === 1 ? altPos : midPos
      markLines.push(makePriceMarkLine(e.label, e.price, e.color, e.lineType, e.emphasized, pos))
      prevPrice = e.price
      prevSlot = slot
    }
  }

  pushStaggered(rightEntries, 'insideEndTop', 'insideEndBottom', 'insideMiddleTop')
  pushStaggered(leftEntries, 'insideStartTop', 'insideStartBottom', 'insideMiddleTop')

  return { markLines, markAreas }
}

function renderChart() {
  if (!chartEl.value) return
  const s = computedSeries.value
  if (!s.rows.length) {
    chart?.clear()
    return
  }

  if (!chart) {
    chart = echarts.init(chartEl.value)
    chart.on('datazoom', () => {
      const opt = chart?.getOption() as any
      const dz = opt?.dataZoom?.[0]
      if (dz && typeof dz.start === 'number' && typeof dz.end === 'number') {
        zoomState = { start: dz.start, end: dz.end }
      }
    })
    chart.on('updateAxisPointer', (evt: any) => {
      const idx = evt?.axesInfo?.[0]?.value
      if (typeof idx === 'number' && Number.isFinite(idx)) {
        hoveredIndex.value = idx
      }
    })
    chart.on('globalout', () => {
      hoveredIndex.value = null
    })
  }

  const subList = activeSubPanelList.value
  const subCount = subList.length
  const sliderSpace = 5.5
  const topPad = 2.5
  const gap = 2.5
  const subHeight = subCount === 0 ? 0 : subCount === 1 ? 15 : subCount === 2 ? 12.5 : 10.5
  const mainHeight = 100 - topPad - sliderSpace - subCount * (subHeight + gap)

  const grids: Array<Record<string, unknown>> = [
    { left: 10, right: 78, top: `${topPad}%`, height: `${mainHeight}%` },
  ]
  const xAxes: Array<Record<string, unknown>> = [
    {
      type: 'category',
      gridIndex: 0,
      data: s.times,
      boundaryGap: true,
      axisLine: { lineStyle: { color: '#E2E8F0' } },
      axisTick: { show: false },
      axisLabel: { show: subCount === 0, color: '#64748B', fontSize: 10, hideOverlap: true },
      splitLine: { show: false },
    },
  ]
  const yAxes: Array<Record<string, unknown>> = [
    {
      gridIndex: 0,
      position: 'right',
      scale: true,
      boundaryGap: ['5%', '5%'],
      splitNumber: 6,
      axisLabel: {
        color: '#64748B',
        fontSize: 10.5,
        formatter: (v: number) => formatDynamicPrice(v),
      },
      splitLine: { lineStyle: { color: '#F1F5F9', type: 'dashed' } },
    },
  ]

  subList.forEach((panelKey, idx) => {
    const gridIdx = idx + 1
    const topPct = topPad + mainHeight + gap + idx * (subHeight + gap)
    grids.push({ left: 10, right: 78, top: `${topPct}%`, height: `${subHeight}%` })
    xAxes.push({
      type: 'category',
      gridIndex: gridIdx,
      data: s.times,
      boundaryGap: true,
      axisLine: { lineStyle: { color: '#E2E8F0' } },
      axisTick: { show: false },
      axisLabel: {
        show: idx === subCount - 1,
        color: '#64748B',
        fontSize: 10,
        hideOverlap: true,
      },
      splitLine: { show: false },
    })
    const isOsc = panelKey === 'rsi' || panelKey === 'kdj'
    yAxes.push({
      gridIndex: gridIdx,
      position: 'right',
      scale: !isOsc,
      min: panelKey === 'rsi' ? 0 : undefined,
      max: panelKey === 'rsi' ? 100 : undefined,
      splitNumber: 2,
      axisLabel: {
        color: '#94A3B8',
        fontSize: 9.5,
        formatter: (val: number) =>
          panelKey === 'vol'
            ? Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(val)
            : String(Number(val.toFixed(2))),
      },
      splitLine: { lineStyle: { color: '#F8FAFC' } },
    })
  })

  const { markLines, markAreas } = buildOverlayMarks()
  const series: Array<Record<string, unknown>> = [
    {
      name: 'K线',
      type: 'candlestick',
      xAxisIndex: 0,
      yAxisIndex: 0,
      data: s.rows.map((r) => [Number(r.open), Number(r.close), Number(r.low), Number(r.high)]),
      itemStyle: {
        color: '#10B981',
        color0: '#EF4444',
        borderColor: '#10B981',
        borderColor0: '#EF4444',
      },
      markLine: markLines.length
        ? {
            silent: true,
            symbol: ['none', 'none'],
            animation: false,
            data: markLines,
          }
        : undefined,
      markArea: markAreas.length
        ? {
            silent: true,
            animation: false,
            data: markAreas,
          }
        : undefined,
    },
  ]

  const lineSeries = (name: string, data: IndicatorValue[], color: string, width = 1.25, dash = false) => ({
    name,
    type: 'line',
    xAxisIndex: 0,
    yAxisIndex: 0,
    data,
    showSymbol: false,
    smooth: false,
    lineStyle: { color, width, type: dash ? 'dashed' : 'solid' },
    itemStyle: { color },
  })

  if (mainOverlays.ema) {
    series.push(
      lineSeries('EMA7', s.ema7, '#2563EB', 1.2),
      lineSeries('EMA20', s.ema20, '#D97706', 1.35),
      lineSeries('EMA50', s.ema50, '#7C3AED', 1.35),
      lineSeries('EMA200', s.ema200, '#0F172A', 1.5, true),
    )
  }

  if (mainOverlays.ma) {
    series.push(
      lineSeries('MA5', s.ma5, '#0284C7', 1.15),
      lineSeries('MA10', s.ma10, '#EA580C', 1.15),
      lineSeries('MA20', s.ma20, '#9333EA', 1.25),
    )
  }

  if (mainOverlays.boll) {
    series.push(
      lineSeries('BOLL上轨', s.boll.upper, '#0D9488', 1.1, true),
      lineSeries('BOLL中轨', s.boll.mid, '#0F766E', 1.2),
      lineSeries('BOLL下轨', s.boll.lower, '#0D9488', 1.1, true),
    )
  }

  // 副图序列
  subList.forEach((panelKey, idx) => {
    const gridIdx = idx + 1
    if (panelKey === 'vol') {
      series.push({
        name: '成交量',
        type: 'bar',
        xAxisIndex: gridIdx,
        yAxisIndex: gridIdx,
        data: s.rows.map((r) => ({
          value: Number(r.volume),
          itemStyle: {
            color: Number(r.close) >= Number(r.open) ? 'rgba(16, 185, 129, 0.45)' : 'rgba(239, 68, 68, 0.45)',
          },
        })),
      })
    } else if (panelKey === 'macd') {
      series.push(
        {
          name: 'MACD柱',
          type: 'bar',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.macd.hist.map((v) => ({
            value: v,
            itemStyle: {
              color: typeof v === 'number' && v >= 0 ? 'rgba(16, 185, 129, 0.55)' : 'rgba(239, 68, 68, 0.55)',
            },
          })),
        },
        {
          name: 'DIF',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.macd.dif,
          showSymbol: false,
          lineStyle: { color: '#2563EB', width: 1.2 },
          itemStyle: { color: '#2563EB' },
        },
        {
          name: 'DEA',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.macd.dea,
          showSymbol: false,
          lineStyle: { color: '#D97706', width: 1.2 },
          itemStyle: { color: '#D97706' },
        },
      )
    } else if (panelKey === 'rsi') {
      series.push(
        {
          name: 'RSI14',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.rsi14,
          showSymbol: false,
          lineStyle: { color: '#7C3AED', width: 1.3 },
          itemStyle: { color: '#7C3AED' },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: '#CBD5E1', type: 'dashed', width: 1 },
            label: { show: false },
            data: [{ yAxis: 70 }, { yAxis: 30 }],
          },
        },
        {
          name: 'RSI6',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.rsi6,
          showSymbol: false,
          lineStyle: { color: '#EC4899', width: 1.05, opacity: 0.75 },
          itemStyle: { color: '#EC4899' },
        },
      )
    } else if (panelKey === 'kdj') {
      series.push(
        {
          name: 'K',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.kdj.k,
          showSymbol: false,
          lineStyle: { color: '#0284C7', width: 1.2 },
          itemStyle: { color: '#0284C7' },
        },
        {
          name: 'D',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.kdj.d,
          showSymbol: false,
          lineStyle: { color: '#D97706', width: 1.2 },
          itemStyle: { color: '#D97706' },
        },
        {
          name: 'J',
          type: 'line',
          xAxisIndex: gridIdx,
          yAxisIndex: gridIdx,
          data: s.kdj.j,
          showSymbol: false,
          lineStyle: { color: '#DB2777', width: 1.1 },
          itemStyle: { color: '#DB2777' },
        },
      )
    }
  })

  const allXIndexes = xAxes.map((_, idx) => idx)

  chart.setOption(
    {
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'cross',
          lineStyle: { color: '#94A3B8', width: 1, type: 'dashed' },
          crossStyle: { color: '#94A3B8', width: 1 },
        },
        backgroundColor: 'rgba(15, 23, 42, 0.92)',
        borderColor: 'rgba(148, 163, 184, 0.25)',
        textStyle: { color: '#F8FAFC', fontSize: 11.5 },
        formatter(params: any) {
          const items = Array.isArray(params) ? params : [params]
          const idx = items[0]?.dataIndex
          if (typeof idx !== 'number' || !s.rows[idx]) return ''
          const o = s.opens[idx]
          const c = s.closes[idx]
          const h = s.highs[idx]
          const l = s.lows[idx]
          const v = s.volumes[idx]
          const color = c >= o ? '#34D399' : '#F87171'
          const lines = [
            `<div style="font-weight:700;margin-bottom:4px;">${activeSymbol.value} · ${s.times[idx]}</div>`,
            `<div>开: <b>${formatDynamicPrice(o)}</b> &nbsp; 收: <b style="color:${color}">${formatDynamicPrice(c)}</b></div>`,
            `<div>高: <b>${formatDynamicPrice(h)}</b> &nbsp; 低: <b>${formatDynamicPrice(l)}</b></div>`,
            `<div>量: <b>${Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(v)}</b></div>`,
          ]
          if (subPanels.macd && s.macd.dif[idx] !== '-') {
            lines.push(`<div style="margin-top:3px;color:#93C5FD">MACD: DIF ${s.macd.dif[idx]} / DEA ${s.macd.dea[idx]} / 柱 ${s.macd.hist[idx]}</div>`)
          }
          if (subPanels.rsi && s.rsi14[idx] !== '-') {
            lines.push(`<div style="color:#C4B5FD">RSI14: ${s.rsi14[idx]} &nbsp; RSI6: ${s.rsi6[idx]}</div>`)
          }
          return lines.join('')
        },
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: grids,
      xAxis: xAxes,
      yAxis: yAxes,
      dataZoom: [
        {
          type: 'inside',
          xAxisIndex: allXIndexes,
          start: zoomState.start,
          end: zoomState.end,
          zoomLock: true,
          zoomOnMouseWheel: false,
          moveOnMouseWheel: false,
          moveOnMouseMove: true,
          preventDefaultMouseMove: false,
        },
        {
          type: 'slider',
          xAxisIndex: allXIndexes,
          bottom: 4,
          height: 16,
          start: zoomState.start,
          end: zoomState.end,
          showDetail: false,
          borderColor: '#E2E8F0',
          fillerColor: 'rgba(37, 99, 235, 0.12)',
          handleStyle: { color: '#2563EB', borderColor: '#2563EB' },
          dataBackground: {
            lineStyle: { color: '#94A3B8', width: 1 },
            areaStyle: { color: '#F1F5F9' },
          },
        },
      ],
      series,
    },
    true,
  )
}

async function fetchMarketData(showSpinner = false) {
  const sym = activeSymbol.value
  if (!sym) return
  const seq = ++reqSeq
  if (showSpinner) loading.value = true
  errorText.value = ''
  try {
    const [kRes, indRes] = await Promise.all([
      marketApi.getKline({
        symbol: sym,
        interval: activeInterval.value,
        limit: 240,
        instType: props.instType,
        environment: selectedEnv.value,
      }),
      marketApi
        .getIndicators({
          symbol: sym,
          interval: activeInterval.value,
          instType: props.instType,
          environment: selectedEnv.value,
        })
        .catch(() => null),
    ])
    if (seq !== reqSeq) return
    klines.value = kRes?.list ?? []
    indicators.value = indRes
    resolvedInstId.value = kRes?.instId || indRes?.instId || ''
    const latestPx = liveLatestPrice.value
    if (latestPx && latestPx > 0) {
      emit('price-updated', {
        symbol: sym,
        price: latestPx,
        change24h: change24hNum.value,
      })
    }
    await nextTick()
    renderChart()
  } catch (e: any) {
    if (seq === reqSeq) {
      errorText.value = e?.message || 'K线行情加载失败，请稍后重试'
    }
  } finally {
    if (seq === reqSeq) loading.value = false
  }
}

watch(
  () => props.environment,
  (env) => {
    if (env && env !== selectedEnv.value) {
      selectedEnv.value = env
    }
  },
)

watch(
  [selectedEnv, () => props.instType],
  () => {
    if (activeSymbol.value) {
      void fetchMarketData(true)
    }
  },
)

watch(
  () => props.modelValue,
  (val) => {
    const c = canonSym(val)
    if (c && c !== activeSymbol.value) {
      activeSymbol.value = c
      zoomState = { start: 45, end: 100 }
      void fetchMarketData(true)
    }
  },
)

watch(
  normalizedSymbols,
  (list) => {
    if (!list.length) return
    if (!activeSymbol.value || !list.includes(activeSymbol.value)) {
      activeSymbol.value = resolveInitialSymbol()
      emit('update:modelValue', activeSymbol.value)
      void fetchMarketData(true)
    }
  },
  { immediate: true },
)

watch(
  [
    () => mainOverlays.ema,
    () => mainOverlays.ma,
    () => mainOverlays.boll,
    () => subPanels.vol,
    () => subPanels.macd,
    () => subPanels.rsi,
    () => subPanels.kdj,
    showPlanOverlays,
    showSentinelOverlays,
    showKeyLevels,
    () => props.playbook,
    () => props.positions,
    () => props.orders,
    () => props.focusedPlanId,
  ],
  async () => {
    await nextTick()
    chart?.resize()
    renderChart()
  },
  { deep: false },
)

onMounted(() => {
  if (!activeSymbol.value) {
    activeSymbol.value = resolveInitialSymbol()
    emit('update:modelValue', activeSymbol.value)
  }
  if (chartEl.value) {
    resizeObserver = new ResizeObserver(() => {
      chart?.resize()
    })
    resizeObserver.observe(chartEl.value)
  }
  void fetchMarketData(true)
  refreshTimer = setInterval(() => {
    void fetchMarketData(false)
  }, 30000)
})

onUnmounted(() => {
  if (refreshTimer) clearInterval(refreshTimer)
  resizeObserver?.disconnect()
  chart?.dispose()
  chart = null
})

defineExpose({
  refresh: () => fetchMarketData(true),
  resize: () => chart?.resize(),
})
</script>

<style scoped>
.kline-terminal-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: 12px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.kline-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 10px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--color-border-light);
  background: #FFFFFF;
}

.kline-menu-btn {
  display: inline-flex;
  align-items: center;
  height: 26px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--color-border);
  background: #F8FAFC;
  color: #334155;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.14s ease;
}

.kline-menu-btn:hover {
  background: #EEF2FF;
  border-color: #BFDBFE;
  color: #1D4ED8;
}

.kline-menu-btn.is-accent {
  color: #1D4ED8;
  background: #EFF6FF;
  border-color: #BFDBFE;
}

.kline-pop-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.kline-pop-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kline-pop-label {
  font-size: 11px;
  font-weight: 700;
  color: #64748B;
}

.kline-pop-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.kline-top-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  min-width: 0;
}

.symbol-pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: var(--color-bg-secondary);
  padding: 3px;
  border-radius: 8px;
  border: 1px solid var(--color-border);
}

.symbol-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: none;
  background: transparent;
  padding: 4px 10px;
  border-radius: 6px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--color-text-secondary);
  cursor: pointer;
  transition: all 0.14s ease;
}

.symbol-pill:hover {
  color: var(--color-text-primary);
}

.symbol-pill.is-active {
  background: #FFFFFF;
  color: var(--color-text-primary);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.sym-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.sym-dot--pos {
  background: #16A34A;
}

.sym-dot--ord {
  background: #D97706;
}

.ticker-strip {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.ticker-price {
  font-size: 20px;
  font-weight: 800;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  color: var(--color-text-primary);
}

.ticker-change {
  font-size: 12px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 5px;
  font-variant-numeric: tabular-nums;
}

.ticker-change.text-up {
  background: #F0FDF4;
  color: #16A34A;
}

.ticker-change.text-down {
  background: #FEF2F2;
  color: #DC2626;
}

.ticker-stats {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.ticker-stats b {
  color: var(--color-text-secondary);
  font-weight: 600;
}

.trend-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 4px;
}

.trend-chip.is-bullish {
  background: #F0FDF4;
  color: #15803D;
}

.trend-chip.is-bearish {
  background: #FEF2F2;
  color: #B91C1C;
}

.trend-chip.is-neutral {
  background: #F1F5F9;
  color: #475569;
}

.market-source-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 700;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.14s ease;
  font-variant-numeric: tabular-nums;
}

.market-source-badge:focus:not(:focus-visible) {
  outline: none;
}

.market-source-badge.is-sandbox {
  background: #FFFBEB;
  border-color: #FDE68A;
  color: #B45309;
}

.market-source-badge.is-sandbox:hover {
  background: #FEF3C7;
  border-color: #F59E0B;
}

.market-source-badge.is-live {
  background: #ECFDF5;
  border-color: #A7F3D0;
  color: #047857;
}

.market-source-badge.is-live:hover {
  background: #D1FAE5;
  border-color: #10B981;
}

.market-source-badge.is-comparing {
  border-style: dashed;
}

.msb-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.msb-inst {
  font-weight: 600;
  opacity: 0.85;
  font-size: 10.5px;
}

.msb-cmp {
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(15, 23, 42, 0.08);
}

.kline-top-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tf-group {
  display: inline-flex;
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: 7px;
  padding: 2px;
  gap: 2px;
}

.tf-btn {
  border: none;
  background: transparent;
  padding: 3px 9px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--color-text-secondary);
  cursor: pointer;
  transition: all 0.14s ease;
}

.tf-btn:hover {
  color: var(--color-text-primary);
}

.tf-btn.is-active {
  background: #FFFFFF;
  color: var(--color-primary);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.toolbar-chip {
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  color: var(--color-text-secondary);
  font-size: 11.5px;
  font-weight: 600;
  padding: 4px 9px;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.toolbar-chip--vision {
  background: #EFF6FF;
  border-color: #BFDBFE;
  color: #1D4ED8;
}

.toolbar-chip--vision:hover {
  background: #DBEAFE;
}

.icon-refresh-btn {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  color: var(--color-text-secondary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.14s ease;
}

.icon-refresh-btn:hover {
  color: var(--color-primary);
  border-color: var(--color-border-active);
}

.icon-refresh-btn.is-spinning :deep(svg) {
  animation: kline-spin 0.9s linear infinite;
}

@keyframes kline-spin {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

/* 指标工具条 */
.indicator-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  padding: 7px 14px;
  background: #F8FAFC;
  border-bottom: 1px solid var(--color-border-light);
}

.ind-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.ind-group-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-muted);
  margin-right: 3px;
}

.ind-divider {
  width: 1px;
  height: 14px;
  background: var(--color-border);
}

.zoom-controls {
  margin-left: auto;
  gap: 3px;
}

.zoom-btn {
  min-width: 24px;
  height: 22px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all 0.14s ease;
}

.zoom-btn:hover {
  border-color: var(--color-border-active);
  color: var(--color-primary);
  background: #EFF6FF;
}

.zoom-btn--reset {
  font-size: 11px;
  padding: 0 7px;
}

.zoom-btn.is-on {
  border-color: #93C5FD;
  background: #EFF6FF;
  color: #1D4ED8;
}

.ind-chip {
  border: 1px solid transparent;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 5px;
  cursor: pointer;
  transition: all 0.12s ease;
}

.ind-chip:focus:not(:focus-visible) {
  outline: none;
}

.ind-chip:hover {
  background: #E2E8F0;
  color: var(--color-text-primary);
}

.ind-chip.is-on {
  background: #FFFFFF;
  border-color: #CBD5E1;
  color: var(--color-primary);
  box-shadow: 0 1px 1px rgba(15, 23, 42, 0.04);
}

.ind-chip--accent.is-on {
  background: #EFF6FF;
  border-color: #93C5FD;
  color: #1D4ED8;
}

.ind-chip--sentinel.is-on {
  border-color: #C4B5FD;
  background: #F5F3FF;
  color: #6D28D9;
}

/* 实时 OHLCV 读数条 */
.readout-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 14px;
  padding: 6px 14px;
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  border-bottom: 1px solid var(--color-border-light);
  background: #FFFFFF;
}

.readout-ohlc {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--color-text-muted);
}

.readout-ohlc b {
  color: var(--color-text-primary);
  font-weight: 600;
}

.ro-time {
  font-weight: 600;
  color: var(--color-text-secondary);
}

.readout-inds {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
}

.ro-ind {
  font-weight: 600;
  font-size: 11px;
}

.text-up {
  color: #16A34A !important;
}

.text-down {
  color: #DC2626 !important;
}

.chart-stage {
  position: relative;
  width: 100%;
  background: #FFFFFF;
  transition: height 0.16s ease;
}

.chart-canvas {
  width: 100%;
  height: 100%;
}

.chart-fallback {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13px;
  color: var(--color-text-muted);
  background: rgba(255, 255, 255, 0.92);
}
</style>
