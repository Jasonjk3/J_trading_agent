import { request } from './request'

export type OpportunityMarketScope = 'all' | 'crypto_swap' | 'crypto_spot' | 'us_stock_swap'
export type OpportunityScenario =
  | 'all'
  | 'breakout'
  | 'reversion'
  | 'squeeze'
  | 'derivatives'
  | 'relative_strength'
  | 'news_catalyst'
export type OpportunityTimeframe = '15m' | '1h' | '4h' | '1d'
export type OpportunityDirection = 'all' | 'long' | 'short' | 'neutral'

export interface OpportunityScanRequest {
  marketScope?: OpportunityMarketScope
  scenario?: OpportunityScenario
  timeframe?: OpportunityTimeframe
  direction?: OpportunityDirection
  minVolumeUsdt?: number
  maxCandidates?: number
  limit?: number
  keyword?: string
}

export interface OpportunityMarketRegime {
  regimeCode?: string
  regimeLabel?: string
  suggestedFocus?: string
  advancers?: number
  decliners?: number
  totalTracked?: number
  breadthPct?: number
  btcPrice?: number | null
  btcChange24h?: number | null
  ethPrice?: number | null
  ethChange24h?: number | null
  solPrice?: number | null
  solChange24h?: number | null
  us100Change24h?: number | null
  stockCount?: number
  cryptoSwapCount?: number
  cryptoSpotCount?: number
}

export interface OpportunityNewsMatch {
  title: string
  summary: string
  sourceName: string
  publishedAt: string
  ageHours: number
  sentiment: 'bullish' | 'bearish' | 'neutral'
}

export interface OpportunityKlineBar {
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export interface OpportunitySignal {
  symbol: string
  canonicalSymbol: string
  baseAsset: string
  name: string
  assetClass: 'crypto' | 'us_stock'
  instType: 'SWAP' | 'SPOT'
  marketBucket: 'crypto_swap' | 'crypto_spot' | 'us_stock_swap'
  direction: 'long' | 'short' | 'neutral'
  scenarios: string[]
  scenarioLabels: string[]
  tags: string[]
  totalScore: number
  scoreBreakdown: {
    resonance: number
    momentum: number
    derivatives: number
    catalyst: number
  }
  latestPrice: number
  change24h: number
  range24h: number
  volume24hUsdt: number
  relativeAlpha: number
  timeframe: OpportunityTimeframe
  higherTimeframe: string
  primaryBias: string
  higherBias: string
  rsi14: number
  volRatio: number
  atrPct: number
  bbPct: number
  bbwPercentile: number
  fundingRatePct?: number | null
  openInterestUsd?: number | null
  emaAlignment: string
  macdStatus: string
  volumeNote: string
  entryZone?: [number, number] | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  rrRatio?: number | null
  thesis: string
  newsMatches: OpportunityNewsMatch[]
  klinePreview: OpportunityKlineBar[]
  isFavorite?: boolean
}

export interface OpportunityAiPick {
  symbol: string
  action: string
  conviction: string
  reason: string
  riskNote: string
}

export interface OpportunityAiBrief {
  marketTheme: string
  topPicks: OpportunityAiPick[]
  riskWarnings: string[]
  modelName?: string
  generatedAt?: string
}

export interface OpportunityScanSummary {
  id: string
  marketScope: OpportunityMarketScope
  scenario: OpportunityScenario
  timeframe: OpportunityTimeframe
  direction: OpportunityDirection
  minVolumeUsdt: number
  status: string
  scannedUniverseCount: number
  analyzedCandidateCount: number
  opportunityCount: number
  durationMs: number
  regimeLabel: string
  hasAiBrief: boolean
  llmModelName?: string
  errorMessage?: string | null
  createdAt: string
}

export interface OpportunityScanDetail extends OpportunityScanSummary {
  marketRegime: OpportunityMarketRegime
  signals: OpportunitySignal[]
  aiBrief?: OpportunityAiBrief | null
}

export const opportunityAnalysisApi = {
  scan(data: OpportunityScanRequest) {
    return request.post<OpportunityScanDetail>('/v1/opportunity-analysis/scan', data, {
      timeout: 90000,
    })
  },

  getLatestScan() {
    return request.get<OpportunityScanDetail | null>('/v1/opportunity-analysis/scans/latest')
  },

  listScans(params?: { page?: number; pageSize?: number }) {
    return request.get<{
      list: OpportunityScanSummary[]
      total: number
      page: number
      pageSize: number
    }>('/v1/opportunity-analysis/scans', { params })
  },

  getScanDetail(scanId: string) {
    return request.get<OpportunityScanDetail>(`/v1/opportunity-analysis/scans/${scanId}`)
  },

  deleteScan(scanId: string) {
    return request.delete(`/v1/opportunity-analysis/scans/${scanId}`)
  },

  generateAiBrief(scanId: string, data?: { llmModelId?: number; topN?: number }) {
    return request.post<OpportunityScanDetail>(
      `/v1/opportunity-analysis/scans/${scanId}/ai-brief`,
      data ?? {},
      { timeout: 90000 },
    )
  },
}
