import { request } from './request'
import type { ExchangeCode, PositionSide } from './positions'
import type { ResearchKeyLevels, ResearchKlineBar, ResearchTimeframe } from './deepResearch'
import {
  mockCreateAiDiagnosis,
  mockDeleteAiReport,
  mockGetAiReportDetail,
  mockGetHistoryInsights,
  mockGetPortfolioAnalysis,
  mockGetPositionDetail,
  mockListAiReports,
  mockRunStressTest,
  mockSetPositionTpSl,
} from '@/mocks/positionAnalysisMock'

/** 已接入真实后端；如需离线演示可临时改为 true */
export const USE_POSITION_ANALYSIS_MOCK = false

export type MarginMode = 'cross' | 'isolated'
export type RiskLevel = 'low' | 'medium' | 'high' | 'critical'
export type AlignmentStatus = 'aligned' | 'neutral' | 'counter'
export type AnalysisScope = 'portfolio' | 'single'
export type DiagnosisMode = 'standard' | 'deep'

export type PositionVerdictAction =
  | 'HOLD'
  | 'MOVE_SL_BREAKEVEN'
  | 'TAKE_PROFIT_PARTIAL'
  | 'REDUCE_RISK'
  | 'SET_PROTECTION'
  | 'ADD_ON_PULLBACK'
  | 'HEDGE'
  | 'CLOSE_NOW'

export interface PositionAnalysisAccountOption {
  accountId: string
  exchange: ExchangeCode
  remark: string
  totalEqUsd: number
  availableUsd: number
  frozenUsd: number
  positionCount: number
  readOnly: boolean
}

export interface PositionProtectionOrder {
  algoId: string
  ordType: 'conditional' | 'oco' | 'trigger'
  tpTriggerPx: number | null
  slTriggerPx: number | null
  sz: number
  coveragePct: number
  createdAt: string
}

export interface AnalyzedPositionItem {
  id: string
  accountId: string
  accountRemark: string
  exchange: ExchangeCode
  symbol: string
  instType: 'SWAP' | 'FUTURES' | 'MARGIN'
  side: PositionSide
  quantity: number
  costPrice: number
  trueBreakevenPrice: number
  markPrice: number
  liqPrice: number | null
  liqDistancePct: number | null
  liqBufferAtr: number | null
  dailyAtrPct: number
  notional: number
  marginUsed: number
  lever: number
  mgnMode: MarginMode
  unrealizedPnl: number
  unrealizedPnlRate: number
  cumFundingFee: number
  cumTradeFee: number
  fundingRatePct: number
  estFunding8h: number
  estFundingDaily: number
  adlLevel: number
  openedAt: string
  holdHours: number
  hasStopLoss: boolean
  hasTakeProfit: boolean
  protectionOrders: PositionProtectionOrder[]
  riskAtStopUsd: number | null
  riskAtStopPct: number | null
  alignmentScore: number
  alignmentStatus: AlignmentStatus
  riskLevel: RiskLevel
  riskTags: string[]
  betaToBtc: number
}

export interface HealthScoreDimension {
  key: string
  label: string
  score: number
  maxScore: number
  status: 'good' | 'warn' | 'danger'
  detail: string
  suggestion: string
}

export interface PortfolioHealthScore {
  total: number
  grade: 'A' | 'B' | 'C' | 'D'
  label: string
  summary: string
  dimensions: HealthScoreDimension[]
}

export interface PortfolioSummaryKpis {
  totalEquityUsd: number
  availableUsd: number
  marginUsedUsd: number
  marginUsagePct: number
  grossExposureUsd: number
  longExposureUsd: number
  shortExposureUsd: number
  netExposureUsd: number
  netExposurePct: number
  effectiveLeverage: number
  totalUnrealizedPnl: number
  totalUnrealizedPnlPct: number
  positionCount: number
  unprotectedCount: number
  riskAtStopUsd: number
  riskAtStopPct: number
  minLiqDistancePct: number | null
  minLiqBufferAtr: number | null
  estFunding8hTotal: number
  estFundingDailyTotal: number
  btcEquivalentExposureUsd: number
  hhiConcentration: number
  weightedAlignmentScore: number
}

