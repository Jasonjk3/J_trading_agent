<template>
  <el-drawer
    :model-value="modelValue"
    size="min(720px, 95vw)"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <template #header>
      <div v-if="signal" class="drawer-head">
        <div class="drawer-title">
          <strong>{{ signal.symbol }}</strong>
          <span class="drawer-name">{{ signal.name }}</span>
          <el-tag size="small" :type="directionTagType(signal.direction)" effect="light">
            {{ directionLabel(signal.direction) }}
          </el-tag>
          <el-tag size="small" effect="plain">{{ marketBucketLabel(signal.marketBucket) }}</el-tag>
        </div>
        <div class="drawer-score">
          <span>综合评分</span>
          <strong>{{ signal.totalScore }}</strong>
        </div>
      </div>
    </template>

    <div v-if="signal" class="drawer-body">
      <!-- 现价与结构计划速览 -->
      <section class="price-plan-grid">
        <div class="stat-box">
          <span class="lbl">最新价 / 24H</span>
          <div class="val-row">
            <strong>{{ formatPrice(signal.latestPrice) }}</strong>
            <span :class="numTone(signal.change24h)">{{ formatPct(signal.change24h) }}</span>
          </div>
        </div>
        <div class="stat-box">
          <span class="lbl">计划关注区间</span>
          <div class="val-row">
            <strong v-if="signal.entryZone">
              {{ formatPrice(signal.entryZone[0]) }} ~ {{ formatPrice(signal.entryZone[1]) }}
            </strong>
            <strong v-else>—</strong>
          </div>
        </div>
        <div class="stat-box">
          <span class="lbl">结构失效 / 第一目标</span>
          <div class="val-row small">
            <span class="negative">止 {{ formatPrice(signal.invalidationPrice) }}</span>
            <span class="positive">目 {{ formatPrice(signal.targetPrice) }}</span>
          </div>
        </div>
        <div class="stat-box">
          <span class="lbl">预估盈亏比</span>
          <div class="val-row">
            <strong class="blue">{{ signal.rrRatio ? `${signal.rrRatio.toFixed(2)} R` : '待方向确认' }}</strong>
          </div>
        </div>
      </section>

      <!-- K 线图叠加关注区间 / 止损 / 目标线 -->
      <section class="card-block">
        <div class="block-head">
          <h3>{{ signal.timeframe.toUpperCase() }} 走势与关键参考位</h3>
          <div class="legend-pills">
            <span class="lp entry">关注区间</span>
            <span class="lp target">第一目标</span>
            <span class="lp stop">结构失效</span>
          </div>
        </div>
        <div ref="chartEl" class="kline-chart" />
      </section>

      <!-- 四维评分拆解 -->
      <section class="card-block">
        <h3>四维评分拆解（总分 {{ signal.totalScore }} / 100）</h3>
        <div class="breakdown-grid">
          <div class="bd-item">
            <div class="bd-row">
              <span>多周期共振（{{ signal.timeframe }} + {{ signal.higherTimeframe }}）</span>
              <strong>{{ signal.scoreBreakdown.resonance }} / 30</strong>
            </div>
            <el-progress :percentage="Math.round((signal.scoreBreakdown.resonance / 30) * 100)" :show-text="false" :stroke-width="6" color="#2563EB" />
          </div>
          <div class="bd-item">
            <div class="bd-row">
              <span>动量与形态触发</span>
              <strong>{{ signal.scoreBreakdown.momentum }} / 30</strong>
            </div>
            <el-progress :percentage="Math.round((signal.scoreBreakdown.momentum / 30) * 100)" :show-text="false" :stroke-width="6" color="#0D9B65" />
          </div>
          <div class="bd-item">
            <div class="bd-row">
              <span>衍生品与流动性</span>
              <strong>{{ signal.scoreBreakdown.derivatives }} / 20</strong>
            </div>
            <el-progress :percentage="Math.round((signal.scoreBreakdown.derivatives / 20) * 100)" :show-text="false" :stroke-width="6" color="#7C3AED" />
          </div>
          <div class="bd-item">
            <div class="bd-row">
              <span>盈亏比与消息催化</span>
              <strong>{{ signal.scoreBreakdown.catalyst }} / 20</strong>
            </div>
            <el-progress :percentage="Math.round((signal.scoreBreakdown.catalyst / 20) * 100)" :show-text="false" :stroke-width="6" color="#D97706" />
          </div>
        </div>
      </section>

      <!-- 触发逻辑与量化细项 -->
      <section class="card-block">
        <h3>核心逻辑与量化细项</h3>
        <p class="thesis-box">{{ signal.thesis }}</p>
        <div class="tags-row">
          <el-tag v-for="t in signal.tags" :key="t" size="small" effect="light">{{ t }}</el-tag>
        </div>
        <dl class="facts-grid">
          <div><dt>均线结构</dt><dd>{{ signal.emaAlignment || '—' }}</dd></div>
          <div><dt>MACD 动能</dt><dd>{{ signal.macdStatus || '—' }}</dd></div>
          <div><dt>RSI(14)</dt><dd>{{ signal.rsi14 }}</dd></div>
          <div><dt>近3根量比</dt><dd>{{ signal.volRatio }}x</dd></div>
          <div><dt>布林位置 / 宽度分位</dt><dd>{{ signal.bbPct }}% / {{ signal.bbwPercentile }}%</dd></div>
          <div><dt>ATR(14) 波动率</dt><dd>{{ signal.atrPct }}%</dd></div>
          <div><dt>相对基准 Alpha</dt><dd :class="numTone(signal.relativeAlpha)">{{ formatPct(signal.relativeAlpha) }}</dd></div>
          <div><dt>24H 成交额</dt><dd>{{ formatCompactUsd(signal.volume24hUsdt) }}</dd></div>
          <div v-if="signal.instType === 'SWAP'">
            <dt>资金费率</dt>
            <dd :class="signal.fundingRatePct != null && signal.fundingRatePct < 0 ? 'positive' : ''">
              {{ signal.fundingRatePct != null ? `${signal.fundingRatePct > 0 ? '+' : ''}${signal.fundingRatePct.toFixed(4)}%` : '—' }}
            </dd>
          </div>
          <div v-if="signal.instType === 'SWAP'">
            <dt>持仓量 (OI)</dt>
            <dd>{{ signal.openInterestUsd ? formatCompactUsd(signal.openInterestUsd) : '—' }}</dd>
          </div>
        </dl>
      </section>

      <!-- 近 72h 关联消息面 -->
      <section class="card-block">
        <h3>近 72h 关联消息面（{{ signal.newsMatches.length }}）</h3>
        <div v-if="!signal.newsMatches.length" class="empty-news">
          本地消息面库近 72 小时暂无直接提及该标的的快讯。
        </div>
        <ul v-else class="news-list">
          <li v-for="(item, idx) in signal.newsMatches" :key="idx" class="news-item">
            <div class="news-top">
              <el-tag
                size="small"
                :type="item.sentiment === 'bullish' ? 'success' : item.sentiment === 'bearish' ? 'danger' : 'info'"
                effect="light"
              >
                {{ item.sentiment === 'bullish' ? '偏利好' : item.sentiment === 'bearish' ? '偏利空' : '中性' }}
              </el-tag>
              <strong>{{ item.title }}</strong>
            </div>
            <p v-if="item.summary">{{ item.summary }}</p>
            <small>{{ item.sourceName }} · {{ item.ageHours }} 小时前</small>
          </li>
        </ul>
      </section>
    </div>

    <template #footer>
      <div v-if="signal" class="drawer-footer">
        <el-button @click="emit('go-market', signal.symbol)">看大盘走势</el-button>
        <el-button @click="emit('go-research', signal.symbol)">发起深度研判</el-button>
        <el-button
          type="primary"
          :disabled="signal.isFavorite"
          @click="emit('add-favorite', signal)"
        >
          {{ signal.isFavorite ? '已在全局自选' : '⭐ 加入全局自选' }}
        </el-button>
      </div>
    </template>
  </el-drawer>
