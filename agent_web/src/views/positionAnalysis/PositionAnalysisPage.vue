<template>
  <div class="position-analysis-page">
    <!-- 顶栏：页面标题 + 实盘账号切换 + 一级视图切换 + 持仓管理联动 -->
    <header class="page-head">
      <div class="head-left">
        <div class="title-wrap">
          <h1>持仓分析</h1>
          <span v-if="isMock" class="mock-badge">Mock 演示数据</span>
        </div>

        <el-select
          v-if="portfolio?.accounts.length"
          :model-value="selectedAccountId ?? ALL_ACCOUNTS"
          size="small"
          style="width: 240px"
          @change="handleAccountChange"
        >
          <el-option :value="ALL_ACCOUNTS" :label="`全部实盘账号 (${portfolio.accounts.length})`" />
          <el-option
            v-for="acc in portfolio.accounts"
            :key="acc.accountId"
            :value="acc.accountId"
            :label="`${acc.exchange.toUpperCase()} · ${acc.remark}`"
          >
            <div class="acc-opt">
              <span>{{ acc.remark }}</span>
              <span class="acc-meta">${{ fmtMoney(acc.totalEqUsd) }} · {{ acc.positionCount }}仓</span>
            </div>
          </el-option>
        </el-select>

        <el-radio-group v-model="primaryTab" size="small">
          <el-radio-button value="live">当前持仓诊断</el-radio-button>
          <el-radio-button value="history">历史行为归因</el-radio-button>
        </el-radio-group>
      </div>

      <div class="head-actions">
        <el-button size="small" :icon="Refresh" :loading="loadingPortfolio" @click="refreshAll">刷新</el-button>
        <el-button size="small" :icon="Clock" @click="historyDrawerOpen = true">
          历史 AI 诊断 ({{ aiReports.length }})
        </el-button>
        <el-button size="small" type="primary" plain :icon="Right" @click="goPositionManagement()">
          前往持仓管理
        </el-button>
      </div>
    </header>

    <!-- 一级 Tab 1：当前持仓诊断 -->
    <template v-if="primaryTab === 'live'">
      <div v-loading="loadingPortfolio" class="live-body">
        <PortfolioHealthHeader
          v-if="portfolio"
          :health="portfolio.health"
          :kpis="portfolio.kpis"
        />

        <div v-if="portfolio && portfolio.positions.length === 0" class="empty-positions-card">
          <el-empty
            :description="
              portfolio.accounts.length === 0
                ? '尚未绑定已启用且校验成功的实盘交易账号'
                : '当前实盘账号暂无在途持仓，可切换查看「历史行为归因」或前往持仓管理'
            "
          >
            <div class="empty-ops">
              <el-button v-if="portfolio.accounts.length === 0" type="primary" @click="router.push('/exchange-accounts')">
                前往交易所配置
              </el-button>
              <el-button type="primary" plain @click="primaryTab = 'history'">查看历史行为归因</el-button>
              <el-button @click="goPositionManagement()">前往持仓管理</el-button>
            </div>
          </el-empty>
        </div>

        <div v-else-if="portfolio" class="workspace-split">
          <!-- 左栏：组合/单仓导航列表 -->
          <aside class="sidebar-panel">
            <button
              type="button"
              class="portfolio-nav-btn"
              :class="{ 'is-active': activeView === 'portfolio' }"
              @click="selectPortfolioView"
            >
              <div class="pn-top">
                <strong>组合全局体检</strong>
                <span class="pn-count">{{ portfolio.positions.length }} 仓</span>
              </div>
              <div class="pn-sub">
                <span>健康度 {{ portfolio.health.total }} 分</span>
                <span :class="portfolio.kpis.unprotectedCount > 0 ? 'is-loss' : 'is-profit'">
                  {{ portfolio.kpis.unprotectedCount > 0 ? `${portfolio.kpis.unprotectedCount} 裸仓` : '全保护' }}
                </span>
              </div>
            </button>

            <div class="sidebar-filter">
              <el-radio-group v-model="riskFilter" size="small">
                <el-radio-button value="all">全部 ({{ portfolio.positions.length }})</el-radio-button>
                <el-radio-button value="risky">高危/裸仓 ({{ riskyCount }})</el-radio-button>
                <el-radio-button value="counter">逆势 ({{ counterCount }})</el-radio-button>
              </el-radio-group>
            </div>

            <div class="pos-card-list">
              <button
                v-for="pos in filteredPositions"
                :key="pos.id"
                type="button"
                class="pos-nav-card"
                :class="{
                  'is-active': activeView === 'single' && selectedPositionId === pos.id,
                  'is-critical': pos.riskLevel === 'critical',
                }"
                @click="selectSinglePosition(pos)"
              >
                <div class="pnc-top">
                  <div class="pnc-sym-wrap">
                    <strong class="pnc-sym">{{ pos.symbol }}</strong>
                    <span class="side-chip" :class="pos.side === 'long' ? 'is-long' : 'is-short'">
                      {{ pos.side === 'long' ? '多' : '空' }} {{ pos.lever }}x
                    </span>
                  </div>
                  <strong class="pnc-pnl" :class="pos.unrealizedPnl >= 0 ? 'is-profit' : 'is-loss'">
                    {{ pos.unrealizedPnl >= 0 ? '+' : '-' }}${{ fmtMoney(pos.unrealizedPnl) }}
                  </strong>
                </div>

                <div class="pnc-mid">
                  <span>市值 ${{ fmtCompact(pos.notional) }}</span>
                  <span>顺势 {{ pos.alignmentScore }}</span>
                  <span :class="(pos.liqBufferAtr ?? 9) < 2 ? 'is-loss' : ''">
                    缓冲 {{ pos.liqBufferAtr != null ? `${pos.liqBufferAtr.toFixed(1)}ATR` : '—' }}
                  </span>
                </div>

                <div class="pnc-tags">
                  <span v-if="!pos.hasStopLoss" class="mini-tag is-danger">⚠ 无止损</span>
                  <span v-else class="mini-tag is-good">已设止损</span>
                  <span v-if="pos.alignmentStatus === 'counter'" class="mini-tag is-danger">逆势</span>
                  <span v-else-if="pos.alignmentStatus === 'aligned'" class="mini-tag is-info">顺势</span>
                  <span class="mini-tag is-muted">{{ pos.mgnMode === 'cross' ? '全仓' : '逐仓' }}</span>
                </div>
              </button>

              <el-empty v-if="!filteredPositions.length" description="当前筛选下无持仓" :image-size="64" />
            </div>
          </aside>

          <!-- 右栏：组合画布 OR 单仓深度穿透画布 -->
          <main class="main-canvas">
            <template v-if="activeView === 'portfolio'">
              <PortfolioRiskDashboard
                :kpis="portfolio.kpis"
                :positions="portfolio.positions"
                :correlation="portfolio.correlation"
                @select-position="selectSinglePosition"
                @open-tpsl="openTpSlDialog"
              />
              <StressTestSimulator
                :account-id="selectedAccountId"
                :refresh-key="refreshCounter"
                @inspect-position="inspectPositionById"
              />
              <PositionAiDiagnosisPanel
                scope="portfolio"
                :account-id="selectedAccountId"
                :external-report="activeAiReport?.scope === 'portfolio' ? activeAiReport : null"
                @report-ready="handleAiReportReady"
              />
            </template>

            <template v-else>
              <div v-loading="loadingDetail" class="single-wrap">
                <SinglePositionDeepDive
                  v-if="positionDetail"
                  :detail="positionDetail"
                  :ai-suggested-sl="activeSingleAiSl"
                  :ai-suggested-tps="activeSingleAiTps"
                  @trade="openTradeDrawer"
                  @open-tpsl="openTpSlDialog"
                  @apply-plan="applyProtectionPlan"
                  @go-positions="goPositionManagement"
                />
                <PositionAiDiagnosisPanel
                  v-if="positionDetail"
                  scope="single"
                  :account-id="positionDetail.position.accountId"
                  :position-id="positionDetail.position.id"
                  :symbol="positionDetail.position.symbol"
                  :side="positionDetail.position.side"
                  :external-report="activeAiReport?.scope === 'single' && activeAiReport?.positionId === positionDetail.position.id ? activeAiReport : null"
                  @report-ready="handleAiReportReady"
                  @apply-ai-tpsl="applyAiTpSl"
                  @execute-reduce="executeAiReduce"
                />
              </div>
            </template>
          </main>
        </div>
      </div>
    </template>

    <!-- 一级 Tab 2：历史持仓行为归因 -->
    <HistoryPositionInsights v-else :account-id="selectedAccountId" />

    <!-- 一键策略止盈止损弹窗 -->
    <TpSlQuickDialog
      v-model="tpslDialogOpen"
      :position="tpslTargetPosition"
      :preset-sl="tpslPresetSl"
      :preset-tp="tpslPresetTp"
      @submitted="refreshAll"
    />

    <!-- 复用实盘手动交易抽屉 -->
    <el-drawer
      v-model="tradingDrawerOpen"
      title="手动交易执行（持仓分析联动）"
      size="min(1100px, 96vw)"
      :close-on-click-modal="false"
      @opened="applyPendingTrade"
    >
      <ManualTradingPanel v-if="tradingDrawerOpen" ref="manualTradingRef" @submitted="refreshAll" />
    </el-drawer>

    <!-- 历史 AI 诊断记录抽屉 -->
    <el-drawer v-model="historyDrawerOpen" title="历史 AI 持仓诊断记录" size="460px">
      <div v-if="aiReports.length" class="rep-list">
        <div v-for="rep in aiReports" :key="rep.id" class="rep-item" @click="loadHistoryReport(rep.id)">
          <div class="rep-head">
            <div class="rep-title">
              <el-tag size="small" :type="rep.scope === 'portfolio' ? 'primary' : 'warning'" effect="light">
                {{ rep.scope === 'portfolio' ? '组合' : '单仓' }}
              </el-tag>
              <strong>{{ rep.symbol || rep.accountRemark }}</strong>
            </div>
            <el-button link type="danger" size="small" @click.stop="removeHistoryReport(rep.id)">删除</el-button>
          </div>
          <div class="rep-verdict">{{ rep.verdictLabel }} · 置信度 {{ rep.confidence }}%</div>
          <p class="rep-summary">{{ rep.executiveSummary }}</p>
          <div class="rep-time">{{ rep.llmModelName }} · {{ fmtDateTime(rep.createdAt) }}</div>
        </div>
      </div>
      <el-empty v-else description="暂无历史诊断记录" />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Clock, Refresh, Right } from '@element-plus/icons-vue'