export interface CorrelationMatrixData {
  symbols: string[]
  matrix: number[][]
  avgPairwiseCorr: number
  highRiskPairs: Array<{
    symbolA: string
    symbolB: string
    correlation: number
    combinedSharePct: number
    sameDirection: boolean
    warning: string
  }>
}

export interface PortfolioAnalysisRes {
  asOf: string
  accounts: PositionAnalysisAccountOption[]
  selectedAccountId: string | null
  health: PortfolioHealthScore
  kpis: PortfolioSummaryKpis
  positions: AnalyzedPositionItem[]
  correlation: CorrelationMatrixData
}

export interface StressTestReq {
  accountId?: string | null
  btcShockPct: number
  respectStopLoss: boolean
  volatilityMultiplier?: number
}

export interface StressTestPositionImpact {
  positionId: string
  symbol: string
  side: PositionSide
  lever: number
  betaToBtc: number
  notional: number
  projectedMovePct: number
  projectedPrice: number
  projectedPnlDelta: number
  projectedTotalPnl: number
  triggeredStatus: 'safe' | 'stop_loss' | 'take_profit' | 'liquidation'
  triggerPrice: number | null
  note: string
}

export interface StressTestRes {
  btcShockPct: number
  respectStopLoss: boolean
  currentEquityUsd: number
  projectedPnlDelta: number
  projectedEquityUsd: number
  projectedEquityChangePct: number
  projectedMarginUsagePct: number
  liquidationCount: number
  stopLossCount: number
  impacts: StressTestPositionImpact[]
}

export interface PositionTradeMarker {
  id: string
  time: string
  action: 'open_long' | 'add_long' | 'reduce_long' | 'open_short' | 'add_short' | 'reduce_short'
  label: string
  price: number
  quantity: number
  source: 'manual' | 'agent'
}

export interface PositionMfeMaeStats {
  mfePrice: number
  mfePnlUsd: number
  mfePnlPct: number
  mfeAt: string
  maePrice: number
  maePnlUsd: number
  maePnlPct: number
  maeAt: string
  profitGivebackPct: number | null
  givebackWarning: string | null
}

export interface PositionOriginContext {
  source: 'agent' | 'manual'
  agentId?: string | null
  agentName?: string | null
  openedReason: string
  originalThesis: string
  plannedTpPrice: number | null
  plannedSlPrice: number | null
  thesisStatus: 'intact' | 'weakening' | 'invalidated'
  thesisCheckNote: string
}

export interface PositionTimeframeAlignment {
  timeframe: ResearchTimeframe
  label: string
  marketBias: 'strong_bullish' | 'bullish' | 'neutral' | 'bearish' | 'strong_bearish'
  alignment: AlignmentStatus
  emaAlignment: string
  rsi14: number
  macdStatus: string
  atrPct: number
  keySignal: string
  impactOnPosition: string
}

export interface PositionDerivativesContext {
  fundingRatePct: number
  fundingAnnualizedPct: number
  fundingImpactOnPosition: 'favorable' | 'neutral' | 'unfavorable'
  openInterestUsd: number
  openInterestChange24hPct: number
  longAccountPct: number
  shortAccountPct: number
  crowdingRisk: 'low' | 'medium' | 'high'
  basisPct: number
  summary: string
}

export interface PositionNewsItem {
  id: string
  title: string
  sourceName: string
  publishedAt: string
  impactOnPosition: 'favorable' | 'unfavorable' | 'neutral'
  importance: 'high' | 'medium' | 'low'
  note: string
}

export interface ProtectionPlanOption {
  key: 'tight' | 'standard' | 'swing' | 'breakeven'
  label: string
  description: string
  stopLossPrice: number
  takeProfit1Price: number
  takeProfit2Price: number
  maxLossUsd: number
  maxLossPctOfEquity: number
  expectedProfit1Usd: number
  riskRewardRatio: number
  recommended: boolean
}

