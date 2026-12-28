<template>
  <div class="trading-accounts-page">
    <header class="page-heading">
      <div class="heading-title">
        <h1>交易账号管理</h1>
        <el-select
          v-if="overview?.accounts.length"
          :model-value="selectedAccountId ?? ALL_ACCOUNTS_VALUE"
          size="small"
          filterable
          placeholder="筛选交易账号"
          class="account-filter-select"
          @change="handleAccountFilterChange"
        >
          <el-option
            v-if="overview.accounts.length > 1"
            :value="ALL_ACCOUNTS_VALUE"
            :label="`全部账号 (${overview.accounts.length})`"
          >
            <div class="account-option">
              <span class="option-main">
                <span class="option-badge all">ALL</span>
                <span class="option-name">全部账号 ({{ overview.accounts.length }})</span>
              </span>
              <span class="option-equity">{{ formatMoney(allAccountsTotalEq) }} USD</span>
            </div>
          </el-option>
          <el-option
            v-for="acc in overview.accounts"
            :key="acc.accountId"
            :value="acc.accountId"
            :label="`${acc.exchange.toUpperCase()} [${acc.isSandbox ? '模拟盘' : '实盘'}] · ${acc.remark}`"
          >
            <div class="account-option">
              <span class="option-main">
                <span class="option-badge">{{ acc.exchange.toUpperCase() }}</span>
                <el-tag
                  :type="acc.isSandbox ? 'warning' : 'danger'"
                  size="small"
                  effect="dark"
                >
                  {{ acc.isSandbox ? '模拟盘' : '实盘' }}
                </el-tag>
                <span class="option-name">{{ acc.remark }}</span>
                <span v-if="acc.readOnly" class="option-tag">只读</span>
              </span>
              <span class="option-right">
                <span class="option-equity">{{ formatMoney(acc.totalEqUsd) }} USD</span>
                <span class="option-pnl" :class="pnlClass(acc.recentNetProfit)">
                  {{ formatSigned(acc.recentNetProfit) }}
                </span>
              </span>
            </div>
          </el-option>
        </el-select>
      </div>
      <div class="heading-actions">
        <el-radio-group v-model="days" size="small" @change="fetchOverview">
          <el-radio-button :value="7">近 7 天</el-radio-button>
          <el-radio-button :value="30">近 30 天</el-radio-button>
          <el-radio-button :value="90">近 90 天</el-radio-button>
        </el-radio-group>
        <el-button size="small" :icon="Refresh" :loading="loadingOverview" @click="refreshAll">刷新</el-button>
        <el-button size="small" :icon="Setting" @click="goExchangeConfig">交易所配置</el-button>
        <el-button size="small" type="primary" :icon="Plus" @click="tradingOpen = true">手动交易</el-button>
      </div>
    </header>

    <el-alert
      v-if="overview && !overview.summary.complete && overview.summary.warnings?.length"
      :title="overview.summary.warnings.join('；')"
      type="warning"
      :closable="false"
      show-icon
      class="scope-alert"
    />

    <div v-if="overviewError" class="load-error" role="alert">
      {{ overviewError }}
      <el-button link type="primary" @click="fetchOverview">重新加载</el-button>
    </div>

    <div v-if="!loadingOverview && overview && overview.accounts.length === 0" class="empty-accounts-card">
      <el-empty description="尚未绑定已启用且校验成功的交易账号">
        <el-button type="primary" @click="goExchangeConfig">前往交易所配置</el-button>
      </el-empty>
    </div>

    <template v-else>
      <section v-loading="loadingOverview" class="overview-wrap">
        <AccountAssetProfitPanel
          v-if="overview"
          :summary="overview.summary"
          :balances="overview.balances"
          :points="overview.profitTrend.points"
          :days="days"
          :from="overview.from"
          :to="overview.to"
          :period="period"
          :scope-label="selectedScopeLabel"
          :active-account-meta="activeAccountMeta"
          @update:period="handlePeriodChange"
        />
      </section>

      <section class="workspace-tabs-card">
        <el-tabs v-model="activeTab" class="workspace-tabs" @tab-change="handleTabChange">
          <el-tab-pane label="持仓管理" name="positions">
            <PositionsPanel
              ref="positionsPanelRef"
              :account-id="selectedAccountId"
              :highlight-position-id="highlightPositionId"
              :highlight-symbol="highlightSymbol"
              @trade="openTrade"
            />
          </el-tab-pane>
          <el-tab-pane label="交易记录" name="orders">
            <OrdersPanel
              ref="ordersPanelRef"
              :account-id="selectedAccountId"
            />
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>

    <el-drawer
      v-model="tradingOpen"
      title="手动交易"
      size="min(1100px, 96vw)"
      :close-on-click-modal="false"
      @opened="applyPendingTrade"
    >
      <ManualTradingPanel
        v-if="tradingOpen"
        ref="manualTradingRef"
        @submitted="refreshAll"
      />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Plus, Refresh, Setting } from '@element-plus/icons-vue'