import {
  positionAnalysisApi,
  USE_POSITION_ANALYSIS_MOCK,
  type AnalyzedPositionItem,
  type ExternalPositionHint,
  type PortfolioAnalysisRes,
  type PositionAiDiagnosisReport,
  type PositionAiReportListItem,
  type PositionDetailRes,
  type ProtectionPlanOption,
} from '@/api/positionAnalysis'
import type { PositionListItem, PositionSide } from '@/api/positions'
import ManualTradingPanel from '@/views/positions/components/ManualTradingPanel.vue'
import PortfolioHealthHeader from './components/PortfolioHealthHeader.vue'
import PortfolioRiskDashboard from './components/PortfolioRiskDashboard.vue'
import StressTestSimulator from './components/StressTestSimulator.vue'
import SinglePositionDeepDive from './components/SinglePositionDeepDive.vue'
import PositionAiDiagnosisPanel from './components/PositionAiDiagnosisPanel.vue'
import HistoryPositionInsights from './components/HistoryPositionInsights.vue'
import TpSlQuickDialog from './components/TpSlQuickDialog.vue'

const ALL_ACCOUNTS = '__all__'
const isMock = USE_POSITION_ANALYSIS_MOCK

const route = useRoute()
const router = useRouter()

const primaryTab = ref<'live' | 'history'>(route.query.tab === 'history' ? 'history' : 'live')
const activeView = ref<'portfolio' | 'single'>(route.query.view === 'single' ? 'single' : 'portfolio')
const selectedAccountId = ref<string | null>(
  typeof route.query.accountId === 'string' && route.query.accountId ? route.query.accountId : null
)
const selectedPositionId = ref<string | null>(
  typeof route.query.positionId === 'string' && route.query.positionId ? route.query.positionId : null
)
const riskFilter = ref<'all' | 'risky' | 'counter'>('all')