export interface PositionDetailRes {
  asOf: string
  position: AnalyzedPositionItem
  accountEquityUsd: number
  klineSeries: Record<ResearchTimeframe, ResearchKlineBar[]>
  keyLevels: ResearchKeyLevels
  tradeMarkers: PositionTradeMarker[]
  mfeMae: PositionMfeMaeStats
  origin: PositionOriginContext
  timeframes: PositionTimeframeAlignment[]
  derivatives: PositionDerivativesContext
  newsItems: PositionNewsItem[]
  protectionPlans: ProtectionPlanOption[]
}

export interface HistoryScatterPoint {
  id: string
  symbol: string
  side: PositionSide
  lever: number
  holdHours: number
  pnlUsd: number
  pnlRatePct: number
  closeType: 'manual' | 'liquidation' | 'partial_liquidation' | 'adl' | 'delivery'
  closedAt: string
}

export interface LeverageBucketStat {
  bucket: string
  count: number
  winRatePct: number
  avgPnlRatePct: number
  totalPnlUsd: number
  profitFactor: number | null
  liquidationCount: number
}

export interface SideComparisonStat {
  side: PositionSide
  label: string
  count: number
  winRatePct: number
  totalPnlUsd: number
  avgPnlUsd: number
  avgHoldHours: number
  profitFactor: number | null
}

export interface CloseTypeAuditItem {
  closeType: string
  label: string
  count: number
  sharePct: number
  totalPnlUsd: number
  tone: 'normal' | 'warn' | 'danger'
}

export interface HistoryPositionInsightsRes {
  days: number
  totalClosed: number
  winRatePct: number
  totalRealizedPnlUsd: number
  avgWinHoldHours: number
  avgLossHoldHours: number
  dispositionRatio: number
  dispositionDiagnosis: string
  optimalLeverageBucket: string
  abnormalCloseCount: number
  abnormalCloseLossUsd: number
  scatterPoints: HistoryScatterPoint[]
  leverageBuckets: LeverageBucketStat[]
  sideComparison: SideComparisonStat[]
  closeTypeAudit: CloseTypeAuditItem[]
}

export interface PositionPlaybookItem {
  condition: string
  triggerPrice?: string
  action: string
  sizeSuggestion: string
  rationale: string
}

export interface PositionAiDiagnosisStructured {
  executiveSummary: string
  verdictAction: PositionVerdictAction
  verdictLabel: string
  urgency: 'low' | 'medium' | 'high' | 'immediate'
  confidence: number
  supportingPoints: Array<{ title: string; detail: string; dimension: 'technical' | 'risk' | 'derivatives' | 'news' }>
  riskPoints: Array<{ title: string; detail: string; dimension: 'technical' | 'risk' | 'derivatives' | 'news' }>
  suggestedSlPrice: number | null
  suggestedTpPrices: number[]
  suggestedReducePct: number | null
  playbooks: PositionPlaybookItem[]
  riskWarnings: string[]
}

export interface PositionAiDiagnosisReport {
  id: string
  scope: AnalysisScope
  accountId: string | null
  accountRemark: string
  positionId: string | null
  symbol: string | null
  side: PositionSide | null
  mode: DiagnosisMode
  status: 'pending' | 'running' | 'completed' | 'failed'
  progressStep: string
  progressPercent: number
  llmModelId: number | null
  llmModelName: string
  userIntent: string | null
  healthScoreAtAnalysis: number
  priceAtAnalysis: number | null
  currentPrice: number | null
  unrealizedPnlAtAnalysis: number
  structured: PositionAiDiagnosisStructured
  reportMd: string
  createdAt: string
  completedAt: string | null
}

export interface PositionAiReportListItem {
  id: string
  scope: AnalysisScope
  accountRemark: string
  symbol: string | null
  side: PositionSide | null
  mode: DiagnosisMode
  status: 'pending' | 'running' | 'completed' | 'failed'
  llmModelName: string
  verdictAction: PositionVerdictAction
  verdictLabel: string
  confidence: number
  healthScoreAtAnalysis: number
  executiveSummary: string
  createdAt: string
}

