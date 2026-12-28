<template>
  <div class="positions-panel">
    <div class="panel-top-bar">
      <el-radio-group v-model="subTab" size="small">
        <el-radio-button value="current">当前持仓</el-radio-button>
        <el-radio-button value="history">历史持仓</el-radio-button>
      </el-radio-group>
      <div class="summary-pills">
        <span class="pill">
          {{ subTab === 'current' ? '持仓总市值' : '已实现盈亏' }}：
          <strong :class="subTab === 'history' ? pnlClass(historySummary?.totalPnl) : ''">
            {{ subTab === 'current' ? money(currentSummary?.totalNotional) : signed(historySummary?.totalPnl) }} USDT
          </strong>
        </span>
        <span v-if="subTab === 'current'" class="pill">
          未实现盈亏：
          <strong :class="pnlClass(currentSummary?.totalUnrealizedPnl)">
            {{ signed(currentSummary?.totalUnrealizedPnl) }} USDT
          </strong>
        </span>
        <span class="pill">
          共 <strong>{{ loading ? '—' : pagination.total }}</strong> 笔
        </span>
        <el-button
          v-if="subTab === 'current'"
          size="small"
          type="primary"
          plain
          :icon="DataBoard"
          @click="goPortfolioAnalysis"
        >
          组合深度体检
        </el-button>
        <el-button
          v-else
          size="small"
          type="primary"
          plain
          :icon="DataBoard"
          @click="goHistoryAnalysis"
        >
          历史行为归因
        </el-button>
      </div>
    </div>

    <PositionChart
      v-if="subTab === 'current' && currentList.length"
      ref="chartRef"
      :positions="currentList"
      :selected-id="selectedId"
      @select="selectedId = $event"
      @analyze="goPositionAnalysis"
    />

    <form class="filters" @submit.prevent="search">
      <el-input
        v-model="filter.symbol"
        :prefix-icon="Search"
        placeholder="搜索交易对"
        clearable
        aria-label="搜索交易对"
      />
      <el-select
        v-if="!accountId"
        v-model="filter.exchange"
        placeholder="全部交易所"
        clearable
        aria-label="筛选交易所"
        @change="search"
      >
        <el-option label="OKX" value="okx" />
        <el-option label="Binance" value="binance" />
        <el-option label="Bybit" value="bybit" />
      </el-select>
      <el-select
        v-model="filter.side"
        placeholder="全部方向"
        clearable
        aria-label="筛选方向"
        @change="search"
      >
        <el-option label="多头" value="long" />
        <el-option label="空头" value="short" />
      </el-select>
      <el-button native-type="submit">查询</el-button>
      <el-button class="reset" @click="resetFilter">重置</el-button>
    </form>

    <div v-if="loadError" class="load-error" role="alert">
      {{ loadError }}
      <el-button link type="primary" @click="fetchList">重新加载</el-button>
    </div>

    <el-alert
      v-if="queryWarnings.length"
      :title="queryWarnings.join('；')"
      type="warning"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
    />

    <section v-loading="loading" class="positions-table">
      <el-table
        v-if="subTab === 'current'"
        :data="currentList"
        :row-class-name="rowClass"
        empty-text="暂无符合条件的持仓"
        @row-click="selectPosition"
      >
        <el-table-column label="交易对 / 方向" min-width="200">
          <template #default="{ row }">
            <button class="symbol-button" @click.stop="selectPosition(row)">{{ row.symbol }}</button>
            <div class="asset-meta">
              {{ exchangeName(row.exchange) }}
              <span v-if="!accountId && row.accountRemark">· {{ row.accountRemark }}</span>
              <el-tag :type="row.side === 'long' ? 'success' : 'danger'" size="small">
                {{ row.side === 'long' ? '多头' : '空头' }}
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="持仓数量" min-width="120" align="right">
          <template #default="{ row }">{{ quantity(row.quantity) }}</template>
        </el-table-column>
        <el-table-column label="成本价 / 当前价" min-width="150" align="right">
          <template #default="{ row }">
            <div>{{ money(row.costPrice) }}</div>
            <div class="secondary">{{ money(row.markPrice) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="市值 (USDT)" min-width="140" align="right">
          <template #default="{ row }">{{ money(row.notional) }}</template>
        </el-table-column>
        <el-table-column label="未实现盈亏 / 收益率" min-width="180" align="right">
          <template #default="{ row }">
            <strong :class="pnlClass(row.unrealizedPnl)">{{ signed(row.unrealizedPnl) }}</strong>
            <div :class="pnlClass(row.unrealizedPnl)">{{ percent(row.unrealizedPnlRate) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="230" align="right" fixed="right">
          <template #default="{ row }">
            <div @click.stop>
              <el-button
                link
                type="primary"
                @click="goPositionAnalysis(row)"
              >深度分析</el-button>
              <el-button
                link
                type="primary"
                :disabled="row.exchange !== 'okx'"
                @click="$emit('trade', row, 'add')"
              >加仓</el-button>
              <el-button
                size="small"
                :disabled="row.exchange !== 'okx'"
                @click="$emit('trade', row, 'close')"
              >平仓</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <el-table v-else :data="historyList" empty-text="暂无符合条件的历史持仓">
        <el-table-column label="交易对 / 方向" min-width="190">
          <template #default="{ row }">
            <strong>{{ row.symbol }}</strong>
            <div class="asset-meta">
              {{ exchangeName(row.exchange) }}
              <span v-if="!accountId && row.accountRemark">· {{ row.accountRemark }}</span>
              <el-tag :type="row.side === 'long' ? 'success' : 'danger'" size="small">
                {{ row.side === 'long' ? '多头' : '空头' }}
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="数量 / 杠杆" min-width="120" align="right">
          <template #default="{ row }">
            {{ quantity(row.quantity) }}
            <div class="secondary">{{ row.lever }}x</div>
          </template>
        </el-table-column>
        <el-table-column label="开仓 / 平仓均价" min-width="140" align="right">
          <template #default="{ row }">
            {{ money(row.openAvgPrice) }}
            <div class="secondary">{{ money(row.closeAvgPrice) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="已实现盈亏 / 收益率" min-width="175" align="right">
          <template #default="{ row }">
            <strong :class="pnlClass(row.pnl)">{{ signed(row.pnl) }}</strong>
            <div :class="pnlClass(row.pnl)">{{ percent(row.pnlRate) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="开仓 / 平仓时间" min-width="170" align="right">
          <template #default="{ row }">
            {{ date(row.openTime) }}
            <div class="secondary">{{ date(row.closeTime) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="平仓类型" min-width="110" align="right">
          <template #default="{ row }">{{ closeTypeName(row.closeType) }}</template>
        </el-table-column>
      </el-table>

      <footer class="table-footer">
        <span>共 {{ pagination.total }} 笔{{ subTab === 'current' ? '持仓' : '历史持仓' }}</span>
        <el-pagination
          v-model:current-page="pagination.page"
          v-model:page-size="pagination.pageSize"
          :page-sizes="[10, 20, 50]"
          :total="pagination.total"
          layout="sizes, prev, pager, next"
          @size-change="search"
          @current-change="fetchList"
        />
      </footer>
    </section>

    <p class="page-note">
      盈亏随行情变化，交易前请核对仓位信息。当前手动交易仅支持 OKX。
      <span v-if="updatedAt">列表更新于 {{ updatedAt }}</span>
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { DataBoard, Search } from '@element-plus/icons-vue'
import {
  positionsApi,
  type CloseType,
  type ExchangeCode,
  type PositionHistoryItem,
  type PositionListItem,
  type PositionSide,
} from '@/api/positions'
import PositionChart from '@/views/positions/components/PositionChart.vue'

const props = defineProps<{
  accountId?: string
  highlightPositionId?: string
  highlightSymbol?: string
}>()

defineEmits<{
  (e: 'trade', row: PositionListItem, action: 'add' | 'close'): void
}>()

const router = useRouter()

const subTab = ref<'current' | 'history'>('current')
const loading = ref(false)
const loadError = ref('')
const selectedId = ref('')
const updatedAt = ref('')
const currentList = ref<PositionListItem[]>([])
const historyList = ref<PositionHistoryItem[]>([])
const currentSummary = ref<{ totalNotional: string; totalUnrealizedPnl: string; warnings?: string[] } | null>(null)
const historySummary = ref<{ totalPnl: string; warnings?: string[] } | null>(null)
const queryWarnings = computed(
  () => (subTab.value === 'current' ? currentSummary.value?.warnings : historySummary.value?.warnings) || []
)
const pagination = reactive({ page: 1, pageSize: 10, total: 0 })
const filter = reactive<{ exchange?: ExchangeCode; symbol?: string; side?: PositionSide }>({})
const chartRef = ref<{ refresh: () => Promise<void> }>()

let requestId = 0
let disposed = false

function exchangeName(code: ExchangeCode) {
  return { okx: 'OKX', binance: 'Binance', bybit: 'Bybit' }[code] || code
}
function money(value?: string) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  return Number(value).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: Number(value) !== 0 && Math.abs(Number(value)) < 1 ? 8 : 2,
  })
}
function signed(value?: string) {
  return value == null ? '—' : `${Number(value) > 0 ? '+' : ''}${money(value)}`
}
function quantity(value: string) {
  return Number(value).toLocaleString('en-US', { maximumFractionDigits: 8 })
}
function percent(value: string) {
  return Number.isFinite(Number(value)) ? `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(2)}%` : '—'
}
function pnlClass(value?: string) {
  return Number(value) > 0 ? 'positive' : Number(value) < 0 ? 'negative' : ''
}
function date(value?: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' }) : '—'
}
function closeTypeName(value?: CloseType) {
  return value
    ? ({ liquidation: '强平', partial_liquidation: '部分强平', adl: 'ADL减仓', delivery: '交割', manual: '手动平仓' }[value] || value)
    : '—'
}
function rowClass({ row }: { row: PositionListItem }) {
  return row.id === selectedId.value ? 'selected-position' : ''
}
function selectPosition(row: PositionListItem) {
  selectedId.value = row.id
}

function goPortfolioAnalysis() {
  const query: Record<string, string> = { view: 'portfolio' }
  if (props.accountId) query.accountId = props.accountId
  void router.push({ path: '/position-analysis', query })
}

function goHistoryAnalysis() {
  const query: Record<string, string> = { tab: 'history' }
  if (props.accountId) query.accountId = props.accountId
  void router.push({ path: '/position-analysis', query })
}

function goPositionAnalysis(row: PositionListItem) {
  const query: Record<string, string> = {
    view: 'single',
    positionId: row.id,
    symbol: row.symbol,
    side: row.side,
    costPrice: row.costPrice,
    markPrice: row.markPrice,
    notional: row.notional,
    unrealizedPnl: row.unrealizedPnl,
    quantity: row.quantity,
  }
  if (row.accountId || props.accountId) {
    query.accountId = row.accountId || props.accountId || ''
  }
  void router.push({ path: '/position-analysis', query })
}

async function fetchList() {
  const id = ++requestId
  const tab = subTab.value
  loading.value = true
  loadError.value = ''
  try {
    const params = {
      accountId: props.accountId || undefined,
      exchange: props.accountId ? undefined : filter.exchange || undefined,
      side: filter.side || undefined,
      symbol: filter.symbol?.trim() || undefined,
      page: pagination.page,
      pageSize: pagination.pageSize,
    }
    if (tab === 'current') {
      const result = await positionsApi.getList(params)
      if (id !== requestId || disposed) return
      currentList.value = result.list
      pagination.total = result.total
      currentSummary.value = result.summary ?? null
      const preferred =
        (props.highlightPositionId && result.list.find((row) => row.id === props.highlightPositionId)) ||
        (props.highlightSymbol && result.list.find((row) => row.symbol === props.highlightSymbol))
      if (preferred) {
        selectedId.value = preferred.id
      } else if (!result.list.some((row) => row.id === selectedId.value)) {
        selectedId.value = result.list[0]?.id ?? ''
      }
    } else {
      const result = await positionsApi.getHistory(params)
      if (id !== requestId || disposed) return
      historyList.value = result.list
      pagination.total = result.total
      historySummary.value = result.summary ?? null
    }
    updatedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  } catch {
    if (id === requestId && !disposed) {
      loadError.value = '持仓加载失败，请重新加载'
      currentList.value = []
      historyList.value = []
      currentSummary.value = null
      historySummary.value = null
      pagination.total = 0
      updatedAt.value = ''
    }
  } finally {
    if (id === requestId && !disposed) loading.value = false
  }
}

function search() {
  pagination.page = 1
  void fetchList()
}

function resetFilter() {
  filter.exchange = undefined
  filter.symbol = undefined
  filter.side = undefined
  search()
}

async function refresh() {
  await fetchList()
  await chartRef.value?.refresh()
}

watch(subTab, () => {
  currentList.value = []
  historyList.value = []
  currentSummary.value = null
  historySummary.value = null
  pagination.total = 0
  search()
})

watch(
  () => props.accountId,
  () => {
    search()
  }
)

defineExpose({ refresh })

onMounted(fetchList)
onBeforeUnmount(() => {
  disposed = true
  requestId++
})
</script>

<style scoped>
.positions-panel {
  font-variant-numeric: tabular-nums;
  color: #182230;
}

.panel-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 14px;
}

.summary-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: #64748b;
}

.summary-pills strong {
  color: #182230;
  font-weight: 600;
}

.filters {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.filters > .el-input {
  width: 240px;
}

.filters > .el-select {
  width: 150px;
}

.filters .reset {
  margin-left: auto;
}

.positions-table {
  border: 1px solid #e8edf3;
  border-radius: 10px;
  overflow: hidden;
  background: #ffffff;
}

.symbol-button {
  font: inherit;
  font-size: 14px;
  font-weight: 600;
  color: #182230;
  cursor: pointer;
  border: 0;
  background: transparent;
  padding: 0;
  text-align: left;
}

.symbol-button:hover {
  color: #2563eb;
}

.asset-meta {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 4px;
  font-size: 11px;
  color: #8490a1;
}

.secondary {
  margin-top: 3px;
  color: #8490a1;
  font-size: 12px;
}

.positive {
  color: #0b9966 !important;
}

.negative {
  color: #dc4654 !important;
}

.positions-table :deep(.el-table td.el-table__cell) {
  padding: 10px;
}

.positions-table :deep(.el-table th.el-table__cell) {
  background: #f8fafc;
  color: #788496;
  font-size: 12px;
  font-weight: 500;
  padding: 10px;
}

.positions-table :deep(.el-table .selected-position td.el-table__cell) {
  background: #f0f5ff !important;
}

.positions-table :deep(.el-table .selected-position td:first-child) {
  box-shadow: inset 3px 0 #2563eb;
}

.positions-table :deep(.el-table__row) {
  cursor: pointer;
}

.positions-table :deep(.el-table__inner-wrapper::before) {
  display: none;
}

.positions-table :deep(.el-tag) {
  border: 0;
}

.table-footer {
  padding: 12px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  color: #8490a1;
  border-top: 1px solid #edf0f5;
}

.page-note {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11px;
  color: #94a0af;
  margin: 12px 0 0;
}

.load-error {
  padding: 12px 16px;
  background: #fff7f7;
  color: #bc3442;
  border-radius: 8px;
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  gap: 12px;
}
</style>
