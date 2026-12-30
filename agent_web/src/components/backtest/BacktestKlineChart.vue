<template>
  <div class="bt-kline-terminal" :class="{ 'is-compact': compact }">
    <!-- 1. 专业终端顶部工具条（对齐实盘 AgentKlineChart） -->
    <div class="kline-top-bar">
      <div class="kline-top-left">
        <span class="sym-badge">{{ normalizedSymbol }}</span>
        <span class="tf-badge">{{ intervalLabel }}</span>

        <div v-if="latestBarMetrics" class="ticker-strip">
          <span class="ticker-price" :class="latestBarMetrics.isUp ? 'text-up' : 'text-down'">
            {{ formatDynamicPrice(latestBarMetrics.close) }}
          </span>
          <span class="ticker-change" :class="latestBarMetrics.isUp ? 'text-up' : 'text-down'">
            {{ latestBarMetrics.changePct >= 0 ? '+' : '' }}{{ latestBarMetrics.changePct.toFixed(2) }}%
          </span>
        </div>

        <span
          v-if="normalizedPlaybook?.strategicBias"
          class="trend-chip"
          :class="`is-${normalizedPlaybook.strategicBias}`"
        >
          {{ biasChipLabel(normalizedPlaybook.strategicBias) }}
        </span>
      </div>

      <div class="kline-top-right">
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

        <el-popover placement="bottom-end" :width="255" trigger="click">
          <template #reference>
            <button type="button" class="kline-menu-btn is-accent">
              叠加 ({{ totalOverlayCount }}) ▾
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
                计划 / 持仓 / 挂单 ({{ planOverlayCount }})
              </button>
              <button
                type="button"
                class="ind-chip"
                :class="{ 'is-on': showTradeMarkers }"
                @click="showTradeMarkers = !showTradeMarkers"
              >
                成交标记 B/S ({{ symbolTradesCount }})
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
                v-if="keyLevelsCount > 0"
                type="button"
                class="ind-chip"
                :class="{ 'is-on': showKeyLevels }"
                @click="showKeyLevels = !showKeyLevels"
              >
                战略支撑阻力 ({{ keyLevelsCount }})
              </button>
            </div>
          </div>
        </el-popover>

        <div class="zoom-group">
          <button type="button" class="zoom-btn" title="放大 K 线" @click="adjustZoom('in')">+</button>
          <button type="button" class="zoom-btn" title="缩小 K 线" @click="adjustZoom('out')">-</button>
          <button type="button" class="zoom-btn zoom-btn--text" title="重置视野" @click="adjustZoom('reset')">重置</button>
          <button
            v-if="currentTime"
            type="button"
            class="zoom-btn zoom-btn--now"
            title="定位到当前模拟时刻 NOW"
            @click="zoomToCurrentTime"
          >
            NOW
          </button>
        </div>
      </div>
    </div>

    <!-- 2. 实时 OHLCV + 选中指标数值读数条（悬停随 K 线联动） -->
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
        <span>量 <b>{{ formatCompactVolume(activeBarReadout.volume) }}</b></span>
      </div>
      <div class="readout-inds">
        <template v-if="mainOverlays.ema">
          <span class="ro-ind" style="color: #2563EB">EMA7 {{ formatDynamicPrice(activeBarReadout.ema7) }}</span>
          <span class="ro-ind" style="color: #D97706">EMA20 {{ formatDynamicPrice(activeBarReadout.ema20) }}</span>
          <span class="ro-ind" style="color: #7C3AED">EMA50 {{ formatDynamicPrice(activeBarReadout.ema50) }}</span>
          <span v-if="activeBarReadout.ema200 !== '-'" class="ro-ind" style="color: #0F172A">
            EMA200 {{ formatDynamicPrice(activeBarReadout.ema200) }}
          </span>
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

    <!-- 3. 主图 + 多副图联动画布 -->
    <div
      v-loading="loading && !hasData"
      class="chart-stage"
      :style="stageStyle"
    >
      <div ref="chartRef" class="chart-canvas" />
      <div v-if="!loading && !hasData" class="chart-empty">
        <el-icon class="empty-icon"><TrendCharts /></el-icon>
        <span class="empty-text">{{ emptyText }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { TrendCharts } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import {
  backtestApi,
  type BacktestActiveOrder,
  type BacktestDecisionRecord,
  type BacktestKlineItem,
  type BacktestLivePlaybookActionPlan,
  type BacktestLivePlaybookPreview,
  type BacktestTradeRecord,
  type KlineInterval,
  type LiveOpenPosition,
} from '@/api/backtest'
import type { TradingPlaybook } from '@/api/agents'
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

interface NormalizedPlanOverlay {
  plan_id: string
  symbol: string
  direction: 'long' | 'short'
  status: string
  entry_zone_low: number
  entry_zone_high: number
  stop_loss_price?: number | null
  tp1_price?: number | null
  tp2_price?: number | null
  tp2_executed_at?: string | null
  tp3_price?: number | null
  breakeven_moved?: boolean
  resting_order_price?: number | null
}

interface NormalizedTriggerOverlay {
  trigger_id: string
  symbol?: string | null
  kind: string
  purpose: string
  label?: string
  target_price?: number | null
  timeframe?: string | null
  break_level?: number | null
  retest_zone_low?: number | null
  retest_zone_high?: number | null
  status: string
}

interface NormalizedPlaybookData {
  strategicBias?: string | null
  keySupports: number[]
  keyResistances: number[]
  actionPlans: NormalizedPlanOverlay[]
  wakeupTriggers: NormalizedTriggerOverlay[]
}

const props = withDefaults(
  defineProps<{
    backtestId: string
    symbol: string
    interval: KlineInterval
    startTime: string
    endTime: string
    /** 当前交易对成交记录，用于在 K 线上标注买卖动作 */
    trades?: BacktestTradeRecord[]
    /** 当前未平持仓（用于成本、目标止盈和保护止损线） */
    positions?: LiveOpenPosition[]
    /** 当前活动挂单（含 P1-4 post_only Maker 回抽限价单） */
    activeOrders?: BacktestActiveOrder[]
    /** 运行中实时 Playbook 快照或完成后最新一版 TradingPlaybook */
    playbook?: BacktestLivePlaybookPreview | TradingPlaybook | null
    /** 回测模拟当前时刻（竖线） */
    currentTime?: string
    /** 是否展示模拟当前时刻之后、回测截止时间之前的 K 线 */
    showFutureKlines?: boolean
    /** 聚焦到决策/成交时刻（竖线 + 视窗） */
    focusTime?: string | null
    /** 当前聚焦的最终决策；只允许传风控复核后的决策记录 */
    focusDecision?: BacktestDecisionRecord | null
    /** 运行中作战台紧凑自适应高度模式 */
    compact?: boolean
  }>(),
  {
    trades: () => [],
    positions: () => [],
    activeOrders: () => [],
    playbook: null,
    currentTime: '',
    showFutureKlines: false,
    focusTime: null,
    focusDecision: null,
    compact: false,
  },
)

const emit = defineEmits<{
  'trade-click': [trade: BacktestTradeRecord]
}>()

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

const mainOverlays = reactive({
  ema: true,
  ma: false,
  boll: false,
})
const subPanels = reactive({
  vol: true,
  macd: !props.compact,
  rsi: false,
  kdj: false,
})
const showPlanOverlays = ref(true)
const showTradeMarkers = ref(true)
const showSentinelOverlays = ref(false)
const showKeyLevels = ref(false)

const loading = ref(false)
const klineList = ref<BacktestKlineItem[]>([])
const loadError = ref('')
const hoveredIndex = ref<number | null>(null)
const chartRef = ref<HTMLElement>()
let chart: ECharts | null = null
let resizeObserver: ResizeObserver | null = null
let reqSeq = 0
let zoomInitialized = false
let zoomState: { start: number; end: number } = { start: 40, end: 100 }
let prevBarCount = 0

function normalizeSymbol(value?: string | null): string {
  return String(value ?? '').replace(/-SWAP$/i, '').replace(/[-_/]/g, '').toUpperCase()
}

const normalizedSymbol = computed(() => normalizeSymbol(props.symbol) || '—')

const intervalLabel = computed(() => {
  const map: Record<string, string> = {
    '1m': '1m',
    '5m': '5m',
    '15m': '15m',
    '30m': '30m',
    '1h': '1H',
    '4h': '4H',
    '1d': '1D',
  }
  return map[props.interval] ?? props.interval
})

function isFullTradingPlaybook(pb: BacktestLivePlaybookPreview | TradingPlaybook): pb is TradingPlaybook {
  return 'action_plans' in pb
}

const normalizedPlaybook = computed<NormalizedPlaybookData | null>(() => {
  const pb = props.playbook
  if (!pb) return null
  if (isFullTradingPlaybook(pb)) {
    return {
      strategicBias: pb.strategic_view?.bias ?? null,
      keySupports: (pb.strategic_view?.key_supports ?? []).map(Number).filter((n) => Number.isFinite(n) && n > 0),
      keyResistances: (pb.strategic_view?.key_resistances ?? []).map(Number).filter((n) => Number.isFinite(n) && n > 0),
      actionPlans: (pb.action_plans ?? []).map((p) => ({
        plan_id: p.plan_id,
        symbol: p.symbol,
        direction: p.direction,
        status: p.status,
        entry_zone_low: Number(p.entry_zone_low),
        entry_zone_high: Number(p.entry_zone_high),
        stop_loss_price: p.current_stop_loss ?? p.stop_loss_price ?? null,
        tp1_price: p.tp1_price ?? null,
        tp2_price: p.tp2_price ?? null,
        tp2_executed_at: p.tp2_executed_at ?? null,
        tp3_price: p.tp3_price ?? null,
        breakeven_moved: Boolean(p.breakeven_moved),
        resting_order_price: p.resting_order_price ?? null,
      })),
      wakeupTriggers: (pb.wakeup_triggers ?? []).map((wt) => ({
        trigger_id: wt.trigger_id,
        symbol: wt.symbol,
        kind: wt.kind,
        purpose: wt.purpose,
        label: wt.label,
        target_price: wt.target_price ?? null,
        timeframe: wt.timeframe ?? null,
        break_level: wt.break_level ?? null,
        retest_zone_low: wt.retest_zone_low ?? null,
        retest_zone_high: wt.retest_zone_high ?? null,
        status: wt.status,
      })),
    }
  }
  return {
    strategicBias: pb.strategicBias ?? null,
    keySupports: (pb.keySupports ?? []).map(Number).filter((n) => Number.isFinite(n) && n > 0),
    keyResistances: (pb.keyResistances ?? []).map(Number).filter((n) => Number.isFinite(n) && n > 0),
    actionPlans: (pb.actionPlans ?? []).map((p: BacktestLivePlaybookActionPlan) => ({
      plan_id: p.plan_id,
      symbol: p.symbol,
      direction: p.direction,
      status: p.status,
      entry_zone_low: Number(p.entry_zone_low),
      entry_zone_high: Number(p.entry_zone_high),
      stop_loss_price: p.stop_loss_price ?? null,
      tp1_price: p.tp1_price ?? null,
      tp2_price: p.tp2_price ?? null,
      tp2_executed_at: p.tp2_executed_at ?? null,
      tp3_price: p.tp3_price ?? null,
      breakeven_moved: Boolean(p.breakeven_moved),
      resting_order_price: p.resting_order_price ?? null,
    })),
    wakeupTriggers: (pb.wakeupTriggers ?? []).map((wt) => ({
      trigger_id: wt.trigger_id,
      symbol: wt.symbol,
      kind: wt.kind,
      purpose: wt.purpose,
      label: wt.label,
      target_price: wt.target_price ?? null,
      timeframe: wt.timeframe ?? null,
      break_level: wt.break_level ?? null,
      retest_zone_low: wt.retest_zone_low ?? null,
      retest_zone_high: wt.retest_zone_high ?? null,
      status: wt.status,
    })),
  }
})

const chartKlineList = computed(() => {
  if (props.showFutureKlines || !props.currentTime) return klineList.value
  const cutoff = new Date(props.currentTime).getTime()
  if (Number.isNaN(cutoff)) return klineList.value
  return klineList.value.filter((item) => {
    const timestamp = new Date(item.time).getTime()
    return !Number.isNaN(timestamp) && timestamp <= cutoff
  })
})

const hasData = computed(() => chartKlineList.value.length > 0)
const emptyText = computed(() => loadError.value || '暂无 K 线数据')

const symbolPositions = computed(() => {
  const norm = normalizedSymbol.value
  return (props.positions ?? []).filter((p) => normalizeSymbol(p.symbol) === norm)
})

const symbolOrders = computed(() => {
  const norm = normalizedSymbol.value
  return (props.activeOrders ?? []).filter(
    (o) => normalizeSymbol(o.symbol) === norm && Number(o.limitPrice) > 0,
  )
})

const activeSymbolPlans = computed<NormalizedPlanOverlay[]>(() => {
  const norm = normalizedSymbol.value
  if (!norm || !normalizedPlaybook.value) return []
  return normalizedPlaybook.value.actionPlans.filter(
    (p) =>
      normalizeSymbol(p.symbol) === norm &&
      ['watching', 'order_resting', 'confirming', 'in_position', 'tp1_hit'].includes(p.status),
  )
})

const activeSymbolTriggers = computed<NormalizedTriggerOverlay[]>(() => {
  const norm = normalizedSymbol.value
  if (!norm || !normalizedPlaybook.value) return []
  return normalizedPlaybook.value.wakeupTriggers.filter(
    (wt) =>
      (!wt.symbol || normalizeSymbol(wt.symbol) === norm) &&
      (wt.status === 'watching' || wt.status === 'armed') &&
      wt.kind !== 'scheduled_time',
  )
})

const symbolTradesCount = computed(() => {
  const norm = normalizedSymbol.value
  return (props.trades ?? []).filter((t) => normalizeSymbol(t.symbol) === norm).length
})

const keyLevelsCount = computed(
  () =>
    (normalizedPlaybook.value?.keySupports.length ?? 0) +
    (normalizedPlaybook.value?.keyResistances.length ?? 0),
)

const planOverlayCount = computed(
  () => activeSymbolPlans.value.length + symbolPositions.value.length + symbolOrders.value.length,
)

const totalOverlayCount = computed(
  () => planOverlayCount.value + activeSymbolTriggers.value.length + (symbolTradesCount.value > 0 ? 1 : 0),
)

const activeSubPanelList = computed<Array<'vol' | 'macd' | 'rsi' | 'kdj'>>(() => {
  const list: Array<'vol' | 'macd' | 'rsi' | 'kdj'> = []
  if (subPanels.vol) list.push('vol')
  if (subPanels.macd) list.push('macd')
  if (subPanels.rsi) list.push('rsi')
  if (subPanels.kdj) list.push('kdj')
  return list
})

const stageStyle = computed(() => {
  if (props.compact) {
    return { flex: '1 1 0%', minHeight: '340px' }
  }
  const count = activeSubPanelList.value.length
  const px = count === 0 ? 440 : count === 1 ? 500 : count === 2 ? 570 : count === 3 ? 640 : 710
  return { height: `${px}px` }
})

function formatChartTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16)
  if (props.interval === '1d') {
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

const computedSeries = computed(() => {
  const rows = chartKlineList.value
  const opens = rows.map((r) => Number(r.open))
  const highs = rows.map((r) => Number(r.high))
  const lows = rows.map((r) => Number(r.low))
  const closes = rows.map((r) => Number(r.close))
  const volumes = rows.map((r) => Number(r.volume))
  const times = rows.map((r) => formatChartTime(r.time))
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

const latestBarMetrics = computed(() => {
  const s = computedSeries.value
  const n = s.rows.length
  if (!n) return null
  const idx = n - 1
  const open = s.opens[idx]
  const close = s.closes[idx]
  const prevClose = idx > 0 ? s.closes[idx - 1] : open
  const changePct = prevClose > 0 ? ((close - prevClose) / prevClose) * 100 : 0
  return { close, isUp: close >= open, changePct }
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
  const volume = s.volumes[idx]
  const prevClose = idx > 0 ? s.closes[idx - 1] : open
  const changePct = prevClose > 0 ? ((close - prevClose) / prevClose) * 100 : 0
  return {
    timeLabel: s.times[idx],
    open,
    high,
    low,
    close,
    volume,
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

function formatCompactVolume(val: number): string {
  if (!Number.isFinite(val)) return '-'
  return Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(val)
}

function biasChipLabel(bias?: string | null): string {
  if (bias === 'bullish') return '战略偏多'
  if (bias === 'bearish') return '战略偏空'
  return '战略中性'
}

function toggleMainOverlay(key: 'ema' | 'ma' | 'boll') {
  mainOverlays[key] = !mainOverlays[key]
}

function toggleSubPanel(key: 'vol' | 'macd' | 'rsi' | 'kdj') {
  subPanels[key] = !subPanels[key]
}

function defaultZoomRange(totalLen: number): { start: number; end: number } {
  if (totalLen <= 95) return { start: 0, end: 100 }
  const visibleBars = 90
  const start = Math.max(0, Number((((totalLen - visibleBars) / totalLen) * 100).toFixed(2)))
  return { start, end: 100 }
}

function adjustZoom(mode: 'in' | 'out' | 'reset') {
  const totalLen = computedSeries.value.rows.length
  if (!totalLen) return
  if (mode === 'reset') {
    zoomState = defaultZoomRange(totalLen)
  } else {
    const span = Math.max(8, zoomState.end - zoomState.start)
    const nextSpan = mode === 'in' ? Math.max(10, span * 0.72) : Math.min(100, span * 1.38)
    const anchorEnd = zoomState.end >= 97 ? 100 : zoomState.end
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

function findKlineIndex(targetTs: number, klines: BacktestKlineItem[]): number {
  if (!klines.length) return -1
  for (let i = klines.length - 1; i >= 0; i -= 1) {
    const barTs = new Date(klines[i].time).getTime()
    if (!Number.isNaN(barTs) && targetTs >= barTs) return i
  }
  return 0
}

function findIndexByIso(iso?: string | null): number {
  if (!iso || !chartKlineList.value.length) return -1
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return -1
  return findKlineIndex(ts, chartKlineList.value)
}

function zoomToIndex(idx: number) {
  const total = computedSeries.value.times.length
  if (!chart || idx < 0 || !total) return
  const windowSize = Math.min(total, Math.max(45, Math.floor(total * 0.3)))
  let startIdx = Math.max(0, idx - Math.floor(windowSize * 0.65))
  let endIdx = Math.min(total - 1, startIdx + windowSize)
  if (endIdx - startIdx < windowSize) {
    startIdx = Math.max(0, endIdx - windowSize)
  }
  const start = Number(((startIdx / Math.max(total - 1, 1)) * 100).toFixed(2))
  const end = Number(((endIdx / Math.max(total - 1, 1)) * 100).toFixed(2))
  zoomState = { start, end }
  chart.dispatchAction({
    type: 'dataZoom',
    start,
    end,
  })
}

function zoomToCurrentTime() {
  const simIdx = findIndexByIso(props.currentTime)
  if (simIdx >= 0) zoomToIndex(simIdx)
}

defineExpose({ zoomToCurrentTime, resize: () => chart?.resize() })

function tradeActionLabel(trade: BacktestTradeRecord): string {
  if (trade.type === 'open') {
    return trade.side === 'buy' ? '开多' : '开空'
  }
  return trade.side === 'sell' ? '平多' : '平空'
}

function finalDecisionActionLabel(action?: string): string {
  const labels: Record<string, string> = {
    hold: '观望',
    open_long: '开多',
    open_short: '开空',
    add_long: '加多',
    add_short: '加空',
    reduce_long: '减多',
    reduce_short: '减空',
    close_long: '平多',
    close_short: '平空',
    system_error: '系统错误',
  }
  const normalized = String(action ?? '').trim().toLowerCase()
  return labels[normalized] ?? (normalized || '未知')
}

function escapeTooltipHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function buildTradeMarkPoints(): Array<Record<string, unknown>> {
  if (!showTradeMarkers.value) return []
  const s = computedSeries.value
  const klines = s.rows
  const times = s.times
  if (!klines.length) return []

  const symbolNorm = normalizedSymbol.value
  const bucketOffset = new Map<string, number>()
  const points: Array<Record<string, unknown>> = []
  const klineTimestamps = klines
    .map((item) => new Date(item.time).getTime())
    .filter((value) => Number.isFinite(value))
  const firstKlineTs = klineTimestamps[0]
  const lastKlineTs = klineTimestamps[klineTimestamps.length - 1]
  const diffs = klineTimestamps
    .slice(1)
    .map((value, index) => value - klineTimestamps[index])
    .filter((value) => value > 0)
  const typicalInterval = diffs.length
    ? diffs.sort((a, b) => a - b)[Math.floor(diffs.length / 2)]
    : 60 * 60 * 1000

  for (const trade of props.trades ?? []) {
    if (normalizeSymbol(trade.symbol) !== symbolNorm) continue
    const tradeTs = new Date(trade.timestamp).getTime()
    if (Number.isNaN(tradeTs)) continue
    if (
      !Number.isFinite(firstKlineTs) ||
      !Number.isFinite(lastKlineTs) ||
      tradeTs < firstKlineTs ||
      tradeTs > lastKlineTs + typicalInterval
    ) {
      continue
    }

    const idx = findKlineIndex(tradeTs, klines)
    if (idx < 0 || idx >= times.length) continue

    const isBuy = trade.side === 'buy'
    const isOpen = trade.type === 'open'
    const color = isBuy ? '#16A34A' : '#DC2626'
    const direction = isBuy ? 1 : -1
    const bucketKey = `${idx}:${trade.side}`
    const offset = bucketOffset.get(bucketKey) ?? 0
    bucketOffset.set(bucketKey, offset + 1)
    const label = tradeActionLabel(trade)
    const markerPrice = direction > 0 ? s.lows[idx] : s.highs[idx]

    points.push({
      name: label,
      coord: [times[idx], Number.isFinite(markerPrice) ? markerPrice : trade.price],
      value: trade.price,
      symbol: 'roundRect',
      symbolSize: [20, 16],
      symbolOffset: [0, direction * (9 + Math.min(offset, 2) * 18)],
      itemStyle: {
        color: isOpen ? color : '#FFFFFF',
        borderColor: color,
        borderWidth: 1.5,
      },
      label: {
        show: true,
        position: 'inside',
        formatter: isBuy ? 'B' : 'S',
        color: isOpen ? '#FFFFFF' : color,
        fontSize: 10,
        fontWeight: 700,
      },
      emphasis: {
        scale: 1.08,
        itemStyle: { borderWidth: 2 },
      },
      trade,
    })
  }
  return points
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
      opacity: emphasized ? 0.96 : 0.84,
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
  const s = computedSeries.value
  const markLines: Array<Record<string, unknown>> = []
  const markAreas: Array<[Record<string, unknown>, Record<string, unknown>]> = []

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

  // 最新价水平虚线 + 右侧价格标牌
  if (latestBarMetrics.value && latestBarMetrics.value.close > 0) {
    const pxColor = latestBarMetrics.value.isUp ? '#10B981' : '#EF4444'
    markLines.push({
      name: '现价',
      yAxis: latestBarMetrics.value.close,
      lineStyle: { color: pxColor, type: 'dotted', width: 1, opacity: 0.75 },
      label: {
        show: true,
        position: 'end',
        formatter: formatDynamicPrice(latestBarMetrics.value.close),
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
    for (const pos of symbolPositions.value) {
      const entry = Number(pos.entryPrice ?? 0)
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
      const sl = Number(pos.tradePlan?.stopLossPrice ?? 0)
      if (sl > 0) {
        rightEntries.push({
          label: '持仓止损',
          price: sl,
          color: '#DC2626',
          lineType: 'dashed',
          emphasized: false,
        })
      }
      const tp = Number(pos.tradePlan?.takeProfitPrice ?? 0)
      if (tp > 0) {
        rightEntries.push({
          label: '持仓止盈',
          price: tp,
          color: '#059669',
          lineType: 'dashed',
          emphasized: false,
        })
      }
    }

    // 2. 当前活动挂单（含 P1-4 post_only Maker 回抽限价单）
    for (const ord of symbolOrders.value) {
      const px = Number(ord.limitPrice)
      if (px > 0) {
        const prefix =
          ord.orderType === 'post_only'
            ? 'Maker'
            : ord.executionRole === 'playbook_resting_limit'
              ? '预挂'
              : '挂单'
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

    // 3. CIO 行动计划（未入场画入场带 + 挂单价 + SL；持仓期画 SL + TP1/TP2/TP3）
    for (const plan of activeSymbolPlans.value) {
      const isLong = plan.direction === 'long'
      const isInPosition = plan.status === 'in_position' || plan.status === 'tp1_hit'
      const zoneColor = isLong ? 'rgba(22, 163, 74, 0.08)' : 'rgba(220, 38, 38, 0.08)'
      const borderColor = isLong ? '#16A34A' : '#DC2626'
      const low = Number(plan.entry_zone_low)
      const high = Number(plan.entry_zone_high)

      if (!isInPosition && low > 0 && high > 0) {
        markAreas.push([
          {
            name: `入场区 ${formatDynamicPrice(low)}-${formatDynamicPrice(high)}`,
            yAxis: Math.min(low, high),
            itemStyle: {
              color: zoneColor,
              borderColor,
              borderWidth: 0.9,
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

      const restPx = Number(plan.resting_order_price ?? 0)
      if (plan.status === 'order_resting' && restPx > 0 && !hasNearPrice(rightEntries, restPx)) {
        rightEntries.push({
          label: isLong ? 'Maker多' : 'Maker空',
          price: restPx,
          color: '#D97706',
          lineType: 'solid',
          emphasized: true,
        })
      }

      const sl = Number(plan.stop_loss_price ?? 0)
      if (sl > 0 && !hasNearPrice(rightEntries, sl)) {
        rightEntries.push({
          label: plan.breakeven_moved ? '保本SL' : '止损SL',
          price: sl,
          color: '#EF4444',
          lineType: 'dashed',
          emphasized: isInPosition,
        })
      }

      if (isInPosition) {
        const tp1 = Number(plan.tp1_price ?? 0)
        if (plan.status !== 'tp1_hit' && tp1 > 0 && !hasNearPrice(rightEntries, tp1)) {
          rightEntries.push({
            label: 'TP1',
            price: tp1,
            color: '#10B981',
            lineType: 'dashed',
            emphasized: false,
          })
        }
        const tp2 = Number(plan.tp2_price ?? 0)
        if (!plan.tp2_executed_at && tp2 > 0 && !hasNearPrice(rightEntries, tp2)) {
          rightEntries.push({
            label: 'TP2',
            price: tp2,
            color: '#047857',
            lineType: 'dotted',
            emphasized: false,
          })
        }
        const tp3 = Number(plan.tp3_price ?? 0)
        if (tp3 > 0 && !hasNearPrice(rightEntries, tp3)) {
          rightEntries.push({
            label: 'TP3',
            price: tp3,
            color: '#065F46',
            lineType: 'dotted',
            emphasized: false,
          })
        }
      }
    }
  }

  // 4. 唤醒哨兵（标签放左侧防碰撞）
  if (showSentinelOverlays.value) {
    for (const wt of activeSymbolTriggers.value) {
      if (wt.kind === 'breakout_retest') {
        const isArmed = wt.status === 'armed'
        const lv = Number(wt.break_level ?? 0)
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
        const zLow = Number(wt.retest_zone_low ?? 0)
        const zHigh = Number(wt.retest_zone_high ?? 0)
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
        const tp = Number(wt.target_price ?? 0)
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

  // 5. 战略支撑阻力（可选开关，标签放左侧）
  if (showKeyLevels.value && normalizedPlaybook.value) {
    for (const sup of normalizedPlaybook.value.keySupports.slice(0, 3)) {
      leftEntries.push({ label: '支撑', price: sup, color: '#0EA5E9', lineType: 'dotted', emphasized: false })
    }
    for (const res of normalizedPlaybook.value.keyResistances.slice(0, 3)) {
      leftEntries.push({ label: '阻力', price: res, color: '#8B5CF6', lineType: 'dotted', emphasized: false })
    }
  }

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

  // 6. 回测时间竖线（回测开始 / NOW / 聚焦决策）
  const simIdx = findIndexByIso(props.currentTime)
  const startIdx = findIndexByIso(props.startTime)
  if (startIdx >= 0 && s.times[startIdx] && startIdx !== simIdx) {
    markLines.push({
      name: '回测开始',
      xAxis: s.times[startIdx],
      label: {
        formatter: '回测开始',
        position: 'insideStartTop',
        color: '#2563EB',
        fontSize: 10,
        fontWeight: 600,
      },
      lineStyle: {
        color: '#2563EB',
        type: 'dashed',
        width: 1.2,
        opacity: 0.75,
      },
    })
  }

  if (simIdx >= 0 && s.times[simIdx]) {
    markLines.push({
      name: '模拟时刻',
      xAxis: s.times[simIdx],
      label: {
        formatter: 'NOW',
        position: 'end',
        color: '#D97706',
        fontSize: 10.5,
        fontWeight: 700,
      },
      lineStyle: {
        color: '#F59E0B',
        type: 'solid',
        width: 1.4,
        opacity: 0.88,
      },
    })
  }

  const focusIdx = findIndexByIso(props.focusTime)
  if (focusIdx >= 0 && s.times[focusIdx]) {
    const focusLabel = props.focusDecision
      ? `决策：${finalDecisionActionLabel(props.focusDecision.action)}`
      : '定位'
    markLines.push({
      name: focusLabel,
      xAxis: s.times[focusIdx],
      label: {
        formatter: focusLabel,
        position: 'insideStartTop',
        color: '#7C3AED',
        fontSize: 10.5,
        fontWeight: 600,
      },
      lineStyle: {
        color: '#7C3AED',
        type: 'dotted',
        width: 1.5,
        opacity: 0.92,
      },
    })
  }

  return { markLines, markAreas }
}

function renderChart(options?: { zoomToFocus?: boolean }) {
  if (!chartRef.value) return
  const s = computedSeries.value
  if (!s.rows.length) {
    chart?.clear()
    return
  }

  // 智能维护缩放窗口：首次渲染用约 90 根清晰宽度；后续新 K 线到来若停靠右端则平滑跟随
  if (!zoomInitialized) {
    zoomState = defaultZoomRange(s.rows.length)
    zoomInitialized = true
    prevBarCount = s.rows.length
  } else if (s.rows.length !== prevBarCount && prevBarCount > 0) {
    if (zoomState.end >= 96) {
      const oldSpanBars = Math.max(20, ((zoomState.end - zoomState.start) / 100) * prevBarCount)
      const nextStart = Math.max(0, Number((((s.rows.length - oldSpanBars) / s.rows.length) * 100).toFixed(2)))
      zoomState = { start: nextStart, end: 100 }
    }
    prevBarCount = s.rows.length
  }

  if (!chart) {
    chart = echarts.init(chartRef.value)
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
    chart.on('click', (params: any) => {
      const data = params?.data as { trade?: BacktestTradeRecord } | null | undefined
      if (params?.componentType === 'markPoint' && data?.trade) {
        emit('trade-click', data.trade)
      }
    })
  }

  const subList = activeSubPanelList.value
  const subCount = subList.length
  const sliderSpace = 6.5
  const topPad = 2.5
  const gap = 2.5
  const subHeight = subCount === 0 ? 0 : subCount === 1 ? 16 : subCount === 2 ? 13 : 10.5
  const mainHeight = 100 - topPad - sliderSpace - subCount * (subHeight + gap)

  const grids: Array<Record<string, unknown>> = [
    { left: 10, right: 74, top: `${topPad}%`, height: `${mainHeight}%` },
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
      splitNumber: 5,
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
    grids.push({ left: 10, right: 74, top: `${topPct}%`, height: `${subHeight}%` })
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
  const tradeMarkPoints = buildTradeMarkPoints()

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
      markPoint: tradeMarkPoints.length
        ? {
            symbolKeepAspect: true,
            tooltip: {
              trigger: 'item',
              confine: true,
              backgroundColor: '#FFFFFF',
              borderColor: '#CBD5E1',
              borderWidth: 1,
              borderRadius: 8,
              padding: [10, 12],
              extraCssText:
                'max-width: 320px; white-space: normal !important; word-break: break-word; overflow-wrap: anywhere; box-shadow: 0 10px 28px rgba(15,23,42,.14);',
              textStyle: { color: '#0F172A', fontSize: 12 },
              formatter: (param: { data?: { trade?: BacktestTradeRecord } }) => {
                const trade = param.data?.trade
                if (!trade) return ''
                const qtyNum = Number(trade.quantity)
                const formattedQty = Number.isFinite(qtyNum) ? Number(qtyNum.toFixed(6)) : trade.quantity
                const pnlHtml =
                  trade.type === 'close'
                    ? `<div>盈亏: <b style="color:${trade.pnl >= 0 ? '#16A34A' : '#DC2626'}">${trade.pnl >= 0 ? '+' : ''}${trade.pnl.toFixed(2)} (${trade.pnlPercent >= 0 ? '+' : ''}${trade.pnlPercent.toFixed(2)}%)</b></div>`
                    : ''
                const reasonHtml = trade.reasoning
                  ? `<div style="margin-top:6px;padding-top:6px;border-top:1px solid #E2E8F0;color:#475569;line-height:1.45;white-space:normal;word-break:break-word;display:-webkit-box;-webkit-line-clamp:5;-webkit-box-orient:vertical;overflow:hidden;">原因: ${escapeTooltipHtml(trade.reasoning)}</div>`
                  : ''
                return (
                  `<div style="max-width:296px;white-space:normal;word-break:break-word;line-height:1.5;font-variant-numeric:tabular-nums;">` +
                  `<div style="font-weight:700;margin-bottom:4px;">实际成交：${tradeActionLabel(trade)}</div>` +
                  `<div>时间: ${formatChartTime(trade.timestamp)}</div>` +
                  `<div>价格: ${formatDynamicPrice(trade.price)}</div>` +
                  `<div>数量: ${formattedQty}</div>` +
                  `<div>金额: ${trade.amount.toFixed(2)} USDT</div>` +
                  pnlHtml +
                  reasonHtml +
                  `</div>`
                )
              },
            },
            data: tradeMarkPoints,
          }
        : undefined,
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
      lineSeries('EMA20', s.ema20, '#D97706', 1.3),
      lineSeries('EMA50', s.ema50, '#7C3AED', 1.3),
      lineSeries('EMA200', s.ema200, '#0F172A', 1.45, true),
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
            color:
              Number(r.close) >= Number(r.open)
                ? 'rgba(16, 185, 129, 0.48)'
                : 'rgba(239, 68, 68, 0.48)',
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
              color:
                typeof v === 'number' && v >= 0
                  ? 'rgba(16, 185, 129, 0.55)'
                  : 'rgba(239, 68, 68, 0.55)',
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
        confine: true,
        axisPointer: {
          type: 'cross',
          lineStyle: { color: '#94A3B8', width: 1, type: 'dashed' },
          crossStyle: { color: '#94A3B8', width: 1 },
        },
        backgroundColor: 'rgba(15, 23, 42, 0.92)',
        borderColor: 'rgba(148, 163, 184, 0.25)',
        borderWidth: 1,
        borderRadius: 8,
        padding: [8, 11],
        extraCssText: 'max-width: 300px; white-space: normal !important; word-break: break-word;',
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
            `<div style="font-weight:700;margin-bottom:4px;">${normalizedSymbol.value} · ${s.times[idx]}</div>`,
            `<div>开: <b>${formatDynamicPrice(o)}</b> &nbsp; 收: <b style="color:${color}">${formatDynamicPrice(c)}</b></div>`,
            `<div>高: <b>${formatDynamicPrice(h)}</b> &nbsp; 低: <b>${formatDynamicPrice(l)}</b></div>`,
            `<div>量: <b>${formatCompactVolume(v)}</b></div>`,
          ]
          if (subPanels.macd && s.macd.dif[idx] !== '-') {
            lines.push(
              `<div style="margin-top:3px;color:#93C5FD">MACD: DIF ${s.macd.dif[idx]} / DEA ${s.macd.dea[idx]} / 柱 ${s.macd.hist[idx]}</div>`,
            )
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
          zoomOnMouseWheel: true,
          moveOnMouseWheel: false,
          moveOnMouseMove: true,
        },
        {
          type: 'slider',
          xAxisIndex: allXIndexes,
          bottom: 4,
          height: 15,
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

  if (options?.zoomToFocus && props.focusTime) {
    const focusIdx = findIndexByIso(props.focusTime)
    if (focusIdx >= 0) zoomToIndex(focusIdx)
  }
}

async function fetchKlines(showSpinner = false) {
  if (!props.backtestId || !props.symbol) return
  const seq = ++reqSeq
  if (showSpinner) loading.value = true
  loadError.value = ''
  try {
    const res = await backtestApi.getKline(props.backtestId, {
      symbol: props.symbol,
      includeFuture: Boolean(props.showFutureKlines),
    })
    if (seq !== reqSeq) return
    klineList.value = res.list ?? []
    await nextTick()
    renderChart()
  } catch (e: any) {
    if (seq === reqSeq) {
      klineList.value = []
      loadError.value = e?.message ?? '加载 K 线失败'
      chart?.clear()
    }
  } finally {
    if (seq === reqSeq) loading.value = false
  }
}

watch(
  () => [props.backtestId, props.symbol, props.interval, props.startTime, props.endTime],
  () => {
    zoomInitialized = false
    prevBarCount = 0
    void fetchKlines(true)
  },
)

watch(
  () => props.currentTime,
  () => {
    if (props.showFutureKlines) renderChart()
    else void fetchKlines(false)
  },
)

watch(
  () => props.showFutureKlines,
  () => {
    void fetchKlines(false)
  },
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
    showTradeMarkers,
    showSentinelOverlays,
    showKeyLevels,
    () => props.trades,
    () => props.positions,
    () => props.activeOrders,
    () => props.playbook,
  ],
  async () => {
    await nextTick()
    chart?.resize()
    renderChart()
  },
  { deep: true },
)

watch(
  () => [props.focusTime, props.focusDecision?.action],
  () => {
    renderChart({ zoomToFocus: true })
  },
)

onMounted(() => {
  if (chartRef.value) {
    resizeObserver = new ResizeObserver(() => {
      chart?.resize()
    })
    resizeObserver.observe(chartRef.value)
  }
  void fetchKlines(true)
})

onUnmounted(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.bt-kline-terminal {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-width: 0;
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  overflow: hidden;
}

.bt-kline-terminal.is-compact {
  height: 100%;
  min-height: 0;
}

.kline-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--color-border-light, #F1F5F9);
  background: #FFFFFF;
  flex-shrink: 0;
}

.kline-top-left,
.kline-top-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  min-width: 0;
}

.sym-badge {
  font-size: 12.5px;
  font-weight: 800;
  color: var(--color-text-primary, #0F172A);
  letter-spacing: -0.01em;
}

.tf-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F1F5F9;
  color: #475569;
}

.ticker-strip {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.ticker-price {
  font-size: 16px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.ticker-change {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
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

.trend-chip {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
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

.kline-menu-btn {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  border-radius: 6px;
  border: 1px solid var(--color-border, #E2E8F0);
  background: #F8FAFC;
  color: #334155;
  font-size: 11px;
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

.ind-chip {
  border: 1px solid transparent;
  background: transparent;
  color: #475569;
  font-size: 11.5px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 5px;
  cursor: pointer;
  transition: all 0.12s ease;
}

.ind-chip:hover {
  background: #E2E8F0;
  color: #0F172A;
}

.ind-chip.is-on {
  background: #FFFFFF;
  border-color: #CBD5E1;
  color: #2563EB;
  box-shadow: 0 1px 1px rgba(15, 23, 42, 0.05);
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

.zoom-group {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.zoom-btn {
  min-width: 24px;
  height: 24px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--color-border, #E2E8F0);
  background: #FFFFFF;
  color: #475569;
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
  border-color: #93C5FD;
  color: #1D4ED8;
  background: #EFF6FF;
}

.zoom-btn--text {
  font-size: 11px;
  padding: 0 7px;
}

.zoom-btn--now {
  font-size: 10.5px;
  font-weight: 700;
  padding: 0 7px;
  color: #B45309;
  background: #FFFBEB;
  border-color: #FDE68A;
}

.zoom-btn--now:hover {
  background: #FEF3C7;
  border-color: #F59E0B;
  color: #92400E;
}

.readout-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
  padding: 5px 10px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  border-bottom: 1px solid var(--color-border-light, #F1F5F9);
  background: #FAFCFF;
  flex-shrink: 0;
}

.readout-ohlc {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  color: #64748B;
}

.readout-ohlc b {
  color: #0F172A;
  font-weight: 600;
}

.ro-time {
  font-weight: 600;
  color: #334155;
}

.readout-inds {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ro-ind {
  font-weight: 600;
  font-size: 10.5px;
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
  min-height: 320px;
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
  background: rgba(255, 255, 255, 0.92);
}

.empty-icon {
  font-size: 40px;
  color: var(--color-text-disabled, #CBD5E1);
}

.empty-text {
  font-size: 13px;
  color: var(--color-text-muted, #64748B);
}
</style>