export interface CreatePositionAiDiagnosisDto {
  scope: AnalysisScope
  accountId?: string | null
  positionId?: string | null
  symbol?: string | null
  side?: PositionSide | null
  mode: DiagnosisMode
  llmModelId?: number | null
  llmModelName?: string
  userIntent?: string | null
}

export interface SetPositionTpSlDto {
  accountId: string
  positionId: string
  symbol: string
  side: PositionSide
  ordType: 'conditional' | 'oco'
  tpTriggerPx?: number | null
  slTriggerPx?: number | null
  coveragePct: number
  sz: number
}

export interface SetPositionTpSlRes {
  algoId: string
  order: PositionProtectionOrder
  message: string
}

export interface ExternalPositionHint {
  accountId?: string
  positionId?: string
  symbol?: string
  side?: PositionSide
  costPrice?: number
  markPrice?: number
  notional?: number
  unrealizedPnl?: number
  quantity?: number
}

export const positionAnalysisApi = {
  async getPortfolio(params?: {
    accountId?: string | null
    exchange?: ExchangeCode
    side?: PositionSide
    corrWindowDays?: number
    externalHint?: ExternalPositionHint
  }): Promise<PortfolioAnalysisRes> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockGetPortfolioAnalysis(params)
    }
    const query = params
      ? {
          accountId: params.accountId || undefined,
          exchange: params.exchange || undefined,
          side: params.side || undefined,
          corrWindowDays: params.corrWindowDays,
        }
      : undefined
    return request.get('/v1/position-analysis/portfolio', { params: query })
  },

  async runStressTest(data: StressTestReq): Promise<StressTestRes> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockRunStressTest(data)
    }
    return request.post('/v1/position-analysis/stress-test', data)
  },

  async getPositionDetail(params: {
    accountId?: string | null
    positionId?: string | null
    symbol?: string | null
    side?: PositionSide | null
    externalHint?: ExternalPositionHint
  }): Promise<PositionDetailRes> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockGetPositionDetail(params)
    }
    const query = {
      accountId: params.accountId || undefined,
      positionId: params.positionId || undefined,
      symbol: params.symbol || undefined,
      side: params.side || undefined,
    }
    return request.get('/v1/position-analysis/position-detail', { params: query })
  },

  async getHistoryInsights(params?: {
    accountId?: string | null
    days?: number
  }): Promise<HistoryPositionInsightsRes> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockGetHistoryInsights(params)
    }
    return request.get('/v1/position-analysis/history-insights', { params })
  },

  async createAiDiagnosis(
    data: CreatePositionAiDiagnosisDto,
    onProgress?: (step: string, percent: number) => void
  ): Promise<PositionAiDiagnosisReport> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockCreateAiDiagnosis(data, onProgress)
    }
    return request.post('/v1/position-analysis/ai-diagnose', data, { timeout: 180000 })
  },

  async listAiReports(params?: {
    scope?: AnalysisScope
    symbol?: string
    page?: number
    pageSize?: number
  }): Promise<{ list: PositionAiReportListItem[]; total: number }> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockListAiReports(params)
    }
    return request.get('/v1/position-analysis/reports', { params })
  },

  async getAiReportDetail(id: string): Promise<PositionAiDiagnosisReport> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockGetAiReportDetail(id)
    }
    return request.get(`/v1/position-analysis/reports/${id}`)
  },

  async deleteAiReport(id: string): Promise<{ deleted: boolean }> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockDeleteAiReport(id)
    }
    return request.delete(`/v1/position-analysis/reports/${id}`)
  },

  async setPositionTpSl(data: SetPositionTpSlDto): Promise<SetPositionTpSlRes> {
    if (USE_POSITION_ANALYSIS_MOCK) {
      return mockSetPositionTpSl(data)
    }
    return request.post('/v1/manual-trading/algo-orders', data)
  },
}
