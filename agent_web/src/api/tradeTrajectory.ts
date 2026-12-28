import { request } from './request'

export type TradeAction =
  | 'open_long'
  | 'close_long'
  | 'open_short'
  | 'close_short'
  | 'buy'
  | 'sell'

export type TradeSource = 'manual' | 'agent'

export interface LinkedAgentInfo {
  id: string
  name: string
}

export interface TrajectoryAccountOption {
  id: string
  exchange: string
  remark: string
  apiKeyMasked?: string
  enabled: boolean
  bindStatus: string
  readyForSync: boolean
  tradeCount: number
  reviewedCount: number
  lastSyncedAt?: string | null
  lastTradeAt?: string | null
  linkedAgents: LinkedAgentInfo[]
}

export interface TradeReviewItem {
  id: string
  tradeRecordId: string
  rating: number | null
  emotion: string | null
  positiveTags: string[]
  negativeTags: string[]
  entryReason: string | null
  contentMd: string | null
  improvementAction: string | null
  aiReviewMd?: string | null
  aiModelName?: string | null
  aiGeneratedAt?: string | null
  reviewedAt: string | null
  updatedAt: string | null
}

export interface TradeAgentContext {
  agentId: string | null
  agentName: string
  operationType: string | null
  reason: string | null
  marketThesis: string | null
  tradePlan: unknown
  chainOfThought: unknown[]
  decisionId: string | null
}

export interface TradeTrajectoryItem {
  id: string
  exchangeAccountId: string
  accountRemark: string
  exchange: string
  externalTradeId: string
  orderId: string | null
  instType: string | null
  symbol: string
  side: 'buy' | 'sell'
  posSide: string | null
  action: TradeAction | string
  execType: string | null
  price: string
  quantity: string
  amount: string
  fee: string
  feeCcy: string | null
  realizedPnl: string
  source: TradeSource | string
  agentId: string | null
  decisionId: string | null
  executedAt: string
  syncedAt: string | null
  reviewed: boolean
  review: TradeReviewItem | null
  agentContext: TradeAgentContext | null
  rawPayload?: Record<string, unknown> | null
}

export interface TrajectorySummary {
  totalTrades: number
  closedTrades: number
  winCount: number
  lossCount: number
  winRate: number
  profitFactor: number | null
  totalRealizedPnl: string
  totalFee: string
  reviewedCount: number
  reviewCompletionRate: number
}

export interface TrajectoryTimelineParams {
  accountId?: string
  symbol?: string
  action?: string
  side?: string
  source?: string
  pnlFilter?: 'profit' | 'loss' | 'flat' | ''
  reviewStatus?: 'reviewed' | 'unreviewed' | ''
  tag?: string
  emotion?: string
  startTime?: string
  endTime?: string
  order?: 'desc' | 'asc'
  page?: number
  pageSize?: number
}

export interface TrajectoryTimelineRes {
  list: TradeTrajectoryItem[]
  total: number
  page: number
  pageSize: number
  summary: TrajectorySummary
  meta: {
    symbols: string[]
    lastSyncedAt: string | null
  }
}

export interface SyncTrajectoryDto {
  accountId?: string
  instTypes?: string[]
  includeArchive?: boolean
  limit?: number
}

export interface SyncTrajectoryRes {
  syncedAccounts: number
  totalAccounts: number
  fetchedCount: number
  insertedCount: number
  updatedCount: number
  syncedAt: string
  warnings: string[]
}

export interface UpsertTradeReviewDto {
  rating: number | null
  emotion: string | null
  positiveTags: string[]
  negativeTags: string[]
  entryReason: string | null
  contentMd: string | null
  improvementAction: string | null
}

export interface EmotionPreset {
  value: string
  label: string
  tone: 'positive' | 'negative'
}

export interface ReviewPresetsRes {
  emotions: EmotionPreset[]
  positiveTags: string[]
  negativeTags: string[]
  customPositiveTags: string[]
  customNegativeTags: string[]
  markdownTemplate: string
}

/* ==================== Phase 2：交易回合、K线回放、周期复盘 ==================== */

export interface TradeEpisodeItem {
  episodeId: string
  exchangeAccountId: string
  accountRemark: string
  exchange: string
  symbol: string
  instType: string | null
  direction: 'long' | 'short'
  status: 'open' | 'closed'
  entryAvgPrice: string | null
  exitAvgPrice: string | null
  totalEntryQty: string
  totalExitQty: string
  remainingQty: string
  maxPositionQty: string
  entryNotional: string
  exitNotional: string
  realizedPnl: string
  returnRate: number | null
  feeTotal: string
  feeCcy: string | null
  openedAt: string
  closedAt: string | null
  lastTradeAt: string | null
  holdSeconds: number | null
  tradeCount: number
  source: 'manual' | 'agent' | 'mixed' | string
  agentNames: string[]
  reviewedCount: number
  allReviewed: boolean
  positiveTags: string[]
  negativeTags: string[]
  trades: TradeTrajectoryItem[]
}