const loadingPortfolio = ref(false)
const loadingDetail = ref(false)
const refreshCounter = ref(0)
const portfolio = ref<PortfolioAnalysisRes | null>(null)
const positionDetail = ref<PositionDetailRes | null>(null)

const aiReports = ref<PositionAiReportListItem[]>([])
const activeAiReport = ref<PositionAiDiagnosisReport | null>(null)
const historyDrawerOpen = ref(false)

const tpslDialogOpen = ref(false)
const tpslTargetPosition = ref<AnalyzedPositionItem | null>(null)
const tpslPresetSl = ref<number | null>(null)
const tpslPresetTp = ref<number | null>(null)

const tradingDrawerOpen = ref(false)
const manualTradingRef = ref<{ openWithPosition: (row: PositionListItem, action: 'close' | 'add') => Promise<void> }>()
let pendingTrade: { row: PositionListItem; action: 'close' | 'add' } | undefined

const riskyCount = computed(
  () => (portfolio.value?.positions ?? []).filter((p) => !p.hasStopLoss || p.riskLevel === 'critical' || p.riskLevel === 'high').length
)
const counterCount = computed(
  () => (portfolio.value?.positions ?? []).filter((p) => p.alignmentStatus === 'counter').length
)

const filteredPositions = computed(() => {
  const list = portfolio.value?.positions ?? []
  if (riskFilter.value === 'risky') {
    return list.filter((p) => !p.hasStopLoss || p.riskLevel === 'critical' || p.riskLevel === 'high')
  }
  if (riskFilter.value === 'counter') {
    return list.filter((p) => p.alignmentStatus === 'counter')
  }
  return list
})