import {
  tradingAccountsApi,
  type TradingAccountOverviewRes,
} from '@/api/tradingAccounts'
import type { PositionListItem } from '@/api/positions'
import ManualTradingPanel from '@/views/positions/components/ManualTradingPanel.vue'
import AccountAssetProfitPanel from './components/AccountAssetProfitPanel.vue'
import PositionsPanel from './components/PositionsPanel.vue'
import OrdersPanel from './components/OrdersPanel.vue'

const ALL_ACCOUNTS_VALUE = '__all__'

const route = useRoute()
const router = useRouter()

const days = ref<7 | 30 | 90>(30)
const period = ref<'day' | 'week'>('day')
const selectedAccountId = ref<string | undefined>(
  typeof route.query.accountId === 'string' && route.query.accountId ? route.query.accountId : undefined
)
const activeTab = ref<'positions' | 'orders'>(
  route.query.tab === 'orders' ? 'orders' : 'positions'
)
const highlightPositionId = computed(() =>
  typeof route.query.positionId === 'string' && route.query.positionId ? route.query.positionId : undefined
)
const highlightSymbol = computed(() =>
  typeof route.query.symbol === 'string' && route.query.symbol ? route.query.symbol : undefined
)

const loadingOverview = ref(false)
const overviewError = ref('')
const overview = ref<TradingAccountOverviewRes | null>(null)

const positionsPanelRef = ref<{ refresh: () => Promise<void> }>()
const ordersPanelRef = ref<{ refresh: () => Promise<void> }>()
const tradingOpen = ref(false)
const manualTradingRef = ref<{ openWithPosition: (row: PositionListItem, action: 'close' | 'add') => Promise<void> }>()
let pendingTrade: { row: PositionListItem; action: 'close' | 'add' } | undefined

const activeAccount = computed(() => {
  if (!overview.value?.accounts.length) return undefined
  if (selectedAccountId.value) {
    return overview.value.accounts.find((a) => a.accountId === selectedAccountId.value)
  }
  return overview.value.accounts.length === 1 ? overview.value.accounts[0] : undefined
})

const selectedScopeLabel = computed(() => {
  if (activeAccount.value) return activeAccount.value.remark
  return '全部账号汇总'
})

const activeAccountMeta = computed(() => {
  if (!activeAccount.value) return undefined
  const parts = [activeAccount.value.exchange.toUpperCase()]
  if (activeAccount.value.apiKeyMasked) parts.push(activeAccount.value.apiKeyMasked)
  return parts.join(' · ')
})

const allAccountsTotalEq = computed(() => {
  const sum = (overview.value?.accounts ?? []).reduce((acc, item) => acc + (Number(item.totalEqUsd) || 0), 0)
  return sum.toFixed(2)
})

