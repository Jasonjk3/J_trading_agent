<template>
  <div class="opportunity-page">
    <!-- 顶部标题与操作 -->
    <header class="page-head">
      <div>
        <h1>机会分析</h1>
        <p>全市场多维扫描（加密永续 · 加密现货 · 美股永续）· 一键沉淀至全局自选并联动深度研判</p>
      </div>
      <div class="head-ops">
        <el-button :icon="Star" @click="watchlistDrawerOpen = true">
          全局自选 ({{ favoriteCount }})
        </el-button>
        <el-button :icon="Clock" @click="historyDrawerOpen = true">
          历史扫描 ({{ historyList.length }})
        </el-button>
        <el-button
          type="primary"
          :icon="Search"
          :loading="scanning"
          @click="handleRunScan"
        >
          {{ scanning ? '全市场扫描中...' : '开始手动扫描' }}
        </el-button>
      </div>
    </header>

    <!-- 扫描控制台 -->
    <section class="surface control-card">
      <div class="control-row">
        <span class="row-label">标的池</span>
        <div class="pill-group">
          <button
            v-for="opt in marketScopeOptions"
            :key="opt.value"
            type="button"
            class="pill-btn"
            :class="{ active: form.marketScope === opt.value }"
            @click="form.marketScope = opt.value"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="control-row">
        <span class="row-label">机会场景</span>
        <div class="pill-group">
          <button
            v-for="opt in scenarioOptions"
            :key="opt.value"
            type="button"
            class="pill-btn"
            :class="{ active: form.scenario === opt.value }"
            @click="form.scenario = opt.value"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="control-filters">
        <div class="filter-item">
          <label>主周期</label>
          <el-radio-group v-model="form.timeframe" size="small">
            <el-radio-button value="15m">15m</el-radio-button>
            <el-radio-button value="1h">1h</el-radio-button>
            <el-radio-button value="4h">4h</el-radio-button>
            <el-radio-button value="1d">1d</el-radio-button>
          </el-radio-group>
        </div>

        <div class="filter-item">
          <label>方向倾向</label>
          <el-select v-model="form.direction" size="small" style="width: 112px">
            <el-option label="全部方向" value="all" />
            <el-option label="偏多机会" value="long" />
            <el-option label="偏空机会" value="short" />
            <el-option label="变盘观察" value="neutral" />
          </el-select>
        </div>

        <div class="filter-item">
          <label>24H 最小成交额</label>
          <el-select v-model="form.minVolumeUsdt" size="small" style="width: 132px">
            <el-option label="不限" :value="0" />
            <el-option label="≥ $1M" :value="1_000_000" />
            <el-option label="≥ $5M (默认)" :value="5_000_000" />
            <el-option label="≥ $20M" :value="20_000_000" />
            <el-option label="≥ $50M" :value="50_000_000" />
          </el-select>
        </div>

        <div class="filter-item">
          <label>关键词</label>
          <el-input
            v-model="form.keyword"
            size="small"
            clearable
            placeholder="如 SOL / NVDA"
            style="width: 140px"
            @keyup.enter="handleRunScan"
          />
        </div>

        <div class="filter-actions">
          <el-button
            v-if="currentScan && currentScan.signals.length > 0"
            size="small"
            type="primary"
            plain
            :icon="MagicStick"
            :loading="aiBriefLoading"
            @click="handleGenerateAiBrief"
          >
            {{ currentScan.aiBrief ? '重新生成 AI 快评' : 'AI 机会快评' }}
          </el-button>
        </div>
      </div>
    </section>

    <!-- 市场体制温度计 -->
    <section v-if="currentScan?.marketRegime?.regimeLabel" class="surface regime-strip">
      <div class="regime-main">
        <div class="regime-badge-wrap">
          <span class="regime-tag" :class="currentScan.marketRegime.regimeCode">
            {{ currentScan.marketRegime.regimeLabel }}
          </span>
          <span class="regime-meta">
            扫描于 {{ formatTime(currentScan.createdAt) }} · 初筛 {{ currentScan.scannedUniverseCount }} 标的 · 精算 {{ currentScan.analyzedCandidateCount }} 个 · 耗时 {{ (currentScan.durationMs / 1000).toFixed(1) }}s
          </span>
        </div>
        <p class="regime-advice">{{ currentScan.marketRegime.suggestedFocus }}</p>
      </div>

      <div class="regime-metrics">
        <div class="rm-item">
          <span>上涨广度</span>
          <strong>{{ currentScan.marketRegime.breadthPct ?? '—' }}%</strong>
          <small>{{ currentScan.marketRegime.advancers }} 涨 / {{ currentScan.marketRegime.decliners }} 跌</small>
        </div>
        <div class="rm-item">
          <span>BTC 24H</span>
          <strong :class="numTone(currentScan.marketRegime.btcChange24h)">
            {{ formatPct(currentScan.marketRegime.btcChange24h) }}
          </strong>
          <small>{{ formatPrice(currentScan.marketRegime.btcPrice) }}</small>
        </div>
        <div class="rm-item">
          <span>ETH 24H</span>
          <strong :class="numTone(currentScan.marketRegime.ethChange24h)">
            {{ formatPct(currentScan.marketRegime.ethChange24h) }}
          </strong>
          <small>{{ formatPrice(currentScan.marketRegime.ethPrice) }}</small>
        </div>
        <div class="rm-item">
          <span>美股 US100</span>
          <strong :class="numTone(currentScan.marketRegime.us100Change24h)">
            {{ formatPct(currentScan.marketRegime.us100Change24h) }}
          </strong>
          <small>覆盖 {{ currentScan.marketRegime.stockCount ?? 0 }} 美股永续</small>
        </div>
      </div>
    </section>

    <!-- 可选 AI 机会快评卡片 -->
    <section v-if="currentScan?.aiBrief" class="surface ai-brief-card">
      <div class="ai-head">
        <div class="ai-title">
          <el-icon><MagicStick /></el-icon>
          <strong>AI 机会快评</strong>
          <span v-if="currentScan.aiBrief.modelName" class="ai-model">{{ currentScan.aiBrief.modelName }}</span>
        </div>
        <span class="ai-time">{{ formatTime(currentScan.aiBrief.generatedAt) }}</span>
      </div>
      <p class="ai-theme">{{ currentScan.aiBrief.marketTheme }}</p>
      <div v-if="currentScan.aiBrief.topPicks?.length" class="picks-grid">
        <div
          v-for="(pick, idx) in currentScan.aiBrief.topPicks"
          :key="idx"
          class="pick-card"
          @click="openSignalBySymbol(pick.symbol)"
        >
          <div class="pick-top">
            <strong>{{ pick.symbol }}</strong>
            <el-tag size="small" effect="light">{{ pick.action }}</el-tag>
            <el-tag size="small" :type="pick.conviction === '高' ? 'success' : 'info'" effect="plain">
              确信度 {{ pick.conviction }}
            </el-tag>
          </div>
          <p class="pick-reason">{{ pick.reason }}</p>
          <small class="pick-risk">风控：{{ pick.riskNote }}</small>
        </div>
      </div>
      <div v-if="currentScan.aiBrief.riskWarnings?.length" class="ai-warnings">
        <span v-for="(w, idx) in currentScan.aiBrief.riskWarnings" :key="idx">⚠ {{ w }}</span>
      </div>
    </section>

    <!-- 机会雷达主列表 -->
    <section class="surface results-card" v-loading="scanning || initialLoading">
      <div class="results-head">
        <div class="results-title">
          <h2>机会雷达结果 <small v-if="currentScan">{{ filteredSignals.length }} / {{ currentScan.signals.length }}</small></h2>
          <el-input
            v-model="localSearch"
            size="small"
            clearable
            placeholder="结果内筛选标的或标签"
            style="width: 190px"
          />
        </div>
        <div class="sort-controls">
          <span>排序：</span>
          <el-radio-group v-model="sortBy" size="small">
            <el-radio-button value="score">综合分</el-radio-button>
            <el-radio-button value="rr">盈亏比</el-radio-button>
            <el-radio-button value="volRatio">量比</el-radio-button>
            <el-radio-button value="change24h">24H涨跌</el-radio-button>
            <el-radio-button value="volume">成交额</el-radio-button>
          </el-radio-group>
        </div>
      </div>

      <div v-if="!currentScan && !initialLoading" class="empty-stage">
        <el-empty description="尚未执行机会扫描。选择标的池与机会场景，点击右上角「开始手动扫描」即可挖掘当前交易机会。">
          <el-button type="primary" :loading="scanning" @click="handleRunScan">立即扫描全市场机会</el-button>
        </el-empty>
      </div>

      <div v-else-if="currentScan && filteredSignals.length === 0" class="empty-stage">
        <el-empty description="当前筛选条件下未命中高匹配机会，建议切换为「综合推荐」或适当降低成交额门槛重新扫描。" />
      </div>

      <el-table
        v-else
        :data="filteredSignals"
        size="small"
        row-key="symbol"
        class="opportunity-table"
        @row-click="openDetail"
      >
        <el-table-column label="标的 / 场景标签" min-width="235">
          <template #default="{ row }">
            <div class="sig-sym">
              <div class="sig-sym-top">
                <strong>{{ row.symbol }}</strong>
                <span class="mkt-badge" :class="row.marketBucket">{{ bucketShortLabel(row.marketBucket) }}</span>
                <span v-if="row.isFavorite" class="fav-badge">已自选</span>
              </div>
              <div class="sig-tags">
                <span v-for="t in row.tags.slice(0, 3)" :key="t" class="tag-chip">{{ t }}</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="方向 & 评分" width="132" align="center">
          <template #default="{ row }">
            <el-tooltip placement="top">
              <template #content>
                <div>共振 {{ row.scoreBreakdown.resonance }}/30 · 动量 {{ row.scoreBreakdown.momentum }}/30</div>
                <div>衍生/流动性 {{ row.scoreBreakdown.derivatives }}/20 · 催化 {{ row.scoreBreakdown.catalyst }}/20</div>
              </template>
              <div class="score-cell">
                <el-tag size="small" :type="directionTagType(row.direction)" effect="light">
                  {{ directionLabel(row.direction) }}
                </el-tag>
                <strong class="score-num" :class="scoreTone(row.totalScore)">{{ row.totalScore }}</strong>
              </div>
            </el-tooltip>
          </template>
        </el-table-column>

        <el-table-column label="最新价 / 24H" width="130" align="right">
          <template #default="{ row }">
            <div class="num-stack">
              <strong>{{ formatPrice(row.latestPrice) }}</strong>
              <span :class="numTone(row.change24h)">{{ formatPct(row.change24h) }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="量能 / 成交额" width="124" align="right">
          <template #default="{ row }">
            <div class="num-stack">
              <strong :class="row.volRatio >= 1.5 ? 'blue' : ''">{{ row.volRatio }}x 量比</strong>
              <small>{{ formatCompactUsd(row.volume24hUsdt) }}</small>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="指标 / 费率" width="142" align="right">
          <template #default="{ row }">
            <div class="num-stack">
              <span>RSI {{ row.rsi14 }} · α {{ formatPct(row.relativeAlpha) }}</span>
              <small v-if="row.fundingRatePct != null">
                费率 {{ row.fundingRatePct > 0 ? '+' : '' }}{{ row.fundingRatePct.toFixed(3) }}%
              </small>
              <small v-else>BBW {{ row.bbwPercentile }}% 分位</small>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="参考关注区 / 盈亏比" min-width="178">
          <template #default="{ row }">
            <div class="plan-stack">
              <div v-if="row.entryZone">
                区 {{ formatPrice(row.entryZone[0]) }} ~ {{ formatPrice(row.entryZone[1]) }}
              </div>
              <div class="plan-sub">
                <span>止 {{ formatPrice(row.invalidationPrice) }}</span>
                <strong v-if="row.rrRatio" class="blue">{{ row.rrRatio.toFixed(2) }}R</strong>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="机会逻辑" min-width="210" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="thesis-cell">{{ row.thesis }}</span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="210" fixed="right" align="right">
          <template #default="{ row }">
            <div class="row-ops" @click.stop>
              <el-button
                size="small"
                :type="row.isFavorite ? 'success' : 'primary'"
                :plain="!row.isFavorite"
                :disabled="row.isFavorite"
                @click="openAddWatchlist(row)"
              >
                {{ row.isFavorite ? '已自选' : '+ 自选' }}
              </el-button>
              <el-button link type="primary" size="small" @click="openDetail(row)">详情</el-button>
              <el-button link type="primary" size="small" @click="goDeepResearch(row.symbol)">研判</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- 详情抽屉 -->
    <OpportunityDetailDrawer
      v-model="detailOpen"
      :signal="activeSignal"
      @add-favorite="openAddWatchlist"
      @go-research="goDeepResearch"
      @go-market="goMarket"
    />

    <!-- 加入自选弹窗（自动带入机会计划上下文） -->
    <WatchlistAddDialog
      v-model="addDialogOpen"
      :draft="watchlistDraft"
      @saved="handleWatchlistSaved"
    />

    <!-- 全局自选侧边抽屉 -->
    <el-drawer v-model="watchlistDrawerOpen" title="我的全局自选" size="min(980px, 96vw)" destroy-on-close>
      <WatchlistPanel
        :show-opportunity-link="false"
        @select="goMarket"
        @changed="handleWatchlistPanelChanged"
      />
    </el-drawer>

    <!-- 历史扫描记录抽屉 -->
    <el-drawer v-model="historyDrawerOpen" title="历史机会扫描记录" size="440px">
      <div v-if="!historyList.length" class="empty-history">暂无历史扫描记录</div>
      <div v-else class="history-list">
        <div
          v-for="item in historyList"
          :key="item.id"
          class="history-item"
          :class="{ active: currentScan?.id === item.id }"
          @click="loadScanById(item.id)"
        >
          <div class="hi-top">
            <strong>{{ scopeLabel(item.marketScope) }} · {{ scenarioLabel(item.scenario) }}</strong>
            <el-tag size="small" effect="plain">{{ item.timeframe }}</el-tag>
          </div>
          <div class="hi-mid">
            <span>命中 {{ item.opportunityCount }} 个机会</span>
            <span v-if="item.regimeLabel">· {{ item.regimeLabel }}</span>
            <el-tag v-if="item.hasAiBrief" size="small" type="success" effect="light">含AI快评</el-tag>
          </div>
          <div class="hi-bottom">
            <small>{{ formatTime(item.createdAt) }}</small>
            <el-button link type="danger" size="small" @click.stop="handleDeleteHistory(item.id)">删除</el-button>
          </div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Clock, MagicStick, Search, Star } from '@element-plus/icons-vue'