const activeSingleAiSl = computed(() =>
  activeAiReport.value?.scope === 'single' && activeAiReport.value.positionId === positionDetail.value?.position.id
    ? activeAiReport.value.structured.suggestedSlPrice
    : null
)
const activeSingleAiTps = computed(() =>
  activeAiReport.value?.scope === 'single' && activeAiReport.value.positionId === positionDetail.value?.position.id
    ? activeAiReport.value.structured.suggestedTpPrices
    : []
)

function readExternalHintFromQuery(): ExternalPositionHint | undefined {
  const sym = typeof route.query.symbol === 'string' ? route.query.symbol : undefined
  if (!sym) return undefined
  const sideRaw = typeof route.query.side === 'string' ? route.query.side : undefined
  const side: PositionSide | undefined = sideRaw === 'long' || sideRaw === 'short' ? sideRaw : undefined
  const num = (v: unknown) => (typeof v === 'string' && v !== '' && Number.isFinite(Number(v)) ? Number(v) : undefined)
  return {
    accountId: typeof route.query.accountId === 'string' ? route.query.accountId : undefined,
    positionId: typeof route.query.positionId === 'string' ? route.query.positionId : undefined,
    symbol: sym,
    side,
    costPrice: num(route.query.costPrice),
    markPrice: num(route.query.markPrice),
    notional: num(route.query.notional),
    unrealizedPnl: num(route.query.unrealizedPnl),
    quantity: num(route.query.quantity),
  }
}

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtCompact(val: number): string {
  return val >= 1000 ? `${(val / 1000).toFixed(1)}k` : val.toFixed(0)
}

