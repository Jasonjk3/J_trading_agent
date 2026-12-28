import { request } from './request'
import {
  mockCreateDeepResearch,
  mockDeleteDeepResearch,
  mockGetDeepResearchDetail,
  mockListDeepResearch,
} from '@/mocks/deepResearchMock'

/** 已接入真实后端；如需离线演示可临时改为 true */
export const USE_DEEP_RESEARCH_MOCK = false

export type ResearchBias =
  | 'strong_bullish'
  | 'bullish'
  | 'neutral'
  | 'bearish'
  | 'strong_bearish'

export type ResearchMode = 'standard' | 'deep'
export type ResearchStatus = 'pending' | 'running' | 'completed' | 'failed'
export type ResearchTimeframe = '15m' | '1h' | '4h' | '1d'

export interface ResearchKlineBar {
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export interface ResearchKeyLevels {
  strongResistance: number[]
  pivotPrice: number
  strongSupport: number[]
  watchZone: [number, number] | null
  invalidationPrice: number | null
}

export interface TimeframeResonanceItem {
  timeframe: ResearchTimeframe
  label: string
  bias: ResearchBias
  trendStrength: 'strong' | 'moderate' | 'weak'
  emaAlignment: string
  rsi14: number
  macdStatus: string
  bbPosition: string
  atrPct: number
  volumeNote: string
  keySignal: string
}

export interface DerivativesSentiment {
  fundingRatePct: number
  fundingAnnualizedPct: number
  fundingState: 'overheated' | 'neutral' | 'negative'
  openInterestUsd: number
  openInterestChange24hPct: number
  longAccountPct: number
  shortAccountPct: number
  orderbookBidPct: number
  basisPct: number
  summary: string
}

export interface ResearchArgumentItem {
  title: string
  detail: string
  dimension: 'technical' | 'derivatives' | 'macro' | 'news'
  weight: 'high' | 'medium'
}

export interface ResearchScenarioItem {
  key: 'base' | 'bull' | 'bear'
  title: string
  probability: number
  triggerCondition: string
  pathDescription: string
  targetRange: string
  invalidation: string
}

export interface HorizonOutlook {
  horizon: 'short' | 'medium' | 'macro'
  label: string
  window: string
  bias: ResearchBias
  headline: string
  coreDrivers: string[]
  keyWatch: string
}

export interface ResearchNewsItem {
  id: string
  title: string
  summary: string
  sourceName: string
  publishedAt: string
  impact: 'bullish' | 'bearish' | 'neutral'
  importance: 'high' | 'medium' | 'low'
  category: 'macro' | 'symbol' | 'sentiment' | 'user_note'
  impactNote: string
}

export interface DeepResearchStructuredResult {
  executiveSummary: string
  horizons: HorizonOutlook[]
  keyLevels: ResearchKeyLevels
  bullArguments: ResearchArgumentItem[]
  bearArguments: ResearchArgumentItem[]
  scenarios: ResearchScenarioItem[]
  riskWarnings: string[]
  actionableChecklist: string[]
}

export interface DeepResearchReport {
  id: string
  symbol: string
  instType: 'SWAP' | 'SPOT'
  mode: ResearchMode
  status: ResearchStatus
  progressStep: string
  progressPercent: number
  llmModelId: number | null
  llmModelName: string
  newsAgentIds: string[]
  customContext: string | null
  priceAtAnalysis: number
  currentPrice: number
  change24hPct: number
  overallBias: ResearchBias
  confidence: number
  timeframes: TimeframeResonanceItem[]
  klineSeries: Record<ResearchTimeframe, ResearchKlineBar[]>
  derivatives: DerivativesSentiment | null
  newsItems: ResearchNewsItem[]
  structured: DeepResearchStructuredResult
  reportMd: string
  errorMessage?: string | null
  createdAt: string
  completedAt: string | null
}

export interface DeepResearchListItem {
  id: string
  symbol: string
  mode: ResearchMode
  status: ResearchStatus
  llmModelName: string
  priceAtAnalysis: number
  currentPrice: number
  overallBias: ResearchBias
  confidence: number
  executiveSummary: string
  errorMessage?: string | null
  createdAt: string
  completedAt: string | null
}

export interface CreateDeepResearchDto {
  symbol: string
  mode: ResearchMode
  llmModelId?: number | null
  llmModelName?: string
  newsAgentIds?: string[]
  customContext?: string | null
  asyncRun?: boolean
}

export const deepResearchApi = {
  async list(params?: { symbol?: string; page?: number; pageSize?: number }): Promise<{
    list: DeepResearchListItem[]
    total: number
  }> {
    if (USE_DEEP_RESEARCH_MOCK) {
      return mockListDeepResearch(params)
    }
    return request.get('/v1/deep-research', { params })
  },

  async getDetail(id: string, params?: { refreshPrice?: boolean }): Promise<DeepResearchReport> {
    if (USE_DEEP_RESEARCH_MOCK) {
      return mockGetDeepResearchDetail(id)
    }
    return request.get(`/v1/deep-research/${id}`, { params })
  },

  async create(data: CreateDeepResearchDto): Promise<DeepResearchReport> {
    if (USE_DEEP_RESEARCH_MOCK) {
      return mockCreateDeepResearch(data)
    }
    return request.post('/v1/deep-research', data, { timeout: 180000 })
  },

  async remove(id: string): Promise<{ deleted: boolean }> {
    if (USE_DEEP_RESEARCH_MOCK) {
      return mockDeleteDeepResearch(id)
    }
    return request.delete(`/v1/deep-research/${id}`)
  },
}
