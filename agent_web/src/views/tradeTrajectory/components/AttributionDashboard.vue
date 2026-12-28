<template>
  <div class="attribution-dashboard">
    <!-- 顶部筛选条 -->
    <div class="attr-toolbar">
      <div class="toolbar-left">
        <el-radio-group v-model="rangePreset" size="small" @change="onRangePresetChange">
          <el-radio-button label="7d">近 7 天</el-radio-button>
          <el-radio-button label="30d">近 30 天</el-radio-button>
          <el-radio-button label="90d">近 90 天</el-radio-button>
          <el-radio-button label="all">全部历史</el-radio-button>
        </el-radio-group>

        <el-select
          v-model="selectedSymbol"
          placeholder="全部交易对"
          clearable
          filterable
          size="small"
          style="width: 170px"
          @change="fetchReport"
        >
          <el-option v-for="sym in symbolOptions" :key="sym" :label="sym" :value="sym" />
        </el-select>
      </div>

      <div class="toolbar-right">
        <el-button size="small" :icon="Refresh" :loading="loading" @click="fetchReport">刷新统计</el-button>
      </div>
    </div>

    <div v-loading="loading" class="attr-body">
      <template v-if="report">
        <!-- 核心洞察卡片 -->
        <div class="insight-grid">
          <div class="insight-card">
            <span class="ins-label">复盘样本覆盖</span>
            <span class="ins-val">
              {{ report.overview.reviewedCount }} / {{ report.overview.totalTrades }}
            </span>
            <span class="ins-sub">
              覆盖率 {{ report.overview.reviewCompletionRate.toFixed(1) }}% · 均分
              {{ report.overview.avgRating !== null ? `${report.overview.avgRating.toFixed(1)}★` : '-' }}
            </span>
          </div>

          <div class="insight-card is-loss-tint">
            <span class="ins-label">头号亏损归因标签</span>
            <span class="ins-val is-loss">
              {{ report.overview.topLossTag ? report.overview.topLossTag.tag : '暂无' }}
            </span>
            <span class="ins-sub">
              <template v-if="report.overview.topLossTag">
                累计亏损 {{ formatNumber(report.overview.topLossTag.lossAmount) }}（占归因亏损
                {{ report.overview.topLossTag.lossSharePct.toFixed(1) }}%）
              </template>
              <template v-else>填写单笔问题标签后自动汇总</template>
            </span>
          </div>

          <div class="insight-card is-profit-tint">
            <span class="ins-label">头号盈利亮点标签</span>
            <span class="ins-val is-profit">
              {{ report.overview.topProfitTag ? report.overview.topProfitTag.tag : '暂无' }}
            </span>
            <span class="ins-sub">
              <template v-if="report.overview.topProfitTag">
                贡献盈利 +{{ formatNumber(report.overview.topProfitTag.profitAmount) }}（胜率
                {{ report.overview.topProfitTag.winRate.toFixed(1) }}%）
              </template>
              <template v-else>填写单笔亮点标签后自动汇总</template>
            </span>
          </div>

          <div class="insight-card">
            <span class="ins-label">黄金时段 / 高风险时段</span>
            <div class="hour-pair">
              <span class="ins-val is-profit">
                {{ report.overview.bestHour ? report.overview.bestHour.label : '-' }}
              </span>
              <span class="pair-sep">/</span>
              <span class="ins-val is-loss">
                {{ report.overview.worstHour ? report.overview.worstHour.label : '-' }}
              </span>
            </div>
            <span class="ins-sub">
              <template v-if="report.overview.bestHour && report.overview.worstHour">
                最高 {{ formatSignedMoney(report.overview.bestHour.totalPnl) }} · 最低
                {{ formatSignedMoney(report.overview.worstHour.totalPnl) }}
              </template>
              <template v-else>基于实盘成交时间自动分布</template>
            </span>
          </div>
        </div>

        <!-- 第一行双图：问题标签亏损归因 + 情绪×胜率/盈亏矩阵 -->
        <div class="chart-row-two">
          <section class="chart-card">
            <div class="card-head">
              <div>
                <h4>错误标签亏损归因排行</h4>
                <p class="card-sub">量化各类交易失误带来的真实亏损额与占比</p>
              </div>
            </div>
            <div v-if="report.negativeTagAttribution.length" ref="negTagChartRef" class="echarts-box" />
            <div v-else class="chart-empty">暂无带问题标签的复盘数据，请在单笔复盘中勾选或添加问题标签</div>

            <div v-if="report.positiveTagAttribution.length" class="pos-tag-strip">
              <div class="strip-title">亮点标签盈利贡献 Top</div>
              <div class="pos-pills">
                <span
                  v-for="p in report.positiveTagAttribution.slice(0, 6)"
                  :key="p.tag"
                  class="pos-pill"
                >
                  + {{ p.tag }} · {{ p.count }}次 · 胜率 {{ p.winRate.toFixed(0) }}% ·
                  {{ formatSignedMoney(p.totalPnl) }}
                </span>
              </div>
            </div>
          </section>

          <section class="chart-card">
            <div class="card-head">
              <div>
                <h4>交易情绪 × 盈亏 & 胜率矩阵</h4>
                <p class="card-sub">柱状为累计净盈亏，折线为该情绪下的平仓胜率</p>
              </div>
            </div>
            <div v-if="report.emotionMatrix.length" ref="emotionChartRef" class="echarts-box" />
            <div v-else class="chart-empty">暂无带情绪记录的复盘数据，请在单笔复盘中记录交易情绪</div>
          </section>
        </div>

        <!-- 第二行：交易时段表现（24小时 / 星期切换） -->
        <section class="chart-card">
          <div class="card-head">
            <div>
              <h4>交易时段表现分析</h4>
              <p class="card-sub">识别高胜率黄金时段与容易犯错的疲劳时段</p>
            </div>
            <el-radio-group v-model="timeAxisMode" size="small" @change="renderTimeChart">
              <el-radio-button label="hour">24 小时分布</el-radio-button>
              <el-radio-button label="weekday">星期分布</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="report.overview.totalTrades > 0" ref="timeChartRef" class="echarts-box tall-box" />
          <div v-else class="chart-empty">当前筛选范围内暂无实盘交易数据</div>
        </section>

        <!-- 第三行：手工 vs AI Agent 对比 + 纪律评分 vs 收益关联 -->
        <div class="chart-row-two">
          <section class="chart-card">
            <div class="card-head">
              <div>
                <h4>手工交易 vs AI Agent 绩效对比</h4>
                <p class="card-sub">同账户维度对比人工决策与 AI 自动执行的真实表现</p>
              </div>
            </div>
            <el-table :data="report.sourceComparison" size="small" class="compare-table">
              <el-table-column prop="label" label="交易来源" min-width="110" />
              <el-table-column prop="tradeCount" label="成交笔数" width="84" align="right" />
              <el-table-column label="胜率" width="76" align="right">
                <template #default="{ row }">{{ row.winRate.toFixed(1) }}%</template>
              </el-table-column>
              <el-table-column label="盈亏比" width="76" align="right">
                <template #default="{ row }">
                  {{ row.profitFactor === null ? '∞' : row.profitFactor.toFixed(2) }}
                </template>
              </el-table-column>
              <el-table-column label="净盈亏" min-width="105" align="right">
                <template #default="{ row }">
                  <span class="num-bold" :class="pnlClass(row.totalPnl)">
                    {{ formatSignedMoney(row.totalPnl) }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="单笔均盈亏" min-width="96" align="right">
                <template #default="{ row }">
                  <span :class="pnlClass(row.avgPnl)">{{ formatSignedMoney(row.avgPnl) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="手续费" width="84" align="right">
                <template #default="{ row }">{{ formatNumber(row.totalFee) }}</template>
              </el-table-column>
            </el-table>
          </section>

          <section class="chart-card">
            <div class="card-head">
              <div>
                <h4>执行纪律星级（1~5★）vs 收益关联</h4>
                <p class="card-sub">验证严格执行纪律是否稳定带来更高期望收益</p>
              </div>
            </div>
            <div v-if="hasRatingSamples" ref="ratingChartRef" class="echarts-box small-box" />
            <div v-else class="chart-empty">暂无带纪律评分的复盘记录</div>
          </section>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { Refresh } from '@element-plus/icons-vue'
import { chartTheme } from '@/styles/chartTheme'
import {
  tradeTrajectoryApi,
  type AttributionReportRes,
} from '@/api/tradeTrajectory'

const props = defineProps<{
  accountId: string
}>()

const loading = ref(false)
const rangePreset = ref<'7d' | '30d' | '90d' | 'all'>('30d')
const selectedSymbol = ref('')
const timeAxisMode = ref<'hour' | 'weekday'>('hour')
const report = ref<AttributionReportRes | null>(null)
const symbolOptions = ref<string[]>([])

const negTagChartRef = ref<HTMLElement | null>(null)
const emotionChartRef = ref<HTMLElement | null>(null)
const timeChartRef = ref<HTMLElement | null>(null)
const ratingChartRef = ref<HTMLElement | null>(null)

let negTagChart: ECharts | null = null
let emotionChart: ECharts | null = null
let timeChart: ECharts | null = null
let ratingChart: ECharts | null = null

const hasRatingSamples = computed(() =>
  (report.value?.ratingBreakdown || []).some((r) => r.count > 0)
)

function buildDateParams(): { startTime?: string; endTime?: string } {
  if (rangePreset.value === 'all') return {}
  const end = new Date()
  const start = new Date(end)
  const days = rangePreset.value === '7d' ? 7 : rangePreset.value === '30d' ? 30 : 90
  start.setDate(start.getDate() - days)
  return {
    startTime: start.toISOString(),
    endTime: end.toISOString(),
  }
}

function disposeChart(instance: ECharts | null): null {
  if (instance) {
    instance.dispose()
  }
  return null
}

function ensureChart(el: HTMLElement | null, current: ECharts | null): ECharts | null {
  if (!el) return null
  if (current && current.getDom() === el) return current
  if (current) current.dispose()
  return echarts.init(el)
}

function renderNegTagChart() {
  const list = (report.value?.negativeTagAttribution || []).slice(0, 8)
  if (!list.length || !negTagChartRef.value) {
    negTagChart = disposeChart(negTagChart)
    return
  }
  negTagChart = ensureChart(negTagChartRef.value, negTagChart)
  if (!negTagChart) return

  const ordered = [...list].reverse()
  negTagChart.setOption({
    ...chartTheme,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: '#FFFFFF',
      borderColor: '#E2E8F0',
      textStyle: { color: '#0F172A', fontSize: 12 },
    },
    grid: { left: 108, right: 56, top: 10, bottom: 24 },
    xAxis: {
      type: 'value',
      axisLabel: { color: '#64748B', fontSize: 11 },
      splitLine: { lineStyle: { color: '#F1F5F9' } },
    },
    yAxis: {
      type: 'category',
      data: ordered.map((i) => `${i.tag} (${i.count}次)`),
      axisLabel: { color: '#334155', fontSize: 11 },
      axisLine: { lineStyle: { color: '#CBD5E1' } },
    },
    series: [
      {
        name: '累计亏损额',
        type: 'bar',
        barMaxWidth: 20,
        data: ordered.map((i) => Number(i.lossAmount) || 0),
        itemStyle: { color: '#EF4444', borderRadius: [0, 4, 4, 0] },
        label: {
          show: true,
          position: 'right',
          color: '#DC2626',
          fontSize: 11,
          formatter: (p: { dataIndex: number }) => `${ordered[p.dataIndex].lossSharePct.toFixed(0)}%`,
        },
      },
    ],
  })
}

function renderEmotionChart() {
  const list = report.value?.emotionMatrix || []
  if (!list.length || !emotionChartRef.value) {
    emotionChart = disposeChart(emotionChart)
    return
  }
  emotionChart = ensureChart(emotionChartRef.value, emotionChart)
  if (!emotionChart) return

  emotionChart.setOption({
    ...chartTheme,
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#FFFFFF',
      borderColor: '#E2E8F0',
      textStyle: { color: '#0F172A', fontSize: 12 },
    },
    legend: { top: 0, textStyle: { color: '#64748B', fontSize: 11 } },
    grid: { left: 52, right: 48, top: 32, bottom: 28 },
    xAxis: {
      type: 'category',
      data: list.map((i) => `${i.label}\n(${i.count})`),
      axisLabel: { color: '#475569', fontSize: 11 },
      axisLine: { lineStyle: { color: '#CBD5E1' } },
    },
    yAxis: [
      {
        type: 'value',
        name: '净盈亏',
        axisLabel: { color: '#64748B', fontSize: 11 },
        splitLine: { lineStyle: { color: '#F1F5F9' } },
      },
      {
        type: 'value',
        name: '胜率%',
        min: 0,
        max: 100,
        axisLabel: { color: '#64748B', fontSize: 11, formatter: '{value}%' },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '净盈亏',
        type: 'bar',
        barMaxWidth: 26,
        data: list.map((i) => {
          const v = Number(i.totalPnl) || 0
          return {
            value: v,
            itemStyle: { color: v >= 0 ? '#16A34A' : '#DC2626', borderRadius: [4, 4, 0, 0] },
          }
        }),
      },
      {
        name: '平仓胜率',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        data: list.map((i) => i.winRate),
        lineStyle: { color: '#2563EB', width: 2 },
        itemStyle: { color: '#2563EB' },
      },
    ],
  })
}

function renderTimeChart() {
  if (!report.value || !report.value.overview.totalTrades || !timeChartRef.value) {
    timeChart = disposeChart(timeChart)
    return
  }
  timeChart = ensureChart(timeChartRef.value, timeChart)
  if (!timeChart) return

  const rows = timeAxisMode.value === 'hour' ? report.value.hourlyBreakdown : report.value.weekdayBreakdown
  timeChart.setOption({
    ...chartTheme,
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#FFFFFF',
      borderColor: '#E2E8F0',
      textStyle: { color: '#0F172A', fontSize: 12 },
    },
    legend: { top: 0, textStyle: { color: '#64748B', fontSize: 11 } },
    grid: { left: 56, right: 52, top: 32, bottom: 28 },
    xAxis: {
      type: 'category',
      data: rows.map((r) => r.label),
      axisLabel: { color: '#64748B', fontSize: 11 },
      axisLine: { lineStyle: { color: '#CBD5E1' } },
    },
    yAxis: [
      {
        type: 'value',
        name: '净盈亏',
        axisLabel: { color: '#64748B', fontSize: 11 },
        splitLine: { lineStyle: { color: '#F1F5F9' } },
      },
      {
        type: 'value',
        name: '胜率%',
        min: 0,
        max: 100,
        axisLabel: { color: '#64748B', fontSize: 11, formatter: '{value}%' },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '时段净盈亏',
        type: 'bar',
        barMaxWidth: 22,
        data: rows.map((r) => {
          const v = Number(r.totalPnl) || 0
          return {
            value: v,
            itemStyle: { color: v >= 0 ? '#16A34A' : '#DC2626', borderRadius: [3, 3, 0, 0] },
          }
        }),
      },
      {
        name: '时段胜率',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        data: rows.map((r) => r.winRate),
        lineStyle: { color: '#2563EB', width: 2 },
        itemStyle: { color: '#2563EB' },
      },
    ],
  })
}

