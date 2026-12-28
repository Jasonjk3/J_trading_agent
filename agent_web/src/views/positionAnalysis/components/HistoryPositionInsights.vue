<template>
  <div v-loading="loading" class="history-insights">
    <div class="insights-toolbar">
      <div>
        <h3>历史持仓行为归因与风控审计</h3>
        <p>挖掘过往已平仓记录中的持仓习惯：处置效应（拿不住盈单/死扛亏单）、最优杠杆区间与异常强平来源</p>
      </div>
      <el-radio-group v-model="days" size="small" @change="fetchData">
        <el-radio-button :value="7">近 7 天</el-radio-button>
        <el-radio-button :value="30">近 30 天</el-radio-button>
        <el-radio-button :value="90">近 90 天</el-radio-button>
      </el-radio-group>
    </div>

    <template v-if="data">
      <div class="kpi-row">
        <div class="kpi-box">
          <span>已平仓笔数 / 胜率</span>
          <strong>{{ data.totalClosed }} 笔 · {{ data.winRatePct }}%</strong>
          <small :class="data.totalRealizedPnlUsd >= 0 ? 'is-profit' : 'is-loss'">
            累计已实现 {{ data.totalRealizedPnlUsd >= 0 ? '+' : '-' }}${{ fmtMoney(data.totalRealizedPnlUsd) }}
          </small>
        </div>

        <div class="kpi-box">
          <span>处置效应系数（亏单/盈单时长）</span>
          <strong :class="data.dispositionRatio >= 1.8 ? 'is-loss' : 'is-profit'">
            {{ data.dispositionRatio.toFixed(2) }}×
          </strong>
          <small>盈利均值 {{ data.avgWinHoldHours }}h · 亏损均值 {{ data.avgLossHoldHours }}h</small>
        </div>

        <div class="kpi-box">
          <span>最优杠杆甜点区</span>
          <strong class="is-primary">{{ data.optimalLeverageBucket }}</strong>
          <small>该区间胜率与盈亏比综合表现最优</small>
        </div>

        <div class="kpi-box">
          <span>强平 / 部分强平 / ADL 审计</span>
          <strong :class="data.abnormalCloseCount > 0 ? 'is-loss' : 'is-profit'">
            {{ data.abnormalCloseCount }} 笔异常平仓
          </strong>
          <small class="is-loss">造成损失 -${{ fmtMoney(Math.abs(data.abnormalCloseLossUsd)) }}</small>
        </div>
      </div>

      <el-alert
        :title="data.dispositionDiagnosis"
        :type="data.dispositionRatio >= 1.8 ? 'warning' : 'success'"
        :closable="false"
        show-icon
      />

      <div class="charts-grid">
        <section class="panel-card">
          <header class="card-head">
            <h4>持仓时长 (小时) vs 收益率 (%) 散点图</h4>
            <span class="hint">绿点=盈利 · 红点=亏损 · 深红菱形=强平/部分强平</span>
          </header>
          <div ref="scatterRef" class="chart-box" />
        </section>

        <section class="panel-card">
          <header class="card-head">
            <h4>杠杆倍数分层绩效（净收益 & 胜率）</h4>
            <span class="hint">识别高杠杆亏损陷阱与稳定盈利杠杆带</span>
          </header>
          <div ref="leverRef" class="chart-box" />
        </section>
      </div>

      <div class="tables-grid">
        <section class="panel-card">
          <header class="card-head">
            <h4>多空方向行为对比</h4>
          </header>
          <el-table :data="data.sideComparison" size="small">
            <el-table-column prop="label" label="方向" min-width="95" />
            <el-table-column prop="count" label="笔数" width="65" align="right" />
            <el-table-column label="胜率" width="80" align="right">
              <template #default="{ row }">{{ row.winRatePct.toFixed(1) }}%</template>
            </el-table-column>
            <el-table-column label="平均持仓" width="90" align="right">
              <template #default="{ row }">{{ row.avgHoldHours.toFixed(1) }}h</template>
            </el-table-column>
            <el-table-column label="累计净盈亏" min-width="115" align="right">
              <template #default="{ row }">
                <strong :class="row.totalPnlUsd >= 0 ? 'is-profit' : 'is-loss'">
                  {{ row.totalPnlUsd >= 0 ? '+' : '-' }}${{ fmtMoney(row.totalPnlUsd) }}
                </strong>
              </template>
            </el-table-column>
          </el-table>
        </section>

        <section class="panel-card">
          <header class="card-head">
            <h4>平仓类型与异常强平审计</h4>
          </header>
          <el-table :data="data.closeTypeAudit" size="small">
            <el-table-column label="平仓类型" min-width="135">
              <template #default="{ row }">
                <el-tag
                  size="small"
                  :type="row.tone === 'danger' ? 'danger' : row.tone === 'warn' ? 'warning' : 'success'"
                  effect="light"
                >
                  {{ row.label }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="count" label="笔数" width="65" align="right" />
            <el-table-column label="占比" width="75" align="right">
              <template #default="{ row }">{{ row.sharePct.toFixed(1) }}%</template>
            </el-table-column>
            <el-table-column label="盈亏影响" min-width="115" align="right">
              <template #default="{ row }">
                <strong :class="row.totalPnlUsd >= 0 ? 'is-profit' : 'is-loss'">
                  {{ row.totalPnlUsd >= 0 ? '+' : '-' }}${{ fmtMoney(row.totalPnlUsd) }}
                </strong>
              </template>
            </el-table-column>
          </el-table>
        </section>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import { positionAnalysisApi, type HistoryPositionInsightsRes } from '@/api/positionAnalysis'

const props = defineProps<{
  accountId?: string | null
}>()

const days = ref(30)
const loading = ref(false)
const data = ref<HistoryPositionInsightsRes | null>(null)
const scatterRef = ref<HTMLElement | null>(null)
const leverRef = ref<HTMLElement | null>(null)
let scatterChart: ECharts | null = null
let leverChart: ECharts | null = null
let ro: ResizeObserver | null = null

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

async function fetchData() {
  loading.value = true
  try {
    data.value = await positionAnalysisApi.getHistoryInsights({
      accountId: props.accountId,
      days: days.value,
    })
    void nextTick(renderCharts)
  } finally {
    loading.value = false
  }
}

function renderCharts() {
  if (!data.value) return
  if (scatterRef.value) {
    scatterChart ??= echarts.init(scatterRef.value, chartTheme)
    const pts = data.value.scatterPoints
    const normalWins = pts.filter((p) => p.pnlUsd >= 0)
    const normalLoss = pts.filter((p) => p.pnlUsd < 0 && p.closeType === 'manual')
    const liqLoss = pts.filter((p) => p.closeType !== 'manual')

    scatterChart.setOption(
      {
        tooltip: {
          trigger: 'item',
          formatter: (p: any) => {
            const d = p.data.raw
            return `<strong>${d.symbol}</strong> (${d.side === 'long' ? '多' : '空'} ${d.lever}x)<br/>持仓时长：${d.holdHours}h<br/>盈亏：${d.pnlUsd >= 0 ? '+' : ''}$${d.pnlUsd} (${d.pnlRatePct}%)`
          },
        },
        grid: { left: 48, right: 20, top: 18, bottom: 32 },
        xAxis: {
          type: 'value',
          name: '持仓时长(h)',
          nameLocation: 'middle',
          nameGap: 20,
          axisLabel: { color: '#64748b', fontSize: 10 },
          splitLine: { lineStyle: { color: '#eef2f6', type: 'dashed' } },
        },
        yAxis: {
          type: 'value',
          name: '收益率%',
          axisLabel: { color: '#64748b', fontSize: 10, formatter: '{value}%' },
          splitLine: { lineStyle: { color: '#eef2f6', type: 'dashed' } },
        },
        series: [
          {
            name: '盈利单',
            type: 'scatter',
            symbolSize: 11,
            itemStyle: { color: '#16A34A' },
            data: normalWins.map((d) => ({ value: [d.holdHours, d.pnlRatePct], raw: d })),
          },
          {
            name: '手动止损/亏损',
            type: 'scatter',
            symbolSize: 11,
            itemStyle: { color: '#F97316' },
            data: normalLoss.map((d) => ({ value: [d.holdHours, d.pnlRatePct], raw: d })),
          },
          {
            name: '强平/部分强平',
            type: 'scatter',
            symbol: 'diamond',
            symbolSize: 14,
            itemStyle: { color: '#DC2626' },
            data: liqLoss.map((d) => ({ value: [d.holdHours, d.pnlRatePct], raw: d })),
          },
        ],
      },
      true
    )
  }

  if (leverRef.value) {
    leverChart ??= echarts.init(leverRef.value, chartTheme)
    const buckets = data.value.leverageBuckets
    leverChart.setOption(
      {
        tooltip: { trigger: 'axis' },
        grid: { left: 52, right: 44, top: 20, bottom: 28 },
        xAxis: {
          type: 'category',
          data: buckets.map((b) => b.bucket),
          axisLabel: { color: '#475569', fontSize: 11 },
          axisLine: { show: false },
          axisTick: { show: false },
        },
        yAxis: [
          {
            type: 'value',
            name: '净盈亏($)',
            axisLabel: { color: '#64748b', fontSize: 10 },
            splitLine: { lineStyle: { color: '#eef2f6', type: 'dashed' } },
          },
          {
            type: 'value',
            name: '胜率%',
            min: 0,
            max: 100,
            axisLabel: { color: '#64748b', fontSize: 10, formatter: '{value}%' },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: '累计净盈亏',
            type: 'bar',
            barMaxWidth: 28,
            data: buckets.map((b) => ({
              value: b.totalPnlUsd,
              itemStyle: { color: b.totalPnlUsd >= 0 ? '#16A34A' : '#DC2626', borderRadius: [4, 4, 0, 0] },
            })),
          },
          {
            name: '胜率',
            type: 'line',
            yAxisIndex: 1,
            smooth: true,
            symbolSize: 7,
            itemStyle: { color: '#2563EB' },
            data: buckets.map((b) => b.winRatePct),
          },
        ],
      },
      true
    )
  }
}

watch(() => props.accountId, () => void fetchData())

onMounted(() => {
  void fetchData()
  ro = new ResizeObserver(() => {
    scatterChart?.resize()
    leverChart?.resize()
  })
  if (scatterRef.value) ro.observe(scatterRef.value)
  if (leverRef.value) ro.observe(leverRef.value)
})

onBeforeUnmount(() => {
  ro?.disconnect()
  scatterChart?.dispose()
  leverChart?.dispose()
})
</script>

<style scoped>
.history-insights {
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-variant-numeric: tabular-nums;
}

.insights-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 14px 16px;
}
.insights-toolbar h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  color: #0f172a;
}
.insights-toolbar p {
  margin: 3px 0 0;
  font-size: 12px;
  color: #64748b;
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.kpi-box {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 12px 14px;
}
.kpi-box span {
  display: block;
  font-size: 11px;
  color: #64748b;
}
.kpi-box strong {
  display: block;
  margin-top: 5px;
  font-size: 18px;
  color: #0f172a;
}
.kpi-box small {
  display: block;
  margin-top: 4px;
  font-size: 11px;
  color: #64748b;
}

.charts-grid,
.tables-grid {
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
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.card-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}
.hint {
  font-size: 11px;
  color: #64748b;
}
.chart-box {
  height: 250px;
  width: 100%;
}

.is-profit { color: #16a34a !important; }
.is-loss { color: #dc2626 !important; }
.is-primary { color: #2563eb !important; }

@media (max-width: 1100px) {
  .kpi-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .charts-grid,
  .tables-grid { grid-template-columns: 1fr; }
}
</style>