function fmtDateTime(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function syncRouteQuery() {
  const query: Record<string, string> = { view: activeView.value }
  if (primaryTab.value === 'history') query.tab = 'history'
  if (selectedAccountId.value) query.accountId = selectedAccountId.value
  if (activeView.value === 'single' && selectedPositionId.value) {
    query.positionId = selectedPositionId.value
    const p = portfolio.value?.positions.find((x) => x.id === selectedPositionId.value)
    if (p) {
      query.symbol = p.symbol
      query.side = p.side
    }
  }
  void router.replace({ query })
}

async function fetchPortfolio(externalHint?: ExternalPositionHint) {
  loadingPortfolio.value = true
  try {
    const res = await positionAnalysisApi.getPortfolio({
      accountId: selectedAccountId.value,
      externalHint,
    })
    portfolio.value = res
    refreshCounter.value += 1

    if (activeView.value === 'single') {
      const matched =
        res.positions.find((p) => selectedPositionId.value && p.id === selectedPositionId.value) ||
        res.positions.find((p) => externalHint?.symbol && p.symbol === externalHint.symbol && (!externalHint.side || p.side === externalHint.side)) ||
        res.positions[0]
      if (matched) {
        selectedPositionId.value = matched.id
        await fetchPositionDetail(matched, externalHint)
      } else {
        activeView.value = 'portfolio'
      }
    }
  } finally {
    loadingPortfolio.value = false
  }
}

async function fetchPositionDetail(pos: AnalyzedPositionItem, externalHint?: ExternalPositionHint) {
  loadingDetail.value = true
  try {
    positionDetail.value = await positionAnalysisApi.getPositionDetail({
      accountId: pos.accountId,
      positionId: pos.id,
      symbol: pos.symbol,
      side: pos.side,
      externalHint,
    })
  } finally {
    loadingDetail.value = false
  }
}

async function fetchAiReports() {
  const res = await positionAnalysisApi.listAiReports()
  aiReports.value = res.list
}

async function refreshAll() {
  await Promise.all([fetchPortfolio(), fetchAiReports()])
}

function handleAccountChange(val: string) {
  selectedAccountId.value = val === ALL_ACCOUNTS ? null : val
  selectedPositionId.value = null
  activeView.value = 'portfolio'
  syncRouteQuery()
  void fetchPortfolio()
}

function selectPortfolioView() {
  activeView.value = 'portfolio'
  syncRouteQuery()
}

function selectSinglePosition(pos: AnalyzedPositionItem) {
  activeView.value = 'single'
  selectedPositionId.value = pos.id
  syncRouteQuery()
  void fetchPositionDetail(pos)
}

function inspectPositionById(positionId: string) {
  const found = portfolio.value?.positions.find((p) => p.id === positionId)
  if (found) selectSinglePosition(found)
}

function openTpSlDialog(pos: AnalyzedPositionItem) {
  tpslTargetPosition.value = pos
  tpslPresetSl.value = null
  tpslPresetTp.value = null
  tpslDialogOpen.value = true
}

function applyProtectionPlan(pos: AnalyzedPositionItem, plan: ProtectionPlanOption) {
  tpslTargetPosition.value = pos
  tpslPresetSl.value = plan.stopLossPrice
  tpslPresetTp.value = plan.takeProfit1Price
  tpslDialogOpen.value = true
}

function applyAiTpSl(rep: PositionAiDiagnosisReport) {
  if (!positionDetail.value) return
  tpslTargetPosition.value = positionDetail.value.position
  tpslPresetSl.value = rep.structured.suggestedSlPrice
  tpslPresetTp.value = rep.structured.suggestedTpPrices[0] ?? null
  tpslDialogOpen.value = true
}

function toPositionListItem(pos: AnalyzedPositionItem): PositionListItem {
  return {
    id: pos.id,
    accountId: pos.accountId,
    accountRemark: pos.accountRemark,
    exchange: pos.exchange,
    symbol: pos.symbol,
    side: pos.side,
    quantity: String(pos.quantity),
    costPrice: String(pos.costPrice),
    markPrice: String(pos.markPrice),
    notional: String(pos.notional),
    unrealizedPnl: String(pos.unrealizedPnl),
    unrealizedPnlRate: String(pos.unrealizedPnlRate),
  }
}

function openTradeDrawer(pos: AnalyzedPositionItem, action: 'add' | 'close') {
  pendingTrade = { row: toPositionListItem(pos), action }
  tradingDrawerOpen.value = true
}

function executeAiReduce() {
  if (!positionDetail.value) return
  openTradeDrawer(positionDetail.value.position, 'close')
}

async function applyPendingTrade() {
  const pending = pendingTrade
  pendingTrade = undefined
  if (!pending) return
  try {
    await manualTradingRef.value?.openWithPosition(pending.row, pending.action)
  } catch {
    ElMessage.info('已打开手动交易面板（Mock 模式下请确认已绑定 OKX 账户后执行实盘下单）')
  }
}

function handleAiReportReady(rep: PositionAiDiagnosisReport) {
  activeAiReport.value = rep
  void fetchAiReports()
}

async function loadHistoryReport(id: string) {
  try {
    const rep = await positionAnalysisApi.getAiReportDetail(id)
    activeAiReport.value = rep
    historyDrawerOpen.value = false
    primaryTab.value = 'live'
    if (rep.scope === 'single' && rep.positionId) {
      inspectPositionById(rep.positionId)
    } else {
      selectPortfolioView()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '加载报告失败')
  }
}

async function removeHistoryReport(id: string) {
  await positionAnalysisApi.deleteAiReport(id)
  if (activeAiReport.value?.id === id) activeAiReport.value = null
  await fetchAiReports()
  ElMessage.success('已删除该诊断记录')
}

function goPositionManagement(pos?: AnalyzedPositionItem) {
  const query: Record<string, string> = { tab: 'positions' }
  const accId = pos?.accountId || selectedAccountId.value
  if (accId && !accId.startsWith('acc-okx-')) {
    query.accountId = accId
  }
  const posId = pos?.id || (activeView.value === 'single' ? selectedPositionId.value : null)
  if (posId) query.positionId = posId
  if (pos?.symbol) query.symbol = pos.symbol
  void router.push({ path: '/trading-accounts', query })
}

watch(primaryTab, () => syncRouteQuery())

onMounted(async () => {
  const hint = readExternalHintFromQuery()
  if (hint?.symbol) {
    activeView.value = 'single'
  }
  await Promise.all([fetchPortfolio(hint), fetchAiReports()])
  if (aiReports.value.length && activeView.value === 'single') {
    const matchedRep = aiReports.value.find((r) => r.symbol === positionDetail.value?.position.symbol)
    if (matchedRep) {
      activeAiReport.value = await positionAnalysisApi.getAiReportDetail(matchedRep.id)
    }
  }
})
</script>

<style scoped>
.position-analysis-page {
  padding: 16px 24px 28px;
  max-width: 1920px;
  margin: 0 auto;
  color: #0f172a;
  font-variant-numeric: tabular-nums;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 14px;
}

.head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.page-head h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.4px;
}