function renderRatingChart() {
  if (!hasRatingSamples.value || !ratingChartRef.value || !report.value) {
    ratingChart = disposeChart(ratingChart)
    return
  }
  ratingChart = ensureChart(ratingChartRef.value, ratingChart)
  if (!ratingChart) return

  const rows = report.value.ratingBreakdown
  ratingChart.setOption({
    ...chartTheme,
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#FFFFFF',
      borderColor: '#E2E8F0',
      textStyle: { color: '#0F172A', fontSize: 12 },
    },
    legend: { top: 0, textStyle: { color: '#64748B', fontSize: 11 } },
    grid: { left: 52, right: 48, top: 30, bottom: 24 },
    xAxis: {
      type: 'category',
      data: rows.map((r) => `${r.label} (${r.count})`),
      axisLabel: { color: '#475569', fontSize: 11 },
      axisLine: { lineStyle: { color: '#CBD5E1' } },
    },
    yAxis: [
      {
        type: 'value',
        name: '均盈亏',
        axisLabel: { color: '#64748B', fontSize: 11 },
        splitLine: { lineStyle: { color: '#F1F5F9' } },
      },
      {
        type: 'value',
        name: '胜率%',
        min: 0,
        max: 100,
        axisLabel: { color: '#64748B', fontSize: 11, formatter: '{value}%' },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '平均单笔盈亏',
        type: 'bar',
        barMaxWidth: 28,
        data: rows.map((r) => {
          const v = Number(r.avgPnl) || 0
          return {
            value: v,
            itemStyle: { color: v >= 0 ? '#16A34A' : '#DC2626', borderRadius: [4, 4, 0, 0] },
          }
        }),
      },
      {
        name: '胜率',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        data: rows.map((r) => r.winRate),
        lineStyle: { color: '#D97706', width: 2 },
        itemStyle: { color: '#D97706' },
      },
    ],
  })
}