function formatMoney(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatSigned(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${n > 0 ? '+' : ''}${formatMoney(value)}`
}

function pnlClass(value?: string) {
  const n = Number(value)
  if (!Number.isFinite(n) || n === 0) return ''
  return n > 0 ? 'positive' : 'negative'
}

function handleAccountFilterChange(val: string) {
  handleSelectAccount(val === ALL_ACCOUNTS_VALUE ? undefined : val)
}

async function fetchOverview() {
  loadingOverview.value = true
  overviewError.value = ''
  try {
    const res = await tradingAccountsApi.getOverview({
      days: days.value,
      period: period.value,
      accountId: selectedAccountId.value,
    })
    overview.value = res
    // 如果只有一个账号且未显式指定，自动高亮该账号但保持正常展示
    if (res.accounts.length === 1 && !selectedAccountId.value) {
      selectedAccountId.value = res.accounts[0].accountId
    }
  } catch (e: any) {
    overviewError.value = e?.message ?? '加载交易账号总览失败，请重试'
  } finally {
    loadingOverview.value = false
  }
}

function syncRouteQuery() {
  const nextQuery: Record<string, string> = { tab: activeTab.value }
  if (selectedAccountId.value) {
    nextQuery.accountId = selectedAccountId.value
  }
  void router.replace({ query: nextQuery })
}

function handleSelectAccount(accountId: string | undefined) {
  if (selectedAccountId.value === accountId) return
  selectedAccountId.value = accountId
  syncRouteQuery()
  void fetchOverview()
}

function handlePeriodChange(nextPeriod: 'day' | 'week') {
  period.value = nextPeriod
  void fetchOverview()
}

function handleTabChange() {
  syncRouteQuery()
}

function goExchangeConfig() {
  void router.push('/exchange-accounts')
}

async function refreshAll() {
  await fetchOverview()
  if (activeTab.value === 'positions') {
    await positionsPanelRef.value?.refresh()
  } else {
    await ordersPanelRef.value?.refresh()
  }
}

function openTrade(row: PositionListItem, action: 'close' | 'add') {
  if (row.exchange !== 'okx') return
  pendingTrade = { row, action }
  tradingOpen.value = true
}

async function applyPendingTrade() {
  const pending = pendingTrade
  pendingTrade = undefined
  if (pending) {
    try {
      await manualTradingRef.value?.openWithPosition(pending.row, pending.action)
    } catch {
      ElMessage.error('交易面板加载失败，请检查账户与行情后重试')
    }
  }
}

watch(tradingOpen, (open) => {
  if (!open) pendingTrade = undefined
})

watch(
  () => route.query.tab,
  (tab) => {
    if (tab === 'orders' || tab === 'positions') {
      activeTab.value = tab
    }
  }
)

onMounted(() => {
  void fetchOverview()
})
</script>

<style scoped>
.trading-accounts-page {
  padding: 16px 24px 24px;
  max-width: 1920px;
  margin: 0 auto;
  color: #182230;
}

.page-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 12px;
}

.heading-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.page-heading h1 {
  font-size: 20px;
  font-weight: 650;
  letter-spacing: -0.4px;
  margin: 0;
}

.account-filter-select {
  width: 240px;
}

.account-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  font-variant-numeric: tabular-nums;
}

.option-main {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.option-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #eff6ff;
  color: #2563eb;
}

.option-badge.all {
  background: #182230;
  color: #ffffff;
}

.option-name {
  font-size: 12px;
  font-weight: 600;
  color: #182230;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.option-tag {
  font-size: 10px;
  color: #64748b;
  background: #f1f5f9;
  padding: 0 4px;
  border-radius: 3px;
}

.option-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.option-equity {
  font-size: 11px;
  color: #475569;
}

.option-pnl {
  font-size: 11px;
  font-weight: 600;
}

.option-pnl.positive {
  color: #0b9966;
}

.option-pnl.negative {
  color: #dc4654;
}

.heading-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.scope-alert {
  margin-bottom: 14px;
}

.load-error {
  padding: 12px 16px;
  background: #fff7f7;
  color: #bc3442;
  border-radius: 8px;
  margin-bottom: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.empty-accounts-card {
  background: #ffffff;
  border: 1px solid #e8edf3;
  border-radius: 12px;
  padding: 36px 20px;
}

.overview-wrap {
  min-height: 120px;
}

.workspace-tabs-card {
  background: #ffffff;
  border: 1px solid #e8edf3;
  border-radius: 12px;
  padding: 12px 18px 18px;
}

.workspace-tabs :deep(.el-tabs__header) {
  margin-bottom: 16px;
}

.workspace-tabs :deep(.el-tabs__item) {
  font-size: 14px;
  font-weight: 600;
}

.trading-accounts-page :deep(.el-drawer__body) {
  overflow: auto;
}

.trading-accounts-page :deep(.manual-panel) {
  margin-bottom: 0;
}

@media (max-width: 768px) {
  .trading-accounts-page {
    padding: 16px;
  }
}
</style>