</template>

<script setup lang="ts">
import { nextTick, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import type { OpportunitySignal } from '@/api/opportunityAnalysis'

const props = defineProps<{
  modelValue: boolean
  signal: OpportunitySignal | null
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', val: boolean): void
  (e: 'add-favorite', signal: OpportunitySignal): void
  (e: 'go-research', symbol: string): void
  (e: 'go-market', symbol: string): void
}>()

const chartEl = ref<HTMLDivElement>()
let chart: echarts.ECharts | undefined

function formatPrice(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: Math.abs(val) >= 1 ? 4 : 6 })
}

function formatPct(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}%`
}

function formatCompactUsd(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return '$' + Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(val)
}

function numTone(val?: number | null) {
  if (val == null) return ''
  return val > 0 ? 'positive' : val < 0 ? 'negative' : ''
}

function directionLabel(dir: string) {
  return dir === 'long' ? '偏多机会' : dir === 'short' ? '偏空机会' : '变盘观察'
}

function directionTagType(dir: string) {
  return dir === 'long' ? 'success' : dir === 'short' ? 'danger' : 'warning'
}

function marketBucketLabel(bucket: string) {
  if (bucket === 'us_stock_swap') return '美股永续'
  if (bucket === 'crypto_swap') return '加密永续'
  return '加密现货'
}

function renderChart() {
  if (!chartEl.value || !props.signal) return
  chart?.dispose()
  chart = echarts.init(chartEl.value, chartTheme)
  const rows = props.signal.klinePreview || []
  const times = rows.map((b) => {
    const d = new Date(b.time)
    if (Number.isNaN(d.getTime())) return b.time
    return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  })

  const markLines: any[] = []
  if (props.signal.targetPrice) {
    markLines.push({
      yAxis: props.signal.targetPrice,
      name: '目标',
      lineStyle: { color: '#0d9b65', type: 'dashed', width: 1.4 },
      label: { formatter: `目标 ${formatPrice(props.signal.targetPrice)}`, color: '#0d9b65', fontSize: 10 },
    })
  }
  if (props.signal.invalidationPrice) {
    markLines.push({
      yAxis: props.signal.invalidationPrice,
      name: '失效',
      lineStyle: { color: '#e5484d', type: 'dashed', width: 1.4 },
      label: { formatter: `失效 ${formatPrice(props.signal.invalidationPrice)}`, color: '#e5484d', fontSize: 10 },
    })
  }

  const markAreas: any[] = []
  if (props.signal.entryZone && props.signal.entryZone.length === 2) {
    markAreas.push([
      { yAxis: props.signal.entryZone[0], itemStyle: { color: 'rgba(37, 99, 235, 0.12)' } },
      { yAxis: props.signal.entryZone[1] },
    ])
  }

  chart.setOption({
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
    grid: { left: 10, right: 76, top: 18, bottom: 26 },
    xAxis: {
      type: 'category',
      data: times,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#94a3b8', fontSize: 10, hideOverlap: true },
    },
    yAxis: {
      position: 'right',
      scale: true,
      splitNumber: 4,
      axisLabel: { color: '#94a3b8', fontSize: 10 },
      splitLine: { lineStyle: { color: '#f0f3f8' } },
    },
    series: [
      {
        name: 'K线',
        type: 'candlestick',
        data: rows.map((b) => [b.open, b.close, b.low, b.high]),
        itemStyle: { color: '#12a16a', color0: '#e5484d', borderColor: '#12a16a', borderColor0: '#e5484d' },
        markLine: markLines.length ? { symbol: 'none', silent: true, data: markLines } : undefined,
        markArea: markAreas.length ? { silent: true, data: markAreas } : undefined,
      },
    ],
  })
}

watch(
  () => [props.modelValue, props.signal] as const,
  async ([open, sig]) => {
    if (open && sig) {
      await nextTick()
      renderChart()
    } else {
      chart?.dispose()
      chart = undefined
    }
  },
)

onUnmounted(() => {
  chart?.dispose()
})
</script>

<style scoped>
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding-right: 12px;
}
.drawer-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.drawer-title strong {
  font-size: 17px;
  color: #152036;
}
.drawer-name {
  font-size: 13px;
  color: #64748b;
}
.drawer-score {
  display: flex;
  align-items: baseline;
  gap: 6px;
}
.drawer-score span {
  font-size: 12px;
  color: #64748b;
}
.drawer-score strong {
  font-size: 22px;
  color: #2563eb;
  font-variant-numeric: tabular-nums;
}
.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
  font-variant-numeric: tabular-nums;
}
.price-plan-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.stat-box {
  background: #f8fafd;
  border: 1px solid #e4eaf2;
  border-radius: 10px;
  padding: 12px 14px;
}
.stat-box .lbl {
  display: block;
  font-size: 11px;
  color: #64748b;
  margin-bottom: 6px;
}
.val-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.val-row strong {
  font-size: 16px;
  color: #152036;
}
.val-row.small {
  font-size: 13px;
  font-weight: 600;
}
.card-block {
  background: #fff;
  border: 1px solid #e4eaf2;
  border-radius: 10px;
  padding: 14px 16px;
}
.card-block h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 650;
  color: #152036;
}
.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.block-head h3 {
  margin: 0;
}
.legend-pills {
  display: flex;
  gap: 8px;
  font-size: 11px;
}
.lp {
  padding: 1px 6px;
  border-radius: 4px;
}
.lp.entry {
  background: rgba(37, 99, 235, 0.12);
  color: #2563eb;
}
.lp.target {
  background: #ecfdf5;
  color: #0d9b65;
}
.lp.stop {
  background: #fef2f2;
  color: #df4651;
}
.kline-chart {
  height: 260px;
  width: 100%;
}
.breakdown-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 18px;
}
.bd-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 5px;
  color: #475569;
}
.bd-row strong {
  color: #152036;
}
.thesis-box {
  margin: 0 0 10px;
  padding: 10px 12px;
  background: #f2f6ff;
  border-left: 3px solid #2563eb;
  border-radius: 4px;
  font-size: 13px;
  line-height: 1.7;
  color: #334155;
}
.tags-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.facts-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  margin: 0;
}
.facts-grid > div {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px solid #f0f3f8;
  font-size: 12px;
}
.facts-grid dt {
  color: #64748b;
}
.facts-grid dd {
  margin: 0;
  font-weight: 500;
  color: #152036;
  text-align: right;
}
.empty-news {
  font-size: 12px;
  color: #94a3b8;
}
.news-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.news-item {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafd;
  border: 1px solid #edf1f7;
}
.news-top {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.news-top strong {
  font-size: 13px;
  color: #152036;
}
.news-item p {
  margin: 4px 0;
  font-size: 12px;
  color: #475569;
  line-height: 1.5;
}
.news-item small {
  font-size: 11px;
  color: #94a3b8;
}
.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
.positive {
  color: #0d9b65;
}
.negative {
  color: #df4651;
}
.blue {
  color: #2563eb;
}
</style>