export interface EpisodesSummary {
  totalEpisodes: number
  closedEpisodes: number
  openEpisodes: number
  winCount: number
  lossCount: number
  winRate: number
  profitFactor: number | null
  totalRealizedPnl: string
  totalFee: string
  avgHoldSeconds: number
  reviewedEpisodes: number
  reviewCompletionRate: number
}

export interface EpisodesQueryParams {
  accountId?: string
  symbol?: string
  direction?: 'long' | 'short' | ''
  status?: 'open' | 'closed' | ''
  source?: string
  pnlFilter?: 'profit' | 'loss' | 'flat' | ''
  reviewStatus?: 'reviewed' | 'unreviewed' | ''
  tag?: string
  startTime?: string
  endTime?: string
  order?: 'desc' | 'asc'
  page?: number
  pageSize?: number
}

export interface EpisodesRes {
  list: TradeEpisodeItem[]
  total: number
  page: number
  pageSize: number
  summary: EpisodesSummary
  meta: {
    symbols: string[]
    lastSyncedAt: string | null
  }
}

export interface KlineBarItem {
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export interface KlineTradeMarker {
  tradeId: string
  executedAt: string
  action: string
  side: 'buy' | 'sell'
  price: string
  quantity: string
  realizedPnl: string
  source: string
}

export interface KlineReplayRes {
  symbol: string
  exchange: string
  interval: string
  startTime: string
  endTime: string
  klines: KlineBarItem[]
  markers: KlineTradeMarker[]
  windowHigh: string | null
  windowLow: string | null
  warning: string | null
}

export type ReviewPeriodType = 'daily' | 'weekly' | 'monthly'

export interface PeriodicReviewItem {
  id: string
  accountId: string | null
  accountRemark?: string
  periodType: ReviewPeriodType | string
  periodKey: string
  periodStart: string | null
  periodEnd: string | null
  title: string | null
  rating: number | null
  summarySnapshot: Record<string, unknown>
  highlights: string | null
  mistakes: string | null
  contentMd: string | null
  nextPlan: string | null
  aiSummaryMd?: string | null
  aiModelName?: string | null
  aiGeneratedAt?: string | null
  reviewedAt: string | null
  updatedAt: string | null
}

export interface PeriodicSymbolBreakdown {
  symbol: string
  tradeCount: number
  winCount: number
  lossCount: number
  winRate: number
  realizedPnl: string
}

export interface PeriodicTagStat {
  tag: string
  count: number
  totalPnl: string
}

export interface PeriodicEmotionStat {
  emotion: string
  count: number
  totalPnl: string
  avgPnl: string
}

export interface PeriodicWorkspaceRes {
  period: {
    periodType: ReviewPeriodType
    periodKey: string
    label: string
    accountId: string | null
    startTime: string
    endTime: string
  }
  stats: TrajectorySummary & { avgRating: number | null }
  topWinners: TradeTrajectoryItem[]
  topLosers: TradeTrajectoryItem[]
  symbolBreakdown: PeriodicSymbolBreakdown[]
  positiveTagStats: PeriodicTagStat[]
  negativeTagStats: PeriodicTagStat[]
  emotionStats: PeriodicEmotionStat[]
  review: PeriodicReviewItem | null
  markdownTemplate: string
}

export interface UpsertPeriodicReviewDto {
  periodType: ReviewPeriodType
  periodKey: string
  accountId?: string | null
  title?: string | null
  rating?: number | null
  highlights?: string | null
  mistakes?: string | null
  contentMd?: string | null
  nextPlan?: string | null
}

export interface PeriodicReviewListRes {
  list: PeriodicReviewItem[]
  total: number
  page: number
  pageSize: number
}

/* ==================== Phase 3：AI 复盘诊断 & 归因统计看板 ==================== */

export interface TradeAiReviewRes {
  tradeId: string
  aiReviewMd: string
  modelName: string
  generatedAt: string
  review: TradeReviewItem | null
}

export interface PeriodicAiReportRes {
  periodType: ReviewPeriodType
  periodKey: string
  aiSummaryMd: string
  modelName: string
  generatedAt: string
  review: PeriodicReviewItem | null
}

export interface NegativeTagAttributionItem {
  tag: string
  count: number
  winCount: number
  lossCount: number
  winRate: number
  totalPnl: string
  lossAmount: string
  lossSharePct: number
}

export interface PositiveTagAttributionItem {
  tag: string
  count: number
  winCount: number
  lossCount: number
  winRate: number
  totalPnl: string
  profitAmount: string
}

export interface EmotionAttributionItem {
  emotion: string
  label: string
  tone: 'positive' | 'negative' | string
  count: number
  winCount: number
  lossCount: number
  winRate: number
  totalPnl: string
  avgPnl: string
}

export interface TimeBucketAttributionItem {
  hour?: number
  weekday?: number
  label: string
  tradeCount: number
  closedCount: number
  winCount: number
  lossCount: number
  winRate: number
  totalPnl: string
}

export interface SourceComparisonItem {
  source: 'manual' | 'agent' | string
  label: string
  tradeCount: number
  closedCount: number
  winCount: number
  lossCount: number
  winRate: number
  profitFactor: number | null
  totalPnl: string
  avgPnl: string
  totalFee: string
}

export interface RatingAttributionItem {
  rating: number
  label: string
  count: number
  winCount: number
  lossCount: number
  winRate: number
  totalPnl: string
  avgPnl: string
}

export interface AttributionReportRes {
  overview: {
    totalTrades: number
    reviewedCount: number
    reviewCompletionRate: number
    avgRating: number | null
    topLossTag: NegativeTagAttributionItem | null
    topProfitTag: PositiveTagAttributionItem | null
    bestHour: TimeBucketAttributionItem | null
    worstHour: TimeBucketAttributionItem | null
  }
  negativeTagAttribution: NegativeTagAttributionItem[]
  positiveTagAttribution: PositiveTagAttributionItem[]
  emotionMatrix: EmotionAttributionItem[]
  hourlyBreakdown: TimeBucketAttributionItem[]
  weekdayBreakdown: TimeBucketAttributionItem[]
  sourceComparison: SourceComparisonItem[]
  ratingBreakdown: RatingAttributionItem[]
  meta: {
    symbols: string[]
    accountId: string | null
    startTime: string | null
    endTime: string | null
  }
}

export const tradeTrajectoryApi = {
  getAccounts(): Promise<{ list: TrajectoryAccountOption[] }> {
    return request.get('/v1/trade-trajectory/accounts')
  },

  sync(data?: SyncTrajectoryDto): Promise<SyncTrajectoryRes> {
    return request.post('/v1/trade-trajectory/sync', data || {}, { timeout: 60000 })
  },

  getTimeline(params?: TrajectoryTimelineParams): Promise<TrajectoryTimelineRes> {
    return request.get('/v1/trade-trajectory/timeline', { params })
  },

  getEpisodes(params?: EpisodesQueryParams): Promise<EpisodesRes> {
    return request.get('/v1/trade-trajectory/episodes', { params })
  },

  getKlineReplay(params: {
    tradeId?: string
    tradeIds?: string
    interval?: string
    paddingBars?: number
  }): Promise<KlineReplayRes> {
    return request.get('/v1/trade-trajectory/kline-replay', { params, timeout: 30000 })
  },

  getTradeDetail(tradeId: string): Promise<TradeTrajectoryItem> {
    return request.get(`/v1/trade-trajectory/trades/${tradeId}`)
  },

  upsertReview(tradeId: string, data: UpsertTradeReviewDto): Promise<TradeReviewItem> {
    return request.put(`/v1/trade-trajectory/trades/${tradeId}/review`, data)
  },

  deleteReview(tradeId: string): Promise<{ deleted: boolean }> {
    return request.delete(`/v1/trade-trajectory/trades/${tradeId}/review`)
  },

  getReviewPresets(): Promise<ReviewPresetsRes> {
    return request.get('/v1/trade-trajectory/review-presets')
  },

  getPeriodicWorkspace(params: {
    periodType: ReviewPeriodType
    periodKey?: string
    accountId?: string
  }): Promise<PeriodicWorkspaceRes> {
    return request.get('/v1/trade-trajectory/periodic-reviews/workspace', { params })
  },

  listPeriodicReviews(params?: {
    periodType?: ReviewPeriodType | ''
    accountId?: string
    page?: number
    pageSize?: number
  }): Promise<PeriodicReviewListRes> {
    return request.get('/v1/trade-trajectory/periodic-reviews', { params })
  },

  upsertPeriodicReview(data: UpsertPeriodicReviewDto): Promise<PeriodicReviewItem> {
    return request.put('/v1/trade-trajectory/periodic-reviews', data)
  },

  deletePeriodicReview(reviewId: string): Promise<{ deleted: boolean }> {
    return request.delete(`/v1/trade-trajectory/periodic-reviews/${reviewId}`)
  },

  generateTradeAiReview(
    tradeId: string,
    data?: { llmModelId?: number; saveToReview?: boolean }
  ): Promise<TradeAiReviewRes> {
    return request.post(`/v1/trade-trajectory/trades/${tradeId}/ai-review`, data || {}, { timeout: 90000 })
  },

  generatePeriodicAiReport(data: {
    periodType: ReviewPeriodType
    periodKey: string
    accountId?: string | null
    llmModelId?: number
    saveToReview?: boolean
  }): Promise<PeriodicAiReportRes> {
    return request.post('/v1/trade-trajectory/periodic-reviews/ai-report', data, { timeout: 90000 })
  },

  getAttributionReport(params?: {
    accountId?: string
    symbol?: string
    startTime?: string
    endTime?: string
  }): Promise<AttributionReportRes> {
    return request.get('/v1/trade-trajectory/attribution', { params })
  },
}
