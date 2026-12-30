import { request } from './request'

export type MarketInterval = '15m' | '1h' | '4h' | '1d'
export type FavoriteBias = 'long' | 'short' | 'neutral'
export type FavoriteSource = 'manual' | 'opportunity' | 'deep_research'
export type WatchlistZoneStatus = 'in_zone' | 'hit_target' | 'invalidated' | 'waiting' | 'none'

export interface MarketSymbolItem {
  symbol: string
  baseAsset: string
  quoteAsset: string
  /** crypto：加密；us_stock：美股 USDT 永续；commodity：大宗商品 USDT 永续 */
  assetClass?: 'crypto' | 'us_stock' | 'commodity'
  instType?: 'SPOT' | 'SWAP'
  name?: string
}

export interface StockPerpItem {
  /** OKX instId，如 AAPL-USDT-SWAP */
  symbol: string
  /** 策略内标的，如 AAPLUSDT */
  canonical: string
  baseAsset: string
  name: string
  category: 'stock' | 'etf' | 'index'
  popular: boolean
  maxLeverage?: string | null
  lotSz?: string | null
  minSz?: string | null
}

export interface KlineItem {
  time: string
  open: string
  high: string
  low: string
  close: string
  volume: string
}

export interface MarketIndicators {
  symbol: string
  instId?: string
  instType?: 'SPOT' | 'SWAP'
  environment?: 'live' | 'sandbox'
  interval: MarketInterval
  latestPrice: string
  change24h: string
  high24h: string
  low24h: string
  volume24h: string
  ma5: string
  ma10: string
  ma20: string
  rsi14: string
  macd: string
  signal: string
  histogram: string
  volatility: string
  recommendation: 'bullish' | 'bearish' | 'neutral'
}

export interface FavoriteSymbolItem {
  id: number
  symbol: string
  canonicalSymbol?: string
  name: string
  assetClass: 'crypto' | 'us_stock' | 'commodity'
  instType: 'SWAP' | 'SPOT'
  groupName: string
  pinned: boolean
  sortOrder: number
  source: FavoriteSource
  bias: FavoriteBias
  addedPrice?: number | null
  targetEntryLow?: number | null
  targetEntryHigh?: number | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  opportunityScore?: number | null
  thesis: string
  tags: string[]
  createdAt?: string | null
  updatedAt?: string | null
  price?: string
  change?: string
}

export interface EnrichedFavoriteItem extends FavoriteSymbolItem {
  latestPrice?: number | null
  change24h?: number | null
  high24h?: number | null
  low24h?: number | null
  volume24h?: number | null
  sinceAddedPct?: number | null
  zoneStatus: WatchlistZoneStatus
  hasMonitor: boolean
  latestResearch?: {
    id: string
    overallBias: string
    confidence: number
    createdAt?: string | null
  } | null
}

export interface WatchlistGroupCount {
  name: string
  value: string
  count: number
}

export interface EnrichedFavoritesResponse {
  list: EnrichedFavoriteItem[]
  groups: WatchlistGroupCount[]
  summary: {
    total: number
    filtered: number
    inZoneCount: number
    updatedAt: string
  }
}

export interface AddFavoritePayload {
  symbol: string
  name?: string
  instType?: 'SWAP' | 'SPOT'
  groupName?: string
  pinned?: boolean
  source?: FavoriteSource
  bias?: FavoriteBias
  addedPrice?: number | null
  targetEntryLow?: number | null
  targetEntryHigh?: number | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  opportunityScore?: number | null
  thesis?: string
  tags?: string[]
}

export interface UpdateFavoritePayload {
  name?: string
  groupName?: string
  pinned?: boolean
  bias?: FavoriteBias
  addedPrice?: number | null
  targetEntryLow?: number | null
  targetEntryHigh?: number | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  opportunityScore?: number | null
  thesis?: string
  tags?: string[]
}

export const DEFAULT_WATCHLIST_GROUPS = [
  '默认自选',
  '重点观察',
  '待触发建仓',
  '趋势候选',
  '美股永续',
]

const marketApi = {
  searchSymbols(keyword?: string) {
    return request.get<{ list: MarketSymbolItem[] }>('/v1/market/symbols', {
      params: { keyword },
    })
  },

  listStockPerps(popularOnly = false) {
    return request.get<{ list: StockPerpItem[] }>('/v1/market/stock-perps', {
      params: { popularOnly },
    })
  },

  getKline(params: {
    symbol: string
    interval: MarketInterval
    limit?: number
    instType?: 'SPOT' | 'SWAP'
    environment?: 'live' | 'sandbox'
  }) {
    return request.get<{
      list: KlineItem[]
      instId?: string
      instType?: 'SPOT' | 'SWAP'
      environment?: 'live' | 'sandbox'
    }>('/v1/market/kline', { params })
  },

  getIndicators(params: {
    symbol: string
    interval: MarketInterval
    instType?: 'SPOT' | 'SWAP'
    environment?: 'live' | 'sandbox'
  }) {
    return request.get<MarketIndicators>('/v1/market/indicators', { params })
  },

  // 全局自选交易对相关
  getFavorites(params?: { groupName?: string; assetClass?: string; instType?: string }) {
    return request.get<{ list: FavoriteSymbolItem[] }>('/v1/market/favorites', { params })
  },

  getEnrichedFavorites(params?: {
    groupName?: string
    assetClass?: string
    instType?: string
    forceRefresh?: boolean
  }) {
    return request.get<EnrichedFavoritesResponse>('/v1/market/favorites/enriched', { params })
  },

  addFavorite(data: AddFavoritePayload) {
    return request.post<FavoriteSymbolItem>('/v1/market/favorites', data)
  },

  updateFavorite(id: number, data: UpdateFavoritePayload) {
    return request.put<FavoriteSymbolItem>(`/v1/market/favorites/${id}`, data)
  },

  removeFavorite(symbol: string) {
    return request.delete('/v1/market/favorites', { params: { symbol } })
  },

  removeFavoriteById(id: number) {
    return request.delete(`/v1/market/favorites/${id}`)
  },

  batchUpdateFavorites(data: {
    ids: number[]
    action: 'delete' | 'move_group' | 'pin' | 'unpin'
    groupName?: string
  }) {
    return request.post<{ affected: number }>('/v1/market/favorites/batch', data)
  },

  checkFavorite(symbol: string) {
    return request.get<{ isFavorite: boolean }>('/v1/market/favorites/check', {
      params: { symbol },
    })
  },

  updateFavoriteSort(items: Array<{ symbol: string; sortOrder: number }>) {
    return request.put('/v1/market/favorites/sort', { items })
  },
}

export { marketApi }