.mock-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #eff6ff;
  color: #2563eb;
  border: 1px solid #bfdbfe;
}

.acc-opt {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  font-size: 12px;
}
.acc-meta { color: #64748b; }

.head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.live-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.empty-positions-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 28px 20px;
}

.empty-ops {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
}

.workspace-split {
  display: grid;
  grid-template-columns: 310px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.sidebar-panel {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  position: sticky;
  top: 14px;
}

.portfolio-nav-btn {
  width: 100%;
  text-align: left;
  padding: 11px 12px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  cursor: pointer;
  transition: all 0.15s ease;
}
.portfolio-nav-btn:hover {
  border-color: #93c5fd;
  background: #eff6ff;
}
.portfolio-nav-btn.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  box-shadow: inset 3px 0 0 #2563eb;
}

.pn-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #0f172a;
}
.pn-count {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: #ffffff;
  color: #475569;
}
.pn-sub {
  display: flex;
  justify-content: space-between;
  margin-top: 4px;
  font-size: 11px;
  color: #64748b;
}

.sidebar-filter :deep(.el-radio-group) {
  display: flex;
  width: 100%;
}
.sidebar-filter :deep(.el-radio-button) {
  flex: 1;
}
.sidebar-filter :deep(.el-radio-button__inner) {
  width: 100%;
  padding: 6px 4px;
  font-size: 11px;
}

.pos-card-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: calc(100vh - 290px);
  overflow-y: auto;
}

.pos-nav-card {
  width: 100%;
  text-align: left;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
  cursor: pointer;
  transition: all 0.15s ease;
}
.pos-nav-card:hover {
  border-color: #93c5fd;
  background: #f8fbff;
}
.pos-nav-card.is-critical {
  border-left: 3px solid #dc2626;
}
.pos-nav-card.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  box-shadow: inset 3px 0 0 #2563eb;
}

.pnc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.pnc-sym-wrap {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.pnc-sym {
  font-size: 12px;
  font-weight: 700;
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.side-chip {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  flex-shrink: 0;
}
.side-chip.is-long { background: #f0fdf4; color: #15803d; }
.side-chip.is-short { background: #fef2f2; color: #dc2626; }
.pnc-pnl {
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
}

.pnc-mid {
  display: flex;
  justify-content: space-between;
  margin-top: 6px;
  font-size: 11px;
  color: #64748b;
}

.pnc-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.mini-tag {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 3px;
  font-weight: 600;
}
.mini-tag.is-danger { background: #fef2f2; color: #dc2626; }
.mini-tag.is-good { background: #f0fdf4; color: #15803d; }
.mini-tag.is-info { background: #eff6ff; color: #2563eb; }
.mini-tag.is-muted { background: #f1f5f9; color: #64748b; }

.main-canvas,
.single-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.rep-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.rep-item {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease;
}
.rep-item:hover {
  border-color: #2563eb;
  background: #f8fbff;
}
.rep-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}
.rep-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.rep-verdict {
  font-size: 12px;
  font-weight: 650;
  color: #1e293b;
  margin-bottom: 4px;
}
.rep-summary {
  margin: 0 0 6px;
  font-size: 12px;
  color: #475569;
  line-height: 1.45;
}
.rep-time {
  font-size: 11px;
  color: #94a3b8;
}

.is-profit { color: #16a34a !important; }
.is-loss { color: #dc2626 !important; }

@media (max-width: 1180px) {
  .workspace-split {
    grid-template-columns: 1fr;
  }
  .sidebar-panel {
    position: static;
  }
  .pos-card-list {
    max-height: none;
  }
}
</style>