import {
  opportunityAnalysisApi,
  type OpportunityDirection,
  type OpportunityMarketScope,
  type OpportunityScanDetail,
  type OpportunityScanSummary,
  type OpportunityScenario,
  type OpportunitySignal,
  type OpportunityTimeframe,
} from '@/api/opportunityAnalysis'
import { marketApi, type EnrichedFavoriteItem, type FavoriteSymbolItem } from '@/api/market'
import WatchlistAddDialog, { type WatchlistDraft } from '@/components/WatchlistAddDialog.vue'
import WatchlistPanel from '@/components/WatchlistPanel.vue'
import OpportunityDetailDrawer from './components/OpportunityDetailDrawer.vue'

const router = useRouter()

const marketScopeOptions: Array<{ value: OpportunityMarketScope; label: string }> = [
  { value: 'all', label: '全市场（永续+现货+美股）' },
  { value: 'crypto_swap', label: '加密永续' },
  { value: 'crypto_spot', label: '加密现货' },
  { value: 'us_stock_swap', label: '美股永续' },
]

const scenarioOptions: Array<{ value: OpportunityScenario; label: string }> = [
  { value: 'all', label: '综合推荐' },
  { value: 'breakout', label: '放量突破' },
  { value: 'reversion', label: '超跌回归' },
  { value: 'squeeze', label: '波动率挤压' },
  { value: 'derivatives', label: '衍生品异动' },
  { value: 'relative_strength', label: '相对强弱' },
  { value: 'news_catalyst', label: '消息面催化' },
]

