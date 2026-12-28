<template>
  <section class="watchlist-panel">
    <div class="wl-head">
      <div class="wl-title-row">
        <h2>我的全局自选</h2>
        <span class="wl-count">{{ summary.total }}</span>
        <el-tag v-if="summary.inZoneCount > 0" size="small" type="success" effect="light">
          {{ summary.inZoneCount }} 个已达关注区
        </el-tag>
      </div>
      <div class="wl-head-actions">
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索标的 / 备注"
          class="wl-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="marketFilter" size="small" class="wl-filter-select">
          <el-option label="全部市场" value="all" />
          <el-option label="加密永续" value="crypto_swap" />
          <el-option label="加密现货" value="crypto_spot" />
          <el-option label="美股永续" value="us_stock_swap" />
        </el-select>
        <el-button size="small" :icon="Refresh" :loading="loading" @click="load(true)">刷新</el-button>
        <el-button v-if="showOpportunityLink" size="small" type="primary" plain @click="goOpportunity">
          去挖掘机会
        </el-button>
      </div>
    </div>

    <!-- 分组 Pills -->
    <div class="wl-groups">
      <button
        v-for="g in visibleGroups"
        :key="g.value"
        type="button"
        class="group-pill"
        :class="{ active: activeGroup === g.value }"
        @click="activeGroup = g.value"
      >
        <span>{{ g.name }}</span>
        <small>{{ g.count }}</small>
      </button>
    </div>

    <!-- 批量操作栏 -->
    <div v-if="selectedIds.length > 0" class="batch-bar">
      <span>已选 {{ selectedIds.length }} 项</span>
      <el-dropdown trigger="click" @command="handleBatchMoveGroup">
        <el-button size="small" plain>批量移至分组</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="g in groupNamesOnly" :key="g" :command="g">{{ g }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-button size="small" plain @click="handleBatchAction('pin')">批量置顶</el-button>
      <el-button size="small" type="danger" plain @click="handleBatchAction('delete')">批量移除</el-button>
      <el-button size="small" link @click="selectedIds = []">取消选择</el-button>
    </div>

    <div v-if="error" class="wl-empty">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="load(true)">重试</el-button>
    </div>
    <div v-else-if="!loading && displayList.length === 0" class="wl-empty">
      <span>当前筛选条件下暂无自选标的，可从「机会分析」或搜索栏一键加入。</span>
      <el-button v-if="showOpportunityLink" link type="primary" @click="goOpportunity">前往机会分析</el-button>
    </div>

    <div v-else v-loading="loading" class="wl-table-wrap">
      <el-table
        :data="displayList"
        size="small"
        row-key="id"
        :row-class-name="rowClassName"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" width="38" />

        <el-table-column label="标的 / 标签" min-width="200">
          <template #default="{ row }">
            <div class="sym-cell">
              <div class="sym-top">
                <button type="button" class="sym-btn" @click="handleSelectSymbol(row)">
                  <el-icon v-if="row.pinned" class="pin-icon"><Top /></el-icon>
                  <span>{{ row.symbol }}</span>
                </button>
                <span class="badge" :class="badgeClass(row)">{{ marketBadge(row) }}</span>
                <span class="bias-dot" :class="row.bias">{{ biasLabel(row.bias) }}</span>
              </div>
              <div class="sym-sub">
                <span>{{ row.groupName }}</span>
                <span v-if="row.opportunityScore != null" class="score-chip">评分 {{ row.opportunityScore }}</span>
                <span v-if="row.hasMonitor" class="status-chip monitor" title="已配置数据监控预警">监控中</span>
                <span
                  v-if="row.latestResearch"
                  class="status-chip research"
                  :title="`近7日深度研判：${row.latestResearch.overallBias} (${row.latestResearch.confidence}%)`"
                >
                  研报 {{ researchBiasText(row.latestResearch.overallBias) }}
                </span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="最新价 / 24H" min-width="128" align="right">
          <template #default="{ row }">
            <div class="num-col">
              <strong>{{ formatPrice(row.latestPrice) }}</strong>
              <span :class="numTone(row.change24h)">{{ formatPct(row.change24h) }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="入池表现" min-width="118" align="right">
          <template #default="{ row }">
            <div class="num-col">
              <span :class="numTone(row.sinceAddedPct)">{{ formatPct(row.sinceAddedPct) }}</span>
              <small class="sub-num">入池 {{ formatPrice(row.addedPrice) }}</small>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="关注区间 / 计划状态" min-width="175">
          <template #default="{ row }">
            <div class="plan-cell">
              <div class="plan-top">
                <span v-if="row.zoneStatus === 'in_zone'" class="zone-pill in-zone">已达关注区</span>
                <span v-else-if="row.zoneStatus === 'hit_target'" class="zone-pill hit-target">触及目标</span>
                <span v-else-if="row.zoneStatus === 'invalidated'" class="zone-pill invalidated">触发失效</span>
                <span v-else-if="row.zoneStatus === 'waiting'" class="zone-pill waiting">等待触达</span>
                <span v-else class="zone-none">未设区间</span>
              </div>
              <div v-if="row.targetEntryLow != null || row.targetEntryHigh != null" class="plan-levels">
                区 {{ formatPrice(row.targetEntryLow) }} ~ {{ formatPrice(row.targetEntryHigh) }}
              </div>
              <div v-if="row.invalidationPrice != null || row.targetPrice != null" class="plan-levels muted">
                <span v-if="row.invalidationPrice != null">止 {{ formatPrice(row.invalidationPrice) }}</span>
                <span v-if="row.targetPrice != null">目 {{ formatPrice(row.targetPrice) }}</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="入池逻辑" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="thesis-text">{{ row.thesis || '—' }}</span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="200" fixed="right" align="right">
          <template #default="{ row }">
            <div class="op-btns">
              <el-button link type="primary" size="small" @click="goDeepResearch(row.symbol)">研判</el-button>
              <el-button link type="primary" size="small" @click="openEdit(row)">计划</el-button>
              <el-button link size="small" @click="togglePin(row)">{{ row.pinned ? '取消顶' : '置顶' }}</el-button>
              <el-button link type="danger" size="small" @click="removeItem(row)">移除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <WatchlistAddDialog
      v-model="editOpen"
      :draft="editDraft"
      :existing-groups="groupNamesOnly"
      @saved="handleEdited"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Search, Top } from '@element-plus/icons-vue'
import {
  DEFAULT_WATCHLIST_GROUPS,
  marketApi,
  type EnrichedFavoriteItem,
  type WatchlistGroupCount,
} from '@/api/market'
import WatchlistAddDialog, { type WatchlistDraft } from './WatchlistAddDialog.vue'

const props = withDefaults(
  defineProps<{
    activeSymbol?: string
    showOpportunityLink?: boolean
  }>(),
  {
    activeSymbol: '',
    showOpportunityLink: true,
  },
)

const emit = defineEmits<{
  (e: 'select', symbol: string): void
  (e: 'changed', items: EnrichedFavoriteItem[]): void
}>()

const router = useRouter()
const loading = ref(false)
const error = ref('')
const items = ref<EnrichedFavoriteItem[]>([])
const groups = ref<WatchlistGroupCount[]>([])
const summary = ref({ total: 0, filtered: 0, inZoneCount: 0, updatedAt: '' })

const activeGroup = ref('all')
const marketFilter = ref<'all' | 'crypto_swap' | 'crypto_spot' | 'us_stock_swap'>('all')
const keyword = ref('')
const selectedIds = ref<number[]>([])

const editOpen = ref(false)
const editDraft = ref<WatchlistDraft | null>(null)

const visibleGroups = computed(() => {
  if (!groups.value.length) {
    return [{ name: '全部', value: 'all', count: items.value.length }]
  }
  return groups.value.filter((g) => g.value === 'all' || g.count > 0 || DEFAULT_WATCHLIST_GROUPS.includes(g.value))
})

const groupNamesOnly = computed(() =>
  Array.from(
    new Set([
      ...DEFAULT_WATCHLIST_GROUPS,
      ...groups.value.filter((g) => g.value !== 'all').map((g) => g.value),
    ]),
  ),
)

const displayList = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return items.value.filter((item) => {
    if (activeGroup.value !== 'all' && item.groupName !== activeGroup.value) return false
    if (marketFilter.value === 'us_stock_swap' && item.assetClass !== 'us_stock') return false
    if (marketFilter.value === 'crypto_swap' && (item.assetClass !== 'crypto' || item.instType !== 'SWAP')) return false
    if (marketFilter.value === 'crypto_spot' && (item.assetClass !== 'crypto' || item.instType !== 'SPOT')) return false
    if (kw) {
      const hay = `${item.symbol} ${item.name} ${item.thesis} ${(item.tags || []).join(' ')}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

function formatPrice(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: Math.abs(val) >= 1 ? 2 : 6 })
}

function formatPct(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}%`
}

function numTone(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return ''
  return val > 0 ? 'positive' : val < 0 ? 'negative' : ''
}

function marketBadge(row: EnrichedFavoriteItem) {
  if (row.assetClass === 'us_stock') return '美股永续'
  return row.instType === 'SWAP' ? '加密永续' : '加密现货'
}

function badgeClass(row: EnrichedFavoriteItem) {
  if (row.assetClass === 'us_stock') return 'stock'
  return row.instType === 'SWAP' ? 'swap' : 'spot'
}

function biasLabel(bias?: string) {
  if (bias === 'long') return '偏多'
  if (bias === 'short') return '偏空'
  return '观望'
}

function researchBiasText(bias?: string) {
  if (!bias) return '中性'
  if (bias.includes('bullish')) return '偏多'
  if (bias.includes('bearish')) return '偏空'
  return '中性'
}

function rowClassName({ row }: { row: EnrichedFavoriteItem }) {
  const cur = props.activeSymbol.replace(/[-/]/g, '').toUpperCase()
  const rowSym = row.symbol.replace(/[-/]/g, '').toUpperCase()
  return cur && (cur === rowSym || props.activeSymbol.toUpperCase() === row.symbol.toUpperCase())
    ? 'is-current-row'
    : ''
}

async function load(forceRefresh = false) {
  loading.value = true
  error.value = ''
  try {
    const res = await marketApi.getEnrichedFavorites({ forceRefresh })
    items.value = res.list ?? []
    groups.value = res.groups ?? []
    summary.value = res.summary ?? { total: items.value.length, filtered: items.value.length, inZoneCount: 0, updatedAt: '' }
    emit('changed', items.value)
  } catch {
    error.value = '自选行情加载失败'
  } finally {
    loading.value = false
  }
}

function onSelectionChange(rows: EnrichedFavoriteItem[]) {
  selectedIds.value = rows.map((r) => r.id)
}

function handleSelectSymbol(row: EnrichedFavoriteItem) {
  emit('select', row.symbol)
}

function openEdit(row: EnrichedFavoriteItem) {
  editDraft.value = {
    id: row.id,
    symbol: row.symbol,
    name: row.name,
    instType: row.instType,
    groupName: row.groupName,
    pinned: row.pinned,
    source: row.source,
    bias: row.bias,
    addedPrice: row.addedPrice,
    targetEntryLow: row.targetEntryLow,
    targetEntryHigh: row.targetEntryHigh,
    invalidationPrice: row.invalidationPrice,
    targetPrice: row.targetPrice,
    opportunityScore: row.opportunityScore,
    thesis: row.thesis,
    tags: row.tags,
  }
  editOpen.value = true
}

function handleEdited() {
  void load(false)
}

async function togglePin(row: EnrichedFavoriteItem) {
  try {
    await marketApi.updateFavorite(row.id, { pinned: !row.pinned })
    await load(false)
  } catch {
    ElMessage.error('更新置顶状态失败')
  }
}

async function removeItem(row: EnrichedFavoriteItem) {
  try {
    await marketApi.removeFavoriteById(row.id)
    ElMessage.success(`已移除 ${row.symbol}`)
    await load(false)
  } catch {
    ElMessage.error('移除自选失败')
  }
}

async function handleBatchMoveGroup(targetGroup: string) {
  if (!selectedIds.value.length) return
  try {
    await marketApi.batchUpdateFavorites({
      ids: selectedIds.value,
      action: 'move_group',
      groupName: targetGroup,
    })
    ElMessage.success(`已移动至「${targetGroup}」`)
    selectedIds.value = []
    await load(false)
  } catch {
    ElMessage.error('批量移动失败')
  }
}

async function handleBatchAction(action: 'pin' | 'delete') {
  if (!selectedIds.value.length) return
  if (action === 'delete') {
    try {
      await ElMessageBox.confirm(`确认移除选中的 ${selectedIds.value.length} 个自选标的？`, '批量移除', {
        type: 'warning',
      })
    } catch {
      return
    }
  }
  try {
    await marketApi.batchUpdateFavorites({ ids: selectedIds.value, action })
    ElMessage.success(action === 'delete' ? '已批量移除' : '已批量置顶')
    selectedIds.value = []
    await load(false)
  } catch {
    ElMessage.error('批量操作失败')
  }
}

function goDeepResearch(symbol: string) {
  void router.push({ path: '/deep-research', query: { symbol } })
}

function goOpportunity() {
  void router.push({ path: '/opportunity-analysis' })
}

defineExpose({ reload: load, items })

onMounted(() => {
  void load(false)
})
</script>

<style scoped>
.watchlist-panel {
  background: #ffffff;
  border: 1px solid #e4eaf2;
  border-radius: 12px;
  padding: 18px 20px;
  font-variant-numeric: tabular-nums;
}
.wl-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.wl-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.wl-title-row h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
  color: #152036;
}
.wl-count {
  font-size: 12px;
  color: #64748b;
  background: #f1f5f9;
  padding: 2px 8px;
  border-radius: 999px;
}
.wl-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.wl-search {
  width: 170px;
}
.wl-filter-select {
  width: 112px;
}
.wl-groups {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.group-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 11px;
  border: 1px solid #e4eaf2;
  border-radius: 999px;
  background: #f8fafd;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.group-pill:hover {
  border-color: #93c5fd;
  color: #2563eb;
}
.group-pill.active {
  background: #eff5ff;
  border-color: #2563eb;
  color: #2563eb;
  font-weight: 600;
}
.group-pill small {
  font-size: 11px;
  opacity: 0.78;
}
.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: #eff5ff;
  font-size: 12px;
  color: #1e3a8a;
}
.wl-empty {
  padding: 28px 0;
  text-align: center;
  color: #8591a5;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
}
.sym-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.sym-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.sym-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  border: 0;
  padding: 0;
  background: none;
  font: inherit;
  font-weight: 650;
  color: #152036;
  cursor: pointer;
}
.sym-btn:hover {
  color: #2563eb;
}
.pin-icon {
  color: #2563eb;
  font-size: 12px;
}
.badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 500;
}
.badge.swap {
  background: #eff5ff;
  color: #2563eb;
}
.badge.spot {
  background: #f1f5f9;
  color: #475569;
}
.badge.stock {
  background: #f5f3ff;
  color: #6d28d9;
}
.bias-dot {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
}
.bias-dot.long {
  background: #ecfdf5;
  color: #059669;
}
.bias-dot.short {
  background: #fef2f2;
  color: #dc2626;
}
.bias-dot.neutral {
  background: #f8fafc;
  color: #64748b;
}
.sym-sub {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: #94a3b8;
  flex-wrap: wrap;
}
.score-chip {
  color: #2563eb;
  font-weight: 500;
}
.status-chip {
  padding: 0 5px;
  border-radius: 4px;
  font-size: 10px;
}
.status-chip.monitor {
  background: #fffbeb;
  color: #b45309;
}
.status-chip.research {
  background: #eef2ff;
  color: #4338ca;
}
.num-col {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}
.num-col strong {
  font-size: 13px;
  color: #152036;
}
.sub-num {
  font-size: 11px;
  color: #94a3b8;
}
.positive {
  color: #0d9b65;
  font-weight: 600;
}
.negative {
  color: #df4651;
  font-weight: 600;
}
.plan-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
}
.zone-pill {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 999px;
  font-weight: 600;
  font-size: 11px;
}
.zone-pill.in-zone {
  background: #dcfce7;
  color: #15803d;
}
.zone-pill.hit-target {
  background: #dbeafe;
  color: #1d4ed8;
}
.zone-pill.invalidated {
  background: #fee2e2;
  color: #b91c1c;
}
.zone-pill.waiting {
  background: #f1f5f9;
  color: #475569;
}
.zone-none {
  color: #94a3b8;
}
.plan-levels {
  color: #334155;
  display: flex;
  gap: 8px;
}
.plan-levels.muted {
  color: #94a3b8;
}
.thesis-text {
  font-size: 12px;
  color: #475569;
}
.op-btns {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
}
:deep(.is-current-row td) {
  background: #f5f9ff !important;
}
</style>