async function renderAllCharts() {
  await nextTick()
  renderNegTagChart()
  renderEmotionChart()
  renderTimeChart()
  renderRatingChart()
}

function handleResize() {
  negTagChart?.resize()
  emotionChart?.resize()
  timeChart?.resize()
  ratingChart?.resize()
}

async function fetchReport() {
  loading.value = true
  try {
    const { startTime, endTime } = buildDateParams()
    const res = await tradeTrajectoryApi.getAttributionReport({
      accountId: props.accountId || undefined,
      symbol: selectedSymbol.value || undefined,
      startTime,
      endTime,
    })
    report.value = res
    if (res.meta?.symbols?.length) {
      symbolOptions.value = Array.from(new Set([...symbolOptions.value, ...res.meta.symbols]))
    }
    await renderAllCharts()
  } finally {
    loading.value = false
  }
}

function onRangePresetChange() {
  fetchReport()
}

function pnlClass(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return 'is-flat'
  return n > 0 ? 'is-profit' : 'is-loss'
}

function formatNumber(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === '') return '-'
  const n = Number(val)
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 4 }) : String(val)
}

function formatSignedMoney(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return '0.00'
  return `${n > 0 ? '+' : ''}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
}

watch(
  () => props.accountId,
  () => {
    fetchReport()
  }
)

defineExpose({ refresh: fetchReport })

onMounted(() => {
  window.addEventListener('resize', handleResize)
  fetchReport()
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
  negTagChart = disposeChart(negTagChart)
  emotionChart = disposeChart(emotionChart)
  timeChart = disposeChart(timeChart)
  ratingChart = disposeChart(ratingChart)
})
</script>

<style scoped>
.attribution-dashboard {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.attr-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 14px 20px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--color-border);
  background: var(--color-bg-card);
  box-shadow: var(--shadow-card);
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.attr-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.insight-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.insight-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  box-shadow: var(--shadow-card);
}

.insight-card.is-loss-tint {
  border-top: 3px solid var(--color-loss);
}

.insight-card.is-profit-tint {
  border-top: 3px solid var(--color-profit);
}

.ins-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.ins-val {
  font-size: 19px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.ins-val.is-profit { color: var(--color-profit); }
.ins-val.is-loss { color: var(--color-loss); }

.ins-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.hour-pair {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.pair-sep {
  color: var(--color-text-disabled);
  font-weight: 600;
}

.chart-row-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.chart-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-card);
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.card-head h4 {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
  margin-bottom: 2px;
}

.card-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.echarts-box {
  width: 100%;
  height: 260px;
}

.echarts-box.tall-box {
  height: 280px;
}

.echarts-box.small-box {
  height: 230px;
}

.chart-empty {
  height: 180px;
  display: flex;
  align-items: center;
  justify-content: center;
  text-align: center;
  font-size: 12px;
  color: var(--color-text-muted);
  background: var(--color-bg-secondary);
  border-radius: var(--radius-md);
  padding: 16px;
}

.pos-tag-strip {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--color-border);
}

.strip-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  margin-bottom: 8px;
}

.pos-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pos-pill {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-profit);
  background: var(--color-profit-bg);
  padding: 3px 9px;
  border-radius: var(--radius-full);
}

.num-bold {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.is-profit { color: var(--color-profit); }
.is-loss { color: var(--color-loss); }
.is-flat { color: var(--color-text-muted); }

@media (max-width: 1180px) {
  .insight-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .chart-row-two {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 680px) {
  .insight-grid {
    grid-template-columns: 1fr;
  }
}
</style>