const form = reactive<{
  marketScope: OpportunityMarketScope
  scenario: OpportunityScenario
  timeframe: OpportunityTimeframe
  direction: OpportunityDirection
  minVolumeUsdt: number
  keyword: string
}>({
  marketScope: 'all',
  scenario: 'all',
  timeframe: '4h',
  direction: 'all',
  minVolumeUsdt: 5_000_000,
  keyword: '',
})

const initialLoading = ref(false)
const scanning = ref(false)
const aiBriefLoading = ref(false)
const currentScan = ref<OpportunityScanDetail | null>(null)
const historyList = ref<OpportunityScanSummary[]>([])
const favoriteCount = ref(0)

const localSearch = ref('')
const sortBy = ref<'score' | 'rr' | 'volRatio' | 'change24h' | 'volume'>('score')

const detailOpen = ref(false)
const activeSignal = ref<OpportunitySignal | null>(null)
const addDialogOpen = ref(false)
const watchlistDraft = ref<WatchlistDraft | null>(null)
const watchlistDrawerOpen = ref(false)
const historyDrawerOpen = ref(false)

const filteredSignals = computed(() => {
  const list = [...(currentScan.value?.signals || [])]
  const kw = localSearch.value.trim().toLowerCase()
  const filtered = kw
    ? list.filter((s) => `${s.symbol} ${s.name} ${s.thesis} ${(s.tags || []).join(' ')}`.toLowerCase().includes(kw))
    : list

  filtered.sort((a, b) => {
    if (sortBy.value === 'rr') return (b.rrRatio || 0) - (a.rrRatio || 0)
    if (sortBy.value === 'volRatio') return b.volRatio - a.volRatio
    if (sortBy.value === 'change24h') return b.change24h - a.change24h
    if (sortBy.value === 'volume') return b.volume24hUsdt - a.volume24hUsdt
    return b.totalScore - a.totalScore
  })
  return filtered
})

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

function formatTime(iso?: string | null) {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

function numTone(val?: number | null) {
  if (val == null) return ''
  return val > 0 ? 'positive' : val < 0 ? 'negative' : ''
}

function scoreTone(score: number) {
  if (score >= 78) return 'high'
  if (score >= 62) return 'mid'
  return 'low'
}

function directionLabel(dir: string) {
  return dir === 'long' ? '偏多' : dir === 'short' ? '偏空' : '变盘'
}

function directionTagType(dir: string) {
  return dir === 'long' ? 'success' : dir === 'short' ? 'danger' : 'warning'
}

function bucketShortLabel(bucket: string) {
  if (bucket === 'us_stock_swap') return '美股永续'
  if (bucket === 'crypto_swap') return '加密永续'
  return '加密现货'
}

function scopeLabel(scope: string) {
  return marketScopeOptions.find((o) => o.value === scope)?.label || scope
}

function scenarioLabel(s: string) {
  return scenarioOptions.find((o) => o.value === s)?.label || s
}

async function loadInitial() {
  initialLoading.value = true
  try {
    const [latest, history, favs] = await Promise.allSettled([
      opportunityAnalysisApi.getLatestScan(),
      opportunityAnalysisApi.listScans({ page: 1, pageSize: 20 }),
      marketApi.getFavorites(),
    ])
    if (latest.status === 'fulfilled' && latest.value) {
      currentScan.value = latest.value
    }
    if (history.status === 'fulfilled' && history.value) {
      historyList.value = history.value.list || []
    }
    if (favs.status === 'fulfilled' && favs.value) {
      favoriteCount.value = favs.value.list?.length || 0
    }
  } finally {
    initialLoading.value = false
  }
}

async function handleRunScan() {
  if (scanning.value) return
  scanning.value = true
  try {
    const res = await opportunityAnalysisApi.scan({
      marketScope: form.marketScope,
      scenario: form.scenario,
      timeframe: form.timeframe,
      direction: form.direction,
      minVolumeUsdt: form.minVolumeUsdt,
      keyword: form.keyword.trim() || undefined,
    })
    currentScan.value = res
    ElMessage.success(`扫描完成，命中 ${res.opportunityCount} 个候选机会`)
    const history = await opportunityAnalysisApi.listScans({ page: 1, pageSize: 20 })
    historyList.value = history.list || []
  } catch (err: any) {
    ElMessage.error(err?.message || '机会扫描失败，请稍后重试')
  } finally {
    scanning.value = false
  }
}

async function handleGenerateAiBrief() {
  if (!currentScan.value || aiBriefLoading.value) return
  aiBriefLoading.value = true
  try {
    const updated = await opportunityAnalysisApi.generateAiBrief(currentScan.value.id, { topN: 8 })
    currentScan.value = updated
    ElMessage.success('AI 机会快评已生成')
  } catch (err: any) {
    ElMessage.error(err?.message || '生成 AI 机会快评失败')
  } finally {
    aiBriefLoading.value = false
  }
}

function openDetail(row: OpportunitySignal) {
  activeSignal.value = row
  detailOpen.value = true
}

function openSignalBySymbol(symbol: string) {
  const found = currentScan.value?.signals.find((s) => s.symbol.toUpperCase() === symbol.toUpperCase())
  if (found) openDetail(found)
}

function openAddWatchlist(sig: OpportunitySignal) {
  watchlistDraft.value = {
    symbol: sig.symbol,
    name: sig.name,
    instType: sig.instType,
    groupName: sig.assetClass === 'us_stock' ? '美股永续' : '重点观察',
    pinned: sig.totalScore >= 80,
    source: 'opportunity',
    bias: sig.direction,
    addedPrice: sig.latestPrice,
    targetEntryLow: sig.entryZone?.[0] ?? null,
    targetEntryHigh: sig.entryZone?.[1] ?? null,
    invalidationPrice: sig.invalidationPrice ?? null,
    targetPrice: sig.targetPrice ?? null,
    opportunityScore: sig.totalScore,
    thesis: sig.thesis,
    tags: sig.tags,
  }
  addDialogOpen.value = true
}

function handleWatchlistSaved(saved: FavoriteSymbolItem) {
  favoriteCount.value += 1
  const targetSym = saved.symbol.toUpperCase()
  if (currentScan.value?.signals) {
    for (const s of currentScan.value.signals) {
      if (s.symbol.toUpperCase() === targetSym) {
        s.isFavorite = true
      }
    }
  }
  if (activeSignal.value && activeSignal.value.symbol.toUpperCase() === targetSym) {
    activeSignal.value.isFavorite = true
  }
}

function handleWatchlistPanelChanged(items: EnrichedFavoriteItem[]) {
  favoriteCount.value = items.length
  const set = new Set(items.map((i) => i.symbol.toUpperCase()))
  if (currentScan.value?.signals) {
    for (const s of currentScan.value.signals) {
      s.isFavorite = set.has(s.symbol.toUpperCase())
    }
  }
}

async function loadScanById(id: string) {
  try {
    currentScan.value = await opportunityAnalysisApi.getScanDetail(id)
    historyDrawerOpen.value = false
  } catch {
    ElMessage.error('加载历史扫描失败')
  }
}

async function handleDeleteHistory(id: string) {
  try {
    await opportunityAnalysisApi.deleteScan(id)
    historyList.value = historyList.value.filter((i) => i.id !== id)
    if (currentScan.value?.id === id) {
      currentScan.value = null
    }
    ElMessage.success('已删除历史记录')
  } catch {
    ElMessage.error('删除失败')
  }
}

function goDeepResearch(symbol: string) {
  void router.push({ path: '/deep-research', query: { symbol } })
}

function goMarket(symbol: string) {
  watchlistDrawerOpen.value = false
  void router.push({ path: '/market', query: { symbol } })
}

onMounted(() => {
  void loadInitial()
})
</script>

<style scoped>
.opportunity-page {
  padding: 24px;
  max-width: 1920px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
  color: #152036;
  font-variant-numeric: tabular-nums;
}
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.page-head h1 {
  margin: 0 0 6px;
  font-size: 26px;
  letter-spacing: -0.5px;
}
.page-head p {
  margin: 0;
  font-size: 13px;
  color: #64748b;
}
.head-ops {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.surface {
  background: #ffffff;
  border: 1px solid #e4eaf2;
  border-radius: 12px;
}
.control-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.control-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.row-label {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  width: 58px;
  flex-shrink: 0;
}
.pill-group {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.pill-btn {
  padding: 6px 13px;
  border: 1px solid #e4eaf2;
  border-radius: 999px;
  background: #f8fafd;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.pill-btn:hover {
  border-color: #93c5fd;
  color: #2563eb;
}
.pill-btn.active {
  background: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
  font-weight: 600;
}
.control-filters {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  padding-top: 10px;
  border-top: 1px solid #f0f3f8;
}
.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
}
.filter-item label {
  font-size: 12px;
  color: #64748b;
}
.filter-actions {
  margin-left: auto;
}
.regime-strip {
  padding: 16px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.regime-main {
  flex: 1;
  min-width: 280px;
}
.regime-badge-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.regime-tag {
  padding: 3px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 700;
  background: #eff5ff;
  color: #2563eb;
}
.regime-tag.bull_trend {
  background: #dcfce7;
  color: #15803d;
}
.regime-tag.bear_trend {
  background: #fee2e2;
  color: #b91c1c;
}
.regime-tag.range_chop {
  background: #fef3c7;
  color: #b45309;
}
.regime-meta {
  font-size: 12px;
  color: #94a3b8;
}
.regime-advice {
  margin: 0;
  font-size: 13px;
  color: #334155;
  line-height: 1.5;
}
.regime-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(110px, 1fr));
  gap: 12px;
}
.rm-item {
  padding: 8px 12px;
  border-radius: 8px;
  background: #f8fafd;
  border: 1px solid #edf1f7;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.rm-item span {
  font-size: 11px;
  color: #64748b;
}
.rm-item strong {
  font-size: 16px;
  color: #152036;
}
.rm-item small {
  font-size: 11px;
  color: #94a3b8;
}
.ai-brief-card {
  padding: 16px 20px;
  background: linear-gradient(135deg, #f8fbff 0%, #ffffff 100%);
  border-color: #c7dcff;
}
.ai-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
.ai-title {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #2563eb;
  font-size: 14px;
}
.ai-model,
.ai-time {
  font-size: 12px;
  color: #64748b;
}
.ai-theme {
  margin: 0 0 12px;
  font-size: 13px;
  color: #1e293b;
  line-height: 1.6;
}
.picks-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
  margin-bottom: 10px;
}
.pick-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e2ecff;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.pick-card:hover {
  border-color: #2563eb;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.08);
}
.pick-top {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.pick-reason {
  margin: 0 0 6px;
  font-size: 12px;
  color: #334155;
  line-height: 1.5;
}
.pick-risk {
  font-size: 11px;
  color: #b45309;
}
.ai-warnings {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #b45309;
}
.results-card {
  padding: 18px 20px;
}
.results-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.results-title {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.results-title h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}
.results-title small {
  font-weight: 400;
  font-size: 12px;
  color: #94a3b8;
  margin-left: 6px;
}
.sort-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #64748b;
}
.empty-stage {
  padding: 24px 0;
}
.opportunity-table :deep(.el-table__row) {
  cursor: pointer;
}
.sig-sym {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.sig-sym-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.sig-sym-top strong {
  font-size: 13px;
  color: #152036;
}
.mkt-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
}
.mkt-badge.crypto_swap {
  background: #eff5ff;
  color: #2563eb;
}
.mkt-badge.crypto_spot {
  background: #f1f5f9;
  color: #475569;
}
.mkt-badge.us_stock_swap {
  background: #f5f3ff;
  color: #6d28d9;
}
.fav-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #dcfce7;
  color: #15803d;
  font-weight: 600;
}
.sig-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}
.tag-chip {
  font-size: 10px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  padding: 0 5px;
  border-radius: 4px;
}
.score-cell {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
}
.score-num {
  font-size: 15px;
}
.score-num.high {
  color: #0d9b65;
}
.score-num.mid {
  color: #2563eb;
}
.score-num.low {
  color: #64748b;
}
.num-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  font-size: 12px;
}
.num-stack small {
  font-size: 11px;
  color: #94a3b8;
}
.plan-stack {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  color: #334155;
}
.plan-sub {
  display: flex;
  gap: 8px;
  color: #94a3b8;
}
.thesis-cell {
  font-size: 12px;
  color: #475569;
}
.row-ops {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 4px;
}
.empty-history {
  text-align: center;
  padding: 36px 0;
  color: #94a3b8;
}
.history-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.history-item {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #e4eaf2;
  cursor: pointer;
  transition: all 0.15s;
}
.history-item:hover,
.history-item.active {
  border-color: #2563eb;
  background: #f5f9ff;
}
.hi-top,
.hi-bottom {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.hi-top strong {
  font-size: 13px;
}
.hi-mid {
  margin: 6px 0;
  font-size: 12px;
  color: #64748b;
  display: flex;
  align-items: center;
  gap: 6px;
}
.hi-bottom small {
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
.blue {
  color: #2563eb;
}
@media (max-width: 900px) {
  .regime-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
  }
}
</style>
